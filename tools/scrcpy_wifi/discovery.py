"""Пошук ADB-портів: скан LAN, підбір динамічного порту, розпізнавання хостів."""
import concurrent.futures
import re
import threading
import time

from .common import DEFAULT_ADB_PORT, _prompt, _split_serial, _stdin_interactive, log
from .net import _tcp_port_open, get_local_subnets
from .mdns import mdns_discover_adb
from .adb import _quick_conn, adb_connect_fast, adb_pair_verify, diagnose_connect_fail, get_device_display_name, get_device_info
from .history import load_last_phone, save_last_phone


def get_scan_ports(adb_port=5555, extra_ports=None, include_last=True, mdns_ports=None):
    """Зібрати впорядкований список портів для LAN-скану.

    Порядок (від найімовірнішого):
      [adb_port (--adb-port/5555), порт останнього відомого пристрою,
       --scan-ports, динамічні порти з mDNS].
    """
    try:
        adb_port = int(adb_port)
    except Exception:
        adb_port = DEFAULT_ADB_PORT
    ports = [adb_port]
    if include_last:
        try:
            _lip, _lport = _split_serial(load_last_phone(), adb_port)
            _lport = int(_lport)
            if 1 <= _lport <= 65535 and _lport not in ports:
                ports.append(_lport)
        except Exception:
            pass
    for p in (extra_ports or []):
        try:
            p = int(p)
            if 1 <= p <= 65535 and p not in ports:
                ports.append(p)
        except Exception:
            pass
    for p in (mdns_ports or []):
        try:
            p = int(p)
            if 1 <= p <= 65535 and p not in ports:
                ports.append(p)
        except Exception:
            pass
    return ports


def resolve_connect_port(ip, adb_port=5555, mdns_timeout=1.5, extra_ports=None,
                         try_tcp=True):
    """Знайти робочий ADB-порт для ВІДОМОГО IP (ручне введення без порту).

    Порядок: mDNS connect-порт цього IP -> порт останнього пристрою ->
    adb_port/5555 -> --scan-ports -> mDNS-порти інших пристроїв.
    Повертає порт (int) або 0 якщо нічого не відкрито.
    """
    ip = (ip or "").strip()
    if not ip:
        return 0
    try:
        adb_port = int(adb_port)
    except Exception:
        adb_port = DEFAULT_ADB_PORT
    mdns_ports_here = []
    mdns_ports_all = []
    try:
        devs = mdns_discover_adb(timeout=max(0.8, min(float(mdns_timeout), 3.0)))
        for d in devs:
            if d.get("kind") == "connect" and d.get("ips") and d.get("port"):
                try:
                    mdns_ports_all.append(int(d["port"]))
                except Exception:
                    pass
                if d["ips"][0] == ip:
                    mdns_ports_here.append(int(d["port"]))
    except Exception:
        pass
    cands = []
    for p in mdns_ports_here:
        if p not in cands:
            cands.append(p)
    try:
        _lip, _lport = _split_serial(load_last_phone(), adb_port)
        _lport = int(_lport)
        if _lip == ip and _lport not in cands:
            cands.append(_lport)
    except Exception:
        pass
    if adb_port not in cands:
        cands.append(adb_port)
    if DEFAULT_ADB_PORT not in cands:
        cands.append(DEFAULT_ADB_PORT)
    for p in (extra_ports or []):
        try:
            p = int(p)
            if p not in cands:
                cands.append(p)
        except Exception:
            pass
    for p in mdns_ports_all:
        if p not in cands:
            cands.append(p)
    if not try_tcp:
        return cands[0] if cands else 0
    for p in cands:
        try:
            if _tcp_port_open(ip, p, 0.5):
                if p != adb_port:
                    log(f"Found open port {p} for {ip} (instead of {adb_port}).")
                return p
        except Exception:
            pass
    return 0


