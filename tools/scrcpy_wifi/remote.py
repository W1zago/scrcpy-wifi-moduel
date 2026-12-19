"""Віддалений режим: телефон у будь-якій мережі (мобільний інтернет) через зворотний тунель.

  --tunnel-pair  один раз, коли телефон підключено до ПК (USB або та сама Wi-Fi):
                 ставить програму на телефон, передає їй ключі і адресу ПК,
                 вмикає adb tcpip 5555 (adbd слухає на телефоні до перезавантаження).
  --tunnel       кожного разу: чекає, поки програма на телефоні підключиться,
                 і запускає scrcpy через 127.0.0.1:<локальний порт>.
"""
import json
import os
import shutil
import threading
import time
import urllib.request
import zipfile

from .adb import adb_connect_fast, adb_devices
from .common import ROOT, ask_yes_no, log, run
from .quality import QUALITY_PROFILES, pick_quality_profile
from .scrcpy import run_scrcpy_supervised
from .tunnel import (APP_PACKAGE, DEFAULT_ADBD_PORT, TUNNEL_DIR, TunnelServer, TunnelState,
                     global_ipv6_addresses, lan_ipv4_address, pairing_link)
from . import upnp

# Програма для телефону — НЕОБОВ'ЯЗКОВА частина: в архіві релізу її немає,
# вона лежить окремим файлом релізу і докачується тільки для віддаленого режиму.
APK_ASSET = "scrcpy-wifi-tunnel.apk"
REPO = os.environ.get("SCRCPY_WIFI_REPO", "W1zago/scrcpy-wifi-moduel")


def apk_candidates():
    return [
        TUNNEL_DIR / APK_ASSET,                                               # докачаний раніше
        ROOT / "android" / "app" / "build" / "outputs" / "apk" / "release" / "app-release.apk",
        ROOT / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk",
    ]


def find_apk():
    return next((p for p in apk_candidates() if p.is_file()), None)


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
        os.replace(tmp, dest)
        return dest
    return None


def obtain_apk(auto_yes=False):
    """Локальний APK, або (за згодою) докачаний з релізу. -> шлях або None."""
    apk = find_apk()
    if apk:
        return apk
    log(f"The phone app for remote mode is an optional download ({APK_ASSET}, ~1 MB, "
        f"from github.com/{REPO}/releases).")
    # Явна команда remote-pair = згода; в інтерактивному терміналі все одно питаємо
    if not auto_yes and os.isatty(0) and not ask_yes_no("Download it now?", default_yes=True):
        return None
    return download_apk()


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


def _pick_device(pick=None):
    devs = [(s, st, t) for s, st, t in adb_devices()
            if st == "device" and not s.startswith("127.0.0.1:")]
    if pick:
        devs = [d for d in devs if d[0] == pick or d[0].split(":")[0] == pick] or devs
    devs.sort(key=lambda d: d[2] != "usb")  # USB першим
    return devs[0] if devs else None


def _adb_out(serial, *args, timeout=20):
    rc, out = run(["adb", "-s", serial] + list(args), timeout=timeout)
    return rc, (out or "").strip()


def pair_main(args):
    if not shutil.which("adb"):
        log("ERROR: adb is missing (winget install Google.PlatformTools or START.bat install).")
        return 1
    state = TunnelState()
    fp = state.ensure_cert()
    hosts = collect_hosts(_split_hosts(args.tunnel_host), use_upnp=not args.no_upnp)
    run(["adb", "start-server"], timeout=30)
    picked = _pick_device(args.pick or None)
    model = ""
    if picked:
        serial = picked[0]
        _, model = _adb_out(serial, "shell", "getprop", "ro.product.model")
    dev = state.new_device(name=model, hosts=hosts)
    link = pairing_link(dev, hosts, args.tunnel_port, fp, adbd_port=DEFAULT_ADBD_PORT)

    if not picked:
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
    _, tcp_port = _adb_out(serial, "shell", "getprop", "service.adb.tcp.port")
    if tcp_port.strip() != str(DEFAULT_ADBD_PORT):
        log(f"Switching adbd on the phone to TCP {DEFAULT_ADBD_PORT} (adb tcpip) - "
            "the adb connection to the phone restarts for a few seconds.")
        _adb_out(serial, "tcpip", str(DEFAULT_ADBD_PORT), timeout=30)
    else:
        log(f"adbd on the phone already listens on TCP {DEFAULT_ADBD_PORT}.")
    log("")
    log("===== PAIRED =====")
    log(f"Phone: {model or serial}  ->  will be 127.0.0.1:{dev['local_port']} on this PC.")
    log(f"PC addresses given to the phone: {', '.join(hosts) or '(none)'}; tunnel port {args.tunnel_port}.")
    log("Now, from any network: START.bat remote (./START.sh remote on Linux) on the PC "
        "and 'Connect' in the app.")
    log("After a phone REBOOT, connect it to this PC once and run the pairing again "
        "(Android forgets 'adb tcpip' on reboot).")
    return 0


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
            "internet the phone will reach this PC only over IPv6, if at all.")
    elif ext:
        stale = [d for d in devices if d.get("hosts") and ext not in d["hosts"]]
        for d in stale:
            log(f"WARNING: external IP changed since pairing '{d.get('name') or d['id']}' "
                f"(was {', '.join(d['hosts'])}, now {ext}). Pair again, or use a DDNS name "
                "via --tunnel-host.")
    return _MappingKeeper(mapping)


def _on_event(kind, info):
    if kind == "phone_connected":
        log(f"Tunnel: phone '{info.get('name') or info['id']}' connected from {info.get('peer')} "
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


def serve_main(args):
    if not shutil.which("adb"):
        log("ERROR: adb is missing (winget install Google.PlatformTools or START.bat install).")
        return 1
    state = TunnelState()
    devices = state.devices()
    if not devices:
        log("No paired phones. First connect the phone to this PC (USB or the same Wi-Fi) and run:")
        log("  START.bat remote-pair   (./START.sh remote-pair, or: python tools/auto_run.py --tunnel-pair)")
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
    serial = ""
    try:
        run(["adb", "start-server"], timeout=30)
        log("Waiting for the phone: open the 'scrcpy-wifi tunnel' app and tap Connect "
            "(Ctrl+C to stop)...")
        info = None
        while info is None:
            info = server.wait_for_phone(timeout=1.0)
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
        server.stop()
