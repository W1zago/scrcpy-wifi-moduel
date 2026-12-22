"""Обгортки над adb: devices, connect, pair, інформація про пристрій."""
import re
import subprocess
import time

from .common import log, run
from .net import _is_usable_lan, _tcp_port_open, get_local_subnets

# Вивід останнього adb pair — для зрозумілого пояснення помилки у вікні
LAST_PAIR_OUTPUT = ""


def adb_devices():
    """Повертає список (serial, state, transport)."""
    try:
        r = subprocess.run(["adb", "devices", "-l"], capture_output=True,
                           text=True, timeout=15, encoding="utf-8", errors="replace")
        out = r.stdout or ""
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    devs = []
    for line in out.splitlines():
        if "List of devices" in line or not line.strip():
            continue
        # Серійник mDNS може містити пробіл: 'adb-R58M-x (2)._adb-tls-connect._tcp'
        m = (re.match(r"(.+?)\s+((?:device|offline|unauthorized|authorizing|connecting|recovery|"
                      r"sideload|bootloader|host|rescue|no permissions)\b.*)", line.strip())
             or re.match(r"(\S+)\s+(.+)", line.strip()))
        if not m:
            continue
        serial, rest = m.groups()
        if rest.startswith("device"):
            state = "device"
        elif "offline" in rest:
            state = "offline"
        elif "unauthorized" in rest:
            state = "unauthorized"
        else:
            state = rest.split()[0]
        tm = re.search(r"transport:(\w+)", rest)
        transport = tm.group(1) if tm else _transport_of(serial)
        devs.append((serial, state, transport))
    return devs


def _transport_of(serial):
    """tcp / emulator / usb за виглядом серійника (adb devices сам цього не пише)."""
    if ":" in serial or serial.endswith("._tcp"):  # IP:порт або ім'я mDNS (Бездротове налагодження)
        return "tcp"
    return "emulator" if serial.startswith("emulator-") else "usb"


def print_adb_devices():
    devs = adb_devices()
    log(f"adb devices: found {len(devs)}")
    for s, st, t in devs:
        log(f"  - {s}  state={st} transport={t}")
    if not devs:
        log("  (empty - phone not connected)")
    return devs


def _adb_shell_on(serial, args, timeout=6):
    """adb -s <serial> <args...> -> stdout або ''."""
    try:
        r = subprocess.run(["adb", "-s", serial] + args, capture_output=True,
                           text=True, timeout=timeout, encoding="utf-8", errors="replace")
        out = (r.stdout or "").strip()
        if "no devices" in out or "device not found" in out or "device offline" in out:
            return ""
        if r.returncode != 0 and not out:
            return ""
        return out
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""


def detect_phone_ips(serial):
    """Зібрати ВСІ кандидати на IP телефону (порядок: спочатку wlan0, потім src з route).

    serial — саме той телефон: без -s adb відмовляється, коли пристроїв кілька.

    ВАЖЛИВО: викликати ДО 'adb tcpip', поки USB-лінк живий — після перезапуску
    adbd в TCP-режим 'adb shell' вже не працює і можна схопити сміття на кшталт
    шлюзу мобільної підмережі (10.x.x.1), до якого connect висить до таймауту.
    """
    cands = []
    out = _adb_shell_on(serial, ["shell", "ip", "addr", "show", "wlan0"], timeout=15)
    for m in re.finditer(r"inet\s+(\d+\.\d+\.\d+\.\d+)/", out):
        ip = m.group(1)
        if _is_usable_lan(ip) and ip not in cands:
            cands.append(ip)
    out = _adb_shell_on(serial, ["shell", "ip", "route"], timeout=15)
    for m in re.finditer(r"src\s+(\d+\.\d+\.\d+\.\d+)", out):
        ip = m.group(1)
        if _is_usable_lan(ip) and ip not in cands:
            cands.append(ip)
    if cands:
        log(f"Phone IP candidates: {', '.join(cands)}")
    return cands


def _tcp_device_ready(serial, adb_port):
    """Чи видно саме цей serial (IP:порт) як 'device' в adb devices?

    Тільки точний збіг: той самий IP на іншому порту — це інше підключення
    (старий порт Бездротового налагодження, інший телефон через тунель на 127.0.0.1),
    і scrcpy -s з нашим портом його не знайде.
    """
    return any(s == serial and st == "device" for s, st, _t in adb_devices())


def adb_connect_verify(ip, adb_port, attempts=3):
    """adb connect + ПЕРЕВІРКА що пристрій реально в стані device (з ретраями).

    Ретраї потрібні бо adbd на телефоні після 'tcpip' рестартиться 3-5с і перший
    connect часто падає/висить, хоча IP правильний.
    """
    serial = f"{ip}:{adb_port}"
    for i in range(1, attempts + 1):
        log(f"Attempt {i}/{attempts}: adb connect {serial} ...")
        run(["adb", "connect", serial], timeout=30)
        # даємо adbd час на handshake (A_CNXN); опитуємо кожні 0.5с щоб не чекати зайвого
        for _ in range(8):
            time.sleep(0.5)
            if _tcp_device_ready(serial, adb_port):
                log(f"Connected and confirmed: {serial} (device).")
                return True
        log("Not device yet, retrying...")
    log(f"Failed to get device state on {serial} after {attempts} attempts.")
    return False