def sweep_connect_port(ip, exclude=(), timeout=0.2, workers=512,
                       port_min=30000, port_max=49999, seen=None):
    """Перебір динамічних портів ОДНОГО IP — останній шанс після парування.

    Коли mDNS connect-сервіс не видно (ріже роутер), а IP телефону ТОЧНО
    відомий (парування щойно пройшло), порт підключення шукаємо перебором
    типового діапазону Бездротового налагодження. Повертає порт з ВІДКРИТИМ
    TCP або 0. Займає ~10-15с, тому викликається тільки тут, а не при кожному скані.
    seen: якщо передано список — сюди допишуться ВСІ знайдені відкриті порти
    (знадобиться guided-флоу для парування).
    """
    ip = (ip or "").strip()
    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", ip):
        return 0
    try:
        excl = {int(p) for p in (exclude or [])}
    except Exception:
        excl = set()
    ports = [p for p in range(port_min, port_max + 1) if p not in excl]
    log(f"Probing ports {ip}:{port_min}-{port_max} (up to ~15s, looking for the dynamic port)...")
    found = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            fut2port = {ex.submit(_tcp_port_open, ip, p, timeout): p for p in ports}
            for fut in concurrent.futures.as_completed(fut2port):
                try:
                    if fut.result():
                        p = fut2port[fut]
                        found.append(p)
                        if seen is not None and p not in seen:
                            seen.append(p)
                        log(f"  ... {ip}:{p} is open, checking if it is ADB...")
                        # Перевіряємо одразу, не чекаючи кінця перебору
                        if adb_connect_fast(ip, p, timeout=4.0):
                            log(f"Found it: {ip}:{p} responds as ADB.")
                            try:
                                ex.shutdown(wait=False, cancel_futures=True)
                            except TypeError:
                                pass
                            found.sort()
                            return p
                except Exception:
                    pass
    except KeyboardInterrupt:
        raise
    except Exception:
        pass
    if found:
        log(f"Open ports on {ip}: {found}, but adb connect failed.")
    else:
        log(f"No open ports in range {port_min}-{port_max} on {ip}.")
    return 0


def _find_connect_port_after_pair(ip, pair_port=0, extra_ports=None):
    """Знайти connect-порт після успішного парування.

    Порядок: mDNS -> TCP-прощуп відомих кандидатів -> перебір 30000-49999.
    Повертає порт або 0. Pair-порт свідомо виключаємо (це інший сервіс).
    """
    try:
        pair_port = int(pair_port or 0)
    except Exception:
        pair_port = 0
    try:
        found = resolve_connect_port(ip, mdns_timeout=2.0, extra_ports=extra_ports)
    except Exception:
        found = 0
    if found and found != pair_port:
        return found
    try:
        return sweep_connect_port(ip, exclude=(pair_port,) if pair_port else ())
    except Exception:
        return 0


