"""Віддалений режим: телефон у будь-якій мережі (мобільний інтернет).

Два способи:
  1) Tailscale (за замовчуванням, якщо він є на ПК): телефон і ПК в одній мережі
     Tailscale, ПК підключається до телефону як `adb connect 100.x.y.z:5555`.
     Ні свого сервера, ні налаштування роутера не потрібно.
  2) --tunnel-app: своя програма на телефоні відкриває зворотний тунель до ПК
     (ПК має бути доступний з інтернету: UPnP / відкритий порт).

  --tunnel-pair  один раз, телефон по USB (або в тій самій Wi-Fi): готує телефон
                 і вмикає adb tcpip 5555 (adbd слухає на телефоні до перезавантаження).
  --tunnel       кожного разу: знаходить телефон і запускає scrcpy.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import zipfile

from .adb import adb_connect_fast, adb_devices
from .common import ROOT, ask_yes_no, log, run
from .quality import QUALITY_PROFILES, pick_quality_profile
from .history import record_connection
from .scrcpy import run_scrcpy_supervised
from .tunnel import (APP_PACKAGE, DEFAULT_ADBD_PORT, TUNNEL_DIR, TunnelServer, TunnelState,
                     global_ipv6_addresses, lan_ipv4_address, pairing_link)
from . import relay as relays_mod
from . import tailscale, upnp

# Програма для телефону — НЕОБОВ'ЯЗКОВА частина: в архіві релізу її немає,
# вона лежить окремим файлом релізу і докачується тільки для віддаленого режиму.
APK_ASSET = "scrcpy-wifi-tunnel.apk"
REPO = os.environ.get("SCRCPY_WIFI_REPO", "W1zago/scrcpy-wifi-moduel")


def local_apks():
    """Зібрані на цьому ПК, найсвіжіший першим (лише в робочій копії з android/)."""
    out = ROOT / "android" / "app" / "build" / "outputs" / "apk"
    built = [p for p in (out / "release" / "app-release.apk", out / "debug" / "app-debug.apk")
             if p.is_file()]
    return sorted(built, key=lambda p: p.stat().st_mtime, reverse=True)


def cached_apk(any_version=False):
    """Докачаний раніше APK, якщо його качала саме ця версія програми: після оновлення
    ПК потрібна й нова програма для телефону. any_version — згодиться будь-який."""
    apk = TUNNEL_DIR / APK_ASSET
    if not apk.is_file():
        return None
    try:
        saved_for = apk.with_suffix(".version").read_text(encoding="utf-8").strip()
    except OSError:
        saved_for = ""
    return apk if any_version or saved_for == _current_version() else None


def _cache_apk(tmp, dest):
    os.replace(tmp, dest)
    dest.with_suffix(".version").write_text(_current_version(), encoding="utf-8")


def find_apk():
    return next(iter(local_apks()), None) or cached_apk()


def _current_version():
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _http_get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "scrcpy-wifi",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _download(url, dest, timeout=120):
    req = urllib.request.Request(url, headers={"User-Agent": "scrcpy-wifi"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f, length=256 * 1024)


def _looks_like_apk(path):
    try:
        with zipfile.ZipFile(path) as z:
            return "AndroidManifest.xml" in z.namelist()
    except (zipfile.BadZipFile, OSError):
        return False


def download_apk():
    """Докачати програму тунелю з GitHub Releases (реліз цієї версії, інакше найновіший).

    -> шлях до APK або None.
    """
    api = f"https://api.github.com/repos/{REPO}/releases"
    ver = _current_version()
    sources = ([f"{api}/tags/v{ver}"] if ver else []) + [f"{api}/latest"]
    for src in sources:
        try:
            release = _http_get_json(src)
        except Exception:
            continue
        asset = next((a for a in release.get("assets") or [] if a.get("name") == APK_ASSET), None)
        if not asset:
            continue
        dest = TUNNEL_DIR / APK_ASSET
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".part")
        log(f"Downloading {APK_ASSET} from release {release.get('tag_name', '?')} "
            f"({int(asset.get('size', 0)) // 1024} KB)...")
        try:
            _download(asset["browser_download_url"], tmp)
        except Exception as e:
            log(f"  download failed: {e}")
            tmp.unlink(missing_ok=True)
            continue
        if not _looks_like_apk(tmp):
            log("  the downloaded file is not an APK - ignoring it.")
            tmp.unlink(missing_ok=True)
            continue
        _cache_apk(tmp, dest)
        return dest
    return None


def _adb_quiet(serial, *args, timeout=20):
    """adb без логу кожного рядка (dumpsys дуже балакучий). -> (rc, output)."""
    try:
        r = subprocess.run(["adb", "-s", serial] + list(args), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def installed_app_version(serial):
    """versionName програми тунелю на телефоні; "" якщо її не встановлено."""
    rc, out = _adb_quiet(serial, "shell", "dumpsys", "package", APP_PACKAGE, timeout=15)
    m = re.search(r"versionName=(\S+)", out or "")
    return m.group(1) if rc == 0 and m else ""


def explain_install_failure(out):
    """Текст adb install -> (state, message) для людини."""
    if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in out or "signatures do not match" in out.lower():
        return ("signature", "The app on the phone is signed with a different key (an old build). "
                             "Uninstall it on the phone once and press Update again - "
                             "pairing for remote mode will have to be done again.")
    if "INSTALL_FAILED_VERSION_DOWNGRADE" in out:
        return ("downgrade", "The phone already has a newer version of the app.")
    if "INSTALL_FAILED_USER_RESTRICTED" in out or "INSTALL_FAILED_ABORTED" in out:
        return ("denied", "The phone refused the install. Allow 'Install via USB' in "
                          "Developer options (Xiaomi/Oppo) and try again.")
    tail = [line for line in out.strip().splitlines() if line.strip()]
    return ("error", tail[-1] if tail else "adb install failed")


def update_phone_app(serial, apk_url, progress=None):
    """Скачати APK з релізу і поставити поверх (adb install -r). -> (state, message).

    state: ok / signature / downgrade / denied / error. APK лишається в кеші,
    тож remote-pair потім поставить ту саму, свіжу версію.
    """
    dest = TUNNEL_DIR / APK_ASSET
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    try:
        req = urllib.request.Request(apk_url, headers={"User-Agent": "scrcpy-wifi"})
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    except Exception as e:
        tmp.unlink(missing_ok=True)
        return "error", f"Download failed: {e}"
    if not _looks_like_apk(tmp):
        tmp.unlink(missing_ok=True)
        return "error", "The downloaded file is not an APK."
    _cache_apk(tmp, dest)
    rc, out = _adb_quiet(serial, "install", "-r", str(dest), timeout=180)
    if rc == 0 and "Success" in out:
        return "ok", ""
    return explain_install_failure(out)


def obtain_apk(auto_yes=False):
    """Локальний APK, або (за згодою) докачаний з релізу. -> шлях або None."""
    apk = find_apk()
    if apk:
        return apk
    log(f"The phone app for remote mode is an optional download ({APK_ASSET}, ~1 MB, "
        f"from github.com/{REPO}/releases).")
    # Явна команда remote-pair = згода; в інтерактивному терміналі все одно питаємо
    if not auto_yes and os.isatty(0) and not ask_yes_no("Download it now?", default_yes=True):
        return cached_apk(any_version=True)
    apk = download_apk()
    if apk is None:
        apk = cached_apk(any_version=True)
        if apk:
            log("Could not download the current version - using the one downloaded earlier.")
    return apk


def _split_hosts(s):
    return [h.strip() for h in (s or "").split(",") if h.strip()]


def _find_gateway_logged():
    log("UPnP: looking for the router...")
    gw = upnp.find_gateway()
    if gw is None:
        log("UPnP: no router answered (UPnP is off in the router settings, or there is none).")
    return gw


def collect_hosts(user_hosts, use_upnp=True, gateway=None):
    """Адреси ПК для телефону в порядку спроб: свої -> публічна IPv4 -> IPv6 -> LAN."""
    hosts = list(user_hosts)
    public_found = bool(user_hosts)
    if use_upnp:
        gw = gateway or _find_gateway_logged()
        if gw is not None:
            try:
                ext = gw.external_ip()
            except upnp.UpnpError as e:
                ext = ""
                log(f"UPnP: could not read the external IP ({e}).")
            kind = upnp.classify_ip(ext)
            if kind == "public":
                log(f"UPnP: external IP of the router: {ext}")
                hosts.append(ext)
                public_found = True
            elif ext:
                log(f"UPnP: the router's external IP {ext} is not public ({kind}) - the provider "
                    "uses CGNAT, the phone will not reach this PC over IPv4 from outside.")
    hosts += global_ipv6_addresses()
    lan = lan_ipv4_address()
    if lan:
        hosts.append(lan)
    hosts = list(dict.fromkeys(hosts))
    if not public_found:
        log("WARNING: no public IPv4 address for this PC was found. Outside your home network the "
            "phone can reach it only over IPv6 (if the provider and router allow it).")
        log("  Options: enable UPnP on the router, or forward the TCP port manually and pass "
            "--tunnel-host <public IP or DDNS name>.")
    return hosts


class PickError(Exception):
    """--pick не збігся з жодним телефоном: вгадувати інший не можна."""


def _pick_device(pick=None):
    """(serial, state, transport) або None, якщо телефонів нема; PickError — нема саме --pick."""
    devs = [(s, st, t) for s, st, t in adb_devices()
            if st == "device" and not s.startswith("127.0.0.1:")]
    if pick:
        found = [d for d in devs if d[0] == pick or d[0].split(":")[0] == pick]
        if not found:
            raise PickError(f"No connected phone matches --pick {pick}. Connected now: "
                            + (", ".join(d[0] for d in devs) or "none") + ".")
        devs = found
    devs.sort(key=lambda d: d[2] != "usb")  # USB першим
    return devs[0] if devs else None


def _adb_out(serial, *args, timeout=20):
    rc, out = run(["adb", "-s", serial] + list(args), timeout=timeout)
    return rc, (out or "").strip()


def _ensure_tcpip(serial):
    """adbd телефону має слухати TCP 5555 (скидається після перезавантаження телефону)."""
    _, tcp_port = _adb_out(serial, "shell", "getprop", "service.adb.tcp.port")
    if tcp_port.strip() != str(DEFAULT_ADBD_PORT):
        log(f"Switching adbd on the phone to TCP {DEFAULT_ADBD_PORT} (adb tcpip) - "
            "the adb connection to the phone restarts for a few seconds.")
        _adb_out(serial, "tcpip", str(DEFAULT_ADBD_PORT), timeout=30)
    else:
        log(f"adbd on the phone already listens on TCP {DEFAULT_ADBD_PORT}.")


def _need_adb():
    if shutil.which("adb"):
        return True
    log("ERROR: adb is missing (winget install Google.PlatformTools or START.bat install).")
    return False


# ================= Tailscale (основний спосіб) =================

TS_FILE = TUNNEL_DIR / "tailscale.json"


def _ts_known():
    try:
        return [d for d in json.loads(TS_FILE.read_text(encoding="utf-8")).get("phones", [])
                if d.get("ip")]
    except Exception:
        return []


def _ts_remember(ip, name="", serial=""):
    items = [d for d in _ts_known() if d["ip"] != ip]
    items.insert(0, {"ip": ip, "name": name, "serial": serial, "seen": int(time.time())})
    try:
        TS_FILE.parent.mkdir(parents=True, exist_ok=True)
        TS_FILE.write_text(json.dumps({"phones": items[:10]}, ensure_ascii=False, indent=1),
                           encoding="utf-8")
    except OSError:
        pass


def use_tailscale(args):
    """Tailscale — за замовчуванням, якщо він є на ПК; --tunnel-app = своя програма-тунель."""
    return not getattr(args, "tunnel_app", False) and tailscale.find_cli() is not None


def ts_pair_main(args):
    """Підготувати телефон до роботи через Tailscale (телефон по USB або в тій самій Wi-Fi)."""
    if not _need_adb():
        return 1
    st = tailscale.status()
    hint = tailscale.state_hint(st)
    if hint:
        log(f"WARNING: {hint}")
    run(["adb", "start-server"], timeout=30)
    try:
        picked = _pick_device(args.pick or None)
    except PickError as e:
        log(f"ERROR: {e}")
        return 2
    if not picked:
        log("No phone connected over adb. Connect it by USB (or the same Wi-Fi) once and run "
            "remote-pair again: it enables 'adb tcpip 5555', needed for access over Tailscale.")
        return 2
    serial = picked[0]
    _, model = _adb_out(serial, "shell", "getprop", "ro.product.model")
    log(f"Phone: {serial} ({model or 'unknown model'}, {picked[2]}).")
    ok = True
    _, installed = _adb_out(serial, "shell", "pm", "path", tailscale.ANDROID_APP)
    if not installed.startswith("package:"):
        ok = False
        log("Tailscale is not installed on the phone - opening it in the store on the phone...")
        _adb_out(serial, "shell",
                 f"am start -a android.intent.action.VIEW -d 'market://details?id={tailscale.ANDROID_APP}'")
        log("  Install Tailscale on the phone and sign in with the SAME account as on this PC.")
    _, addrs = _adb_out(serial, "shell", "ip", "-4", "addr")
    ts_ip = tailscale.phone_ip_from_adb(addrs)
    if ts_ip:
        _ts_remember(ts_ip, model, serial)
        log(f"Phone address in Tailscale: {ts_ip}")
        if st and st["state"] == "Running":
            if any(p["ip"] == ts_ip for p in st["peers"]):
                log("This PC sees the phone in its Tailscale network - OK.")
            else:
                ok = False
                log("WARNING: this PC does not see the phone in its Tailscale network - "
                    "sign in on both with the same account.")
    elif installed.startswith("package:"):
        ok = False
        log("Tailscale on the phone is not connected: open it on the phone and turn it on.")
    _ensure_tcpip(serial)
    log("")
    if ok and not hint:
        log("===== READY =====")
        log("Now, from any network (mobile data too): run START.bat remote on the PC.")
        log("Keep Tailscale turned on on the phone. Nothing else to tap.")
    else:
        log("===== ALMOST READY =====")
        log("Fix the items above, then run remote-pair again (the phone still on USB).")
    log("After a phone REBOOT, connect it to this PC once and run remote-pair again "
        "(Android forgets 'adb tcpip' on reboot).")
    return 0 if ok and not hint else 2


def ts_serve_main(args, st):
    """Знайти телефон у Tailscale, підключити adb і запустити scrcpy."""
    if not _need_adb():
        return 1
    hint = tailscale.state_hint(st)
    if hint:
        log(f"ERROR: {hint}")
        return 2
    known = [d["ip"] for d in _ts_known()]
    target = ""
    try:
        peer, announced = None, False
        while peer is None:
            peer = tailscale.pick_phone(st, known, args.pick or "")
            if peer and not peer["online"]:
                peer = None
            if peer:
                break
            if not announced:
                phones = tailscale.android_peers(st)
                if phones:
                    log("Phones in your Tailscale network: " + ", ".join(
                        f"{p['name']} {p['ip']} ({'online' if p['online'] else 'offline'})" for p in phones))
                if len([p for p in phones if p["online"]]) > 1 and not known:
                    log("Several phones are online - pick one: START.bat remote --pick <IP or name>")
                    return 2
                log("Waiting for the phone: turn on Tailscale on it (Ctrl+C to stop)...")
                announced = True
            time.sleep(3)
            st = tailscale.status() or st
        ip = peer["ip"]
        target = f"{ip}:{DEFAULT_ADBD_PORT}"
        rtt, via = tailscale.ping_ms(ip)
        log(f"Phone '{peer['name']}' in Tailscale: {ip}"
            + (f", {via}" if via else "") + (f", RTT {rtt} ms" if rtt is not None else "") + ".")
        run(["adb", "start-server"], timeout=30)
        connected = False
        for attempt in range(1, 4):
            if adb_connect_fast(ip, DEFAULT_ADBD_PORT, timeout=10.0):
                connected = True
                break
            log(f"adb is not connected yet (attempt {attempt}/3). If the phone asks "
                "'Allow USB debugging?' - allow it.")
        if not connected:
            log(f"ERROR: adb could not connect to {target}.")
            log("  Usually adb on the phone is not listening on 5555 after a reboot: connect the "
                "phone to this PC once and run START.bat remote-pair.")
            return 2
        _ts_remember(ip, peer["name"])
        record_connection(ip, DEFAULT_ADBD_PORT, peer["name"])
        if args.no_scrcpy:
            log(f"Phone ready: adb -s {target} ... (--no-scrcpy).")
            return 0
        if not shutil.which("scrcpy"):
            log(f"Phone ready as {target}, but scrcpy is missing (winget install Genymobile.scrcpy).")
            return 1
        cmd = ["scrcpy", "-s", target] + _tunnel_quality(args, rtt)
        log(f"Starting scrcpy over Tailscale ({target}); it reconnects by itself when the "
            "phone's internet drops. Close the window to finish.")
        rc = run_scrcpy_supervised(cmd, ip=ip, port=DEFAULT_ADBD_PORT, reconnect_timeout=120)
        return 0 if rc in (0, 2) else rc
    except KeyboardInterrupt:
        log("Ctrl+C - stopping.")
        return 0
    finally:
        if target:
            run(["adb", "disconnect", target], timeout=10)


def pair_main(args):
    if use_tailscale(args):
        log("Remote mode via Tailscale (use --tunnel-app for the built-in tunnel app instead).")
        return ts_pair_main(args)
    if not getattr(args, "tunnel_app", False):
        log("Tailscale is not installed on this PC - using the built-in tunnel app. "
            "(Easier: install Tailscale on the PC and the phone: https://tailscale.com/download)")
    return app_pair_main(args)


def serve_main(args):
    if use_tailscale(args):
        st = tailscale.status()
        if tailscale.state_hint(st) and TunnelState().devices():
            log(f"{tailscale.state_hint(st)} Falling back to the built-in tunnel app.")
            return app_serve_main(args)
        return ts_serve_main(args, st)
    return app_serve_main(args)


# ================= своя програма-тунель (--tunnel-app) =================


def app_pair_main(args):
    if not shutil.which("adb"):
        log("ERROR: adb is missing (winget install Google.PlatformTools or START.bat install).")
        return 1
    run(["adb", "start-server"], timeout=30)
    try:
        picked = _pick_device(args.pick or None)
    except PickError as e:
        log(f"ERROR: {e}")
        return 2
    state = TunnelState()
    fp = state.ensure_cert()
    hosts = collect_hosts(_split_hosts(args.tunnel_host), use_upnp=not args.no_upnp)
    model = phone_id = ""
    if picked:
        serial = picked[0]
        _, model = _adb_out(serial, "shell", "getprop", "ro.product.model")
        _, phone_id = _adb_out(serial, "shell", "getprop", "ro.serialno")

    relay_list = relays_mod.encode_list(relays_mod.RelayStore().list())
    if not picked:
        dev = state.new_device(name=model, hosts=hosts)
        link = pairing_link(dev, hosts, args.tunnel_port, fp, adbd_port=DEFAULT_ADBD_PORT,
                            relays=relay_list)
        log("")
        log("No phone connected over adb - pairing manually.")
        log("Install the 'scrcpy-wifi tunnel' app on the phone and paste this link into it:")
        log("")
        log(f"  {link}")
        log("")
        log("Note: the phone also needs 'adb tcpip 5555' once after every reboot "
            "(connect it to this PC and run --tunnel-pair again).")
        return 0

    log(f"Phone for pairing: {serial} ({model or 'unknown model'}, {picked[2]}).")
    _, installed = _adb_out(serial, "shell", "pm", "path", APP_PACKAGE)
    has_app = installed.startswith("package:")
    # Локальний APK ставимо завжди (оновлення); докачуємо тільки якщо програми ще немає
    apk = find_apk() or (None if has_app else obtain_apk(auto_yes=bool(getattr(args, "yes", False))))
    if apk:
        log(f"Installing the tunnel app: {apk.name} ...")
        rc, out = _adb_out(serial, "install", "-r", str(apk), timeout=180)
        if rc != 0 or "Success" not in out:
            log("ERROR: could not install the app (see the adb output above).")
            if not has_app:
                return 1
    elif not has_app:
        log("ERROR: the tunnel app is not on the phone and could not be downloaded.")
        log(f"  Download {APK_ASSET} from https://github.com/{REPO}/releases and put it here:")
        log(f"  {TUNNEL_DIR / APK_ASSET}")
        log("  (or build it: cd android && gradlew assembleDebug), then run remote-pair again.")
        return 1
    # Запис спарювання — тільки тепер, коли програма є (невдала спроба не лишає сміття),
    # і той самий для того самого телефону: повторне спарювання після ребуту не плодить
    # нові записи з новими локальними портами.
    dev = _device_for_phone(state, phone_id, model, hosts)
    link = pairing_link(dev, hosts, args.tunnel_port, fp, adbd_port=DEFAULT_ADBD_PORT,
                        relays=relay_list)
    # Сповіщення (Android 13+) і виняток з економії батареї — щоб сервіс жив у фоні
    run(["adb", "-s", serial, "shell", "pm", "grant", APP_PACKAGE,
         "android.permission.POST_NOTIFICATIONS"], timeout=15)
    run(["adb", "-s", serial, "shell", "dumpsys", "deviceidle", "whitelist", f"+{APP_PACKAGE}"],
        timeout=15)
    log("Sending the keys and the PC address to the app...")
    rc, out = _adb_out(serial, "shell",
                       f"am start -a android.intent.action.VIEW -n {APP_PACKAGE}/.MainActivity -d '{link}'")
    if rc != 0 or "Error" in out:
        log("ERROR: could not open the app with the pairing link. Paste it manually:")
        log(f"  {link}")
    # adbd на телефоні має слухати TCP 5555 — туди підключається програма зсередини телефону
    _ensure_tcpip(serial)
    log("")
    log("===== PAIRED =====")
    log("If the phone asks to replace the PC, confirm it there - until then the old pairing stays.")
    log(f"Phone: {model or serial}  ->  will be 127.0.0.1:{dev['local_port']} on this PC.")
    log(f"PC addresses given to the phone: {', '.join(hosts) or '(none)'}; tunnel port {args.tunnel_port}.")
    if relay_list:
        log(f"Your relay servers given to the phone: "
            f"{', '.join(relays_mod.format_address(r, False) for r in relays_mod.decode_list(relay_list))}.")
    else:
        log("No relay servers. If the phone cannot reach this PC directly (provider CGNAT), run "
            "tools/relay_server.py on your own server and add it: START.bat relay add HOST:PORT KEY")
    log("Now, from any network: START.bat remote (./START.sh remote on Linux) on the PC "
        "and 'Connect' in the app.")
    log("After a phone REBOOT, connect it to this PC once and run the pairing again "
        "(Android forgets 'adb tcpip' on reboot).")
    return 0


def _device_for_phone(state, phone_id, name, hosts):
    """Запис спарювання цього телефону (за ro.serialno): наявний з оновленими адресами
    ПК, або новий. Телефон зберігає лише одне спарювання, тож дублікат на ПК був би мертвим."""
    phone_id = (phone_id or "").strip()
    old = next((d for d in state.devices() if phone_id and d.get("phone_id") == phone_id), None)
    if old:
        state.update(old["id"], name=name or old.get("name", ""), hosts=list(hosts))
        log(f"This phone was paired before - keeping its slot 127.0.0.1:{old['local_port']}.")
        return state.get(old["id"])
    dev = state.new_device(name=name, hosts=hosts)
    if phone_id:
        state.update(dev["id"], phone_id=phone_id)
        dev["phone_id"] = phone_id
    return dev


class _MappingKeeper:
    """Відкритий порт на роутері + фонове поновлення оренди."""

    def __init__(self, mapping):
        self.mapping = mapping
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self):
        while not self._stop.wait(60):
            try:
                self.mapping.refresh_if_needed()
            except upnp.UpnpError as e:
                log(f"UPnP: could not renew the port mapping ({e}).")

    def close(self):
        self._stop.set()
        self.mapping.close()


def _open_upnp(port, devices):
    gw = _find_gateway_logged()
    if gw is None:
        return None
    try:
        ext = gw.external_ip()
    except upnp.UpnpError:
        ext = ""
    mapping = upnp.PortMapping(gw, port)
    try:
        mapping.open()
    except upnp.UpnpError as e:
        log(f"UPnP: the router refused to open port {port} ({e}). Forward TCP {port} -> "
            f"{gw.local_ip}:{port} manually in the router settings.")
        return None
    log(f"UPnP: port {port} opened on the router -> {gw.local_ip}:{port}"
        + (f" (external IP {ext})" if ext else "") + ".")
    kind = upnp.classify_ip(ext)
    if ext and kind != "public":
        log(f"WARNING: the router's external IP {ext} is {kind} (provider CGNAT) - from mobile "
            "internet the phone will reach this PC only over IPv6, if at all. Use your own relay "
            "server instead: START.bat relay add HOST:PORT KEY (see README).")
    elif ext:
        stale = [d for d in devices if d.get("hosts") and ext not in d["hosts"]]
        for d in stale:
            log(f"WARNING: external IP changed since pairing '{d.get('name') or d['id']}' "
                f"(was {', '.join(d['hosts'])}, now {ext}). Pair again, or use a DDNS name "
                "via --tunnel-host.")
    return _MappingKeeper(mapping)


def _on_event(kind, info):
    if kind == "phone_connected":
        peer = info.get("peer") or ""
        via = "through your relay" if peer.startswith("127.0.0.1:") else f"from {peer}"
        log(f"Tunnel: phone '{info.get('name') or info['id']}' connected {via} "
            f"-> 127.0.0.1:{info.get('local_port')}.")
    elif kind == "phone_disconnected":
        log(f"Tunnel: phone '{info.get('name') or info['id']}' disconnected.")
    elif kind == "open_failed":
        log(f"Tunnel: the phone could not open adb: {info.get('msg')}.")
        if "adbd" in (info.get("msg") or ""):
            log("  adbd on the phone is not listening on TCP 5555 (usually after a reboot). "
                "Connect the phone to this PC once and run --tunnel-pair (or: adb tcpip 5555).")


def _tunnel_quality(args, rtt_ms):
    """Профіль для інтернету: auto -> за RTT, але не вище medium (вузьке місце — аплінк телефону)."""
    if args.quality in ("high", "medium", "low"):
        prof = args.quality
    else:
        prof = pick_quality_profile(rtt_ms, 0)
        if prof == "high":
            prof = "medium"
    log(f"Quality: '{prof}' ({QUALITY_PROFILES[prof][2]})"
        + (f", tunnel RTT {rtt_ms} ms." if rtt_ms is not None else "."))
    return list(QUALITY_PROFILES[prof][0])


def _match_paired(devices, pick):
    """Спарений телефон за --pick: ім'я, id, локальний порт або 127.0.0.1:порт."""
    want = pick.strip().lower()
    exact = [d for d in devices if want in (
        d["id"].lower(), (d.get("name") or "").lower(),
        str(d.get("local_port")), f"127.0.0.1:{d.get('local_port')}")]
    if len(exact) != 1:
        log(f"ERROR: --pick {pick} matches " + ("several phones" if exact else "no paired phone")
            + ". Paired phones (pick by the port):")
        for d in devices:
            log(f"  {d.get('name') or d['id']} -> {d.get('local_port')}")
        return None
    return exact[0]


