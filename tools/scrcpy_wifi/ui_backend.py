"""Бекенд вікна CyberDeck: одна логіка сканування / підключення / парування.

Два способи запуску вікна, обидва використовують UiSession:
  * electron_gui_mode   — Electron запустив Python (START_UI, npm start):
                          події в stdout, команди зі stdin, вікно лишається відкритим,
                          scrcpy запускається звідси.
  * gui_pick_and_connect — Python (START.bat) запускає вікно: події через TCP-сокет
                          (stdin Electron на Windows глухий), команди — з stdout вікна;
                          після підключення вікно закривається, scrcpy запускає main.
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time

from . import settings, tailscale
from .relay import RelayStore, format_address as format_relay, probe as probe_relay
from .adb import (adb_connect_fast, adb_devices, adb_pair_verify, explain_connect_failure,
                  explain_pair_failure, get_device_display_name)
from .common import DEFAULT_ADB_PORT, ROOT, _split_serial, log
from .discovery import (_find_connect_port_after_pair, get_scan_ports, identify_hosts,
                        scan_lan_with_names)
from .deps import _manual_install_cmd
from .electron import _count_electron_processes, _display_missing_reason, electron_launch_cmd
from .history import forget, list_recent, record_connection
from .mdns import mdns_discover_adb
from .net import _tcp_port_open, discover_alive_ips
from .quality import quality_args_for
from .scrcpy import launch_scrcpy_for_device
from . import unlock as phone_unlock

NET_NAME = "Host on network (port unknown)"


# Вікно перевідкривається після кожного scrcpy — не смикаємо GitHub API щоразу
_UPDATE_CACHE = {"time": 0.0, "info": None}
UPDATE_CACHE_SEC = 1800


def _load_updater():
    """tools/updater.py лежить поза пакетом — вантажимо за шляхом (як cli.py)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("updater", str(ROOT / "tools" / "updater.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
ELECTRON_LIBS = ("libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 "
                 "libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 libasound2")


class UiSession:
    """Стан одного вікна: знайдені пристрої + обробка команд вікна.

    send(event, data)              — доставка події у вікно.
    on_connected(ip, port, name, quality) -> bool
                                   — що робити після підключення (напр. запустити
                                     scrcpy); результат іде в connect-result.scrcpy.
    on_done(ip, port)              — після відправки connect-result (напр. закрити вікно).
    """

    def __init__(self, send, adb_port=DEFAULT_ADB_PORT, mdns_timeout=2.5, scan_timeout=0.45,
                 scan_ports=None, on_connected=None, on_done=None):
        self.send = send
        self.adb_port = adb_port
        self.mdns_timeout = mdns_timeout
        self.scan_timeout = scan_timeout
        self.extra_ports = [int(p) for p in (scan_ports or []) if str(p).isdigit()]
        self.on_connected = on_connected
        self.on_done = on_done
        self.lock = threading.Lock()
        self.seen = {}               # (kind, ip, port) -> device
        self.mdns_connect = {}       # ip -> connect-порт з останнього mDNS (миттєвий кандидат)
        self.scan_serials = set()    # серійники, які скан сам підключив (get_device_info)
        self.preexisting = None      # TCP-серійники, підключені ДО вікна — їх не чіпаємо
        self.busy = set()            # IP, до яких зараз іде підключення
        self.update_release = None   # остання знайдена версія на GitHub (fetch_release_info)
        self.updating = False        # оновлення вже качається
        self._relay_state = {}       # адреса relay -> {'state': ok/error/checking, 'msg'}

    # ---------------- події ----------------

    def send_history(self):
        self.send("history", [
            {"ip": d["ip"], "port": d.get("port", 0), "name": d.get("name", ""),
             "last_connected": d.get("last_connected", 0),
             "has_pin": phone_unlock.has_pin(d["ip"]),
             "lock_kind": phone_unlock.stored_kind(d["ip"]),
             "has_grid": bool(phone_unlock.load_grid(d["ip"]))}
            for d in list_recent()
        ])

    def status(self, text):
        self.send("status-update", text)

    def report_device(self, device):
        key = (device.get("kind", "lan"), device.get("ip"), device.get("port"))
        with self.lock:
            if key in self.seen:
                if self.seen[key].get("name") == "polling..." and device.get("name") != "polling...":
                    self.seen[key] = device
                else:
                    return
            else:
                if device.get("kind") == "lan" and any(
                        d.get("ip") == device.get("ip") and d.get("kind") == "connect"
                        for d in self.seen.values()):
                    return
                self.seen[key] = device
        self.send("device-found", self._public(device))

    @staticmethod
    def _public(d):
        return {"ip": d.get("ip"), "port": d.get("port"), "name": d.get("name", "Android Device"),
                "kind": d.get("kind", "lan"), "state": d.get("state", "device")}

    # ---------------- сканування ----------------

    def start_scan(self, clear=False):
        if clear:
            with self.lock:
                self.seen.clear()
        threading.Thread(target=self.run_full_scan, daemon=True).start()

    def run_full_scan(self):
        if self.preexisting is None:
            try:
                self.preexisting = {s for s, _st, _t in adb_devices() if ":" in s}
            except Exception:
                self.preexisting = set()
        self.status("Looking for devices via mDNS and on the network...")
        ts_scan = threading.Thread(target=self._scan_tailscale, daemon=True)
        ts_scan.start()
        self._report_recent()
        mdevs = self._scan_mdns()
        mports = sorted({int(d["port"]) for d in mdevs
                         if d.get("kind") == "connect" and d.get("port")})
        ports = get_scan_ports(self.adb_port, extra_ports=self.extra_ports,
                               include_last=True, mdns_ports=mports)
        if settings.SKIP_PORT_SCAN:
            self._scan_alive_hosts(ports)
        else:
            self._scan_ports(ports)
        self._report_unsigned(fast=True)
        ts_scan.join(timeout=15)     # інакше контрольний знімок затер би знайдене
        with self.lock:
            snap = [self._public(d) for d in self.seen.values()]
        self.send("scan-progress", {"done": True, "count": len(snap)})
        # Контрольний знімок всього списку: окремі device-found могли загубитись
        self.send("device-list", snap)
        self.status(f"Search finished. Found {len(snap)} devices.")
        self._check_phone_apps()

    def _report_recent(self):
        """Недавні пристрої, які зараз відповідають — одразу нагору, без чекання скану."""
        for d in list_recent(5):
            ip, port = d.get("ip"), int(d.get("port") or 0)
            if ip and port and _tcp_port_open(ip, port, 0.4):
                name = d.get("name") or get_device_display_name(f"{ip}:{port}")
                if not name or "unknown" in name:
                    name = f"Last known ({ip})"
                kind = "tailscale" if tailscale.is_tailscale_ip(ip) else "connect"
                self.report_device({"kind": kind, "ip": ip, "port": port,
                                    "name": name, "state": "device"})

    def _scan_tailscale(self):
        """Android-телефони онлайн у Tailscale: вони в іншій мережі, тож mDNS і скан їх не бачать.

        Порт 5555 закритий (телефон перезавантажили / не готували) -> state 'no_adb'.
        """
        try:
            for p in tailscale.android_peers(tailscale.status(), online_only=True):
                ip = p["ip"]
                is_open = _tcp_port_open(ip, DEFAULT_ADB_PORT, 3.0)
                self.report_device({"kind": "tailscale", "ip": ip, "port": DEFAULT_ADB_PORT,
                                    "name": p["name"] or "Android Device",
                                    "state": "device" if is_open else "no_adb"})
        except Exception as e:
            self.status(f"Tailscale: {e}")

    def _scan_mdns(self):
        try:
            mdevs = mdns_discover_adb(timeout=self.mdns_timeout)
        except Exception as e:
            self.status(f"mDNS: {e}")
            return []
        for d in mdevs:
            ip = d["ips"][0] if d.get("ips") else ""
            if not ip:
                continue
            if d["kind"] == "connect":
                self.mdns_connect[ip] = int(d["port"])
            host = (d.get("host") or d.get("instance") or "").replace(".local", "")
            item = {"kind": d["kind"], "ip": ip, "port": d["port"],
                    "name": host or "Android Device", "state": "device"}
            if d["kind"] == "connect":
                try:
                    name = get_device_display_name(f"{ip}:{d['port']}")
                    if name and "unknown" not in name:
                        item["name"] = name
                except Exception:
                    pass
            self.report_device(item)
        return mdevs

    def _known_ips(self):
        with self.lock:
            return {d.get("ip") for d in self.seen.values() if d.get("ip")}

    def _scan_alive_hosts(self, ports):
        """Без скану портів: живі IP (ping+arp), потім точкова перевірка ADB у кожного."""
        self.status("Looking for live hosts on the network (no port scan)...")
        alive = []
        try:
            known = self._known_ips()
            for ip in discover_alive_ips():
                if ip not in known:
                    known.add(ip)
                    alive.append(ip)
                    self.report_device({"kind": "net", "ip": ip, "port": 0,
                                        "name": NET_NAME, "state": "unknown"})
        except Exception as e:
            self.status(f"Host search: {e}")
        if not alive:
            return
        self.status("Checking who has ADB open...")
        try:
            for ip, info in identify_hosts(alive, ports).items():
                with self.lock:
                    self.seen.pop(("net", ip, 0), None)
                if info.get("serial"):
                    self.scan_serials.add(info["serial"])
                port = _split_serial(info.get("serial", ""), self.adb_port)[1]
                self.report_device({"kind": "lan", "ip": info["ip"], "port": port,
                                    "name": info.get("name", "Android Device"),
                                    "state": info.get("state", "device")})
        except Exception:
            pass

    def _scan_ports(self, ports):
        """--port-scan: масовий TCP-скан підмережі по кандидатних портах."""
        def on_open(ip, port=None):
            self.report_device({"kind": "lan", "ip": ip, "port": port or ports[0],
                                "name": "polling...", "state": "device"})

        def on_named(info):
            if info.get("serial"):
                self.scan_serials.add(info["serial"])
            port = _split_serial(info.get("serial", ""), ports[0])[1]
            self.report_device({"kind": "lan", "ip": info["ip"], "port": port,
                                "name": info.get("name", "Android Device"),
                                "state": info.get("state", "device")})
        try:
            scan_lan_with_names(adb_port=self.adb_port, timeout=self.scan_timeout,
                                on_port_open=on_open, on_found=on_named, adb_ports=ports)
        except Exception as e:
            self.status(f"LAN scan: {e}")

    def _report_unsigned(self, fast=True):
        """Живі хости без ADB (з arp-кешу) — рядком «порт невідомий», клік підбере сам."""
        try:
            known = self._known_ips()
            for ip in discover_alive_ips(fast=fast):
                if ip not in known:
                    self.report_device({"kind": "net", "ip": ip, "port": 0,
                                        "name": NET_NAME, "state": "unknown"})
        except Exception:
            pass

    # ---------------- команди вікна ----------------

    def handle(self, cmd):
        """Обробити команду вікна. Повертає 'close' якщо вікно просить завершення."""
        kind = cmd.get("type")
        if kind == "scan":
            self.start_scan(clear=True)
        elif kind == "connect":
            port = int(cmd.get("port") or 0)
            self._spawn(self.connect, cmd["ip"].strip(), port, cmd.get("quality", "auto"))
        elif kind == "pair":
            self._spawn(self.pair, cmd["ip"].strip(), int(cmd["port"]),
                        str(cmd["code"]).strip(), cmd.get("quality", "auto"))
        elif kind == "forget":
            forget(cmd.get("ip", ""))
            phone_unlock.forget_pin(cmd.get("ip", ""))
            phone_unlock.forget_grid(cmd.get("ip", ""))
            self.send_history()
        elif kind == "unlock":
            kind = cmd.get("kind") if cmd.get("kind") in phone_unlock.KINDS else ""
            self._spawn(self.unlock, cmd["ip"].strip(), str(cmd.get("pin") or ""), kind)
        elif kind == "test-grid":
            self._spawn(self.test_grid, cmd["ip"].strip())
        elif kind == "forget-grid":
            phone_unlock.forget_grid(cmd.get("ip", "").strip())
            self.send_history()
        elif kind == "calibrate":
            self._spawn(self.calibrate, cmd["ip"].strip())
        elif kind == "forget-pin":
            phone_unlock.forget_pin(cmd.get("ip", "").strip())
            self.send_history()
        elif kind == "history":
            self.send_history()
        elif kind == "update-check":
            self.check_update(manual=True)
        elif kind == "update-install":
            self.install_update()
        elif kind == "phone-app-update":
            self._spawn(self.update_phone_app, cmd["ip"].strip())
        elif kind == "relay-list":
            self.send_relays(probe_all=True)
        elif kind == "relay-add":
            self.add_relay(str(cmd.get("address", "")), str(cmd.get("key", "")))
        elif kind == "relay-remove":
            RelayStore().remove(str(cmd.get("address", "")))
            self.send_relays()
        elif kind == "close":
            return "close"
        return None

    # ---------------- власні relay-сервери (віддалений режим) ----------------

    def send_relays(self, probe_all=False):
        """Список relay для вікна; probe_all — ще й перевірити кожен у фоні."""
        relays = RelayStore().list()
        out = []
        for r in relays:
            addr = format_relay(r, False)
            st = self._relay_state.get(addr, {"state": "unknown", "msg": ""})
            out.append({"address": addr, "hasKey": bool(r["key"]), **st})
        self.send("relays", out)
        if probe_all:
            for r in relays:
                self._probe_relay(r)

    def _probe_relay(self, r):
        addr = format_relay(r, False)
        self._relay_state[addr] = {"state": "checking", "msg": ""}

        def run():
            ok, msg = probe_relay(r)
            self._relay_state[addr] = {"state": "ok" if ok else "error", "msg": msg}
            self.send_relays()
        threading.Thread(target=run, daemon=True).start()

    def add_relay(self, address, key):
        try:
            r = RelayStore().add(address, key)
        except ValueError as e:
            self.send("relays-error", str(e))
            return
        self._probe_relay(r)
        self.send_relays()

    # ---------------- оновлення з GitHub Releases ----------------

    def check_update(self, manual=False):
        """Тільки перевірка (один запит до GitHub API), нічого не качає."""
        threading.Thread(target=self._check_update, args=(manual,), daemon=True).start()

    def _check_update(self, manual):
        try:
            up = _load_updater()
            cur = up.current_version()
            base = {"current": cur, "dev": up.is_dev_checkout(), "manual": manual}
        except Exception as e:
            self.send("update-info", {"state": "error", "manual": manual, "message": str(e)})
            return
        try:
            info = _UPDATE_CACHE["info"]
            if manual or not info or time.time() - _UPDATE_CACHE["time"] > UPDATE_CACHE_SEC:
                info = up.fetch_release_info()
                _UPDATE_CACHE.update(time=time.time(), info=info)
        except Exception as e:
            self.send("update-info", {**base, "state": "error", "message": str(e)})
            return
        self.update_release = info
        newer = up.is_newer(info["tag"], cur)
        self.send("update-info", {**base, "state": "available" if newer else "latest",
                                  "latest": info["tag"], "page": info["page"],
                                  "notes": info["notes"], "size": info["size"]})

    def install_update(self):
        """Скачати нову версію, закрити програму, застосувати й запустити знову."""
        with self.lock:
            if self.updating:
                return
            self.updating = True
        threading.Thread(target=self._install_update, daemon=True).start()

    def _install_update(self):
        def fail(message):
            self.send("update-result", {"state": "error", "message": message})
            with self.lock:
                self.updating = False

        try:
            up = _load_updater()
            if up.is_dev_checkout():
                fail("This folder is a git checkout - update it with: git pull")
                return
            info = self.update_release or up.fetch_release_info()
            if not up.is_newer(info["tag"], up.current_version()):
                self.send("update-result", {"state": "latest", "version": up.current_version()})
                with self.lock:
                    self.updating = False
                return
            last = {"pct": -1}

            def progress(done, total):
                pct = int(done * 100 / total) if total else -1
                if pct != last["pct"]:
                    last["pct"] = pct
                    self.send("update-progress", {"done": done, "total": total, "percent": pct})

            # Вікно, запущене з Electron (START_UI), відкриваємо тим самим лаунчером
            relaunch = "START_UI" if "--electron-mode" in sys.argv else "START"
            script = up.prepare_update(info, progress=progress, wait_pid=os.getpid(),
                                       relaunch=relaunch)
        except Exception as e:
            fail(f"Update failed: {e}")
            return
        log(f"Update v{info['tag']} downloaded - closing to install it.")
        self.send("update-result", {"state": "ready", "version": info["tag"]})
        up.launch_apply(script)
        # Скрипт чекає, поки цей процес завершиться, тоді копіює файли й запускає знову
        time.sleep(1.5)
        self.send("close-window", {})
        time.sleep(1.0)
        os._exit(0)

    # ---------------- програма тунелю на телефоні ----------------

    def _latest_release(self):
        """Реліз з кешу (той самий запит, що й для оновлення ПК) або свіжий."""
        info = _UPDATE_CACHE["info"]
        if not info or time.time() - _UPDATE_CACHE["time"] > UPDATE_CACHE_SEC:
            info = _load_updater().fetch_release_info()
            _UPDATE_CACHE.update(time=time.time(), info=info)
        return info

    def _check_phone_apps(self):
        """Після скану: телефони, підключені по ADB, зі старою програмою тунелю.
        Нових підключень не робить; телефони без програми пропускає (вона необов'язкова)."""
        from .remote import installed_app_version
        try:
            serials = [s for s, st, _t in adb_devices() if st == "device"]
            if not serials:
                return
            info = self._latest_release()
            if not info.get("apk_url"):
                return
            up = _load_updater()
        except Exception:
            return
        names = {d["ip"]: d.get("name", "") for d in list_recent()}
        with self.lock:
            names.update({d["ip"]: d.get("name", "") for d in self.seen.values() if d.get("name")})
        for serial in serials:
            ver = installed_app_version(serial)
            if ver and up.is_newer(info["tag"], ver):
                ip = serial.split(":")[0]
                self.send("phone-app-info", {"ip": ip, "name": names.get(ip, "") or serial,
                                             "installed": ver, "latest": info["tag"],
                                             "size": info.get("apk_size", 0)})

    def update_phone_app(self, ip):
        from .remote import installed_app_version, update_phone_app

        def result(state, message="", **extra):
            self.send("phone-app-result", {"ip": ip, "state": state, "message": message, **extra})

        serial = self._serial_for(ip)
        if not serial:
            result("error", f"{ip} is not reachable over ADB. Connect to the phone first.")
            return
        try:
            info = self._latest_release()
        except Exception as e:
            result("error", f"Cannot reach GitHub: {e}")
            return
        if not info.get("apk_url"):
            result("error", "The latest release has no phone app file.")
            return
        last = {"pct": -2}

        def progress(done, total):
            pct = int(done * 100 / total) if total else -1
            if pct != last["pct"]:
                last["pct"] = pct
                self.send("phone-app-progress", {"ip": ip, "percent": pct})

        self.status(f"Updating the tunnel app on {ip}...")
        state, message = update_phone_app(serial, info["apk_url"], progress=progress)
        if state == "ok":
            ver = installed_app_version(serial) or info["tag"]
            self.status(f"Tunnel app on {ip} updated to v{ver}")
            result("ok", version=ver)
        else:
            result(state, message)

    def _spawn(self, fn, ip, *args):
        with self.lock:
            if ip in self.busy:
                self.status(f"Already connecting to {ip}...")
                return
            self.busy.add(ip)

        def run():
            try:
                fn(ip, *args)
            except Exception as e:
                self.send("error", {"message": str(e)})
            finally:
                with self.lock:
                    self.busy.discard(ip)
        threading.Thread(target=run, daemon=True).start()

    def _port_candidates(self, ip, port):
        """Порт від користувача, потім mDNS з останнього скану, потім історія."""
        cands = [port] if port else []
        for p in [self.mdns_connect.get(ip)] + [d.get("port") for d in list_recent()
                                                 if d.get("ip") == ip]:
            if p and int(p) not in cands:
                cands.append(int(p))
        return cands

    def connect(self, ip, port, quality="auto"):
        self.status(f"Connecting to {ip}:{port}..." if port else f"Looking for the port of {ip}...")
        eff = 0
        for cand in self._port_candidates(ip, port):
            if adb_connect_fast(ip, cand, timeout=5.0 if cand == port else 3.0):
                eff = cand
                break
        # Через інтернет порти не перебираємо: там adb завжди на 5555 (adb tcpip)
        if not eff and not tailscale.is_tailscale_ip(ip):
            # Порт динамічний (Бездротове налагодження): mDNS -> прощуп -> перебір
            self.status(f"Port {port or '?'} is silent, picking a port for {ip} myself...")
            try:
                found = _find_connect_port_after_pair(ip, port, extra_ports=self.extra_ports)
            except Exception:
                found = 0
            if found and adb_connect_fast(ip, found, timeout=6.0):
                eff = found
        if eff:
            self._on_success(ip, eff, quality)
            return
        self.status(f"Connection error to {ip}:{port}")
        reason = explain_connect_failure(ip, port) if port else (
            f"No ADB port found on {ip}. Enable Wireless debugging on the phone "
            "(Settings -> Developer options) or pair it with the 6-digit code.")
        self.send("connect-result", {"success": False, "ip": ip, "port": port, "error": reason})

    def pair(self, ip, port, code, quality="auto"):
        self.status(f"Pairing with {ip}:{port}...")
        if not adb_pair_verify(ip, port, code):
            reason = explain_pair_failure()
            self.send("pair-result", {"success": False, "ip": ip, "port": port, "error": reason})
            self.status("Pairing failed.")
            return
        self.send("pair-result", {"success": True, "ip": ip, "port": port})
        self.status("Paired successfully! Looking for the connection port...")
        try:
            for d in mdns_discover_adb(timeout=2.0):
                if d["kind"] == "connect" and d["ips"] and d["ips"][0] == ip:
                    if adb_connect_fast(ip, d["port"], timeout=6.0):
                        self._on_success(ip, int(d["port"]), quality)
                        return
        except Exception:
            pass
        self.status("mDNS gave no port - looking for the port (probe, then brute force)...")
        try:
            found = _find_connect_port_after_pair(ip, port, extra_ports=self.extra_ports)
        except Exception:
            found = 0
        if found and adb_connect_fast(ip, found, timeout=6.0):
            self._on_success(ip, found, quality)
            return
        self.send("connect-result", {
            "success": False, "ip": ip, "port": port,
            "error": "Paired, but the connection port was not found. Enter the port from "
                     "'IP address & Port' on the phone in the Manual form."})
        self.status("Connection port not found.")

    def _serial_for(self, ip):
        """Підключений ADB-серійник цього IP; якщо нема — пробуємо підключитись (без scrcpy)."""
        for serial, state, _t in adb_devices():
            if state == "device" and serial.split(":")[0] == ip:
                return serial
        for cand in self._port_candidates(ip, 0):
            if adb_connect_fast(ip, cand, timeout=4.0):
                return f"{ip}:{cand}"
        return ""

    def unlock(self, ip, pin="", kind=""):
        """Розблокувати телефон. kind: pin / password / pattern / swipe; без pin і kind —
        збережений спосіб. Новий спосіб з вікна зберігається, якщо спрацював."""
        def result(state, message, **extra):
            self.send("unlock-result", {"ip": ip, "state": state, "message": message, **extra})

        saved = not kind and not pin
        serial = phone = ""
        if saved and phone_unlock.has_any_secret():
            # Спершу дізнаємось, чий це телефон: на цій IP міг опинитись інший
            serial = self._serial_for(ip)
            phone = phone_unlock.phone_serial(serial) if serial else ""
            if phone_unlock.bind_to_phone(ip, phone):
                self.send_history()
            pin, kind = phone_unlock.load_secret(ip)
            if not phone_unlock.stored_kind(ip):
                kind = ""
        kind = kind or "pin"
        if kind == "swipe":
            pin = ""
        elif not pin:
            result("need_pin", "Choose how the phone unlocks - it will be saved encrypted on this PC.")
            return
        if not phone_unlock.valid_secret(kind, pin):
            result("need_pin", {"pin": "Invalid PIN: 4-16 digits.",
                                "pattern": "Invalid pattern: connect at least 4 dots."}
                   .get(kind, "Invalid password."), kind=kind)
            return
        self.status(f"Unlocking {ip}...")
        serial = serial or self._serial_for(ip)
        if not serial:
            result("error", f"{ip} is not reachable over ADB. Connect to the phone first. "
                            "After a phone reboot the first unlock has to be done on the phone.")
            return
        phone = phone or phone_unlock.phone_serial(serial)
        if not saved:
            phone_unlock.bind_to_phone(ip, phone)  # запис іншого телефону не затираємо
        elif not phone and phone_unlock.bound_phone(ip):
            result("error", f"ADB command to {serial} failed. Reconnect and try again.")
            return
        state = phone_unlock.unlock(serial, pin, kind, ip)
        if state == "unlocked":
            # Лише коли видно, що спосіб спрацював: «вже розблоковано» нічого не доводить
            phone_unlock.save_pin(ip, pin, kind, phone)
            self.send_history()
        if state == "still_locked":
            # Невірний PIN: стираємо, щоб наступне натискання не їло спроби Android
            phone_unlock.forget_pin(ip)
            self.send_history()
            result("need_pin", "The phone is still locked - wrong PIN, password or pattern? "
                               "Enter it again." if kind != "swipe" else
                               "The phone is still locked - it has a PIN, password or pattern.",
                   kind=kind, wrong=True)
        elif state == "adb_error":
            result("error", f"ADB command to {serial} failed. Reconnect and try again.")
        else:
            msg = {"unlocked": "Unlocked", "already": "Already unlocked",
                   "unknown": "PIN sent (could not check the lock state)"}[state]
            self.status(f"{msg}: {ip}")
            # щойно введений спосіб не перевірено — вікно скаже, що його не збережено
            result(state, msg, not_saved=not saved and state != "unlocked")

    def test_grid(self, ip):
        """Торкнутись центральної точки сітки ключа на телефоні — видно, чи влучили."""
        serial = self._serial_for(ip)
        if not serial:
            self.send("grid-test-result", {"ip": ip, "state": "error",
                                           "message": f"{ip} is not reachable over ADB."})
            return
        state, source = phone_unlock.test_grid(serial, ip)
        self.send("grid-test-result", {"ip": ip, "state": state, "source": source})

    def calibrate(self, ip):
        """Запам'ятати, де на телефоні сітка ключа: користувач торкається точок 1 і 9."""
        serial = self._serial_for(ip)
        if not serial:
            self.send("calibrate-result", {"ip": ip, "ok": False,
                                           "message": f"{ip} is not reachable over ADB."})
            return
        self.send("calibrate-result", {"ip": ip, "ok": None, "message": "waiting"})
        bounds = phone_unlock.calibrate(serial, ip)
        self.send_history()
        self.send("calibrate-result", {"ip": ip, "ok": bool(bounds), "bounds": bounds,
                                       "message": "saved" if bounds else "no taps"})

    def _on_success(self, ip, port, quality):
        name = get_device_display_name(f"{ip}:{port}")
        record_connection(ip, port, name if "unknown" not in name else "")
        self._disconnect_scan_leftovers(keep_ip=ip)
        settings.UI_QUALITY = quality or "auto"
        scrcpy_ok = False
        if self.on_connected:
            try:
                scrcpy_ok = bool(self.on_connected(ip, port, name, quality))
            except Exception as e:
                log(f"After-connect step failed: {e}")
        self.send("connect-result", {"success": True, "ip": ip, "port": port,
                                     "name": name, "scrcpy": scrcpy_ok})
        self.status(f"Connected to {ip}:{port} - {name}")
        self.send_history()
        if self.on_done:
            self.on_done(ip, port)

    def _disconnect_scan_leftovers(self, keep_ip):
        """Скан підключав adb до кожного знайденого хоста — прибираємо зайві підключення."""
        for serial in list(self.scan_serials):
            if serial.split(":")[0] == keep_ip or serial in (self.preexisting or set()):
                continue
            try:
                subprocess.run(["adb", "disconnect", serial], capture_output=True, timeout=10)
            except Exception:
                pass
            self.scan_serials.discard(serial)


# ======================= режим 1: Electron запустив Python =======================

def electron_gui_mode(adb_port=DEFAULT_ADB_PORT, mdns_timeout=2.5, scan_timeout=0.45,
                      scan_ports=None, auto_scrcpy=True):
    """GUI режим для Electron: JSON-події в stdout, команди зі stdin."""
    out_lock = threading.Lock()

    def emit(event_type, data):
        try:
            payload = json.dumps({"event": event_type, "data": data}, ensure_ascii=False)
        except Exception as ex:
            sys.stderr.write(f"[ERROR] emit {event_type}: {ex}\n")
            return
        with out_lock:
            sys.stdout.write(payload + "\n")  # один write: рядок не переплітається з логом
            sys.stdout.flush()

    session = None

    def on_scrcpy_event(kind, info):
        msgs = {"reconnecting": f"Connection to {info.get('ip')} lost - reconnecting...",
                "reconnected": f"Reconnected to {info.get('ip')}:{info.get('port')}",
                "lost": f"Phone {info.get('ip')} did not come back. Press Refresh."}
        emit("session", {"state": kind, **info})
        emit("status-update", msgs.get(kind, kind))

    def launch(ip, port, _name, quality):
        if not auto_scrcpy:
            return False
        if (quality or "auto") == "auto":
            session.status("Measuring the link to pick video quality...")
        extra, _prof = quality_args_for(quality, ip)
        return launch_scrcpy_for_device(ip, port, extra, on_event=on_scrcpy_event)

    session = UiSession(emit, adb_port=adb_port, mdns_timeout=mdns_timeout,
                        scan_timeout=scan_timeout, scan_ports=scan_ports, on_connected=launch)
    session.send_history()
    session.start_scan()
    session.check_update()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            if session.handle(json.loads(line)) == "close":
                break
        except Exception as e:
            emit("error", {"message": str(e)})


# ======================= режим 2: Python запускає вікно =======================

class _WindowLink:
    """Канал подій Python -> вікно: TCP-сокет (основний) або stdin вікна (запасний)."""

    def __init__(self, proc_ref):
        self.proc_ref = proc_ref
        self.sock = None
        self.srv = None
        self.failed = False
        self.pending = []
        self.lock = threading.Lock()

    def listen(self):
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            self.srv = srv
            return srv.getsockname()[1]
        except Exception as e:
            log(f"Socket for the window was not created ({e}) - events will go via stdin.")
            self.failed = True
            return 0

    def accept_loop(self):
        if self.srv is None:
            return
        self.srv.settimeout(1.0)
        t0 = time.time()
        while self.proc_ref().poll() is None and time.time() - t0 < 25:
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            log("Window connected via socket - events will go directly.")
            with self.lock:
                self.sock = conn
                pend, self.pending = self.pending, []
            for pl in pend:
                try:
                    conn.sendall(pl)
                except Exception:
                    break
            return
        if self.sock is None and self.proc_ref().poll() is None:
            log("Window did not connect via socket (25s) - events will go via stdin.")
            self.failed = True

    def send(self, event_type, data):
        proc = self.proc_ref()
        if proc.poll() is not None:
            return
        try:
            line = json.dumps({"event": event_type, "data": data}, ensure_ascii=False)
        except Exception:
            return
        payload = (line + "\n").encode("utf-8")
        with self.lock:
            if self.sock is not None:
                try:
                    self.sock.sendall(payload)
                    return
                except Exception:
                    try:
                        self.sock.close()
                    except Exception:
                        pass
                    self.sock = None
            if not self.failed:
                # Сокет ще не підключено — в чергу, відправимо при accept
                self.pending = (self.pending + [payload])[-300:]
                return
        try:
            proc.stdin.write(line + "\n")
            proc.stdin.flush()
        except Exception:
            pass

    def close(self):
        for s in (self.sock, self.srv):
            try:
                if s is not None:
                    s.close()
            except Exception:
                pass


def _explain_electron_exit(err_tail):
    low = err_tail.lower()
    if "no-sandbox" in low or ("root" in low and "sandbox" in low):
        log("This is a root launch: restart NOT as root, or run electron with --no-sandbox.")
    elif ("libnss" in low or "libatk" in low or "cannot open shared object" in low
          or "error while loading shared libraries" in low):
        log("Electron system libraries are missing. Install: "
            f"{_manual_install_cmd(ELECTRON_LIBS)} or run: bash scripts/setup_linux.sh")
    elif "no display" in low or "missing x server" in low or "cannot open display" in low:
        log("No display: " + _display_missing_reason())
    elif "gpu" in low:
        log("Looks like a GPU stack crash (VM/old drivers): try ELECTRON_DISABLE_GPU=1 ./START.sh")


def gui_pick_and_connect(adb_port=DEFAULT_ADB_PORT, mdns_timeout=2.5, scan_timeout=0.45,
                         pair_code=None, scan_ports=None):
    """Вікно зі списком телефонів. Повертає (ip, port, ok) або None, якщо вікна не буде
    (нема дисплея / Electron) — тоді викликач продовжує в консолі."""
    del pair_code  # код вводиться у вікні
    if os.name != "nt" and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        log("Window skipped: " + _display_missing_reason())
        return None
    ui_dir = ROOT / "ui"
    if not (ui_dir / "package.json").exists():
        log(f"Window skipped: no ui/package.json (looked in {ui_dir}). Run from the repo root.")
        return None
    cmd = electron_launch_cmd(ui_dir)
    if cmd is None:
        return None

    log("Opening CyberDeck Electron UI...")
    proc_box = {}
    link = _WindowLink(lambda: proc_box["proc"])
    py_port = link.listen()
    if py_port:
        cmd = cmd + ["--py-port", str(py_port)]
    try:
        if _count_electron_processes():
            log("WARNING: the app window is already running. If you see an empty window - "
                "close ALL app windows and start again (the old window does not refresh).")
    except Exception:
        pass
    try:
        proc = subprocess.Popen(cmd, cwd=str(ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace", bufsize=1)
        log(f"UI process started (pid={proc.pid}).")
    except Exception as e:
        log(f"Failed to open Electron UI: {e}")
        link.close()
        return None
    proc_box["proc"] = proc
    threading.Thread(target=link.accept_loop, daemon=True).start()

    result = {"ip": "", "port": 0, "ok": False, "done": False}

    def on_done(ip, port):
        time.sleep(0.6)
        link.send("close-window", {})
        result.update(ip=ip, port=port, ok=True, done=True)

    session = UiSession(link.send, adb_port=adb_port, mdns_timeout=mdns_timeout,
                        scan_timeout=scan_timeout, scan_ports=scan_ports, on_done=on_done)
    session.send_history()
    session.start_scan()
    session.check_update()

    def read_window_output():
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                cmd_obj = json.loads(line)
            except Exception:
                print(f"[UI] {line}", flush=True)  # службові рядки самого вікна
                continue
            try:
                if session.handle(cmd_obj) == "close":
                    result["done"] = True
            except Exception as e:
                link.send("error", {"message": str(e)})

    threading.Thread(target=read_window_output, daemon=True).start()

    time.sleep(0.5)
    if proc.poll() is not None:
        err_tail = ""
        try:
            err_tail = "\n".join((proc.stderr.read() or "").strip().splitlines()[-15:])
        except Exception:
            pass
        log(f"Electron failed to start (code {proc.poll()}) - continuing in the console...")
        if err_tail:
            log(f"Reason from stderr: {err_tail[:1500]}")
            _explain_electron_exit(err_tail)
        else:
            log("Hint: most often this is missing ui/node_modules - run: cd ui && npm install. "
                "Diagnostics: START.bat check / ./START.sh check")
        link.close()
        return None

    def drain_stderr():
        # Інакше труба stderr переповнюється при verbose-логах і вікно зависає
        try:
            for err_line in proc.stderr:
                err_line = (err_line or "").strip()
                if err_line:
                    print(f"[UI-ERR] {err_line}", flush=True)
        except Exception:
            pass

    threading.Thread(target=drain_stderr, daemon=True).start()
    log("CyberDeck Electron UI opened.")
    while proc.poll() is None and not result["done"]:
        time.sleep(0.1)
    if proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass
    link.close()
    if result["ok"]:
        settings.PICKED_IN_WINDOW = True
        return result["ip"], result["port"], True
    return "", 0, False
