"""Спільне: шляхи, константи, лог, запуск команд, введення з консолі."""
import subprocess
import sys
from pathlib import Path


# tools/scrcpy_wifi/common.py -> корінь репозиторію
ROOT = Path(__file__).resolve().parents[2]


BUILD_DIR = ROOT / "build"


SENDER_NAMES = ["agent_sender.exe", "agent_sender"]


RECEIVER_NAMES = ["agent_receiver.exe", "agent_receiver"]


DEFAULT_SENDER_PORT = 22777


DEFAULT_ADB_PORT = 5555


def log(msg=""):
    # Один write на рядок: у режимі вікна stdout — канал JSON-подій, і print()
    # (текст + перенос окремо) з іншого потоку міг розірвати JSON-рядок навпіл.
    sys.stdout.write(f"[AUTO] {msg}\n")
    sys.stdout.flush()


def log_cmd(cmd):
    if isinstance(cmd, (list, tuple)):
        cmd = " ".join(str(c) for c in cmd)
    log(f"$ {cmd}")


def run(cmd, shell=False, timeout=30, check=False, capture=True):
    """Виконати команду, показати її, повернути (rc, output)."""
    log_cmd(cmd)
    try:
        r = subprocess.run(
            cmd, shell=shell, timeout=timeout,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace",
        )
        out = r.stdout or ""
        if out.strip():
            for line in out.strip().splitlines()[:30]:
                log(f"  | {line}")
            if len(out.strip().splitlines()) > 30:
                log("  | ...")
        return r.returncode, out
    except subprocess.TimeoutExpired:
        log("   | TIMEOUT")
        return 124, ""
    except FileNotFoundError as e:
        log(f"   | NOT FOUND: {e}")
        return 127, ""


def _prompt(text):
    try:
        return input(text).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return ""


def _stdin_interactive():
    try:
        return sys.stdin.isatty()
    except Exception:
        return False


def ask_yes_no(question, default_yes=True):
    """Питання Y/n з підтвердженням. Повертає True тільки при явній згоді.

    Порожній ввід (просто Enter) = default_yes. Будь-яке незрозуміле = Ні
    (безпечно: нічого не встановлюємо без явної згоди).
    Працює тільки в інтерактивному терміналі, інакше повертає False.
    """
    if not _stdin_interactive():
        return False
    suffix = " [Y/n]: " if default_yes else " [y/N]: "
    try:
        # Навмисно НЕ використовуємо _prompt(): він перетворює EOF на "",
        # що невідрізнити від Enter. А при закритому stdin (CI/пайп) ставити
        # нічого не можна — тільки явна згода живої людини.
        ans = input(question + suffix).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    except Exception:
        return False
    if not ans:
        return bool(default_yes)
    if ans in ("y", "yes", "yep", "yeah", "т", "так", "та", "да", "д", "ага", "1", "+"):
        return True
    return False


def _decode_any(b):
    """Декодувати вивід консольної утиліти (OEM-кодування непередбачуване)."""
    if isinstance(b, str):
        return b
    for enc in ("utf-8", "cp866", "cp1251"):
        try:
            return b.decode(enc)
        except Exception:
            continue
    return b.decode("utf-8", errors="replace")


def _split_serial(serial, default_port):
    """'192.168.1.50:37123' -> ('192.168.1.50', 37123)."""
    try:
        host, _, port = serial.partition(":")
        return host, int(port) if port.isdigit() else default_port
    except Exception:
        return serial, default_port


def parse_scan_ports(s, default_port=5555):
    """'5555,37123' -> [5555, 37123]. Сміття ігнорується."""
    ports = []
    for part in str(s or "").replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit():
            p = int(part)
            if 1 <= p <= 65535 and p not in ports:
                ports.append(p)
    try:
        default_port = int(default_port)
    except Exception:
        default_port = DEFAULT_ADB_PORT
    if default_port not in ports:
        ports.insert(0, default_port)
    return ports