def adb_connect_fast(ip, adb_port, timeout=5.0):
    """Швидкий connect для ВІДОМИХ/знайдених пристроїв: один adb connect + опитування.

    На відміну від adb_connect_verify (довгі ретраї для adbd що рестартиться після
    tcpip) — повертається за ~1-2с коли все добре, і не висить коли погано.
    """
    serial = f"{ip}:{adb_port}"
    run(["adb", "connect", serial], timeout=15)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if _tcp_device_ready(serial, adb_port):
            log(f"Connected: {serial} (device).")
            return True
        time.sleep(0.5)
    return False


def _quick_conn(ip, port, poll=3.0):
    """Одна швидка спроба adb connect (для перебору портів, без довгих ретраїв)."""
    serial = f"{ip}:{port}"
    try:
        subprocess.run(["adb", "connect", serial], capture_output=True, text=True,
                       timeout=8, encoding="utf-8", errors="replace")
    except Exception:
        return False
    t0 = time.time()
    while time.time() - t0 < poll:
        if _tcp_device_ready(serial, port):
            return True
        time.sleep(0.4)
    return False


def diagnose_connect_fail(ip, adb_port):
    log("")
    log("DIAGNOSTICS: adb connect failed. Check the following:")
    log(f"  1. Are the phone and PC on the SAME Wi-Fi network? (IP {ip} should be from your LAN, e.g. 192.168.x.x)")
    log("     If the IP looks like a mobile subnet (10.x) - enable Wi-Fi on the phone.")
    log("  2. On the phone: Settings -> Developer options -> Wireless debugging ENABLED?")
    log("  3. Is AP isolation disabled on the router? (some routers block Wi-Fi clients from each other)")
    log(f"  4. Is Windows Firewall blocking port {adb_port}? Test: ping {ip}")
    log("  5. Or pass the IP manually: --phone-ip <IP from Settings -> About phone -> Status>")
    log("")


def adb_pair_verify(ip, pair_port, code, timeout=30):
    """adb pair <ip>:<pair_port> з кодом з екрану телефону. True якщо 'Successfully paired'."""
    global LAST_PAIR_OUTPUT
    serial = f"{ip}:{pair_port}"
    log(f"adb pair {serial} (code from the phone screen)...")
    LAST_PAIR_OUTPUT = ""
    try:
        r = subprocess.run(["adb", "pair", serial], input=(code.strip() + "\n"),
                           capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        out = (r.stdout or "") + (r.stderr or "")
        LAST_PAIR_OUTPUT = out
        for line in out.strip().splitlines():
            if line.strip():
                log(f"   | {line.strip()}")
        if "Successfully paired" in out:
            log("Pairing succeeded.")
            return True
    except FileNotFoundError:
        log("adb not found.")
        return False
    except subprocess.TimeoutExpired:
        LAST_PAIR_OUTPUT = "timeout"
        log("adb pair hung (timeout).")
        return False
    log("Pairing FAILED. The code is one-time - reopen the pairing screen and try again.")
    return False


def get_device_display_name(serial):
    """Прочитати 'Виробник Модель (Android X)' з уже підключеного пристрою."""
    man = _adb_shell_on(serial, ["shell", "getprop", "ro.product.manufacturer"])
    mod = _adb_shell_on(serial, ["shell", "getprop", "ro.product.model"])
    andr = _adb_shell_on(serial, ["shell", "getprop", "ro.build.version.release"])
    name = f"{man} {mod}".strip() or "unknown model"
    if andr:
        name += f" (Android {andr})"
    return name


def get_device_info(ip, adb_port=5555):
    """Підключитись до IP, прочитати назву. Повертає dict(ip, serial, name, model, ...)."""
    serial = f"{ip}:{adb_port}"
    # Один connect (без довгих ретраїв — ретраї будуть після вибору користувача)
    try:
        subprocess.run(["adb", "connect", serial], capture_output=True, text=True,
                       timeout=20, encoding="utf-8", errors="replace")
    except Exception:
        pass
    time.sleep(0.5)
    state = ""
    for s, st, _t in adb_devices():
        if s == serial or (s.split(":")[0] == ip and ":" in s):
            state = st
            serial = s  # adb міг показати інший порт — беремо реальний серійник
            break
    manufacturer = _adb_shell_on(serial, ["shell", "getprop", "ro.product.manufacturer"]) if state == "device" else ""
    model = _adb_shell_on(serial, ["shell", "getprop", "ro.product.model"]) if state == "device" else ""
    device = _adb_shell_on(serial, ["shell", "getprop", "ro.product.device"]) if state == "device" else ""
    android = _adb_shell_on(serial, ["shell", "getprop", "ro.build.version.release"]) if state == "device" else ""
    dev_name = _adb_shell_on(serial, ["shell", "settings", "get", "global", "device_name"]) if state == "device" else ""
    if not manufacturer and not model:
        # Запасний варіант: банер з adb devices -l (model:...)
        try:
            r = subprocess.run(["adb", "devices", "-l"], capture_output=True, text=True,
                               timeout=10, encoding="utf-8", errors="replace")
            for line in (r.stdout or "").splitlines():
                if serial.split(":")[0] in line:
                    m = re.search(r"model:(\S+)", line)
                    if m:
                        model = model or m.group(1)
                    m2 = re.search(r"device:(\S+)", line)
                    if m2:
                        device = device or m2.group(1)
        except Exception:
            pass
    if manufacturer or model:
        name = f"{manufacturer} {model}".strip()
    elif dev_name and dev_name not in ("null", ""):
        name = dev_name
    elif device:
        name = device
    elif model:
        name = model
    else:
        name = "unknown model"
    if android:
        name = f"{name} (Android {android})"
    if state == "unauthorized":
        name += " [need to confirm RSA on screen]"
    elif state == "offline":
        name += " [offline]"
    elif not state:
        name += " [not responding to ADB - maybe not a phone]"
    return {"ip": ip, "serial": serial, "name": name, "state": state,
            "manufacturer": manufacturer, "model": model, "android": android}


# ---------------- зрозумілі пояснення помилок (для вікна і консолі) ----------------

def explain_pair_failure(output=None):
    """Людське пояснення невдалого adb pair за його виводом."""
    out = (LAST_PAIR_OUTPUT if output is None else output or "").lower()
    if "wrong password" in out or "incorrect" in out or "bad code" in out:
        return ("Wrong pairing code. The code is one-time: tap 'Pair device with pairing code' "
                "on the phone again and enter the new code.")
    if "timeout" in out:
        return ("Pairing timed out. Keep the pairing dialog open on the phone and make sure "
                "the phone and PC are on the same Wi-Fi.")
    if ("refused" in out or "unable to start" in out or "protocol fault" in out
            or "failed to connect" in out or "cannot connect" in out):
        return ("The pairing port is closed: the pairing dialog on the phone was closed or its "
                "port changed. Reopen 'Pair device with pairing code' and use the new port and code.")
    if not out.strip():
        return "Pairing failed: adb gave no answer. Is adb installed and in PATH?"
    return "Pairing failed. Get a new code on the phone and try again."


def _host_answers_ping(ip):
    import os
    cmd = (["ping", "-n", "1", "-w", "800", ip] if os.name == "nt"
           else ["ping", "-c", "1", "-W", "1", ip])
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=6)
        return re.search(rb"ttl=\d+", r.stdout or b"", re.IGNORECASE) is not None
    except Exception:
        return False


