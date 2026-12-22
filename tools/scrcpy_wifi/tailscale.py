"""Tailscale: знайти телефон у своїй мережі Tailscale (tailnet) — для віддаленого режиму.

Tailscale сам з'єднує пристрої через NAT/CGNAT (напряму або через свої
ретранслятори DERP), тому ні сервер, ні налаштування роутера не потрібні.
Телефон отримує адресу 100.x.y.z, і ПК підключається до нього звичайним
`adb connect 100.x.y.z:5555` (на телефоні має бути увімкнено adb tcpip 5555).

Тут тільки робота з CLI `tailscale` і розбір `tailscale status --json`.
"""
import ipaddress
import json
import os
import re
import shutil
import subprocess

CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")  # діапазон адрес Tailscale (IPv4)
ANDROID_APP = "com.tailscale.ipn"

_CANDIDATES = [
    r"C:\Program Files\Tailscale\tailscale.exe",
    "/usr/bin/tailscale",
    "/usr/local/bin/tailscale",
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
]


def is_tailscale_ip(ip):
    """Чи це адреса з діапазону Tailscale (100.64.0.0/10)."""
    try:
        return ipaddress.ip_address((ip or "").strip()) in CGNAT_NET
    except ValueError:
        return False


def find_cli():
    """Шлях до CLI tailscale або None."""
    p = shutil.which("tailscale")
    if p:
        return p
    return next((c for c in _CANDIDATES if os.path.isfile(c)), None)


def _run(cli, args, timeout=10):
    try:
        r = subprocess.run([cli] + args, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        return r.returncode, r.stdout or "", r.stderr or ""
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def ipv4_of(ips):
    for ip in ips or []:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if a.version == 4:
            return ip
    return ""


def _peer(p):
    return {
        "name": (p.get("HostName") or p.get("DNSName") or "").strip(),
        "dns": (p.get("DNSName") or "").rstrip("."),
        "os": (p.get("OS") or "").lower(),
        "ip": ipv4_of(p.get("TailscaleIPs")),
        "online": bool(p.get("Online")),
        "direct": bool(p.get("CurAddr")),     # пряме з'єднання, а не через DERP
        "relay": p.get("Relay") or "",
    }


def parse_status(data):
    """Розібрати `tailscale status --json`.

    -> {'state', 'auth_url', 'self': peer|None, 'peers': [peer, ...]}
    state: 'Running' / 'NeedsLogin' / 'Stopped' / 'Starting' / 'NoState' / ...
    """
    data = data or {}
    peers = [_peer(p) for p in (data.get("Peer") or {}).values() if isinstance(p, dict)]
    peers.sort(key=lambda p: (not p["online"], p["name"].lower()))
    return {
        "state": data.get("BackendState") or "NoState",
        "auth_url": data.get("AuthURL") or "",
        "self": _peer(data["Self"]) if isinstance(data.get("Self"), dict) else None,
        "peers": peers,
    }


def status(cli=None):
    """Поточний стан Tailscale або None, якщо CLI немає / не відповідає."""
    cli = cli or find_cli()
    if not cli:
        return None
    rc, out, _ = _run(cli, ["status", "--json"])
    try:
        return parse_status(json.loads(out))
    except (ValueError, TypeError):
        return None


def android_peers(st, online_only=False):
    return [p for p in (st or {}).get("peers", [])
            if p["os"] == "android" and p["ip"] and (p["online"] or not online_only)]


def pick_phone(st, known_ips=(), pick=""):
    """Вибрати телефон: --pick (IP або частина імені) -> відомий IP -> єдиний Android онлайн.

    -> peer або None.
    """
    phones = android_peers(st)
    if pick:
        pick_l = pick.lower()
        for p in (st or {}).get("peers", []):
            if p["ip"] == pick or (pick_l and pick_l in p["name"].lower()):
                return p
        return None
    online = [p for p in phones if p["online"]]
    for ip in known_ips:
        for p in online:
            if p["ip"] == ip:
                return p
    if len(online) == 1:
        return online[0]
    return None


def state_hint(st):
    """Що сказати користувачу, якщо Tailscale на ПК не готовий. '' = готовий."""
    if st is None:
        return "Tailscale is not installed on this PC (https://tailscale.com/download)."
    state = st["state"]
    if state == "Running":
        return ""
    if state == "NeedsLogin":
        return ("Tailscale on this PC is not signed in: open Tailscale from the tray and sign in"
                + (f" (or open {st['auth_url']})" if st["auth_url"] else "") + ".")
    if state == "Stopped":
        return "Tailscale on this PC is turned off: open Tailscale from the tray and connect (or run: tailscale up)."
    return "Tailscale on this PC is not running yet: start the Tailscale app and sign in."


def ping_ms(ip, cli=None, timeout=15):
    """RTT до пристрою через Tailscale (мс) і як іде трафік: (ms|None, 'direct'|'DERP(...)'|'')."""
    cli = cli or find_cli()
    if not cli:
        return None, ""
    rc, out, err = _run(cli, ["ping", "--c", "3", "--timeout", "5s", ip], timeout=timeout)
    text = out + err
    times = [float(x) for x in re.findall(r"in\s+([\d.]+)\s*ms", text)]
    via = ""
    m = re.findall(r"via\s+(\S+)", text)
    if m:
        via = "relay " + m[-1] if m[-1].startswith("DERP") else "direct"
    return (int(min(times)) if times else None), via


def phone_ip_from_adb(ip_addr_output):
    """IPv4 Tailscale з виводу `ip -4 addr` телефону.

    Береться адреса з 100.64.0.0/10 на інтерфейсі tun* (VPN Tailscale). Той самий
    діапазон дає й мобільний оператор (CGNAT на rmnet*), тому інтерфейс важливий.
    """
    iface = ""
    for line in (ip_addr_output or "").splitlines():
        m = re.match(r"\s*\d+:\s*([^:@\s]+)", line)
        if m:
            iface = m.group(1)
            continue
        m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)/", line)
        if not m or not iface.startswith("tun"):
            continue
        try:
            if ipaddress.ip_address(m.group(1)) in CGNAT_NET:
                return m.group(1)
        except ValueError:
            continue
    return ""
