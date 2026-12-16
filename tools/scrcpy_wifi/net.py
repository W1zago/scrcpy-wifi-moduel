"""Локальна мережа: підмережі ПК, живі хости, TCP-прощуп, адаптери."""
import concurrent.futures
import ipaddress
import os
import re
import socket
import subprocess

from .common import _decode_any, log


def _is_usable_lan(ip):
    """Відсікаємо loopback/link-local; решта — кандидати (навіть .1, шлюз теж буває телефоном)."""
    if ip.startswith("127.") or ip.startswith("169.254."):
        return False
    return True


def _prefix_from_netmask(mask_str):
    """'255.255.255.0' -> 24. Повертає 24 якщо розпарсити не вдалося."""
    try:
        return ipaddress.IPv4Network(f"0.0.0.0/{mask_str.strip()}").prefixlen
    except Exception:
        return 24


def get_local_subnets(first_ip=None):
    """Визначити локальні підмережі ПК. Повертає список IPv4Network.

    Пробує: ipconfig (Windows) -> ip addr (Linux) -> fallback socket (/24).
    Великі мережі (префікс < 24) обрізаємо до /24 навколо власного IP,
    щоб сканування займало секунди, а не години.
    first_ip: якщо задано — підмережа з цим IP йде ПЕРШОЮ (там найімовірніше телефон).
    """
    found = []  # список (ip_str, prefix)

    def add(ip_str, prefix):
        try:
            ip = ipaddress.ip_address(ip_str.strip())
            if not isinstance(ip, ipaddress.IPv4Address):
                return
            if ip.is_loopback or ip.is_link_local:
                return
            if ip_str.strip().startswith("169.254."):
                return
            prefix = max(0, min(32, int(prefix)))
            found.append((str(ip), prefix))
        except Exception:
            pass

    # Windows: ipconfig (мовно-незалежно: IP-рядок -> найближчий рядок з маскою 255.x).
    # Мітки ipconfig локалізовані (Subnet Mask / Маска подсети / Маска підмережі) і йдуть
    # в OEM-кодуванні, тому покладаємось тільки на ASCII-ознаки: "IPv4" і "255.".
    if os.name == "nt":
        try:
            r = subprocess.run(["ipconfig"], capture_output=True, text=True,
                               timeout=15, encoding="utf-8", errors="replace")
            out = r.stdout or ""
            cur_ip = ""
            for line in out.splitlines():
                ips_in_line = re.findall(r"(\d+\.\d+\.\d+\.\d+)", line)
                if not ips_in_line:
                    continue
                masks = [ip for ip in ips_in_line if ip.startswith("255.")]
                if masks and cur_ip:
                    # Рядок з маскою — паруємо з останнім побаченим IP
                    add(cur_ip, _prefix_from_netmask(masks[0]))
                    cur_ip = ""
                    continue
                # Рядок з адресою інтерфейсу: містить "IPv4" (є і в EN, і в RU/UA "IPv4-адрес").
                # DNS-шлюзи не чіпаємо — вони без мітки IPv4.
                if re.search(r"IPv4", line, re.IGNORECASE):
                    for ip in ips_in_line:
                        if not ip.startswith("255.") and _is_usable_lan(ip):
                            cur_ip = ip
                            break
                    continue
            if cur_ip:
                # Маски не знайшли (рідко) — беремо /24
                add(cur_ip, 24)
        except Exception:
            pass
    else:
        # Linux: ip -4 addr show
        for cmd in (["ip", "-4", "addr", "show"], ["ifconfig"]):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True,
                                   timeout=15, encoding="utf-8", errors="replace")
                out = r.stdout or ""
                for m in re.finditer(r"inet\s+(\d+\.\d+\.\d+\.\d+)/(\d+)", out):
                    add(m.group(1), int(m.group(2)))
                for m in re.finditer(r"inet\s+(?:addr:)?(\d+\.\d+\.\d+\.\d+).*?(?:Mask|netmask)[:\s]+(\d+\.\d+\.\d+\.\d+)",
                                     out, re.IGNORECASE):
                    add(m.group(1), _prefix_from_netmask(m.group(2)))
                if found:
                    break
            except (FileNotFoundError, subprocess.TimeoutExpired):
                continue
            except Exception:
                continue

    # Fallback: локальний IP через "з'єднання" на 8.8.8.8 (трафіку нема, тільки getsockname)
    if not found:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(3)
            s.connect(("8.8.8.8", 80))
            local_ip = s.getsockname()[0]
            s.close()
            add(local_ip, 24)
        except Exception:
            pass
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                add(info[4][0], 24)
        except Exception:
            pass

    nets = []
    seen = set()
    for ip_str, prefix in found:
        try:
            # Великі мережі сканувати цілком довго — беремо /24 навколо власного IP
            eff_prefix = prefix if prefix >= 24 else 24
            net = ipaddress.ip_network(f"{ip_str}/{eff_prefix}", strict=False)
            if str(net) not in seen:
                seen.add(str(net))
                nets.append(net)
        except Exception:
            continue
    if first_ip:
        # Підмережа з останнім відомим IP телефону — першою (там він найімовірніше)
        try:
            fip = ipaddress.ip_address(first_ip.strip())
            nets.sort(key=lambda n: (0 if fip in n else 1, str(n)))
        except Exception:
            pass
    return nets


def _tcp_port_open(ip, port, timeout):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except Exception:
        return False


