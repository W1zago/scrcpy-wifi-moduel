"""Запуск scrcpy."""
import shutil
import subprocess
import threading
import time

from .adb import adb_connect_fast
from .common import log, log_cmd
from .history import record_connection
from .mdns import mdns_discover_adb


# scrcpy завершується з кодом 2, коли пристрій відвалився під час роботи
# (0 = користувач закрив вікно, 1 = помилка запуску/параметрів).
SCRCPY_EXIT_DISCONNECTED = 2

# Активні супервізори: IP -> потік (щоб повторний клік не відкривав друге вікно)
_active = {}
_active_lock = threading.Lock()


def _replace_serial(cmd, serial):
    out = list(cmd)
    if "-s" in out:
        i = out.index("-s")
        if i + 1 < len(out):
            out[i + 1] = serial
    return out


def wait_for_device(ip, port, timeout=60.0, stop_event=None, connect=None, discover=None):
    """Чекати поки телефон знову доступний. Повертає робочий порт або 0.

    Порт Бездротового налагодження може змінитись (перезапуск налагодження),
    тому кожну третю спробу дивимось у mDNS, чи не анонсує цей IP новий порт.
    connect/discover — для тестів.
    """
    connect = connect or (lambda i, p: adb_connect_fast(i, p, timeout=3.0))
    discover = discover or (lambda: mdns_discover_adb(timeout=2.0))
    deadline = time.time() + timeout
    attempt = 0
    while time.time() < deadline:
        if stop_event is not None and stop_event.is_set():
            return 0
        attempt += 1
        if connect(ip, port):
            return port
        if attempt % 3 == 0:
            try:
                for d in discover():
                    if d.get("kind") == "connect" and ip in (d.get("ips") or []):
                        new_port = int(d["port"])
                        if new_port != port and connect(ip, new_port):
                            log(f"Phone {ip} came back on a new port {new_port}.")
                            return new_port
            except Exception:
                pass
        delay = min(2.0 + attempt, 5.0)
        if stop_event is not None:
            stop_event.wait(delay)
        else:
            time.sleep(delay)
    return 0


def run_scrcpy_supervised(cmd, ip=None, port=None, on_event=None, max_restarts=5,
                          reconnect_timeout=60.0, stop_event=None, popen=None, waiter=None):
    """Запустити scrcpy і перезапускати його, якщо зв'язок з телефоном обірвався.

    Блокує до кінця сесії. Користувач закрив вікно (код 0) — кінець.
    Обрив (код 2, або помилка після 15+ с роботи) — чекаємо телефон і
    перезапускаємо, до max_restarts разів поспіль (лічильник скидається після
    2 хв стабільної роботи). on_event(kind, info): 'reconnecting'/'reconnected'/'lost'.
    popen/waiter — для тестів. Повертає код виходу scrcpy.
    """
    popen = popen or subprocess.Popen
    notify = on_event or (lambda kind, info: None)
    restarts = 0
    while True:
        log_cmd(cmd)
        t0 = time.time()
        try:
            proc = popen(cmd)
        except FileNotFoundError:
            log("Failed to start scrcpy (not found).")
            return 127
        if waiter is not None:
            rc = waiter(proc)
        else:
            while proc.poll() is None:
                if stop_event is not None and stop_event.wait(0.5):
                    proc.terminate()
                    return 0
                if stop_event is None:
                    time.sleep(0.5)
            rc = proc.returncode
        ran = time.time() - t0
        if stop_event is not None and stop_event.is_set():
            return rc
        if rc == 0:
            log("scrcpy window closed.")
            return 0
        # Після обриву телефон ще кілька секунд може відмовляти (код 1) — це той самий обрив,
        # а не помилка запуску; кількість спроб обмежує max_restarts
        lost = rc == SCRCPY_EXIT_DISCONNECTED or ran > 15 or restarts > 0
        if not lost or not ip:
            log(f"scrcpy exited with code {rc}.")
            return rc
        if ran > 120:
            restarts = 0
        restarts += 1
        if restarts > max_restarts:
            log(f"Connection dropped {max_restarts} times in a row - giving up.")
            notify("lost", {"ip": ip, "port": port})
            return rc
        log(f"Connection to {ip}:{port} lost (scrcpy code {rc}) - reconnecting "
            f"(attempt {restarts}/{max_restarts})...")
        notify("reconnecting", {"ip": ip, "port": port, "attempt": restarts})
        new_port = wait_for_device(ip, port, timeout=reconnect_timeout, stop_event=stop_event)
        if not new_port:
            log(f"Phone {ip} did not come back within {int(reconnect_timeout)}s.")
            notify("lost", {"ip": ip, "port": port})
            return rc
        if new_port != port:
            port = new_port
            cmd = _replace_serial(cmd, f"{ip}:{port}")
            record_connection(ip, port)
        log(f"Phone {ip}:{port} is back - restarting scrcpy.")
        notify("reconnected", {"ip": ip, "port": port})


def launch_scrcpy_for_device(ip, port, extra_args=None, on_event=None, supervise=True):
    """Запустити scrcpy -s IP:port у фоні (картинка одразу після adb connect).

    extra_args: прапорці якості (напр. ['-m','1280','-b','6M']).
    supervise: перезапускати при обриві зв'язку (див. run_scrcpy_supervised).
    Повертає True якщо запуск почато, False якщо scrcpy нема.
    ВАЖЛИВО: саме '-s серійник', а НЕ '--select-usb' (той бачить тільки USB).
    """
    if not shutil.which("scrcpy"):
        log("scrcpy not found in PATH - not opening the video window "
            "(adb connect already done).")
        return False
    serial = f"{ip}:{port}"
    cmd = ["scrcpy", "-s", serial] + list(extra_args or [])
    with _active_lock:
        t = _active.get(ip)
        if t is not None and t.is_alive():
            log(f"scrcpy for {ip} is already running - not opening a second window.")
            return True
        if not supervise:
            try:
                log_cmd(cmd)
                subprocess.Popen(cmd)
                return True
            except Exception as e:
                log(f"Failed to start scrcpy: {e}")
                return False
        t = threading.Thread(target=run_scrcpy_supervised, args=(cmd,),
                             kwargs={"ip": ip, "port": int(port), "on_event": on_event},
                             daemon=True)
        _active[ip] = t
        t.start()
    log(f"scrcpy started for {serial} - the video window should open.")
    return True


def build_scrcpy_cmd(args, quality_extra, adb_host, adb_port_eff, use_fake_adb):
    """Побудувати команду scrcpy з урахуванням TCP-пристрою.

    - Демо/127.0.0.1 без телефону: як було (args.scrcpy_args).
    - Реальний Wi-Fi пристрій: ['scrcpy','-s','IP:port', ...] без --select-usb
      (--select-usb ігнорує TCP-пристрої — через це і не було картинки).
    - Свої --scrcpy-args з -s/--select-*: поважаємо як є.
    """
    base = (getattr(args, "scrcpy_args", "") or "").split()
    extra = list(quality_extra or [])
    if use_fake_adb:
        return ["scrcpy"] + base + extra
    is_default = (getattr(args, "scrcpy_args", "") or "").strip() == "--select-usb"
    if not is_default:
        # Свої --scrcpy-args — поважаємо як є (там вже є -s / --select-*).
        return ["scrcpy"] + base + extra
    host = (adb_host or "").strip()
    # TCP-пристрій: завжди -s (працює і для 5555, і для динамічного порту)
    filtered = [t for t in base if t != "--select-usb"]
    return ["scrcpy", "-s", f"{host}:{adb_port_eff}"] + filtered + extra
