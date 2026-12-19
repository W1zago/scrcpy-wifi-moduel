"""Прихований запуск (START_HIDDEN.vbs): без вікна консолі, весь лог — у файл.

Консоль процесу створена прихованою (WScript.Shell.Run ..., 0), тому дочірні
adb/scrcpy теж не показують вікон. Вивід Python і дочірніх процесів іде в
logs/scrcpy-wifi.log (попередній запуск — scrcpy-wifi.prev.log). Питань у
консоль не ставимо (stdin — порожня труба): ніхто не побачить, процес завис би назавжди.
Якщо програма завершилась з помилкою — показуємо вікно з шляхом до логу.

Одна копія за раз: без консолі після кліку кілька секунд нічого не видно, і
повторний клік запускав другу/третю копію — вони разом стартували scrcpy на
той самий телефон, сервери scrcpy конфліктували (Server connection failed),
і кожна копія показувала своє вікно з помилкою. Тепер повторний запуск лише
виводить уже відкрите вікно наперед і тихо виходить.
"""
import os
import sys
import traceback

from .common import ROOT

LOG_DIR = ROOT / "logs"
LOG_FILE = LOG_DIR / "scrcpy-wifi.log"
PREV_LOG_FILE = LOG_DIR / "scrcpy-wifi.prev.log"
MUTEX_NAME = "Local\\scrcpy-wifi-module-autorun"
WINDOW_TITLE = "Virtual USB Cable"  # <title> сторінки ui/renderer/index.html

_mutex_handle = None  # тримаємо до кінця процесу; Windows звільнить сам


def acquire_single_instance(name=MUTEX_NAME):
    """True — ми єдина копія (або не Windows); False — вже запущено іншу."""
    global _mutex_handle
    if os.name != "nt" or (_mutex_handle and name == MUTEX_NAME):
        return True
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, name)
        already = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True  # не змогли перевірити — краще запуститись, ніж мовчки не стартувати
    if not handle:
        return True
    if already:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return False
    _mutex_handle = handle
    return True


def focus_existing_window(title=WINDOW_TITLE):
    """Вивести вже відкрите вікно програми наперед (якщо воно вже з'явилось)."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, title)
        if not hwnd:
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def setup_hidden_logging(log_file=LOG_FILE, prev_log_file=PREV_LOG_FILE):
    """Перенаправити stdout/stderr (і дочірніх процесів теж) у лог, stdin — у NUL."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        if log_file.exists():
            os.replace(log_file, prev_log_file)
    except OSError:
        pass  # лог зайнятий іншим запуском — просто допишемо в нього
    f = open(log_file, "a", encoding="utf-8", errors="replace", buffering=1)
    # dup2 на рівні дескрипторів: дочірні adb/scrcpy успадковують ці хендли
    # і теж пишуть у файл, а не в приховану консоль.
    sys.stdout.flush()
    sys.stderr.flush()
    os.dup2(f.fileno(), 1)
    os.dup2(f.fileno(), 2)
    # stdin — порожня закрита труба, а не NUL: на Windows NUL — символьний
    # пристрій, isatty() для нього True, і програма вирішила б, що є людина.
    r, w = os.pipe()
    os.close(w)
    os.dup2(r, 0)
    os.close(r)
    sys.stdout = f
    sys.stderr = f
    sys.stdin = os.fdopen(0, "r", encoding="utf-8", closefd=False)
    return f


def _message_box(text, title, flags):
    if os.name != "nt":
        return 0
    try:
        import ctypes
        return ctypes.windll.user32.MessageBoxW(None, text, title, flags)
    except Exception:
        return 0


def report_failure(rc, log_file=LOG_FILE, message_box=_message_box):
    """Показати вікно з помилкою і запропонувати відкрити лог."""
    MB_YESNO, MB_ICONWARNING, IDYES = 0x4, 0x30, 6
    text = (f"Програма завершилась з помилкою (код {rc}).\n\n"
            f"Лог: {log_file}\n\n"
            "Відкрити лог зараз?\n\n"
            "Для діагностики запустіть START.bat debug — "
            "там усе видно в консолі.")
    if message_box(text, "scrcpy Wi-Fi", MB_YESNO | MB_ICONWARNING) == IDYES:
        try:
            os.startfile(str(log_file))  # noqa: S606 — тільки Windows
        except Exception:
            pass


def run_hidden(main):
    """Запустити main() у прихованому режимі; повернути код виходу."""
    # До налаштування логу: друга копія не повинна ротувати лог першої
    if not acquire_single_instance():
        focus_existing_window()
        return 0
    setup_hidden_logging()
    try:
        rc = main()
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except BaseException:
        traceback.print_exc()
        rc = 1
    sys.stdout.flush()
    if rc:
        report_failure(rc)
    return rc