def discover_alive_ips(ping_timeout_ms=400, workers=128, fast=False):
    """Знайти ВСІ живі хости в LAN (ping-sweep + arp-таблиця) — без знання портів.

    Етап 1 «сама знайшла IP»: повертає відсортований список IP. Далі користувач
    тикає свій телефон зі списку (або дивиться IP в Налаштуваннях), а порти
    програма підбере сама (див. guided_connect_by_ip).
    fast=True: тільки arp-таблиця, миттєво без трафіку (для показу «хто в мережі»
    одразу після порт-скану — всі відповідаючі хости вже є в arp-кеші).
    """
    nets = get_local_subnets()
    targets = []
    for net in nets:
        hosts = list(net.hosts())
        if len(hosts) > 1024:
            hosts = hosts[:1024]
        targets.extend(str(h) for h in hosts)
    targets = list(dict.fromkeys(targets))
    alive = set()
    # arp -a: миттєво, без трафіку (кого ПК вже бачив у мережі)
    try:
        r = subprocess.run(["arp", "-a"], capture_output=True, timeout=15)
        out = _decode_any(r.stdout or b"")
        for m in re.finditer(r"(\d+\.\d+\.\d+\.\d+)", out):
            alive.add(m.group(1))
    except Exception:
        pass
    # ping-sweep по підмережі (в fast-режимі пропускаємо — вистачить arp)
    def _ping(ip):
        if os.name == "nt":
            cmd = ["ping", "-n", "1", "-w", str(int(ping_timeout_ms)), ip]
        else:
            cmd = ["ping", "-c", "1", "-W", "1", ip]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=6)
            out = _decode_any(r.stdout or b"")
            if re.search(r"TTL=\d+|ttl=\d+|time[=<]\s*\d+", out, re.IGNORECASE):
                return ip
        except Exception:
            pass
        return ""

    if targets and not fast:
        log(f"Looking for live hosts ({len(targets)} addresses, ping)... a few seconds.")
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                for ip in ex.map(_ping, targets):
                    if ip:
                        alive.add(ip)
        except Exception:
            pass
    res = []
    for ip in alive:
        try:
            addr = ipaddress.ip_address(ip)
            if addr.is_loopback or addr.is_link_local or addr.is_multicast:
                continue
            own_nets = [n for n in nets if addr in n]
            if not own_nets:
                continue
            # Адреса мережі (.0) і broadcast (.255) — не хости, відсікаємо
            # (відповідають на ping, але телефона там нема)
            if any(addr == n.network_address or addr == n.broadcast_address
                   for n in own_nets):
                continue
            res.append(ip)
        except Exception:
            pass
    try:
        res.sort(key=lambda s: tuple(int(p) for p in s.split(".")))
    except Exception:
        res.sort()
    return res


def get_adapter_info():
    """Список мережевих інтерфейсів: [{adapter, desc, ip, prefix}]. Тільки ASCII-ознаки."""
    infos = []
    cur = {"adapter": "", "desc": "", "ip": "", "prefix": 24}
    have_ip = False

    def flush():
        if cur["ip"] and _is_usable_lan(cur["ip"]):
            infos.append(dict(cur))

    try:
        r = subprocess.run(["ipconfig"] if os.name == "nt" else ["ip", "-4", "addr", "show"],
                           capture_output=True, timeout=15)
        out = _decode_any(r.stdout or b"")
    except Exception:
        return infos
    if os.name == "nt":
        # Мовно-незалежно, тільки ASCII-ознаки:
        # - порожній рядок = межа секцій (скидаємо ім'я адаптера, щоб не приписати чуже);
        # - '*' в заголовку без IP = віртуальний адаптер роздачі ("Local Area Connection* 12",
        #   зірочка є в усіх мовах); EN-заголовки містять 'adapter';
        # - 'Description' (імена драйверів зазвичай англійські навіть на локалізованій Windows);
        # - 'IPv4' є і в EN, і в RU/UA ("IPv4-адрес"); рядок 'Connection-specific DNS Suffix .:'
        #   ігноруємо (нема '*'/'adapter'/'IPv4').
        for line in out.splitlines():
            s = line.strip()
            if not s:
                # Межа секцій: зберігаємо зібране, але ім'я НЕ скидаємо тут —
                # після заголовка теж йде порожній рядок, а новий заголовок
                # і так почне секцію заново (див. гілку нижче).
                if have_ip:
                    flush()
                    cur = {"adapter": "", "desc": "", "ip": "", "prefix": 24}
                    have_ip = False
                continue
            no_ip = not re.search(r"\d+\.\d+\.\d+\.\d+", s)
            if s.endswith(":") and no_ip and ("*" in s or "adapter" in s.lower()):
                if have_ip:
                    flush()
                cur = {"adapter": s[:-1].strip(), "desc": "", "ip": "", "prefix": 24}
                have_ip = False
                continue
            low = s.lower()
            if "description" in low and ":" in s:
                cur["desc"] = s.split(":", 1)[1].strip()
                continue
            ips_in_line = re.findall(r"(\d+\.\d+\.\d+\.\d+)", s)
            if not ips_in_line:
                continue
            masks = [ip for ip in ips_in_line if ip.startswith("255.")]
            if masks and cur["ip"]:
                cur["prefix"] = _prefix_from_netmask(masks[0])
                continue
            if re.search(r"IPv4", s, re.IGNORECASE):
                for ip in ips_in_line:
                    if not ip.startswith("255.") and _is_usable_lan(ip):
                        if have_ip:
                            flush()
                            cur = {"adapter": cur["adapter"], "desc": cur["desc"],
                                   "ip": "", "prefix": 24}
                        cur["ip"] = ip
                        have_ip = True
                        break
        if have_ip:
            flush()
    else:
        for m in re.finditer(r"inet\s+(\d+\.\d+\.\d+\.\d+)/(\d+)", out):
            if _is_usable_lan(m.group(1)):
                infos.append({"adapter": "", "desc": "", "ip": m.group(1),
                              "prefix": int(m.group(2))})
    return infos
