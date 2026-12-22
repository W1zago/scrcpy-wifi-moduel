"""Запуск вікна Electron (CyberDeck): пошук/ремонт бінарника, діагностика."""
import os
import shutil
import subprocess
import tempfile
import webbrowser
from pathlib import Path

from . import settings
from .common import _stdin_interactive, ask_yes_no, log, log_cmd, message_box


def _electron_bin_path(ui_dir):
    """Шлях до бінарника Electron: electron.exe на Windows, electron на Linux/macOS."""
    name = "electron.exe" if os.name == "nt" else "electron"
    return ui_dir / "node_modules" / "electron" / "dist" / name


def _count_electron_processes():
    """Скільки процесів Electron вже запущено (детект дубль-вікна). 0 при невдачі."""
    try:
        if os.name == "nt":
            r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq electron.exe", "/FO", "CSV"],
                               capture_output=True, text=True, timeout=10,
                               encoding="utf-8", errors="replace")
            return max(0, len([l for l in (r.stdout or "").splitlines()
                               if "electron.exe" in l.lower()]))
        if shutil.which("pgrep"):
            r = subprocess.run(["pgrep", "-c", "-f", "[e]lectron"],
                               capture_output=True, text=True, timeout=10,
                               encoding="utf-8", errors="replace")
            return max(0, int((r.stdout or "0").strip() or 0))
    except Exception:
        pass
    return 0


def _display_missing_reason():
    """Людяне пояснення чому вікна не буде (тільки для логів на Linux)."""
    if os.name == "nt":
        return ""
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_CLIENT"):
            return ("no DISPLAY/WAYLAND_DISPLAY (SSH without X-forwarding). "
                    "For the window: ssh -X user@host, or run locally. "
                    "Without window: ./START_CONSOLE.sh or --no-gui.")
        return ("no DISPLAY/WAYLAND_DISPLAY (no graphical session). "
                "Run from a graphical terminal, not from plain TTY/docker without -e DISPLAY. "
                "Without window: ./START_CONSOLE.sh or --no-gui.")
    return ""


def _needs_no_sandbox():
    """Чи треба запускати Electron з --no-sandbox (root на Linux)."""
    if os.name == "nt":
        return False
    try:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    except Exception:
        return False


def _repair_electron_dist(ui_dir):
    """Дотягнути бінарник Electron вручну без npm-хуків.

    Навіщо: Node 24/26 ламає вбудований extract-zip в Electron —
    після install в dist/ лишається тільки locales/, бінарника нема.
    Качаємо офіційний zip з GitHub через stdlib (urllib/zipfile) і
    розпаковуємо самі. Повертає True якщо dist/electron з'явився.
    """
    import json
    import platform
    import urllib.request
    import zipfile
    try:
        edir = Path(ui_dir) / "node_modules" / "electron"
        dist = edir / "dist"
        exe = _electron_bin_path(Path(ui_dir))
        if exe.exists():
            return True
        ver = ""
        try:
            ver = json.loads((edir / "package.json").read_text(encoding="utf-8")).get("version", "")
        except Exception:
            ver = ""
        if not ver:
            try:
                lock = json.loads((Path(ui_dir) / "package-lock.json").read_text(encoding="utf-8"))
                ver = lock.get("packages", {}).get("node_modules/electron", {}).get("version", "")
            except Exception:
                ver = ""
        if not ver:
            ver = "28.3.3"
        mach = platform.machine().lower()
        if mach in ("x86_64", "amd64"):
            arch = "x64"
        elif mach in ("aarch64", "arm64"):
            arch = "arm64"
        else:
            log(f"Unknown architecture for manual Electron repair: {mach}")
            return False
        plat = {"nt": "win32"}.get(os.name, "darwin" if platform.system() == "Darwin" else "linux")
        url = ("https://github.com/electron/electron/releases/download/"
               f"v{ver}/electron-v{ver}-{plat}-{arch}.zip")
        log(f"Fetching the Electron binary manually: {url}")
        fd, tmp = tempfile.mkstemp(prefix="electron-fix-", suffix=".zip")
        os.close(fd)
        try:
            urllib.request.urlretrieve(url, tmp)
        except Exception as e:
            log(f"Failed to download Electron: {e}")
            os.unlink(tmp)
            return False
        try:
            dist.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(tmp, "r") as z:
                z.extractall(str(dist))
        except Exception as e:
            log(f"Failed to unpack Electron: {e}")
            return False
        finally:
            os.unlink(tmp)
        try:
            pt = edir / "path.txt"
            if not pt.exists():
                pt.write_text(exe.name, encoding="utf-8")
        except Exception:
            pass
        try:
            os.chmod(str(exe), 0o755)
        except Exception:
            pass
        if exe.exists():
            log("Manual Electron repair succeeded.")
            return True
        return False
    except Exception as e:
        log(f"Manual Electron repair failed: {e}")
        return False