def explain_connect_failure(ip, port):
    """Чому не вдалося підключитись до ip:port — одне конкретне речення з порадою."""
    import ipaddress
    from .tailscale import is_tailscale_ip
    via_tailscale = is_tailscale_ip(ip)
    try:
        addr = ipaddress.ip_address(ip)
        nets = [] if via_tailscale else get_local_subnets()
        if nets and not any(addr in n for n in nets):
            return (f"{ip} is not on this PC's network ({', '.join(str(n) for n in nets)}). "
                    "Connect the phone and PC to the same Wi-Fi (not a guest network, VPN off).")
    except ValueError:
        return f"'{ip}' is not a valid IP address."
    except Exception:
        pass
    serial = f"{ip}:{port}"
    state = next((st for s, st, _t in adb_devices() if s == serial), "")
    if state == "unauthorized":
        return ("The phone asks to allow USB/wireless debugging: confirm the prompt on the "
                "phone screen, then connect again.")
    if state == "offline":
        return ("The phone shows as offline. Turn Wireless debugging off and on again on the "
                "phone, then refresh.")
    if via_tailscale and port and not _tcp_port_open(ip, port, 3.0):
        return (f"ADB on the phone does not answer over Tailscale ({ip}:{port}). Check that Tailscale "
                "is on on the phone. After a phone reboot connect it by USB once and run: "
                "START.bat remote-pair")
    if port and not _tcp_port_open(ip, port, 1.0):
        if not _host_answers_ping(ip):
            return (f"The phone at {ip} does not respond. Make sure it is awake and on Wi-Fi, "
                    "and that the router has no client (AP) isolation.")
        return (f"Port {port} on {ip} is closed. Wireless debugging is off or its port changed "
                "(it changes after a reboot or toggle). Open Settings -> Developer options -> "
                "Wireless debugging and press Refresh.")
    try:
        r = subprocess.run(["adb", "connect", serial], capture_output=True, text=True,
                           timeout=10, encoding="utf-8", errors="replace")
        out = ((r.stdout or "") + (r.stderr or "")).lower()
    except Exception:
        out = ""
    if "authenticate" in out or "unauthorized" in out:
        return ("The phone refused the connection: it is not paired with this PC yet. "
                "Use 'Pair device with pairing code' and enter the 6-digit code.")
    if "refused" in out:
        return (f"Port {port} refused the connection - it is probably the pairing port, not the "
                "connection port. Use the port from 'IP address & Port' on the phone.")
    return (f"ADB on {serial} did not become ready. If the phone is not paired yet, pair it "
            "with the 6-digit code first.")
