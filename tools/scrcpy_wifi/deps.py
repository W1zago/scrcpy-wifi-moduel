"""Залежності: перевірка, встановлення (winget/apt/pacman), збірка C++ агентів."""
import os
import shutil
import subprocess

from .common import BUILD_DIR, RECEIVER_NAMES, ROOT, SENDER_NAMES, _stdin_interactive, ask_yes_no, log, run
from .electron import _display_missing_reason, _electron_bin_path


def check_vhci():
    """Чи є драйвер vhci (для --vhci)."""
    if os.name != "nt":
        # Linux: VHCI — штатний модуль ядра vhci-hcd, Test Signing не потрібен.
        try:
            import glob as _glob
            if _glob.glob("/dev/vhci*") or _glob.glob("/sys/bus/platform/drivers/vhci_hcd/*"):
                log("VHCI (vhci-hcd) found - virtual USB is possible.")
                return True
            r = subprocess.run(["lsmod"], capture_output=True, text=True, timeout=10,
                               encoding="utf-8", errors="replace")
            if "vhci_hcd" in (r.stdout or ""):
                log("VHCI (vhci_hcd module loaded) - virtual USB is possible.")
                return True
        except Exception:
            pass
        if shutil.which("usbip"):
            log("VHCI: vhci-hcd module not loaded, but the usbip tool exists "
                "(sudo modprobe vhci-hcd for virtual USB).")
        else:
            log("VHCI: no vhci-hcd/usbip - will work via scrcpy over TCP "
                f"(usbip comes with: {_manual_install_cmd('linux-tools-generic')}).")
        return False
    for dev in (r"\\.\vhci", r"\\.\USBIP_VHCI"):
        try:
            import ctypes
            GENERIC = 0x80000000 | 0x40000000
            h = ctypes.windll.kernel32.CreateFileW(
                dev, GENERIC, 0, None, 3, 0, None)
            if h and h != -1 and int(h) != -1:
                ctypes.windll.kernel32.CloseHandle(h)
                log(f"VHCI driver found ({dev}).")
                return True
        except Exception:
            pass
    log("VHCI driver NOT found - will be SIMULATION (no Device Manager).")
    log("For real USB: scripts/setup_windows.ps1  (installs usbip-win2)")
    return False


WINGET_PKGS = (
    ("cmake", "Kitware.CMake"),
    ("adb", "Google.PlatformTools"),
    ("scrcpy", "Genymobile.scrcpy"),
)


# Linux (Debian/Ubuntu): tool -> apt-пакет. adb дає android-tools-adb,
# scrcpy є в universe починаючи з 22.04.
APT_PKGS = (
    ("cmake", "cmake"),
    ("adb", "android-tools-adb"),
    ("scrcpy", "scrcpy"),
)


# Linux (Arch): tool -> pacman-пакет.
PACMAN_PKGS = (
    ("cmake", "cmake"),
    ("adb", "android-tools"),
    ("scrcpy", "scrcpy"),
)


def _linux_pkg_mgr():
    """Менеджер пакетів Linux: 'apt', 'pacman' або None."""
    if shutil.which("apt-get"):
        return "apt"
    if shutil.which("pacman"):
        return "pacman"
    return None


def _manual_install_cmd(*pkgs):
    """Команда ручного встановлення пакетів під поточну ОС (для підказок)."""
    if os.name == "nt":
        return "winget install " + " ".join(pkgs)
    if _linux_pkg_mgr() == "pacman":
        conv = {"android-tools-adb": "android-tools",
                "build-essential": "base-devel",
                "python3-tk": "tk",
                "linux-tools-generic": "usbip",
                "cmake build-essential": "cmake base-devel"}
        pkgs = [conv.get(p, p) for p in pkgs]
        return "sudo pacman -S --needed " + " ".join(pkgs)
    return "sudo apt-get install -y " + " ".join(pkgs)


def _os_pkgs():
    """Таблиця (tool, pkg-id) під поточну ОС і менеджер пакетів."""
    if os.name == "nt":
        return WINGET_PKGS
    return PACMAN_PKGS if _linux_pkg_mgr() == "pacman" else APT_PKGS