def guided_connect_by_ip(ip, pair_code=None, extra_ports=None, adb_port=5555,
                         mdns_timeout=2.0):
    """IP відомий (знайшли сканом або ввів користувач) — РЕШТУ знаходимо САМІ.

    1) Прощупуємо відомі порти (5555, останній, --scan-ports, mDNS-порти цього IP).
    2) Перебір 30000-49999 цього IP (ловить динамічні порти налагодження).
    3) По кожному відкритому: adb connect. Успіх -> (port, True).
    4) Якщо connect ніде не пішов (треба парування): питаємо ТІЛЬКИ код
       з екрану і пробуємо adb pair по відкритих портах, потім connect.
    Повертає (port, ok). Порти з екрану вводити НЕ треба.
    """
    ip = (ip or "").strip()
    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", ip):
        return 0, False
    try:
        adb_port = int(adb_port)
    except Exception:
        adb_port = DEFAULT_ADB_PORT
    # Відомі кандидати + mDNS-порти САМЕ цього IP
    cands = get_scan_ports(adb_port, extra_ports=extra_ports, include_last=True)
    try:
        for d in mdns_discover_adb(timeout=min(float(mdns_timeout), 2.0)):
            if d.get("ips") and d["ips"][0] == ip and d.get("port"):
                p = int(d["port"])
                if p not in cands:
                    cands.append(p)
    except Exception:
        pass
    log(f"Picking a port for {ip} (candidates: {', '.join(str(p) for p in cands)})...")
    opens = []
    for p in cands:
        try:
            if _tcp_port_open(ip, p, 0.5) and p not in opens:
                opens.append(p)
        except Exception:
            pass
    # Перебір динаміки (збираємо ВСІ відкриті, знадобляться і для pair)
    seen = []
    try:
        sweep_hit = sweep_connect_port(ip, exclude=(), seen=seen)
    except Exception:
        sweep_hit = 0
        seen = []
    if sweep_hit:
        save_last_phone(f"{ip}:{sweep_hit}")
        return sweep_hit, True
    for p in (seen or []):
        if p not in opens:
            opens.append(p)
    # Connect по кожному відкритому
    for p in opens:
        log(f"Trying adb connect {ip}:{p}...")
        if _quick_conn(ip, p):
            name = get_device_display_name(f"{ip}:{p}")
            log(f"Connected: {ip}:{p} - {name}.")
            save_last_phone(f"{ip}:{p}")
            return p, True
    # Треба парування: питаємо ТІЛЬКИ код, pair-порт визначаємо перебором
    code = (pair_code or "").strip()
    if not code:
        if not _stdin_interactive():
            log("Pairing is required but no code was given (non-interactive mode, pass --pair-code).")
            return 0, False
        log("Looks like the phone is not paired yet. On the screen: 'Pair device with pairing code'.")
        code = _prompt("Enter the 6-digit code from the phone screen: ")
    if not code:
        return 0, False
    for p in opens:
        log(f"Trying to pair on {ip}:{p}...")
        if adb_pair_verify(ip, p, code, timeout=15):
            log(f"Paired on {ip}:{p}, looking for the connection port...")
            for q in opens:
                if q == p:
                    continue
                if _quick_conn(ip, q):
                    name = get_device_display_name(f"{ip}:{q}")
                    log(f"Connected over Wi-Fi WITHOUT cable: {ip}:{q} - {name}.")
                    save_last_phone(f"{ip}:{q}")
                    return q, True
            f = _find_connect_port_after_pair(ip, p, extra_ports=extra_ports)
            if f and _quick_conn(ip, f):
                name = get_device_display_name(f"{ip}:{f}")
                log(f"Connected over Wi-Fi WITHOUT cable: {ip}:{f} - {name}.")
                save_last_phone(f"{ip}:{f}")
                return f, True
            diagnose_connect_fail(ip, p)
            return 0, False
    log("No open port accepted the pairing code. The code is one-time - refresh the screen and try again.")
    return 0, False


def identify_host(ip, ports):
    """Чи є на IP живий ADB? Прощупуємо кандидатні порти, читаємо назву з телефона.

    Повертає info dict (як get_device_info) або None. Приймає і device, і
    unauthorized/offline (такі теж підписуємо — це точно телефони).
    """
    ip = (ip or "").strip()
    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", ip):
        return None
    for p in (ports or []):
        try:
            p = int(p)
        except Exception:
            continue
        try:
            if not _tcp_port_open(ip, p, 0.35):
                continue
        except Exception:
            continue
        try:
            info = get_device_info(ip, p)
        except Exception:
            continue
        if info.get("state") in ("device", "unauthorized", "offline"):
            return info
    return None


def identify_hosts(ips, ports, workers=8):
    """Паралельно розпізнати список IP. Повертає {ip: info} тільки для ADB-хостів."""
    found = {}
    lock = threading.Lock()

    def _one(ip):
        info = None
        try:
            info = identify_host(ip, ports)
        except Exception:
            info = None
        if info is not None:
            with lock:
                found[ip] = info
        return ip

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            list(ex.map(_one, list(ips or [])))
    except Exception:
        pass
    return found


