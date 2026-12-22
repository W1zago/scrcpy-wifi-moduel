"""Спільне: шляхи, константи, лог, запуск команд, введення з консолі."""
import os
import re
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


def mask_secrets(text):
    """Посилання спарювання містить ключ тунелю і паролі relay — у консоль і лог без них."""
    return re.sub(r"(scrcpywifi://pair)[^\s'\"]+", r"\1?***", str(text))


def write_private(path, text):
    """Записати файл із секретами: атомарно, на Linux/macOS одразу з правами 0600."""
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        make_private(tmp)  # старий .tmp міг лишитись з іншими правами
        f.write(text)
    os.replace(tmp, path)


def make_private(path):
    """0600 для вже наявного файлу (у Windows права успадковуються від профілю)."""
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def log_cmd(cmd):
    if isinstance(cmd, (list, tuple)):
        cmd = " ".join(str(c) for c in cmd)
    log(f"$ {mask_secrets(cmd)}")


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
                log(f"  | {mask_secrets(line)}")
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


def message_box(text, title, flags):
    """Вікно Windows для запуску без консолі. Повертає код кнопки, 0 — не Windows/невдача."""
    if os.name != "nt":
        return 0
    try:
        import ctypes
        return ctypes.windll.user32.MessageBoxW(None, text, title, flags)
    except Exception:
        return 0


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