def install_linux_deps():
    """Самому доустановити відсутнє (apt на Debian/Ubuntu, pacman на Arch)."""
    mgr = _linux_pkg_mgr()
    table = APT_PKGS if mgr == "apt" else (PACMAN_PKGS if mgr == "pacman" else ())
    if not table:
        log("No apt-get/pacman - install dependencies manually (see README).")
        return False
    missing_pkgs = [pkg for tool, pkg in table if not shutil.which(tool)]
    if not missing_pkgs:
        return False
    if os.geteuid() != 0 and not shutil.which("sudo"):
        log("Need root or sudo - install manually: "
            f"{_manual_install_cmd(*missing_pkgs)}")
        return False
    prefix = [] if os.geteuid() == 0 else ["sudo"]
    if mgr == "apt":
        log(f"Installing MYSELF: apt-get install -y {' '.join(missing_pkgs)} ...")
        rc, _ = run(prefix + ["apt-get", "update"], timeout=300)
        if rc != 0:
            log("apt-get update failed - trying to install as-is below.")
        rc, _ = run(prefix + ["apt-get", "install", "-y"] + missing_pkgs, timeout=600)
    else:
        log(f"Installing MYSELF: pacman -S --needed {' '.join(missing_pkgs)} ...")
        rc, _ = run(prefix + ["pacman", "-S", "--needed", "--noconfirm"] + missing_pkgs,
                     timeout=600)
    return rc == 0


def install_deps():
    """Самому доустановити відсутнє: winget на Windows, apt на Linux."""
    if os.name != "nt":
        return install_linux_deps()
    if not shutil.which("winget"):
        log("winget not found - install dependencies manually (see README).")
        return False
    installed_any = False
    for tool, pkg in WINGET_PKGS:
        if shutil.which(tool):
            continue
        log(f"Installing {tool} MYSELF: winget install {pkg} ... (takes 1-3 min)")
        rc, _ = run(["winget", "install", "--accept-source-agreements", "--accept-package-agreements",
             "-e", "--id", pkg], timeout=600)
        if rc == 0:
            installed_any = True
    # оновити PATH поточної сесії з машинного/користувацького оточення
    log("Refreshing the session PATH...")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + "
                            "[Environment]::GetEnvironmentVariable('Path','User')"],
                           capture_output=True, text=True, timeout=30,
                           encoding="utf-8", errors="replace")
        if r.stdout.strip():
            os.environ["Path"] = r.stdout.strip() + ";" + os.environ.get("Path", "")
    except Exception:
        pass
    return installed_any


def offer_install_missing_deps(missing, auto_yes=False):
    """Запропонувати довстановити відсутнє (winget/apt), спитавши підтвердження.

    missing: список (tool, pkg-id під поточну ОС). auto_yes=True — встановити
    без питань (режим --install-deps / --yes). Повертає True якщо встановлення
    виконано (або спробовано), False якщо відмова/неможливо/неінтерактивно.
    """
    if not missing:
        return False
    names = ", ".join(t for t, _ in missing)
    log(f"Missing: {names}.")
    if os.name != "nt":
        mgr = _linux_pkg_mgr()
        if mgr is None:
            log("Auto-install: apt-get (Debian/Ubuntu) and pacman (Arch) are supported.")
            for tool, pkg in missing:
                log(f"  Manual: install the package with {tool} ({pkg})")
            return False
        manual_word = "apt-get" if mgr == "apt" else "pacman"
        if auto_yes:
            log("Auto-install enabled by flag - installing with no questions...")
            install_linux_deps()
            return True
        if not _stdin_interactive():
            log("Non-interactive mode - skipping auto-install.")
            for tool, pkg in missing:
                log(f"  Manual: {_manual_install_cmd(pkg)}  (or run with --install-deps)")
            return False
        log(f"I can install MYSELF via {manual_word} ({names}, sudo will be needed).")
        if ask_yes_no("Install the missing components automatically?", default_yes=True):
            log("OK, installing...")
            install_linux_deps()
            return True
        log("OK, skipping auto-install. Continuing with what is present.")
        for tool, pkg in missing:
            log(f"  When you have time: {_manual_install_cmd(pkg)}  (or ./START.sh install)")
        return False
    if not shutil.which("winget"):
        log("Auto-install is possible only on Windows with winget.")
        for tool, pkg in missing:
            log(f"  Manual: winget install {pkg}")
        return False
    if auto_yes:
        log("Auto-install enabled by flag - installing with no questions...")
        install_deps()
        return True
    if not _stdin_interactive():
        log("Non-interactive mode - skipping auto-install.")
        for tool, pkg in missing:
            log(f"  Manual: winget install {pkg}  (or run with --install-deps)")
        return False
    log(f"I can install MYSELF via winget ({names}, 1-3 min, may ask for UAC).")
    if ask_yes_no("Install the missing components automatically?", default_yes=True):
        log("OK, installing...")
        install_deps()
        return True
    log("OK, skipping auto-install. Continuing with what is present.")
    for tool, pkg in missing:
        log(f"  When you have time: winget install {pkg}  (or START.bat install)")
    return False