def scan_lan_for_adb_ports(ports, timeout=0.45, workers=96, first_ip=None, on_found=None):
    """Просканувати LAN по КІЛЬКОХ портах (5555 + динамічні порти Wi-Fi налагодження).

    ports: список портів. on_found(ip, port): колбек одразу як знайдено
    (для сумісності колбек on_found(ip) з одним аргументом теж підтримується).
    Повертає відсортований список (ip, port).
    """
    try:
        ports = [int(p) for p in (ports or []) if 1 <= int(p) <= 65535]
    except Exception:
        ports = []
    ports = list(dict.fromkeys(ports))
    if not ports:
        return []
    nets = get_local_subnets(first_ip=first_ip)
    if not nets:
        log("LAN scan: failed to determine the local subnet.")
        return []
    targets = []
    for net in nets:
        hosts = list(net.hosts())
        # Захист від /22 і більше (хоч get_local_subnets вже ріже до /24, перестраховуємось)
        if len(hosts) > 1024:
            log(f"LAN scan: {net} is too large ({len(hosts)} addresses) - scanning the first 1024.")
            hosts = hosts[:1024]
        targets.extend(str(h) for h in hosts)
    # Прибрати дублікати, зберегти порядок (пріоритетна підмережа — першою)
    targets = list(dict.fromkeys(targets))
    if not targets:
        return []
    log(f"Scanning network: {', '.join(str(n) for n in nets)} "
        f"({len(targets)} addresses, ports {', '.join(str(p) for p in ports)})... this will take a few seconds.")
    open_pairs = []
    t0 = time.time()
    combos = [(ip, port) for ip in targets for port in ports]
    # Більше комбінацій — більше воркерів, але не безмежно
    eff_workers = min(max(workers, 96), 256) if len(ports) > 1 else workers
    with concurrent.futures.ThreadPoolExecutor(max_workers=eff_workers) as ex:
        fut2pair = {ex.submit(_tcp_port_open, ip, port, timeout): (ip, port)
                    for ip, port in combos}
        for fut in concurrent.futures.as_completed(fut2pair):
            try:
                if fut.result():
                    ip, port = fut2pair[fut]
                    open_pairs.append((ip, port))
                    if on_found:
                        try:
                            try:
                                on_found(ip, port)
                            except TypeError:
                                on_found(ip)
                        except Exception:
                            pass
            except Exception:
                pass
    # Сортуємо як IP, потім порт
    try:
        open_pairs.sort(key=lambda t: (tuple(int(p) for p in t[0].split(".")), t[1]))
    except Exception:
        open_pairs.sort()
    dt = time.time() - t0
    if open_pairs:
        log(f"Open ADB ports: {', '.join(f'{ip}:{p}' for ip, p in open_pairs)} (scan {dt:.1f}s).")
    else:
        log(f"Nothing with open ports {ports} found (scan {dt:.1f}s).")
        log("Hint: enable Wireless debugging on the phone or run 'adb tcpip 5555' over USB.")
    return open_pairs


