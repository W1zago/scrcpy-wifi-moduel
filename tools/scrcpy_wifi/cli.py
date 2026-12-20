"""Точка входу: аргументи командного рядка і головний сценарій."""
import argparse
import os
import shutil
import subprocess
import sys
import threading
import time

from . import settings

from .common import DEFAULT_ADB_PORT, DEFAULT_SENDER_PORT, log, log_cmd, parse_scan_ports, run
from .mdns import mdns_listen_check
from .adb import adb_devices, print_adb_devices
from .quality import decide_quality, quality_args_for
from .scrcpy import build_scrcpy_cmd, run_scrcpy_supervised
from .deps import _manual_install_cmd, _os_pkgs, check_compiler, check_gui, check_vhci, ensure_built, install_deps, offer_install_missing_deps
from .console import setup_phone_wifi
from .ui_backend import electron_gui_mode, gui_pick_and_connect
from .tunnel import DEFAULT_TUNNEL_PORT


class ProcMon:
    """Запуск підпроцесу з префіксом логу, коректне завершення."""
    def __init__(self, tag, cmd):
        self.tag = tag
        self.cmd = cmd
        self.proc = None
        self.thread = None

    def start(self, dry_run=False):
        log_cmd(self.cmd)
        if dry_run:
            log(f"({self.tag} dry-run: not starting)")
            return True
        try:
            self.proc = subprocess.Popen(
                self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
            )
        except FileNotFoundError:
            log(f"[{self.tag}] NOT FOUND: {self.cmd[0]}")
            return False
        self.thread = threading.Thread(target=self._pump, daemon=True)
        self.thread.start()
        return True

    def _pump(self):
        try:
            for line in self.proc.stdout:
                print(f"[{self.tag}] {line.rstrip()}", flush=True)
        except Exception:
            pass

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.proc and self.alive():
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            except Exception:
                pass