MB_YESNO, MB_ICONWARNING, MB_ICONQUESTION, IDYES = 0x4, 0x30, 0x20, 6
NODE_URL = "https://nodejs.org/"


def _confirm_ui_install():
    """Чи ставити залежності вікна: питання в терміналі, а без консолі — вікном Windows."""
    if settings.HIDDEN:
        return message_box(
            "Вікну програми потрібні додаткові файли (приблизно 400 МБ).\n"
            "Це робиться один раз і триває 1-3 хвилини.\n\nВстановити зараз?",
            "scrcpy Wi-Fi", MB_YESNO | MB_ICONQUESTION) == IDYES
    return _stdin_interactive() and ask_yes_no(
        "Install CyberDeck UI dependencies now (cd ui && npm install, 1-3 min, one-time)?",
        default_yes=True)


def _report_no_node():
    log("Electron UI skipped: npm not found in PATH "
        f"(install Node.js LTS from {NODE_URL}). Continuing in the console...")
    if settings.HIDDEN and message_box(
            "Для вікна програми потрібен Node.js, а на цьому ПК його не знайдено.\n\n"
            "Встановіть версію LTS і запустіть програму ще раз.\n\n"
            f"Відкрити сторінку завантаження {NODE_URL}?",
            "scrcpy Wi-Fi", MB_YESNO | MB_ICONWARNING) == IDYES:
        try:
            webbrowser.open(NODE_URL)
        except Exception:
            pass


def _install_ui_deps(ui_dir, npm):
    """npm install у ui/ з обхідними шляхами для заблокованого postinstall Electron."""
    electron_exe = _electron_bin_path(ui_dir)
    log("Installing UI dependencies - do not close the window...")
    inst = [npm, "install", "--no-audit", "--no-fund"]
    if os.name == "nt" and str(npm).lower().endswith((".cmd", ".bat")):
        inst = ["cmd", "/c"] + inst
    # Без консолі людина кілька хвилин не бачила б нічого — показуємо npm в окремому вікні
    flags = subprocess.CREATE_NEW_CONSOLE if settings.HIDDEN and os.name == "nt" else 0
    try:
        log_cmd(["npm", "install", "--no-audit", "--no-fund"])
        r = subprocess.run(inst, cwd=str(ui_dir), timeout=900, creationflags=flags)
        # npm 12 блокить postinstall за замовчуванням (allowScripts).
        # approve пробуємо завжди коли бінарника нема (ls до install
        # каже "No packages..." бо node_modules ще нема; на npm 12
        # команда — `npm approve-scripts`, старий alias теж пробуємо).
        if not electron_exe.exists() and (ui_dir / "node_modules" / "electron").exists():
            log("npm: no Electron binary - trying to allow postinstall...")
            for cmd in (["approve-scripts", "electron"],
                        ["install-scripts", "approve", "electron"]):
                _quiet_run(inst[:-3] + cmd, ui_dir, 60)
            log_cmd(["npm", "install", "--no-audit", "--no-fund"])
            r = subprocess.run(inst, cwd=str(ui_dir), timeout=900, creationflags=flags)
            if not electron_exe.exists():
                # Прапорець напряму + ручний install.js
                # (ручний обходить і блок, і битий extract-zip на Node 26).
                _quiet_run(inst + ["--allow-scripts=electron"], ui_dir, 600)
            install_js = ui_dir / "node_modules" / "electron" / "install.js"
            if not electron_exe.exists() and install_js.is_file():
                log("Trying manual node install.js...")
                _quiet_run([shutil.which("node") or "node", str(install_js)], ui_dir, 300)
            # Node 24/26 + Electron: install.js мовчки лишає
            # тільки locales/ — дотягуємо офіційний zip самі.
            if not electron_exe.exists():
                _repair_electron_dist(ui_dir)
        if electron_exe.exists():
            log("UI dependencies installed.")
            return True
        log(f"npm install exited with code {r.returncode}. "
            "If Electron does not start - try manually: cd ui && npm install, "
            "npm 12: npm approve-scripts electron && npm install. "
            "Node 26 breaks Electron unpacking: Node 20 LTS is required "
            "(nvm install 20 && nvm use 20).")
    except Exception as e:
        log(f"npm install failed ({e}) - continuing without CyberDeck.")
    if settings.HIDDEN:
        message_box("Не вдалося встановити файли для вікна програми.\n\n"
                    "Перевірте інтернет і запустіть START.bat debug — там видно причину.",
                    "scrcpy Wi-Fi", MB_ICONWARNING)
    return False