def scan_lan_for_adb(adb_port=5555, timeout=0.45, workers=96, first_ip=None, on_found=None,
                     extra_ports=None, mdns_ports=None):
    """Просканувати всі локальні підмережі, повернути сортированный список IP з відкритим adb-портом.

    first_ip: підмережа з цим IP сканується першою. on_found(ip): колбек одразу як
    знайдено відкритий порт (не чекаючи кінця скану — для живого оновлення списку).
    extra_ports/mdns_ports: додаткові порти (динамічні порти Бездротового
    налагодження, --scan-ports). Якщо їх нема — поведінка як раніше (тільки adb_port).
    УВАГА: при кількох портах повертає IP у яких відкритий ХОЧА Б ОДИН з портів.
    Для точних пар (ip, port) використовуйте scan_lan_for_adb_ports().
    """
    ports = get_scan_ports(adb_port, extra_ports=extra_ports,
                           include_last=True, mdns_ports=mdns_ports)
    if len(ports) == 1:
        nets = get_local_subnets(first_ip=first_ip)
        if not nets:
            log("LAN scan: failed to determine the local subnet.")
            return []
        targets = []
        for net in nets:
            hosts = list(net.hosts())
            # Захист від /22 і більше (хоч get_local_subnets вже ріже до /24, перестраховуємось)
            if len(hosts) > 1024:
                log(f"LAN scan: {net} is too large ({len(hosts)} addresses) - scanning the first 1024.")
                hosts = hosts[:1024]
            targets.extend(str(h) for h in hosts)
        # Прибрати дублікати, зберегти порядок (пріоритетна підмережа — першою)
        targets = list(dict.fromkeys(targets))
        if not targets:
            return []
        log(f"Scanning network: {', '.join(str(n) for n in nets)} "
            f"({len(targets)} addresses, port {adb_port})... this will take a few seconds.")
        open_ips = []
        t0 = time.time()
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            fut2ip = {ex.submit(_tcp_port_open, ip, adb_port, timeout): ip for ip in targets}
            for fut in concurrent.futures.as_completed(fut2ip):
                try:
                    if fut.result():
                        ip = fut2ip[fut]
                        open_ips.append(ip)
                        if on_found:
                            try:
                                on_found(ip)
                            except Exception:
                                pass
                except Exception:
                    pass
        # Сортуємо як IP, не як рядки (щоб .100 не було перед .20)
        try:
            open_ips.sort(key=lambda s: tuple(int(p) for p in s.split(".")))
        except Exception:
            open_ips.sort()
        dt = time.time() - t0
        if open_ips:
            log(f"Open port {adb_port} found on: {', '.join(open_ips)} (scan {dt:.1f}s).")
        else:
            log(f"Nothing with open port {adb_port} found (scan {dt:.1f}s).")
            log("Hint: enable Wireless debugging on the phone or run 'adb tcpip 5555' over USB.")
        return open_ips
    # Кілька портів: один прохід, повертаємо унікальні IP (перший знайдений порт — пріоритет adb_port)
    pairs = scan_lan_for_adb_ports(ports, timeout=timeout, workers=workers,
                                   first_ip=first_ip, on_found=on_found)
    best = {}
    rank = {p: i for i, p in enumerate(ports)}
    for ip, port in pairs:
        if ip not in best or rank.get(port, 99) < rank.get(best[ip], 99):
            best[ip] = port
    try:
        return sorted(best.keys(), key=lambda s: tuple(int(p) for p in s.split(".")))
    except Exception:
        return sorted(best.keys())


def scan_lan_with_names(adb_port=5555, timeout=0.45, on_found=None, first_ip=None,
                        on_port_open=None, adb_ports=None, extra_ports=None, mdns_ports=None):
    """Скан LAN + назва кожного пристрою. Повертає список dict (див. get_device_info).

    Назви читаються ПАРАЛЕЛЬНО (по ~2с на всі, а не по черзі). on_port_open(ip):
    порт відкрився (назви ще нема). on_found(info): готова назва (одразу, не чекаючи інших).
    adb_ports: явний список портів для скану. Якщо не задано — збирається сам:
    [adb_port, порт останнього пристрою, extra_ports (--scan-ports), mdns_ports].
    Це знаходить і 5555 (adb tcpip), і ДИНАМІЧНІ порти Бездротового налагодження.
    """
    ports = list(adb_ports) if adb_ports else get_scan_ports(
        adb_port, extra_ports=extra_ports, include_last=True, mdns_ports=mdns_ports)
    try:
        ports = [int(p) for p in ports if 1 <= int(p) <= 65535]
    except Exception:
        ports = [adb_port]
    ports = list(dict.fromkeys(ports))
    if not ports:
        ports = [adb_port]

    def on_open(ip, port=None):
        if on_port_open:
            try:
                try:
                    on_port_open(ip, port if port is not None else ports[0])
                except TypeError:
                    on_port_open(ip)
            except Exception:
                pass

    if len(ports) == 1:
        ips = scan_lan_for_adb(adb_port=ports[0], timeout=timeout,
                               first_ip=first_ip, on_found=on_open)
        pairs = [(ip, ports[0]) for ip in ips]
    else:
        pairs = scan_lan_for_adb_ports(ports, timeout=timeout,
                                       first_ip=first_ip, on_found=on_open)
    if not pairs:
        return []
    infos = []
    lock = threading.Lock()

    def resolve(pair):
        ip, port = pair
        info = get_device_info(ip, port)
        with lock:
            infos.append(info)
        log(f"  - {info['serial']} — {info['name']}")
        if on_found:
            try:
                on_found(info)
            except Exception:
                pass
        return info

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(resolve, pairs))
    try:
        infos.sort(key=lambda d: (tuple(int(p) for p in d["ip"].split(".")), d.get("serial", "")))
    except Exception:
        pass
    return infos