def main():
    ap = argparse.ArgumentParser(
        description="Virtual USB Cable - autopilot (types all commands itself).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Examples:\n"
               "  python tools/auto_run.py                 # auto: phone if present, else demo\n"
               "  python tools/auto_run.py --mode demo     # no phone\n"
               "  python tools/auto_run.py --mode real --phone-ip 192.168.1.100\n"
               "  python tools/auto_run.py --check         # dependency check only\n"
               "  python tools/auto_run.py --dry-run       # show commands only\n")
    ap.add_argument("--mode", choices=["auto", "demo", "real"], default="auto")
    ap.add_argument("--phone-ip", default="", help="Phone IP (if auto-detect failed)")
    ap.add_argument("--adb-port", type=int, default=DEFAULT_ADB_PORT)
    ap.add_argument("--sender-port", type=int, default=DEFAULT_SENDER_PORT)
    ap.add_argument("--experimental-usb", action="store_true",
                    help="EXPERIMENTAL: build and run the C++ virtual USB agents "
                         "(agent_sender/agent_receiver). Not needed for screen mirroring.")
    ap.add_argument("--with-vhci", action="store_true",
                    help="EXPERIMENTAL: try the real vhci.sys (needs usbip-win2); implies --experimental-usb")
    ap.add_argument("--skip-build", action="store_true")
    ap.add_argument("--no-scrcpy", action="store_true", help="Do not start scrcpy automatically")
    ap.add_argument("--scrcpy-args", default="--select-usb")
    ap.add_argument("--quality", choices=["auto", "high", "medium", "low"], default="auto",
                    help="Video quality: auto (measures the link on hotspot itself), high/medium/low (forced)")
    ap.add_argument("--measure", action="store_true",
                    help="Force link measurement (ping) and quality match, even without hotspot")
    ap.add_argument("--check", action="store_true", help="Check dependencies only and exit")
    ap.add_argument("--dry-run", action="store_true", help="Show commands only, start nothing")
    ap.add_argument("--install-deps", action="store_true",
                    help="Auto-install the missing (cmake/adb/scrcpy) via winget with NO questions")
    ap.add_argument("--no-install-deps", action="store_true",
                    help="Never offer auto-install (check + hints only)")
    ap.add_argument("--yes", "-y", action="store_true",
                    help="Answer YES to all install questions (for scripts)")
    ap.add_argument("--scan", action="store_true",
                    help="Force-scan the whole LAN and offer device choice (with name), "
                         "even if the phone is already connected")
    ap.add_argument("--no-scan", action="store_true",
                    help="Do NOT scan the network (USB/last-phone/--phone-ip only)")
    ap.add_argument("--scan-timeout", type=float, default=0.45,
                    help="Timeout of one IP during LAN scan, sec (default 0.45)")
    ap.add_argument("--pick", default="",
                    help="Auto-select device with no prompt: list number or IP (for scripts)")
    ap.add_argument("--pair-code", default="",
                    help="6-digit pairing code from the screen (Wireless debugging) - no prompt")
    ap.add_argument("--mdns-timeout", type=float, default=2.5,
                    help="How many seconds to listen to phone mDNS announcements (default 2.5)")
    ap.add_argument("--mdns-check", action="store_true",
                    help="Air diagnostics: listen to mDNS for 8s and show WHY auto-discovery "
                         "does not see the phone (silence / no adb announcements / all heard)")
    ap.add_argument("--no-wireless", action="store_true",
                    help="Do NOT try cable-free connection (USB/tcpip/LAN scan only)")
    ap.add_argument("--scan-ports", default="",
                    help="Extra ADB ports for LAN scan, comma-separated (e.g. 37123,41234). "
                         "By default the scan already covers 5555 + the last "
                         "device port + dynamic mDNS ports; this is for manual extras.")
    ap.add_argument("--no-auto-scrcpy", action="store_true",
                    help="In electron mode do NOT run scrcpy -s after adb connect (adb only)")
    ap.add_argument("--ip-only", action="store_true",
                    help="Same as the default: look for live IPs only "
                         "(no TCP port scan of the network). Kept for compatibility.")
    ap.add_argument("--port-scan", action="store_true",
                    help="Enable mass TCP port scan of the network (5555 + dynamic). "
                         "Disabled by default: only live IPs are looked for, "
                         "and ports are picked precisely on the selected one.")
    ap.add_argument("--gui", action="store_true",
                    help="Force showing the device picker window (by default the window pops up by itself)")
    ap.add_argument("--no-gui", action="store_true",
                    help="No window - console prompts only")
    ap.add_argument("--electron-mode", action="store_true",
                    help="JSON event mode for Electron GUI")
    ap.add_argument("--tunnel", action="store_true",
                    help="Remote mode: the phone is on ANY network (mobile data). Finds the phone "
                         "in Tailscale (or waits for the tunnel app with --tunnel-app) and starts scrcpy")
    ap.add_argument("--tunnel-pair", action="store_true",
                    help="Prepare the phone for remote mode (once, phone over USB or the same "
                         "Wi-Fi): checks Tailscale on it and enables adb tcpip 5555")
    ap.add_argument("--tunnel-app", action="store_true",
                    help="Remote mode via the built-in tunnel app instead of Tailscale "
                         "(the PC must be reachable from the internet: UPnP / open port)")
    ap.add_argument("--tunnel-port", type=int, default=DEFAULT_TUNNEL_PORT,
                    help=f"TCP port the phone connects to (default {DEFAULT_TUNNEL_PORT})")
    ap.add_argument("--tunnel-host", default="",
                    help="Public address(es) of this PC for the phone, comma-separated "
                         "(public IP or DDNS name). Default: found via UPnP")
    ap.add_argument("--no-upnp", action="store_true",
                    help="Do not open the tunnel port on the router via UPnP")
    ap.add_argument("--relay", nargs="*", metavar="ARG",
                    help="Your own relay servers for the tunnel app (tools/relay_server.py on your VPS): "
                         "'--relay' lists them, '--relay add HOST[:PORT] [KEY]', '--relay remove HOST[:PORT]'")
    ap.add_argument("--update", action="store_true",
                    help="Download and install update from GitHub Releases (explicit only)")
    ap.add_argument("--update-check", action="store_true",
                    help="Only show if a newer version exists, install nothing")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    _setup_console()
    # Віртуальний USB (C++ агенти) — експериментальний: тільки на явний запит.
    # demo теж його потребує (fake adbd живе в agent_sender).
    experimental = bool(args.experimental_usb or args.with_vhci or args.mode == "demo")

    settings.SKIP_PORT_SCAN = not bool(args.port_scan)
    if settings.SKIP_PORT_SCAN:
        log("Default mode: looking for live IPs only (no mass port scan).")
    else:
        log("--port-scan mode: scanning TCP ports on the network.")

    if args.mdns_check:
        print("=== mDNS air diagnostics ===", flush=True)
        mdns_listen_check()
        return 0

    if getattr(args, "update_check", False):
        from pathlib import Path as _P
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location(
            "updater", str(_P(__file__).resolve().parents[1] / "updater.py"))
        _mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod.run_check()

    if getattr(args, "update", False):
        from pathlib import Path as _P2
        import importlib.util as _ilu2
        _spec2 = _ilu2.spec_from_file_location(
            "updater", str(_P2(__file__).resolve().parents[1] / "updater.py"))
        _mod2 = _ilu2.module_from_spec(_spec2)
        _spec2.loader.exec_module(_mod2)
        return _mod2.run_update(yes=bool(getattr(args, "yes", False)))

    if args.relay is not None:
        from .relay import relay_cli
        return relay_cli(args.relay)

    if args.tunnel_pair or args.tunnel:
        from .remote import pair_main, serve_main
        if args.tunnel_pair:
            print("=== scrcpy over the internet - preparing the phone (remote-pair) ===", flush=True)
            return pair_main(args)
        print("=== scrcpy over the internet - REMOTE mode ===", flush=True)
        return serve_main(args)

    if args.electron_mode:
        _cli_scan_ports = [p for p in parse_scan_ports(args.scan_ports, args.adb_port)
                           if p != args.adb_port] if args.scan_ports else []
        electron_gui_mode(adb_port=args.adb_port, mdns_timeout=args.mdns_timeout,
                          scan_timeout=args.scan_timeout, scan_ports=_cli_scan_ports,
                          auto_scrcpy=(not args.no_auto_scrcpy))
        return 0

    print("=== scrcpy over Wi-Fi - AUTOPILOT (types all commands itself) ===", flush=True)

    # [0] залежності (+ довстановлення з підтвердженням)
    # --install-deps / --yes = ставити мовчки; --no-install-deps = тільки підказки;
    # за замовчуванням в інтерактивному терміналі ПИТАЄМО, в неінтерактиві — тільки підказки.
    auto_yes = bool(getattr(args, "install_deps", False) or getattr(args, "yes", False))
    no_install = bool(getattr(args, "no_install_deps", False))
    if auto_yes and not args.dry_run and not no_install:
        install_deps()
    log("Step 0: checking dependencies...")
    has_adb = shutil.which("adb") is not None
    has_scrcpy = shutil.which("scrcpy") is not None
    has_cmake = shutil.which("cmake") is not None
    if os.name == "nt":
        log(f"  adb: {'OK' if has_adb else 'MISSING (winget install Google.PlatformTools or --install-deps)'}")
        log(f"  scrcpy: {'OK' if has_scrcpy else 'MISSING (winget install Genymobile.scrcpy or --install-deps)'}")
        log(f"  cmake: {'OK' if has_cmake else 'MISSING (winget install Kitware.CMake or --install-deps)'}")
    else:
        log(f"  adb: {'OK' if has_adb else 'MISSING (' + _manual_install_cmd('android-tools-adb') + ' or --install-deps)'}")
        log(f"  scrcpy: {'OK' if has_scrcpy else 'MISSING (' + _manual_install_cmd('scrcpy') + ' or --install-deps)'}")
        log(f"  cmake: {'OK' if has_cmake else 'MISSING (' + _manual_install_cmd('cmake', 'build-essential') + ' or --install-deps)'}")
    log(f"  python: OK ({sys.version.split()[0]})")
    need_cmake = experimental
    if (not has_adb or not has_scrcpy or (need_cmake and not has_cmake)) \
            and not args.dry_run and not no_install:
        missing = [(t, p) for t, p in _os_pkgs()
                   if not shutil.which(t) and (need_cmake or t != "cmake")]
        if missing:
            offer_install_missing_deps(missing, auto_yes=auto_yes)
            # перечитати після можливого встановлення
            has_adb = shutil.which("adb") is not None
            has_scrcpy = shutil.which("scrcpy") is not None
            has_cmake = shutil.which("cmake") is not None
            log(f"  re-check: adb={'OK' if has_adb else 'MISSING'} "
                f"scrcpy={'OK' if has_scrcpy else 'MISSING'} cmake={'OK' if has_cmake else 'MISSING'}")
    if args.check:
        check_compiler()
        check_gui()
        return 0 if (has_adb and has_scrcpy) else 1
    if not has_adb and args.mode == "real":
        log("ERROR: --mode real needs adb.")
        return 1

    # [1-2] телефон (крім demo)
    adb_host = "127.0.0.1"
    adb_port_eff = args.adb_port
    use_fake_adb = False
    if args.mode == "demo":
        log("Step 1-2: --mode demo - no phone needed, will simulate (fake adbd).")
        use_fake_adb = True
    else:
        if not has_adb:
            log("No adb - switching to demo mode.")
            use_fake_adb = True
        else:
            log("Step 1: adb start-server (MYSELF)...")
            if not args.dry_run:
                run(["adb", "start-server"], timeout=30)
            else:
                log_cmd(["adb", "start-server"])
            log("Step 2: looking for the phone (MYSELF)...")
            if not args.dry_run:
                devs = print_adb_devices()
            else:
                devs = []
                log_cmd(["adb", "devices", "-l"])
            if (args.mode == "real" and not devs and not args.phone_ip
                    and args.no_scan and args.no_wireless):
                log("ERROR: --mode real, but 'adb devices' is empty and --phone-ip is not given.")
                log("Options: USB cable, --phone-ip, or WITHOUT cable via Wireless debugging (without --no-wireless).")
                return 2
            # За замовчуванням: USB -> БЕЗ кабелю (mDNS + pair) -> скан LAN.
            # --no-wireless вимикає безкабельний етап, --no-scan — скан LAN,
            # --scan примушує показати всі пристрої навіть при наявному підключенні.
            _cli_scan_ports = [p for p in parse_scan_ports(args.scan_ports, args.adb_port)
                               if p != args.adb_port] if args.scan_ports else []
            adb_host, adb_port_eff, need_demo = setup_phone_wifi(
                args.adb_port, args.phone_ip, args.dry_run,
                devs if not args.dry_run else None,
                allow_scan=(not args.no_scan), force_scan=args.scan,
                scan_timeout=args.scan_timeout, pick=args.pick or None,
                allow_wireless=(not args.no_wireless),
                mdns_timeout=args.mdns_timeout, pair_code=args.pair_code or None,
                use_gui=args.gui or (not args.no_gui and not args.pick),
                scan_ports=_cli_scan_ports)
            if args.mode == "real" and need_demo and not args.dry_run:
                # в real пробуємо ще раз показати
                devs2 = print_adb_devices()
                if not any(st == "device" for _, st, _ in devs2):
                    log("ERROR: the phone never appeared. Check USB/Wi-Fi and the RSA confirmation.")
                    return 2
            use_fake_adb = need_demo and (args.mode != "real")

    # Якість, вибрана у вікні, має пріоритет над авто (якщо --quality не задано явно)
    cli_quality = args.quality
    if settings.UI_QUALITY and args.quality == "auto":
        args.quality = settings.UI_QUALITY

    if not experimental:
        return _plain_scrcpy_with_window(args, adb_host, adb_port_eff, use_fake_adb,
                                         has_scrcpy, cli_quality)

    # ===== ЕКСПЕРИМЕНТАЛЬНО: віртуальний USB через C++ агенти =====
    log("EXPERIMENTAL virtual USB mode (--experimental-usb): building/starting the C++ agents.")

    # [3] збірка
    log("Step 3: build (if needed, MYSELF)...")
    sender_bin, receiver_bin = ensure_built(args.skip_build, args.dry_run,
                                            auto_yes=auto_yes, no_install=no_install)
    if args.dry_run:
        log("(dry-run) only showing the launch commands below:")
        log_cmd(f"agent_sender --adb {adb_host}:{adb_port_eff} --listen 0.0.0.0:{args.sender_port}"
                + (" --simulate-adb" if use_fake_adb else ""))
        log_cmd(f"agent_receiver --server 127.0.0.1:{args.sender_port} --auto --simulate"
                + (" --vhci" if args.with_vhci else ""))
        if not args.no_scrcpy:
            _dry_quality, _ = decide_quality(args, adb_host, use_fake_adb)
            log_cmd(" ".join(build_scrcpy_cmd(args, _dry_quality, adb_host, adb_port_eff, use_fake_adb)))
        log("DRY-RUN done.")
        return 0
    # [3b] якість каналу (хотспот? замір? профіль scrcpy + jitter).
    # В демо decide_quality нічого не робить (нема телефону).
    log("Step 3b: checking link quality (hotspot/measurement)...")
    quality_extra, jitter_ms = decide_quality(args, adb_host, use_fake_adb)
    if not sender_bin or not receiver_bin:
        # FALLBACK: бінарників нема (нема toolchain), АЛЕ телефон вже по Wi-Fi в device —
        # даємо робоче дзеркало ВЖЕ ЗАРАЗ через звичайний scrcpy по TCP.
        # Це НЕ віртуальний USB (для нього добудуйте toolchain), але екран/керування працюють.
        tcp_serial = ""
        if not use_fake_adb and has_adb and not args.dry_run:
            for s, st, t in adb_devices():
                if ":" in s and st == "device":
                    tcp_serial = s
                    break
        if tcp_serial and not args.no_scrcpy and has_scrcpy:
            log("")
            log("===== FALLBACK (temporary, while there is no toolchain) =====")
            log(f"Phone {tcp_serial} is already on Wi-Fi - starting PLAIN scrcpy over TCP:")
            log(f"  scrcpy -s {tcp_serial}")
            log("This is plain scrcpy TCP mode (NOT virtual USB).")
            log("For the full module (virtual USB) add the toolchain:")
            if os.name == "nt":
                log("  winget install Kitware.CMake  (or START.bat install)")
                log("  + MSVC Build Tools with C++ (the command was in --check)")
            else:
                log("  sudo apt-get install -y cmake build-essential  (or ./START.sh install)")
            log("Then restart START.bat - it will pick up the phone itself (IP remembered).")
            log("======================================================")
            log("")
            _h, _p = tcp_serial.rsplit(":", 1)
            try:
                run_scrcpy_supervised(["scrcpy", "-s", tcp_serial] + quality_extra,
                                      ip=_h, port=int(_p))
            except KeyboardInterrupt:
                log("Ctrl+C - stopping scrcpy...")
            return 0
        log("ERROR: no binaries and the build failed.")
        if os.name == "nt":
            log("Options: START.bat install (cmake itself) + MSVC Build Tools, or --skip-build if the binaries are elsewhere.")
        else:
            log("Options: ./START.sh install (cmake itself) + build-essential, or --skip-build if the binaries are elsewhere.")
        return 1

    # VHCI?
    vhci_ok = check_vhci()
    use_vhci = bool(args.with_vhci and vhci_ok)
    if args.with_vhci and not vhci_ok:
        log("--with-vhci requested, but no driver - continuing in SIMULATION.")

    # [4] sender
    log("Step 4: starting agent_sender MYSELF...")
    sender_cmd = [sender_bin, "--adb", f"{adb_host}:{adb_port_eff}",
                  "--listen", f"0.0.0.0:{args.sender_port}"]
    if use_fake_adb:
        sender_cmd.append("--simulate-adb")
    # sender --auto тільки для реального телефону (з fake він не потрібен).
    # Передаємо вже знайдений IP:порт як --phone-ip/--adb-port, щоб sender одразу
    # підключився і НЕ перепитував/перескановував (особливо важливо для динамічного
    # порту Бездротового налагодження).
    if not use_fake_adb:
        sender_cmd.append("--auto")
        sender_cmd += ["--phone-ip", adb_host, "--adb-port", str(adb_port_eff)]
        if args.pair_code:
            sender_cmd += ["--pair-code", args.pair_code]
    sender = ProcMon("SENDER", sender_cmd)
    if not sender.start():
        return 1
    time.sleep(1.0)
    if not sender.alive():
        log("WARNING: sender exited immediately. Maybe the port is busy or adb is unavailable.")
        log("Trying to continue - the receiver will show the connection error.")

    # [5] receiver (він САМ зробить adb devices; scrcpy запускаємо тут щоб не дублювати)
    log("Step 5: starting agent_receiver MYSELF (--auto, but I will start scrcpy myself centrally)...")
    receiver_cmd = [receiver_bin, "--server", f"127.0.0.1:{args.sender_port}", "--auto", "--no-scrcpy"]
    # handshake-симуляція ТІЛЬКИ для демо; з реальним телефоном handshake прийде з мережі
    if use_fake_adb:
        receiver_cmd.append("--simulate")
    if use_vhci:
        receiver_cmd.append("--vhci")
    if jitter_ms != 30:
        # Старі бінарники невідомий прапорець мовчки ігнорують — безпечно
        receiver_cmd += ["--jitter-ms", str(jitter_ms)]
    receiver = ProcMon("RECEIVER", receiver_cmd)
    if not receiver.start():
        sender.stop()
        return 1

    # [6] очікування + перевірка
    log("Step 6: waiting 3s and checking adb devices MYSELF...")
    for i in range(3):
        time.sleep(1)
        if not sender.alive():
            log("WARNING: sender stopped.")
        if not receiver.alive():
            log("WARNING: receiver stopped.")
    if has_adb and not args.dry_run:
        print_adb_devices()

    # [7] scrcpy — для Wi-Fi пристрою ОБОВ'ЯЗКОВО '-s IP:port', а не --select-usb
    # (--select-usb бачить тільки USB і давав чорний екран / "no device").
    scrcpy_cmd = build_scrcpy_cmd(args, quality_extra, adb_host, adb_port_eff, use_fake_adb)
    scrcpy_proc = None
    if not args.no_scrcpy:
        if not has_scrcpy:
            if os.name == "nt":
                log("Step 7: no scrcpy - skipping autostart. Install: winget install Genymobile.scrcpy")
            else:
                log("Step 7: no scrcpy - skipping autostart. "
                    f"Install: {_manual_install_cmd('scrcpy')}")
        else:
            log(f"Step 7: starting scrcpy MYSELF: {' '.join(scrcpy_cmd)} ...")
            try:
                scrcpy_proc = subprocess.Popen(scrcpy_cmd)
                log(f"scrcpy started (pid={scrcpy_proc.pid}).")
            except FileNotFoundError:
                log("Failed to start scrcpy.")
    else:
        log("Step 7: --no-scrcpy - not starting scrcpy.")

    log("")
    log("===== EVERYTHING STARTED AUTOMATICALLY. No input needed. Ctrl+C to stop. =====")
    log(f"Sender: agent_sender (port {args.sender_port}) | Receiver: agent_receiver --auto | scrcpy: {'on' if scrcpy_proc else 'off'}")

    # [8] моніторинг до Ctrl+C
    try:
        while True:
            time.sleep(1)
            if not sender.alive() and not receiver.alive():
                log("Both processes stopped - exiting.")
                break
    except KeyboardInterrupt:
        log("")
        log("Ctrl+C - stopping everything MYSELF...")
    finally:
        sender.stop()
        receiver.stop()
        if scrcpy_proc and scrcpy_proc.poll() is None:
            try:
                scrcpy_proc.terminate()
            except Exception:
                pass
        # фінальний adb devices щоб показати стан
        if has_adb:
            try:
                print_adb_devices()
            except Exception:
                pass
        log("Stopped. Goodbye!")
    return 0