def check_compiler():
    """Чи є чим компілювати C++ (MSVC на Windows, gcc/clang на Linux)."""
    if os.name != "nt":
        for cc in ("gcc", "clang", "cc"):
            if shutil.which(cc):
                log(f"  compiler ({cc}): OK")
                return True
        log("  compiler: MISSING - a C++ compiler is needed for the build.")
        log(f"    {_manual_install_cmd('cmake', 'build-essential')}")
        return False
    if shutil.which("cl") or shutil.which("msbuild"):
        log("  compiler (MSVC): OK")
        return True
    # vswhere — точніший спосіб знайти Visual Studio
    vswhere = (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
               + r"\Microsoft Visual Studio\Installer\vswhere.exe")
    try:
        r = subprocess.run([vswhere, "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                            "-property", "installationPath"],
                           capture_output=True, text=True, timeout=30,
                           encoding="utf-8", errors="replace")
        if r.stdout.strip():
            log(f"  compiler (MSVC): OK ({r.stdout.strip().splitlines()[0]})")
            return True
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    log("  compiler (MSVC): MISSING - only needed for the EXPERIMENTAL virtual USB (--experimental-usb). "
        "Screen mirroring works without it.")
    log("  Install YOURSELF with one command (3-8 GB, 10-30 min, one-time):")
    log("    winget install Microsoft.VisualStudio.2022.BuildTools --override "
        "\"--quiet --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended\"")
    return False


def check_gui():
    """Діагностика вікна Node/Electron (CyberDeck). Без нього — консольний режим."""
    log("  --- window (GUI) ---")
    if os.name != "nt" and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        log(f"  display: none - no window, console only. Reason: {_display_missing_reason()}")
    if os.name != "nt":
        _disp = os.environ.get("DISPLAY", "")
        _way = os.environ.get("WAYLAND_DISPLAY", "")
        _sess = os.environ.get("XDG_SESSION_TYPE", "")
        log(f"  display: DISPLAY={_disp or '-'} WAYLAND_DISPLAY={_way or '-'} XDG_SESSION_TYPE={_sess or '-'}")
        try:
            _is_root = hasattr(os, "geteuid") and os.geteuid() == 0
        except Exception:
            _is_root = False
        if _is_root:
            log("  sandbox: running as ROOT - Electron needs --no-sandbox "
                "(this code already adds it; the old version crashed silently).")
    ui_dir = ROOT / "ui"
    log(f"  ui/package.json: {'OK' if (ui_dir / 'package.json').exists() else 'MISSING (not run from repo root?)'}")
    _exe = _electron_bin_path(ui_dir)
    if _exe.exists():
        log("  electron: OK (CyberDeck window will work)")
    else:
        log("  electron: MISSING - for the CyberDeck window, one-time: cd ui && npm install "
            "(needs Node.js LTS from https://nodejs.org). "
            "Without it the program works in the console.")
        if (ui_dir / "node_modules" / "electron").exists():
            log("  hint: node_modules/electron folder exists but has no binary - "
                "this is a blocked postinstall (npm 11+: 'install scripts blocked'). "
                "Fix: cd ui && npm install-scripts approve electron && npm install")
    _node = shutil.which("node")
    _npm = shutil.which("npm.cmd") or shutil.which("npm")
    log(f"  node: {_node if _node else 'MISSING (https://nodejs.org)'}")
    log(f"  npm: {_npm if _npm else 'MISSING (https://nodejs.org)'}")
    if _node and os.name != "nt":
        try:
            _r = subprocess.run([_node, "--version"], capture_output=True, text=True, timeout=10,
                                encoding="utf-8", errors="replace")
            _ver = (_r.stdout or "").strip()
            log(f"  node version: {_ver or '?'}")
            if _ver.startswith("v"):
                try:
                    _major = int(_ver[1:].split(".")[0])
                    if _major < 18:
                        log("  node: TOO OLD (<18). Electron needs Node 18+. "
                            "apt gives an old node - install LTS from https://nodejs.org "
                            "or via NodeSource (see scripts/setup_linux.sh). "
                            "Otherwise npm install will fail.")
                except Exception:
                    pass
        except Exception:
            pass


def offer_install_compiler(auto_yes=False):
    """Запропонувати встановити компілятор C++ з підтвердженням.

    Windows: MSVC Build Tools (важкий пакет!). Linux: build-essential через apt.
    Повертає True якщо встановлення спробовано, False якщо відмова/неможливо.
    """
    if os.name != "nt":
        if check_compiler():
            return False
        if not shutil.which("apt-get"):
            log("Install the compiler manually (see README).")
            return False
        do_it = bool(auto_yes)
        if not do_it:
            if not _stdin_interactive():
                log("Non-interactive mode - not installing the compiler (run with --install-deps to install with no questions).")
                return False
            do_it = ask_yes_no("Install build-essential now (sudo apt-get, ~200 MB)?", default_yes=True)
        if not do_it:
            log("OK, without a compiler the C++ build is impossible - continuing without it (fallback via scrcpy over TCP).")
            return False
        prefix = [] if os.geteuid() == 0 else ["sudo"]
        if not shutil.which("sudo") and os.geteuid() != 0:
            log("No sudo and not root - install manually: sudo apt-get install -y build-essential")
            return False
        run(prefix + ["apt-get", "install", "-y", "build-essential"], timeout=600)
        if check_compiler():
            log("Compiler appeared - continuing the build.")
            return True
        log("Compiler still not found.")
        return True
    if not shutil.which("winget"):
        log("Compiler auto-install is possible only on Windows with winget.")
        return False
    if check_compiler():
        return False
    log("WARNING: Build Tools is 3-8 GB and 10-30 min, installed ONCE. There will be a UAC prompt.")
    do_it = bool(auto_yes)
    if not do_it:
        if not _stdin_interactive():
            log("Non-interactive mode - not installing the compiler (run with --install-deps to install with no questions).")
            return False
        do_it = ask_yes_no("Install Visual Studio Build Tools with C++ now?", default_yes=False)
    if not do_it:
        log("OK, without a compiler the C++ build is impossible - continuing without it (fallback via scrcpy over TCP if the phone is already on Wi-Fi).")
        return False
    log("Installing Build Tools MYSELF (slow, do not close the window)...")
    run(["winget", "install", "--accept-source-agreements", "--accept-package-agreements",
         "-e", "--id", "Microsoft.VisualStudio.2022.BuildTools", "--override",
         "--quiet --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"],
        timeout=3600)
    if check_compiler():
        log("Compiler appeared - continuing the build.")
        return True
    log("Compiler still not found (a console restart may be needed).")
    return True


def find_binary(names):
    """Шукає зібраний бінарник: build/Release, build/Debug, build/."""
    search_dirs = [BUILD_DIR / "Release", BUILD_DIR / "Debug", BUILD_DIR,
                   ROOT / "build" / "Release"]
    for d in search_dirs:
        for n in names:
            p = d / n
            if p.is_file():
                return str(p)
    # fallback: в PATH
    for n in names:
        w = shutil.which(n.replace(".exe", ""))
        if w:
            return w
    return None


def ensure_built(skip_build, dry_run, auto_yes=False, no_install=False):
    sender = find_binary(SENDER_NAMES)
    receiver = find_binary(RECEIVER_NAMES)
    # Receiver існує тільки на Windows (VHCI-драйвер); на Linux його відсутність —
    # норма, там працюємо через scrcpy по TCP, перезбирати щоразу не треба.
    need_receiver = (os.name == "nt")
    if sender and (receiver or not need_receiver):
        log(f"Binaries found: sender={sender} receiver={receiver}")
        return sender, receiver
    if skip_build:
        log("No binaries and --skip-build: continuing without them (dry-run / adb only).")
        return sender, receiver
    if dry_run:
        log("No binaries (dry-run: skipping the build).")
        return None, None
    log("No binaries - building MYSELF (cmake)...")
    if not shutil.which("cmake"):
        # cmake вже пропонували встановити на кроці 0 (з підтвердженням).
        # Тут повторно не ставимо мовчки — тільки підказка.
        log("ERROR: no 'cmake' (you declined auto-install or it failed).")
        log("Option 1 (automatic): re-run with --install-deps")
        if os.name == "nt":
            log("Option 2 (manual): winget install Kitware.CMake")
            log("Option 3 (all at once): powershell -ExecutionPolicy Bypass -File scripts/setup_windows.ps1")
        else:
            log(f"Option 2 (manual): {_manual_install_cmd('cmake', 'build-essential')}")
            log("Option 3 (all at once): bash scripts/setup_linux.sh")
        return None, None
    if not check_compiler():
        if no_install:
            log("ERROR: cmake is present but there is no C++ compiler - build is impossible.")
            return None, None
        # Важкий пакет — тільки з явної згоди (за замовчуванням default=Ні).
        offer_install_compiler(auto_yes=auto_yes)
        if not check_compiler():
            log("ERROR: cmake is present but there is no C++ compiler - build is impossible.")
            return None, None
    rc, _ = run(["cmake", "-B", "build", "-DCMAKE_BUILD_TYPE=Release"], timeout=180)
    if rc != 0:
        log("ERROR: cmake configure failed.")
        return None, None
    rc, _ = run(["cmake", "--build", "build", "--config", "Release"], timeout=600)
    if rc != 0:
        log("ERROR: build failed.")
        return None, None
    sender = find_binary(SENDER_NAMES)
    receiver = find_binary(RECEIVER_NAMES)
    log(f"Build ready: sender={sender} receiver={receiver}")
    return sender, receiver
