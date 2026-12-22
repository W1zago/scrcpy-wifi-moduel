"""Консольний сценарій: меню вибору, Бездротове налагодження, USB->Wi-Fi."""
import concurrent.futures
import re
import subprocess
import sys
import time

from . import settings, tailscale

from .common import DEFAULT_ADB_PORT, _prompt, _split_serial, _stdin_interactive, log, run
from .net import _tcp_port_open, discover_alive_ips
from .mdns import mdns_discover_adb
from .adb import adb_connect_fast, adb_connect_verify, adb_pair_verify, detect_phone_ips, diagnose_connect_fail, get_device_display_name, print_adb_devices
from .discovery import _find_connect_port_after_pair, get_scan_ports, guided_connect_by_ip, identify_hosts, resolve_connect_port, scan_lan_with_names
from .history import load_last_phone, save_last_phone
from .ui_backend import gui_pick_and_connect


def interactive_pick_ip(ips, names=None):
    """Список живих IP -> вибір користувача. Повертає IP або ''.
    names: {ip: 'назва'} — підписані показуються з назвою."""
    if not ips:
        return ""
    log("")
    log(f"Live hosts on the network: {len(ips)}. Which one is your phone? "
        "(IP is shown at: Settings -> About phone -> Status, or Wi-Fi -> your network)")
    # Позначаємо у кого відкрито 5555 (ймовірно adb/tcpip)
    marks = {}
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
            res = list(ex.map(lambda a: (a, _tcp_port_open(a, 5555, 0.35)), ips))
        marks = dict(res)
    except Exception:
        pass
    for i, ip in enumerate(ips, 1):
        tag = " [likely ADB:5555]" if marks.get(ip) else ""
        if names and names.get(ip):
            tag = f" — {names[ip]}"
        log(f"  {i}. {ip}{tag}")
    log("  0. Enter IP manually / skip")
    log("")
    try:
        ans = input(f"Enter a number (1-{len(ips)}) or IP, 0/Enter to skip: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return ""
    if not ans or ans == "0":
        return ""
    if ans.isdigit():
        idx = int(ans)
        if 1 <= idx <= len(ips):
            return ips[idx - 1]
        return ""
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", ans):
        return ans
    return ""


def interactive_pick_device(dev_infos, adb_port=5555, pick=None):
    """Показати список і попросити вибрати. Повертає IP (або ''). Зайві підключення відключає."""
    if not dev_infos:
        return ""
    log("")
    log(f"Found {len(dev_infos)} devices on the network. Which one to join?")
    for i, d in enumerate(dev_infos, 1):
        log(f"  {i}. {d['serial']} — {d['name']}")
    log("  0. Skip (demo without phone)")
    log("")

    def cleanup(keep_ip):
        for d in dev_infos:
            if d["ip"] != keep_ip:
                try:
                    subprocess.run(["adb", "disconnect", d["serial"]],
                                   capture_output=True, timeout=10)
                except Exception:
                    pass

    # Неінтерактивний вибір через --pick (номер або IP)
    if pick:
        p = str(pick).strip()
        chosen = ""
        if p.isdigit():
            idx = int(p)
            if 1 <= idx <= len(dev_infos):
                chosen = dev_infos[idx - 1]["ip"]
        else:
            for d in dev_infos:
                if d["ip"] == p or d["serial"] == p or p in d["serial"]:
                    chosen = d["ip"]
                    break
        if chosen:
            log(f"Auto-select (--pick {pick}): {chosen}.")
            cleanup(chosen)
            return chosen
        log(f"--pick={pick} matched nothing, asking manually...")

    # Один пристрій + неінтерактивний термінал (скрипт/CI) — беремо його мовчки
    try:
        interactive = sys.stdin.isatty()
    except Exception:
        interactive = False
    if not interactive:
        if len(dev_infos) == 1:
            log(f"Non-interactive mode - taking the only device {dev_infos[0]['ip']} automatically.")
            return dev_infos[0]["ip"]
        log("Non-interactive mode with several devices - taking the first one in device state (if any).")
        for d in dev_infos:
            if d["state"] == "device":
                cleanup(d["ip"])
                return d["ip"]
        return ""

    # Інтерактивний вибір
    try:
        ans = input("Enter a number (1-%d), IP, or 0/Enter to skip: " % len(dev_infos)).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        log("Selection cancelled.")
        cleanup(None)
        return ""
    if not ans or ans == "0":
        log("Skipped by user choice.")
        cleanup(None)
        return ""
    if ans.isdigit():
        idx = int(ans)
        if 1 <= idx <= len(dev_infos):
            chosen = dev_infos[idx - 1]["ip"]
            log(f"Selected: {dev_infos[idx-1]['serial']} - {dev_infos[idx-1]['name']}.")
            cleanup(chosen)
            return chosen
        log("Invalid number - skipping.")
        cleanup(None)
        return ""
    # Ввели IP або серійник вручну
    for d in dev_infos:
        if d["ip"] == ans or d["serial"] == ans:
            log(f"Selected: {d['serial']} - {d['name']}.")
            cleanup(d["ip"])
            return d["ip"]
    # Дозволяємо будь-який IP вручну (навіть якщо сканер його не бачив — порт міг відкритись пізніше)
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", ans):
        log(f"IP entered manually: {ans} (it was not in the scan, trying to connect).")
        cleanup(None)
        return ans
    log("Unrecognized input - skipping.")
    cleanup(None)
    return ""


def interactive_pick_wireless(conns, pairs, pair_code=None, pick=None):
    """Меню Wi-Fi пристроїв без кабелю. Повертає (action, dev).

    action: 'connect' (adb connect), 'pair' (adb pair по коду), 'manual' (ручне введення), '' (пропуск).
    """
    items = [("connect", d) for d in conns] + [("pair", d) for d in pairs]
    if not items:
        return "", None
    log("")
    log("Found over Wi-Fi WITHOUT cable:")
    for i, (act, d) in enumerate(items, 1):
        host = (d["host"] or d["instance"]).replace(".local", "")
        if act == "connect":
            log(f"  {i}. [connect] {host} - {d['ips'][0]}:{d['port']}")
        else:
            log(f"  {i}. [pair] {host} - {d['ips'][0]}:{d['port']} (need the 6-digit code from the screen)")
    log(f"  {len(items) + 1}. Enter IP/ports/code manually")
    log("  0. Skip")
    log("")

    def match(p):
        p = str(p).strip()
        if p.isdigit():
            idx = int(p)
            if 1 <= idx <= len(items):
                return items[idx - 1]
            return None
        for act, d in items:
            if d["ips"] and (d["ips"][0] == p or p in d["instance"] or p in (d["host"] or "")):
                return (act, d)
        return None

    if pick:
        m = match(pick)
        if m:
            log(f"Auto-select (--pick {pick}).")
            return m
        log(f"--pick={pick} matched nothing, asking manually...")
    if not _stdin_interactive():
        if len(items) == 1 and items[0][0] == "connect":
            log(f"Non-interactive mode - connecting to {items[0][1]['ips'][0]}:{items[0][1]['port']}.")
            return items[0]
        if pair_code:
            for act, d in items:
                if act == "pair":
                    log("Non-interactive mode - pairing with --pair-code.")
                    return (act, d)
        log("Non-interactive mode - cannot choose, skipping.")
        return "", None
    ans = _prompt(f"Enter a number (1-{len(items) + 1}), IP, or 0/Enter to skip: ")
    if not ans or ans == "0":
        return "", None
    if ans == str(len(items) + 1):
        return "manual", None
    m = match(ans)
    if m:
        return m
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", ans):
        return "manual_ip", {"ips": [ans]}
    log("Unrecognized input - skipping.")
    return "", None


def _wireless_do_pair(ip, pair_port, pair_code):
    """Запитати код (або взяти --pair-code) і виконати adb pair. Повертає True/False."""
    code = (pair_code or "").strip()
    if not code:
        if not _stdin_interactive():
            log("Non-interactive mode and no pairing code (--pair-code) - skipping.")
            return False
        log("On the phone open 'Pair device with pairing code' - there is a 6-digit code.")
        code = _prompt("Enter the code from the phone screen: ")
    if not code:
        return False
    return adb_pair_verify(ip, pair_port, code)


def _wireless_manual(pair_code, adb_port=DEFAULT_ADB_PORT, extra_ports=None,
                     mdns_timeout=2.0):
    """Ручне введення: питаємо ТІЛЬКИ IP (порти підбираємо самі, код — якщо треба).

    Повертає (ip, port, ok). Старі поля портів лишили як запасний шлях.
    """
    log("")
    log("Manual entry: the phone IP is enough (Settings -> About phone -> Status).")
    log("I will pick ports myself by probing; I will ask for the code only if pairing is needed.")
    ip = _prompt("Phone IP (e.g. 192.168.1.50, Enter to skip): ")
    if not ip:
        return "", 0, False
    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", ip):
        log("Does not look like an IP - skipping.")
        return "", 0, False
    port, ok = guided_connect_by_ip(ip, pair_code=pair_code,
                                    extra_ports=extra_ports,
                                    adb_port=adb_port,
                                    mdns_timeout=mdns_timeout)
    if ok:
        return ip, port, True
    # Запасний шлях: порти з екрану (раптом автопідбір не взяв)
    log("Auto-pick failed - trying with ports from the phone screen.")
    pair_port = _prompt("Pairing port ('Pair device with pairing code', Enter if the phone is already paired): ")
    if pair_port:
        if not pair_port.isdigit():
            log("Port must be a number - skipping.")
            return "", 0, False
        if not _wireless_do_pair(ip, int(pair_port), pair_code):
            return "", 0, False
    cport = _prompt("Connection port ('IP address & Port', e.g. 37123): ")
    if not cport or not cport.isdigit():
        log("No connection port - cannot proceed, skipping.")
        return "", 0, False
    if adb_connect_verify(ip, int(cport)):
        name = get_device_display_name(f"{ip}:{cport}")
        log(f"Connected over Wi-Fi WITHOUT cable: {ip}:{cport} - {name}.")
        save_last_phone(f"{ip}:{cport}")
        return ip, int(cport), True
    diagnose_connect_fail(ip, int(cport))
    return "", 0, False


def _try_wireless_debug(mdns_timeout=2.5, pair_code=None, pick=None,
                        adb_port=DEFAULT_ADB_PORT, extra_ports=None):
    """Підключення БЕЗ кабелю через Бездротове налагодження. Повертає (ip, port, ok)."""
    log("")
    log("Looking for the phone over Wi-Fi WITHOUT cable (mDNS, Wireless debugging)...")
    log("Must be enabled on the phone: Settings -> Developer options -> Wireless debugging.")
    try:
        devs = mdns_discover_adb(timeout=mdns_timeout)
    except Exception as e:
        log(f"mDNS discovery failed: {e}")
        devs = []
    conns = [d for d in devs if d["kind"] == "connect"]
    pairs = [d for d in devs if d["kind"] == "pair"]
    for d in conns + pairs:
        host = (d["host"] or d["instance"]).replace(".local", "")
        log(f"  - [{d['kind']}] {host} — {d['ips'][0]}:{d['port']}")
    if not conns and not pairs:
        log("Nothing found over Wi-Fi (mDNS) (maybe the router/firewall cuts multicast).")
        log("But I will find the IP myself by scanning the network, and pick ports by probing - "
            "only the code from the screen will be needed.")
        if pick and re.match(r"^\d+\.\d+\.\d+\.\d+$", str(pick)):
            log(f"--pick looks like an IP, picking ports for {pick} myself...")
            port, ok = guided_connect_by_ip(str(pick), pair_code=pair_code,
                                            extra_ports=extra_ports,
                                            adb_port=adb_port,
                                            mdns_timeout=mdns_timeout)
            if ok:
                return str(pick), port, True
            return "", 0, False
        if _stdin_interactive() and not pick:
            try:
                alive = discover_alive_ips()
            except Exception as e:
                log(f"Live host scan failed: {e}")
                alive = []
            if alive:
                log("Finding live hosts myself - pick your phone from the list.")
                try:
                    _iports = get_scan_ports(adb_port, extra_ports=extra_ports,
                                             include_last=True)
                except Exception:
                    try:
                        _iports = [int(adb_port)]
                    except Exception:
                        _iports = [DEFAULT_ADB_PORT]
                try:
                    identified = identify_hosts(alive, _iports)
                except Exception:
                    identified = {}
                names = {ip: info.get("name", "") for ip, info in identified.items()}
                chosen = interactive_pick_ip(alive, names=names)
                if chosen:
                    if chosen in identified:
                        try:
                            _h, _p = _split_serial(identified[chosen].get("serial", ""),
                                                   adb_port)
                            cport = int(_p)
                        except Exception:
                            try:
                                cport = int(adb_port)
                            except Exception:
                                cport = DEFAULT_ADB_PORT
                        if adb_connect_fast(chosen, cport, timeout=5.0):
                            save_last_phone(f"{chosen}:{cport}")
                            return chosen, cport, True
                    port, ok = guided_connect_by_ip(chosen, pair_code=pair_code,
                                                    extra_ports=extra_ports,
                                                    adb_port=adb_port,
                                                    mdns_timeout=mdns_timeout)
                    if ok:
                        return chosen, port, True
                    return "", 0, False
            ans = _prompt("Enter the IP manually from the phone screen? (y/n): ").lower()
            if ans in ("так", "да", "y", "yes", "т", "д", ""):
                return _wireless_manual(pair_code, adb_port=adb_port,
                                        extra_ports=extra_ports,
                                        mdns_timeout=mdns_timeout)
        return "", 0, False
    action, dev = interactive_pick_wireless(conns, pairs, pair_code, pick)
    if action == "connect":
        ip, port = dev["ips"][0], dev["port"]
        if adb_connect_fast(ip, port, timeout=6.0):
            name = get_device_display_name(f"{ip}:{port}")
            log(f"Connected over Wi-Fi WITHOUT cable: {ip}:{port} - {name}.")
            save_last_phone(f"{ip}:{port}")
            return ip, port, True
        log("Direct connection failed - the phone may not be paired yet. Looking for pairing...")
        same = [d for d in pairs if d["ips"] and d["ips"][0] == ip]
        if same:
            return _wireless_pair_then_connect(same[0], pair_code, mdns_timeout)
        diagnose_connect_fail(ip, port)
        return "", 0, False
    if action == "pair":
        return _wireless_pair_then_connect(dev, pair_code, mdns_timeout)
    if action in ("manual", "manual_ip"):
        if action == "manual_ip":
            cport = _prompt(f"Connection port for {dev['ips'][0]} ('IP address & Port'): ")
            if cport and cport.isdigit() and adb_connect_verify(dev["ips"][0], int(cport)):
                save_last_phone(f"{dev['ips'][0]}:{cport}")
                return dev["ips"][0], int(cport), True
            return "", 0, False
        return _wireless_manual(pair_code, adb_port=adb_port,
                                extra_ports=extra_ports,
                                mdns_timeout=mdns_timeout)
    return "", 0, False


def _wireless_pair_then_connect(pair_dev, pair_code, mdns_timeout=2.5):
    """adb pair по коду, потім пошук connect-порту і adb connect. Повертає (ip, port, ok)."""
    ip, pair_port = pair_dev["ips"][0], pair_dev["port"]
    if not _wireless_do_pair(ip, pair_port, pair_code):
        return "", 0, False
    # Після парування шукаємо connect-сервіс того ж IP (порт динамічний!)
    log("Looking for the connection port of the same phone...")
    try:
        devs = mdns_discover_adb(timeout=max(2.0, min(mdns_timeout, 4.0)))
    except Exception:
        devs = []
    same = [d for d in devs if d["kind"] == "connect" and d["ips"] and d["ips"][0] == ip]
    if same:
        cport = same[0]["port"]
    else:
        # mDNS connect-сервіс не побачив (хоча парування пройшло) —
        # не чекаємо вводу одразу, а спочатку прощупуємо порти цього IP напряму
        # (останній порт, 5555, порти з mDNS), в крайньому разі — перебір
        # 30000-49999. Часто знаходить без жодних питань.
        log("mDNS connect service not found - looking for this IP's port (probe, then brute force)...")
        found = _find_connect_port_after_pair(ip, pair_port)
        if found:
            cport = found
        else:
            cport_s = _prompt("Could not find the port automatically. Enter the connection port ('IP address & Port'): ")
            if not cport_s or not cport_s.isdigit():
                return "", 0, False
            cport = int(cport_s)
    if adb_connect_fast(ip, cport, timeout=6.0):
        name = get_device_display_name(f"{ip}:{cport}")
        log(f"Connected over Wi-Fi WITHOUT cable: {ip}:{cport} - {name}.")
        save_last_phone(f"{ip}:{cport}")
        return ip, cport, True
    diagnose_connect_fail(ip, cport)
    return "", 0, False


def _last_known_ip(default_port):
    """Останній відомий IP телефону (для пріоритету скану). Повертає (ip, port) або ('', port)."""
    last = load_last_phone()
    if last:
        return _split_serial(last, default_port)
    return "", default_port


def _try_lan_scan_pick(adb_port, scan_timeout, pick, scan_ports=None, mdns_timeout=2.5):
    """Допоміжне: просканувати LAN, показати назви, дати вибрати, підключитись.

    Повертає (ip, port, ok). Порт — реальний (може бути динамічний, не 5555).
    В --ip-only: без скану портів — список живих IP + автопідбір порту на вибраному.
    """
    if settings.SKIP_PORT_SCAN:
        try:
            alive = discover_alive_ips()
        except Exception as e:
            log(f"Host search failed: {e}")
            return "", adb_port, False
        if not alive:
            return "", adb_port, False
        # Підписуємо у кого відповідає ADB — вибір з назвами, а не голими IP
        log("Checking who has ADB open...")
        try:
            _iports = get_scan_ports(adb_port, extra_ports=scan_ports, include_last=True)
        except Exception:
            _iports = [adb_port]
        try:
            identified = identify_hosts(alive, _iports)
        except Exception:
            identified = {}
        names = {ip: info.get("name", "") for ip, info in identified.items()}
        chosen_ip = ""
        if pick:
            p = str(pick).strip()
            if p.isdigit():
                idx = int(p)
                chosen_ip = alive[idx - 1] if 1 <= idx <= len(alive) else ""
            elif re.match(r"^\d+\.\d+\.\d+\.\d+$", p):
                chosen_ip = p
            if chosen_ip:
                log(f"Auto-select (--pick {pick}): {chosen_ip}.")
        if not chosen_ip:
            chosen_ip = interactive_pick_ip(alive, names=names)
        if not chosen_ip:
            return "", adb_port, False
        # Вже розпізнаний — конектимось одразу по відомому порту
        if chosen_ip in identified:
            try:
                _h, _p = _split_serial(identified[chosen_ip].get("serial", ""), adb_port)
                chosen_port = int(_p)
            except Exception:
                chosen_port = adb_port
            if adb_connect_fast(chosen_ip, chosen_port, timeout=5.0):
                save_last_phone(f"{chosen_ip}:{chosen_port}")
                return chosen_ip, chosen_port, True
        port, ok = guided_connect_by_ip(chosen_ip, adb_port=adb_port,
                                        extra_ports=scan_ports,
                                        mdns_timeout=mdns_timeout)
        if ok:
            return chosen_ip, port, True
        return "", adb_port, False
    try:
        first_ip = _last_known_ip(adb_port)[0] or None
        # mDNS-порти сюди: навіть якщо сам mDNS-хост не дістав IP, його порт
        # підкаже які динамічні порти сканувати по всій LAN.
        mdns_ports = []
        try:
            for _d in mdns_discover_adb(timeout=min(float(mdns_timeout), 2.5)):
                if _d.get("kind") == "connect" and _d.get("port"):
                    _p = int(_d["port"])
                    if _p not in mdns_ports:
                        mdns_ports.append(_p)
        except Exception:
            pass
        infos = scan_lan_with_names(adb_port=adb_port, timeout=scan_timeout, first_ip=first_ip,
                                    extra_ports=scan_ports, mdns_ports=mdns_ports)
    except Exception as e:
        log(f"LAN scan failed: {e}")
        return "", adb_port, False
    if not infos:
        return "", adb_port, False
    chosen_ip = interactive_pick_device(infos, adb_port, pick=pick)
    if not chosen_ip:
        return "", adb_port, False
    # Порт беремо з знайденого серійника (може бути динамічний, не 5555!)
    chosen_port = adb_port
    for _d in infos:
        if _d.get("ip") == chosen_ip:
            try:
                _h, _p = _split_serial(_d.get("serial", ""), adb_port)
                chosen_port = int(_p)
            except Exception:
                pass
            break
    # Порт уже відкритий і назву прочитано — вистачить швидкого конекту
    ok = adb_connect_fast(chosen_ip, chosen_port, timeout=5.0)
    if ok:
        save_last_phone(f"{chosen_ip}:{chosen_port}")
        return chosen_ip, chosen_port, True
    diagnose_connect_fail(chosen_ip, chosen_port)
    return "", adb_port, False


def _try_tailscale(adb_port):
    """Телефон в іншій мережі: підключитись через Tailscale. -> (ip, port, ok).

    Кілька телефонів онлайн і жоден не відомий — не вгадуємо (вибір є у вікні).
    """
    from .remote import _ts_known
    try:
        peer = tailscale.pick_phone(tailscale.status(), [d["ip"] for d in _ts_known()])
    except Exception:
        peer = None
    if not peer:
        return "", 0, False
    ip = peer["ip"]
    log(f"Phone '{peer['name']}' is online in Tailscale ({ip}) - connecting through it...")
    if not _tcp_port_open(ip, adb_port, 3.0):
        log(f"  adb on the phone does not answer on port {adb_port} there (after a phone reboot "
            "connect it by USB once and run START.bat remote-pair).")
        return "", 0, False
    if not adb_connect_fast(ip, adb_port, timeout=10.0):
        log("  adb did not connect. If the phone asks 'Allow USB debugging?' - allow it and start again.")
        return "", 0, False
    save_last_phone(f"{ip}:{adb_port}")
    return ip, adb_port, True


def setup_phone_wifi(adb_port, phone_ip_override, dry_run, devs=None,
                     allow_scan=True, force_scan=False, scan_timeout=0.45, pick=None,
                     allow_wireless=True, mdns_timeout=2.5, pair_code=None,
                     use_gui=True, scan_ports=None):
    """Повний ланцюжок: СПОЧАТКУ вікно вибору, потім USB->tcpip->connect,
    БЕЗ кабелю (Бездротове налагодження), скан LAN.

    Повертає (adb_host, adb_port_eff, demo_needed). Порт окремо бо в Бездротового
    налагодження він динамічний (не 5555).
    scan_ports: додаткові порти для LAN-скану (--scan-ports).
    Без вікна: --no-gui / --pick / явно заданий --phone-ip (див. START_CONSOLE.bat).
    """
    if dry_run:
        log("(dry-run) would skip tcpip/pair/connect/LAN scan")
        return "127.0.0.1", adb_port, True
    # ВІКНО — ЗАВЖДИ першим (крім --no-gui / --pick / явно заданого --phone-ip):
    # список телефонів, клік → підключення, код парування — в тому ж вікні.
    # Закрили без вибору або вікно неможливе — тихо йдемо звичайним шляхом нижче.
    _window_tried = False
    if use_gui and not pick and not phone_ip_override:
        log("Opening the device picker window...")
        try:
            _w = gui_pick_and_connect(adb_port, mdns_timeout, scan_timeout, pair_code,
                                      scan_ports=scan_ports)
        except Exception as e:
            log(f"Window did not open ({e}) - continuing automatically in the console.")
            _w = None
        _window_tried = True
        if _w is not None:
            _wip, _wport, _wok = _w
            if _wok:
                return _wip, _wport, False
            log("Nothing selected in the window - continuing automatically.")
    # adb server вже запущено викликачем (main); список або передано, або читаємо свіжий
    if devs is None:
        devs = print_adb_devices()
    # вже є TCP device?
    already_tcp = ""
    for s, st, t in devs:
        if ":" in s and st == "device":
            already_tcp = s
            break
    if already_tcp and not force_scan:
        log(f"Wi-Fi device {already_tcp} already present - skipping tcpip.")
        save_last_phone(already_tcp)
        host, port = _split_serial(already_tcp, adb_port)
        return host, port, False
    if already_tcp and force_scan and (allow_scan or allow_wireless):
        # --scan: навіть якщо щось вже підключено, показуємо ВСІ доступні IP і даємо вибрати
        log(f"Forced scan (--scan): {already_tcp} already connected, but looking at all IPs on the network...")
        # Вікно вже показували на вході (_window_tried) — повторно не відкриваємо.
        if use_gui and not pick and not _window_tried:
            log("Opening the device picker window (--scan)...")
            try:
                _g = gui_pick_and_connect(adb_port, mdns_timeout, scan_timeout, pair_code,
                                          scan_ports=scan_ports)
            except Exception as e:
                log(f"Window did not open ({e}) - continuing in the console.")
                _g = None
            if _g is not None:
                _ip, _port, _ok = _g
                if _ok:
                    return _ip, _port, False
                log("Nothing selected in the window - trying the console path.")
        elif not _window_tried:
            if pick:
                log(f"Window skipped: --pick {pick} given (auto-select without window).")
            elif not use_gui:
                log("Window skipped: --no-gui mode (console only, see START_CONSOLE.bat).")
        if allow_wireless:
            ip, port, ok = _try_wireless_debug(mdns_timeout, pair_code, pick,
                                               adb_port=adb_port,
                                               extra_ports=scan_ports)
            if ok:
                return ip, port, False
        if allow_scan:
            ip, port, ok = _try_lan_scan_pick(adb_port, scan_timeout, pick,
                                              scan_ports=scan_ports, mdns_timeout=mdns_timeout)
            if ok:
                return ip, port, False
        log(f"Keeping the already connected {already_tcp}.")
        host, port = _split_serial(already_tcp, adb_port)
        return host, port, False
    if phone_ip_override:
        log(f"Given --phone-ip={phone_ip_override}, doing adb connect MYSELF...")
        ok = adb_connect_verify(phone_ip_override, adb_port)
        if ok:
            save_last_phone(f"{phone_ip_override}:{adb_port}")
            return phone_ip_override, adb_port, False
        # Порт міг бути динамічним (Бездротове налагодження): шукаємо реальний
        found = resolve_connect_port(phone_ip_override, adb_port=adb_port,
                                     mdns_timeout=mdns_timeout, extra_ports=scan_ports)
        if found and found != adb_port:
            log(f"Port {adb_port} is silent, trying the found {found}...")
            if adb_connect_verify(phone_ip_override, found):
                save_last_phone(f"{phone_ip_override}:{found}")
                return phone_ip_override, found, False
        return phone_ip_override, adb_port, True
    usb = [s for s, st, t in devs if t == "usb" and st == "device"]
    usb_serial = pick if pick in usb else (usb[0] if usb else "")
    if not usb_serial:
        # Телефон міг залишитись в tcpip-режимі з минулого запуску (USB тоді мертвий).
        # Пробуємо реанімацію: reconnect + останній відомий IP — все САМ.
        log("No USB devices. Trying resuscitation (the phone may have stayed in tcpip mode)...")
        run(["adb", "reconnect"], timeout=30)
        time.sleep(1.5)
        devs = print_adb_devices()
        for s, st, t in devs:
            if ":" in s and st == "device":
                log(f"Resuscitation worked: {s}.")
                save_last_phone(s)
                host, port = _split_serial(s, adb_port)
                return host, port, False
        last = load_last_phone()
        if last:
            log(f"Trying the last known device MYSELF: {last} ...")
            lip, lport = _split_serial(last, adb_port)
            # Спочатку швидкий TCP-пречек (0.5с), щоб не висіти на мертвому IP,
            # потім швидкий конект (без довгих ретраїв — пристрій же відомий).
            fast_ok = False
            try:
                if _tcp_port_open(lip, lport, 0.5):
                    fast_ok = adb_connect_fast(lip, lport, timeout=4.0)
            except Exception:
                fast_ok = False
            if fast_ok:
                save_last_phone(f"{lip}:{lport}")
                return lip, lport, False
        ip, port, ok = _try_tailscale(adb_port)
        if ok:
            return ip, port, False
        # Вікно вже показували на вході (_window_tried) — повторно не відкриваємо,
        # далі тільки консольний флоу.
        if use_gui and not pick and not _window_tried:
            log("Opening the device picker window...")
            try:
                g = gui_pick_and_connect(adb_port, mdns_timeout, scan_timeout, pair_code,
                                         scan_ports=scan_ports)
            except Exception as e:
                log(f"Window did not open ({e}) - continuing in the console.")
                g = None
            if g is not None:
                ip, port, ok = g
                if ok:
                    return ip, port, False
                log("Window closed with no selection - NOT going demo, trying the console path.")
                use_gui = False  # щоб нижче не відкривати вікно повторно
        elif not _window_tried:
            # Вікно мало відкритись, але пропущено — пояснюємо чому, інакше
            # виглядає як «UI не відкривається» без жодної підказки.
            if pick:
                log(f"Window skipped: --pick {pick} given (auto-select without window). "
                    "Remove --pick to see the window.")
            elif not use_gui:
                log("Window skipped: --no-gui mode (console only, see START_CONSOLE.bat).")
        # Без вікна (нема дисплея / --no-gui / --pick / вікно не допомогло):
        # консольний флоу.
        # СПОЧАТКУ пробуємо взагалі БЕЗ кабелю (Бездротове налагодження),
        # і тільки потім класичний скан порту 5555 (для тих хто вже робив tcpip по USB).
        if allow_wireless:
            ip, port, ok = _try_wireless_debug(mdns_timeout, pair_code, pick,
                                               adb_port=adb_port,
                                               extra_ports=scan_ports)
            if ok:
                return ip, port, False
        if allow_scan:
            log("")
            log("Looking at all available IP addresses on the network (5555 + dynamic Wi-Fi ports)...")
            ip, port, ok = _try_lan_scan_pick(adb_port, scan_timeout, pick,
                                              scan_ports=scan_ports, mdns_timeout=mdns_timeout)
            if ok:
                return ip, port, False
            log("Nothing suitable selected on the network.")
        log("Resuscitation failed. Options:")
        log("  - WITHOUT CABLE (Android 11+): enable 'Wireless debugging' and run again - I will offer code pairing")
        log("  - Replug the USB cable and (if the phone is stuck in tcpip) reboot the phone, then START.bat")
        log("  - Or pass the IP manually: --phone-ip <IP from Settings -> About phone -> Status>")
        log("  - Or demo without phone: START.bat demo")
        return "127.0.0.1", adb_port, True
    # КРОК 1: IP визначаємо ДО tcpip, поки USB живий
    log("Detecting the phone IP BEFORE adbd restart (while USB is alive)...")
    if len(usb) > 1:
        log(f"Several phones on USB - using {usb_serial} (another one: --pick <serial>).")
    candidates = detect_phone_ips(usb_serial)
    log(f"USB found - switching to Wi-Fi MYSELF: adb tcpip {adb_port} ...")
    run(["adb", "-s", usb_serial, "tcpip", str(adb_port)], timeout=30)
    # adbd рестартиться 3-5с — чекаємо довше ніж раніше (було 2с, цього мало)
    log("Waiting 4s for adbd to restart in TCP mode...")
    time.sleep(4)
    if not candidates:
        log("IP was not detected before tcpip - retrying (may fail, USB is already dead)...")
        candidates = detect_phone_ips(usb_serial)
    # Телефон в іншій мережі (його Wi-Fi адреса звідси мовчить): одразу Tailscale,
    # без трьох довгих спроб на недосяжну адресу
    if not any(_tcp_port_open(ip, adb_port, 1.5) for ip in candidates):
        ip, port, ok = _try_tailscale(adb_port)
        if ok:
            return ip, port, False
    if not candidates:
        log("Could not detect IP over USB. Trying WITHOUT cable, then network scan...")
        if allow_wireless:
            ip, port, ok = _try_wireless_debug(mdns_timeout, pair_code, pick,
                                               adb_port=adb_port,
                                               extra_ports=scan_ports)
            if ok:
                return ip, port, False
        if allow_scan:
            ip, port, ok = _try_lan_scan_pick(adb_port, scan_timeout, pick,
                                              scan_ports=scan_ports, mdns_timeout=mdns_timeout)
            if ok:
                return ip, port, False
        log("Could not detect IP. Pass it manually: --phone-ip <phone IP>")
        return "127.0.0.1", adb_port, True
    # КРОК 2: пробуємо КОЖНОГО кандидата з перевіркою
    for ip in candidates:
        if adb_connect_verify(ip, adb_port):
            save_last_phone(f"{ip}:{adb_port}")
            return ip, adb_port, False
    diagnose_connect_fail(candidates[0], adb_port)
    # USB-кандидати не підійшли — пробуємо без кабелю, потім інші пристрої в LAN
    if allow_wireless:
        log("")
        log("USB candidates did not fit. Trying WITHOUT cable (Wireless debugging)...")
        ip, port, ok = _try_wireless_debug(mdns_timeout, pair_code, pick,
                                           adb_port=adb_port,
                                           extra_ports=scan_ports)
        if ok:
            return ip, port, False
    if allow_scan:
        log("")
        log("Looking at all available IP addresses on the network...")
        ip, port, ok = _try_lan_scan_pick(adb_port, scan_timeout, pick,
                                          scan_ports=scan_ports, mdns_timeout=mdns_timeout)
        if ok:
            return ip, port, False
    return "127.0.0.1", adb_port, True