def _setup_console():
    """Windows-консоль часто в cp866/cp1251 — вмикаємо UTF-8, щоб українська не ламалась."""
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        if os.name == "nt" and sys.stdout.isatty():
            os.system("chcp 65001 >nul 2>&1")
    except Exception:
        pass


def _plain_scrcpy_with_window(args, adb_host, adb_port_eff, use_fake_adb, has_scrcpy,
                              cli_quality, pick_window=None):
    """scrcpy для вибраного телефону; якщо його вибрали у вікні програми, то після
    закриття scrcpy вікно відкривається знову. Закрили вікно без вибору — кінець.

    pick_window() -> (ip, port, ok) | None — для тестів (за замовчуванням вікно програми).
    """
    if pick_window is None:
        scan_ports = ([p for p in parse_scan_ports(args.scan_ports, args.adb_port)
                       if p != args.adb_port] if getattr(args, "scan_ports", "") else [])

        def pick_window():
            return gui_pick_and_connect(args.adb_port, args.mdns_timeout, args.scan_timeout,
                                        None, scan_ports=scan_ports)
    while True:
        session = {}
        rc = _run_plain_scrcpy(args, adb_host, adb_port_eff, use_fake_adb, has_scrcpy,
                               session=session)
        if not (settings.PICKED_IN_WINDOW and session.get("closed")):
            return rc
        log("scrcpy closed - opening the app window again (close it to finish).")
        settings.PICKED_IN_WINDOW = False
        try:
            picked = pick_window()
        except Exception as e:
            log(f"Window did not open ({e}) - finishing.")
            return rc
        if not picked or not picked[2]:
            log("App window closed - finishing.")
            return 0
        adb_host, adb_port_eff, use_fake_adb = picked[0], picked[1], False
        if settings.UI_QUALITY and cli_quality == "auto":
            args.quality = settings.UI_QUALITY


