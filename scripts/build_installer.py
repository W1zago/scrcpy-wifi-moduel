#!/usr/bin/env python3
"""build_installer.py — зібрати інсталятор для Windows (setup.exe) або Linux (.run).

Використовується і в GitHub Actions, і вручну:
    python scripts/build_installer.py --platform win   --out dist/scrcpy-wifi-module-win64-setup.exe
    python scripts/build_installer.py --platform linux --out dist/scrcpy-wifi-module-linux-installer.run

Набір файлів той самий, що й в архівах релізу (scripts/package_release.py).
Windows: файли кладуться в тимчасову папку і компілюються Inno Setup 6
(installer/windows/scrcpy-wifi-module.iss); потрібен ISCC.exe.
Linux: installer/linux/installer_header.sh + дописаний у кінець tar.gz.
"""
import argparse
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from package_release import ROOT, collect, tar_filter  # noqa: E402

ISS = ROOT / "installer" / "windows" / "scrcpy-wifi-module.iss"
RUN_HEADER = ROOT / "installer" / "linux" / "installer_header.sh"


def version():
    return (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def find_iscc():
    found = shutil.which("ISCC") or shutil.which("iscc")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        if base:
            p = Path(base) / "Inno Setup 6" / "ISCC.exe"
            if p.is_file():
                return str(p)
    return None


def build_win(out):
    iscc = find_iscc()
    if not iscc:
        print("ISCC.exe (Inno Setup 6) not found: winget install JRSoftware.InnoSetup",
              file=sys.stderr)
        return 1
    files = collect("win")
    with tempfile.TemporaryDirectory(prefix="scrcpy_installer_") as stage:
        for f in files:
            dst = Path(stage) / f.relative_to(ROOT)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
        print(f"Staged {len(files)} files, compiling {ISS.name} ...")
        cmd = [iscc, "/Q",
               f"/DAppVersion={version()}",
               f"/DSourceDir={stage}",
               f"/DOutputDir={out.parent.resolve()}",
               f"/DOutputName={out.stem}",
               str(ISS)]
        rc = subprocess.call(cmd)
    if rc != 0:
        print(f"ISCC failed with code {rc}", file=sys.stderr)
        return rc
    print(f"OK: {out} ({out.stat().st_size // 1024} KB)")
    return 0


def build_linux(out):
    files = collect("linux")
    top = "scrcpy-wifi-module-linux"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for f in files:
            t.add(f, f"{top}/{f.relative_to(ROOT).as_posix()}", filter=tar_filter)
    header = RUN_HEADER.read_text(encoding="utf-8").replace("\r\n", "\n")
    header = header.replace("@VERSION@", version())
    if not header.endswith("__ARCHIVE_BELOW__\n"):
        print("installer_header.sh must end with the __ARCHIVE_BELOW__ line", file=sys.stderr)
        return 1
    out.write_bytes(header.encode("utf-8") + buf.getvalue())
    os.chmod(out, 0o755)
    print(f"OK: {out} ({out.stat().st_size // 1024} KB, {len(files)} files)")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", choices=["win", "linux"], required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    default = {"win": "dist/scrcpy-wifi-module-win64-setup.exe",
               "linux": "dist/scrcpy-wifi-module-linux-installer.run"}[args.platform]
    out = Path(args.out or default)
    out.parent.mkdir(parents=True, exist_ok=True)
    return build_win(out) if args.platform == "win" else build_linux(out)


if __name__ == "__main__":
    sys.exit(main())
