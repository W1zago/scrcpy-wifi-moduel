"""Запуск вікна Electron (CyberDeck): пошук/ремонт бінарника, діагностика."""
import os
import shutil
import subprocess
from pathlib import Path

from .common import _stdin_interactive, ask_yes_no, log, log_cmd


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
        url = f"https://github.com/electron/electron/releases/download/v{ver}/electron-v{ver}-linux-{arch}.zip"
        log(f"Fetching the Electron binary manually: {url}")
        tmp = Path("/tmp/electron-fix.zip")
        try:
            urllib.request.urlretrieve(url, str(tmp))
        except Exception as e:
            log(f"Failed to download Electron: {e}")
            return False
        try:
            dist.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(str(tmp), "r") as z:
                z.extractall(str(dist))
        except Exception as e:
            log(f"Failed to unpack Electron: {e}")
            return False
        try:
            pt = edir / "path.txt"
            if not pt.exists():
                pt.write_text("dist/electron", encoding="utf-8")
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


def electron_launch_cmd(ui_dir):
    """Команда запуску вікна CyberDeck з --parent-python або None, якщо Electron недоступний.

    Якщо ui/node_modules нема — в інтерактивному терміналі пропонує npm install
    (з усіма обхідними шляхами для заблокованого postinstall Electron).
    """
    electron_exe = _electron_bin_path(ui_dir)
    if not electron_exe.exists() and not (ui_dir / "node_modules").exists():
        log("Electron UI: no ui/node_modules - CyberDeck cannot start without it.")
        _npm_try = shutil.which("npm.cmd") or shutil.which("npm")
        if _npm_try and _stdin_interactive() and ask_yes_no(
                "Install CyberDeck UI dependencies now (cd ui && npm install, 1-3 min, one-time)?",
                default_yes=True):
            log("Installing UI dependencies - do not close the window...")
            _inst = [_npm_try, "install", "--no-audit", "--no-fund"]
            if os.name == "nt" and str(_npm_try).lower().endswith((".cmd", ".bat")):
                _inst = ["cmd", "/c"] + _inst
            try:
                log_cmd(["npm", "install", "--no-audit", "--no-fund"])
                _ir = subprocess.run(_inst, cwd=str(ui_dir), timeout=600)
                # npm 12 блокить postinstall за замовчуванням (allowScripts).
                # approve пробуємо завжди коли бінарника нема (ls до install
                # каже "No packages..." бо node_modules ще нема; на npm 12
                # команда — `npm approve-scripts`, старий alias теж пробуємо).
                if not electron_exe.exists():
                    try:
                        log("npm: no Electron binary - trying to allow postinstall...")
                        for _cmd in (["approve-scripts", "electron"],
                                     ["install-scripts", "approve", "electron"]):
                            try:
                                subprocess.run([_npm_try] + _cmd,
                                               cwd=str(ui_dir), timeout=60,
                                               capture_output=True)
                            except Exception:
                                pass
                        log_cmd(["npm", "install", "--no-audit", "--no-fund"])
                        _ir = subprocess.run(_inst, cwd=str(ui_dir), timeout=600)
                        if not electron_exe.exists():
                            # Прапорець напряму + ручний install.js
                            # (ручний обходить і блок, і битий extract-zip на Node 26).
                            try:
                                subprocess.run(_inst + ["--allow-scripts=electron"],
                                               cwd=str(ui_dir), timeout=600,
                                               capture_output=True)
                            except Exception:
                                pass
                            _ij = ui_dir / "node_modules" / "electron" / "install.js"
                            if not electron_exe.exists() and _ij.is_file():
                                log("Trying manual node install.js...")
                                try:
                                    subprocess.run([shutil.which("node") or "node", str(_ij)],
                                                   cwd=str(ui_dir), timeout=300)
                                except Exception:
                                    pass
                            # Node 24/26 + Electron: install.js мовчки лишає
                            # тільки locales/ — дотягуємо офіційний zip самі.
                            if not electron_exe.exists():
                                try:
                                    _repair_electron_dist(ui_dir)
                                    electron_exe = _electron_bin_path(ui_dir)
                                except Exception:
                                    pass
                    except Exception:
                        pass
                if _ir.returncode == 0 and electron_exe.exists():
                    log("UI dependencies installed.")
                else:
                    log(f"npm install exited with code {_ir.returncode}. "
                        "If Electron does not start - try manually: cd ui && npm install, "
                        "npm 12: npm approve-scripts electron && npm install. "
                        "Node 26 breaks Electron unpacking: Node 20 LTS is required "
                        "(nvm install 20 && nvm use 20).")
            except Exception as e:
                log(f"npm install failed ({e}) - continuing without CyberDeck.")
        else:
            log("Once, run manually: cd ui && npm install "
                "(needs Node.js LTS from https://nodejs.org). "
                "Trying to launch via npm for now...")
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