def _run_plain_scrcpy(args, adb_host, adb_port_eff, use_fake_adb, has_scrcpy, session=None):
    """Звичайний сценарій: телефон уже підключено по Wi-Fi -> scrcpy з автоперепідключенням.

    session['closed'] = True, якщо scrcpy відпрацював і закрився сам (не Ctrl+C).
    """
    session = session if session is not None else {}
    if args.dry_run:
        # У dry-run телефон не підключали — показуємо команду для вказаного/умовного IP
        host = adb_host if not use_fake_adb else (args.phone_ip or "<phone-ip>")
        port = adb_port_eff if not use_fake_adb else "<port>"
        quality_extra = quality_args_for(args.quality if args.quality != "auto" else "high")[0]
        log_cmd(build_scrcpy_cmd(args, quality_extra, host, port, False))
        log("DRY-RUN done.")
        return 0
    if use_fake_adb:
        log("No phone connected. Options:")
        log("  - enable Wireless debugging on the phone (Android 11+) and run again;")
        log("  - or pass the IP: --phone-ip <IP from Settings -> About phone -> Status>;")
        log("  - experimental virtual USB demo without a phone: --mode demo")
        return 2
    quality_extra, _jitter = decide_quality(args, adb_host, use_fake_adb)
    cmd = build_scrcpy_cmd(args, quality_extra, adb_host, adb_port_eff, use_fake_adb)
    if args.no_scrcpy:
        log(f"Phone connected: {adb_host}:{adb_port_eff}. --no-scrcpy - not starting scrcpy.")
        return 0
    if not has_scrcpy:
        hint = ("winget install Genymobile.scrcpy" if os.name == "nt"
                else _manual_install_cmd("scrcpy"))
        log(f"Phone connected: {adb_host}:{adb_port_eff}, but scrcpy is missing. Install: {hint}")
        return 1
    log(f"Starting scrcpy for {adb_host}:{adb_port_eff} "
        "(reconnects automatically if Wi-Fi drops; close the window to finish).")
    try:
        rc = run_scrcpy_supervised(cmd, ip=adb_host, port=adb_port_eff)
    except KeyboardInterrupt:
        log("Ctrl+C - stopping.")
        return 0
    session["closed"] = True
    return 0 if rc in (0, 2) else rc