def _quiet_run(cmd, cwd, timeout):
    try:
        subprocess.run(cmd, cwd=str(cwd), timeout=timeout, capture_output=True)
    except Exception:
        pass


def electron_launch_cmd(ui_dir):
    """Команда запуску вікна CyberDeck з --parent-python або None, якщо Electron недоступний.

    Якщо пакетів вікна ще нема — пропонує npm install (у терміналі, а без консолі —
    вікном Windows). Відмовились або не вийшло — None: `npm start` без них лише впаде.
    """
    electron_exe = _electron_bin_path(ui_dir)
    if not electron_exe.exists() and not (ui_dir / "node_modules" / "electron").exists():
        log("Electron UI: ui/node_modules is not installed - CyberDeck cannot start without it.")
        npm = shutil.which("npm.cmd") or shutil.which("npm")
        if not npm:
            _report_no_node()
            return None
        if not _confirm_ui_install():
            log("Electron UI skipped. Once, run manually: cd ui && npm install. "
                "Continuing in the console...")
            return None
        if not _install_ui_deps(ui_dir, npm) and not (ui_dir / "node_modules" / "electron").exists():
            return None
    if electron_exe.exists():
        cmd = [str(electron_exe), str(ui_dir), "--parent-python"]
        # Root на Linux: Chromium відмовляється без --no-sandbox, main.js теж додає
        # прапорець, але передаємо явно для надійності (старий білд main.js).
        if _needs_no_sandbox() and "--no-sandbox" not in cmd:
            cmd = [cmd[0], "--no-sandbox"] + cmd[1:]
    else:
        npm_bin = shutil.which("npm.cmd") or shutil.which("npm") or shutil.which("npx.cmd") or shutil.which("npx")
        if not npm_bin:
            log("Electron UI skipped: npm/npx not found in PATH "
                "(install Node.js LTS from https://nodejs.org). "
                "Continuing in the console...")
            return None
        cmd = [npm_bin, "--prefix", str(ui_dir), "start", "--", "--parent-python"]
        if _needs_no_sandbox():
            # npm start -- <args> прокидаються в electron, chromium їх розбере
            cmd = cmd + ["--no-sandbox"]
        if os.name == "nt" and str(npm_bin).lower().endswith((".cmd", ".bat")):
            # .cmd/.bat не запускаються напряму через CreateProcess —
            # виконуємо через cmd /c, інакше вікно мовчки не стартує.
            cmd = ["cmd", "/c"] + cmd
    return cmd