def app_serve_main(args):
    if not shutil.which("adb"):
        log("ERROR: adb is missing (winget install Google.PlatformTools or START.bat install).")
        return 1
    state = TunnelState()
    devices = state.devices()
    if not devices:
        log("No paired phones. First connect the phone to this PC (USB or the same Wi-Fi) and run:")
        log("  START.bat remote-pair --tunnel-app   (or: python tools/auto_run.py --tunnel-pair --tunnel-app)")
        return 2
    wanted = None
    if getattr(args, "pick", None):
        wanted = _match_paired(devices, str(args.pick))
        if wanted is None:
            return 2
    state.ensure_cert()
    try:
        server = TunnelServer(state, port=args.tunnel_port, on_event=_on_event).start()
    except (OSError, RuntimeError) as e:
        log(f"ERROR: tunnel server did not start: {e}")
        return 1
    log(f"Tunnel: listening on TCP {args.tunnel_port} (Windows may ask to allow Python in the firewall - allow it).")
    for d in devices:
        log(f"  paired: {d.get('name') or d['id']} -> 127.0.0.1:{d['local_port']}")
    keeper = None if args.no_upnp else _open_upnp(args.tunnel_port, devices)
    relay_list = relays_mod.RelayStore().list()
    agent = None
    if relay_list:
        log(f"Relay: also waiting for the phone on your servers: "
            f"{', '.join(relays_mod.format_address(r, False) for r in relay_list)}.")
        agent = relays_mod.RelayAgent(relay_list, state.ensure_cert(), server.bound_port,
                                      on_event=relays_mod.log_event).start()
    serial = ""
    try:
        run(["adb", "start-server"], timeout=30)
        log(f"Waiting for {(wanted.get('name') or wanted['id']) if wanted else 'the phone'}: "
            "open the 'scrcpy-wifi tunnel' app and tap Connect "
            "(Ctrl+C to stop)...")
        info = None
        while info is None:
            info = server.wait_for_phone(timeout=1.0, dev_id=wanted and wanted["id"])
        port = info["local_port"]
        serial = f"127.0.0.1:{port}"
        time.sleep(0.5)  # перший ping/pong — для RTT
        connected = False
        for attempt in range(1, 4):
            if adb_connect_fast("127.0.0.1", port, timeout=10.0):
                connected = True
                break
            log(f"adb through the tunnel is not ready yet (attempt {attempt}/3). "
                "If the phone shows 'Allow USB debugging?' - allow it.")
        if not connected:
            reason = server.last_fail.get(info["id"])
            log("ERROR: adb could not connect through the tunnel"
                + (f": {reason}." if reason else "."))
            return 2
        if args.no_scrcpy:
            log(f"Phone ready: adb -s {serial} ... (--no-scrcpy). The tunnel stays up until Ctrl+C.")
            while True:
                time.sleep(1)
        if not shutil.which("scrcpy"):
            log(f"Phone ready as {serial}, but scrcpy is missing (winget install Genymobile.scrcpy).")
            return 1
        extra = _tunnel_quality(args, server.rtt_ms(info["id"]))
        cmd = ["scrcpy", "-s", serial] + extra
        log(f"Starting scrcpy through the tunnel ({serial}); it reconnects by itself when the "
            "phone's internet drops. Close the window to finish.")
        rc = run_scrcpy_supervised(cmd, ip="127.0.0.1", port=port, reconnect_timeout=120)
        return 0 if rc in (0, 2) else rc
    except KeyboardInterrupt:
        log("Ctrl+C - stopping the tunnel.")
        return 0
    finally:
        if serial:
            run(["adb", "disconnect", serial], timeout=10)
        if keeper:
            keeper.close()
        if agent:
            agent.stop()
        server.stop()
