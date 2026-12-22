#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""updater.py — явне оновлення програми з GitHub Releases.

Встановлення — ТІЛЬКИ за явною командою користувача:
    START.bat update            (Windows)
    ./START.sh update           (Linux)
    python tools/auto_run.py --update
    кнопка «Оновити» у вікні програми

Вікно при старті лише перевіряє, чи є новіша версія (один запит до GitHub API),
і нічого не качає без натискання.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"

# TODO: замініть на свій репозиторій, напр. "user/scrcpy-wifi-module"
REPO = os.environ.get("SCRCPY_WIFI_REPO", "W1zago/scrcpy-wifi-moduel")
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"

APK_ASSET = "scrcpy-wifi-tunnel.apk"
TMP_PREFIX = "scrcpy_update_"

ASSET_HINTS = {
    "nt": ("win64.zip", ".zip"),
    "posix": ("linux.tar.gz", ".tar.gz"),
}


def current_version():
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"


def _http_get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "scrcpy-wifi-updater",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def is_dev_checkout():
    """Робоча копія git: оновлювати через git pull, а не перезаписом файлів."""
    return (ROOT / ".git").exists()


def fetch_release_info():
    """Остання версія на GitHub: dict(tag, url, name, size, page, notes) або виняток."""
    data = _http_get_json(API_LATEST)
    tag = (data.get("tag_name") or "").strip().lstrip("v")
    assets = data.get("assets") or []
    hint, ext = ASSET_HINTS.get(os.name, ("win64.zip", ".zip"))
    best = None
    for a in assets:
        name = a.get("name", "")
        if hint in name:
            best = a
            break
    if best is None:
        for a in assets:
            if a.get("name", "").endswith(ext):
                best = a
                break
    if not tag or best is None:
        raise RuntimeError("Release found, but no suitable asset for this OS.")
    apk = next((a for a in assets if a.get("name") == APK_ASSET), None)
    return {"tag": tag, "url": best["browser_download_url"], "name": best["name"],
            "size": int(best.get("size") or 0), "page": data.get("html_url") or "",
            "notes": (data.get("body") or "").strip()[:4000],
            # програма для телефона — той самий реліз, окремий файл
            "apk_url": apk["browser_download_url"] if apk else "",
            "apk_size": int(apk.get("size") or 0) if apk else 0}


def fetch_latest():
    """Повертає (tag, asset_url, asset_name) або кидає виняток з людським текстом."""
    info = fetch_release_info()
    return info["tag"], info["url"], info["name"]


def _ver_tuple(v):
    parts = []
    for p in v.strip().lstrip("v").split("."):
        num = "".join(c for c in p if c.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts + [0] * (3 - len(parts)))


def is_newer(latest, current):
    try:
        return _ver_tuple(latest) > _ver_tuple(current)
    except Exception:
        return latest != current


def download(url, dest, timeout=120, progress=None):
    """progress(done_bytes, total_bytes) — total 0, якщо сервер не дав розмір."""
    req = urllib.request.Request(url, headers={"User-Agent": "scrcpy-wifi-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1024 * 256)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return dest


def _safe_target(staging, rel):
    """Шлях усередині staging; архів з ../ або абсолютними шляхами — відмова."""
    target = (staging / rel).resolve()
    if target != staging.resolve() and staging.resolve() not in target.parents:
        raise RuntimeError(f"Unsafe path in archive: {rel}")
    return target


def _top_level_dir(members):
    """Зняти спільний top-level префікс архіву (scrcpy-wifi-module-win/...)."""
    if not members:
        return ""
    first = members[0].split("/")[0]
    if first and all(m == first or m.startswith(first + "/") for m in members):
        return first + "/"
    return ""


def stage_archive(archive, staging):
    staging = Path(staging)
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
            prefix = _top_level_dir(names)
            for m in names:
                rel = m[len(prefix):] if prefix and m.startswith(prefix) else m
                if not rel or rel.endswith("/"):
                    continue
                target = _safe_target(staging, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(m) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 256)
    elif tarfile.is_tarfile(archive):
        with tarfile.open(archive) as t:
            members = [m for m in t.getmembers() if m.isfile()]
            names = [m.name for m in members]
            prefix = _top_level_dir(names)
            for m in members:
                rel = m.name[len(prefix):] if prefix and m.name.startswith(prefix) else m.name
                target = _safe_target(staging, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                src = t.extractfile(m)
                if src is None:
                    continue
                with src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 256)
    else:
        raise RuntimeError("Unknown archive format.")
    return staging


# Теки програми: у резервну копію йдуть цілком, а файли, яких у новій версії вже нема,
# з них прибираються. Усе інше (build/, logs/, backup_v*) — дані користувача, їх не чіпаємо.
PROGRAM_DIRS = ("tools", "ui", "scripts", "src")

_BAT = r"""@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "STAGING=@STAGING@"
set "BACKUP=@BACKUP@"
set "RC=%SystemRoot%\System32\robocopy.exe"
rem /R /W: without them robocopy retries a locked file a million times
set "OPT=/R:3 /W:2 /NP /NDL /NJH /NJS /LOG+:logs\update.log"
set "SKIP=/XD node_modules __pycache__"
echo [Update] Installing the new version...
if not exist logs mkdir logs
>logs\update.log echo Update to @VERSION@
@WAIT@
if exist "%BACKUP%" rmdir /S /Q "%BACKUP%"
mkdir "%BACKUP%"
"%RC%" . "%BACKUP%" /XF apply_update.bat %OPT%
if errorlevel 8 goto :NOBACKUP
for %%D in (@DIRS@) do if exist "%%D\" (
  "%RC%" "%%D" "%BACKUP%\%%D" /E %SKIP% %OPT%
  if errorlevel 8 goto :NOBACKUP
)
if exist "build\" "%RC%" build "%BACKUP%\build" agent_* /S %OPT%
if errorlevel 8 goto :NOBACKUP
rem VERSION goes last: it must change only when everything else is in place
"%RC%" "%STAGING%" . /E /XF "%STAGING%\VERSION" %OPT%
if errorlevel 8 goto :ROLLBACK
for %%D in (@DIRS@) do if exist "%STAGING%\%%D\" "%RC%" "%STAGING%\%%D" "%%D" /MIR %SKIP% %OPT%
(>VERSION echo @VERSION@) || goto :ROLLBACK
rmdir /S /Q "@CLEANUP@"
echo [Update] Done. Restart START.bat
goto :END

:NOBACKUP
set "WHY=could not back up the old files, nothing was changed"
goto :FAILED

:ROLLBACK
echo [Update] Copying failed, restoring the old version...
set "WHY=some files are in use or not writable, the old version was restored"
"%RC%" "%BACKUP%" . /E %OPT%
if errorlevel 8 set "WHY=and the old version was not fully restored, copy it back from %BACKUP%"
for %%D in (@DIRS@) do if exist "%BACKUP%\%%D\" "%RC%" "%BACKUP%\%%D" "%%D" /MIR %SKIP% %OPT%

:FAILED
rmdir /S /Q "@CLEANUP@"
echo [Update] FAILED: %WHY%.
>>logs\update.log echo FAILED: %WHY%.
start "Update failed" cmd /c "echo Update to @VERSION@ failed: %WHY%.& echo.& echo Details: logs\update.log& echo.& pause"

:END
@RELAUNCH@
(goto) 2>nul & del "%~f0"
"""

_SH = r"""#!/usr/bin/env bash
set -u -o pipefail
cd "$(dirname "$0")" || exit 1
STAGING="@STAGING@"
BACKUP="@BACKUP@"
DIRS="@DIRS@"
mkdir -p logs
echo "Update to @VERSION@" > logs/update.log
@WAIT@
# prune REF: remove program files that REF does not have
prune() {
  local d f
  for d in $DIRS; do
    [ -d "$1/$d" ] && [ -d "$d" ] || continue
    find "$d" \( -name node_modules -o -name __pycache__ \) -prune -o -type f -print0 |
      while IFS= read -r -d '' f; do [ -e "$1/$f" ] || rm -f "$f"; done
  done
}
backup() {
  rm -rf "$BACKUP" && mkdir -p "$BACKUP" || return 1
  find . -maxdepth 1 -type f ! -name apply_update.sh -exec cp -p {} "$BACKUP/" \; || return 1
  local d f
  for d in $DIRS; do
    [ -d "$d" ] || continue
    tar cf - --exclude=node_modules --exclude=__pycache__ "$d" | tar xf - -C "$BACKUP" || return 1
  done
  for f in build/agent_*; do
    [ -f "$f" ] || continue
    mkdir -p "$BACKUP/build" && cp -p "$f" "$BACKUP/build/" || return 1
  done
}
WHY=""
if ! backup 2>>logs/update.log; then
  WHY="could not back up the old files, nothing was changed"
else
  # VERSION goes last: it must change only when everything else is in place
  rm -f "$STAGING/VERSION"
  if cp -r --remove-destination "$STAGING/." ./ 2>>logs/update.log; then
    prune "$STAGING"
    echo '@VERSION@' > VERSION
    chmod +x START.sh START_CONSOLE.sh START_UI.sh 2>/dev/null || true
  else
    WHY="some files could not be written, the old version was restored"
    cp -rp --remove-destination "$BACKUP/." ./ 2>>logs/update.log ||
      WHY="and the old version was not fully restored, copy it back from $BACKUP"
    prune "$BACKUP"
  fi
fi
rm -rf "@CLEANUP@"; rm -f "$0"
if [ -z "$WHY" ]; then
  echo '[Update] Done. Restart ./START.sh'
else
  echo "FAILED: $WHY." >> logs/update.log
  echo "[Update] FAILED: $WHY. Details: logs/update.log"
  command -v notify-send >/dev/null 2>&1 &&
    notify-send "scrcpy Wi-Fi" "Update failed: $WHY. Details: logs/update.log"
fi
@RELAUNCH@
"""


def _fill(template, **values):
    for key, value in values.items():
        template = template.replace(f"@{key}@", value)
    return template


def write_apply_script(staging, new_version, wait_pid=0, relaunch=""):
    """Генерує apply-скрипт, який застосовується ПІСЛЯ виходу Python.

    Скрипт робить повну копію програми в backup_v<стара>/, копіює нові файли, прибирає
    зниклі, і лише тоді міняє VERSION. Не скопіювалось — повертає стару версію і каже про це.

    wait_pid — дочекатися завершення цього процесу (до ~30 с) перед копіюванням;
    relaunch — ім'я лаунчера без розширення (START / START_UI), запустити після.
    """
    staging = Path(staging)
    # prepare_update кладе staging у власну теку mkdtemp(prefix="scrcpy_update_") —
    # прибираємо її цілком, а не лише staging (інакше в %TEMP% лишаються порожні теки)
    cleanup = str(staging.parent if staging.parent.name.startswith(TMP_PREFIX) else staging)
    common = {"STAGING": str(staging), "CLEANUP": cleanup, "VERSION": new_version,
              "BACKUP": f"backup_v{current_version()}", "DIRS": " ".join(PROGRAM_DIRS)}
    if os.name == "nt":
        script = ROOT / "apply_update.bat"
        wait = again = ""
        if wait_pid:
            # Повні шляхи: у PATH може бути find/timeout з Git for Windows
            wait = ("set /a WAITN=0\n"
                    ":WAITPID\n"
                    f'"%SystemRoot%\\System32\\tasklist.exe" /NH /FI "PID eq {int(wait_pid)}" 2>nul'
                    f' | "%SystemRoot%\\System32\\find.exe" " {int(wait_pid)} " >nul\n'
                    "if errorlevel 1 goto :APPLY\n"
                    "set /a WAITN+=1\n"
                    "if %WAITN% GEQ 30 goto :APPLY\n"
                    '"%SystemRoot%\\System32\\PING.EXE" -n 2 127.0.0.1 >nul\n'
                    "goto :WAITPID\n"
                    ":APPLY")
        if relaunch:
            again = f'start "" "%~dp0{relaunch}.bat"'
        text = _fill(_BAT, WAIT=wait, RELAUNCH=again, **common)
        script.write_text(text.replace("\n", "\r\n"), encoding="utf-8", newline="")
    else:
        script = ROOT / "apply_update.sh"
        wait = again = ""
        if wait_pid:
            wait = (f"for _ in $(seq 30); do kill -0 {int(wait_pid)} 2>/dev/null || break; "
                    "sleep 1; done")
        if relaunch:
            again = (f"[ -x ./{relaunch}.sh ] && setsid ./{relaunch}.sh >/dev/null 2>&1 "
                     "< /dev/null &")
        script.write_text(_fill(_SH, WAIT=wait, RELAUNCH=again, **common),
                          encoding="utf-8", newline="")
        script.chmod(0o755)
    return script


def launch_apply(script):
    """Запустити apply-скрипт окремим процесом, що переживе цей Python."""
    if os.name == "nt":
        subprocess.Popen(["cmd", "/c", "start", "/min", "", str(script)],
                         cwd=str(ROOT), shell=False)
    else:
        subprocess.Popen(["bash", str(script)], cwd=str(ROOT),
                         start_new_session=True)


def prepare_update(info, progress=None, wait_pid=0, relaunch=""):
    """Скачати й розпакувати реліз info (з fetch_release_info), записати apply-скрипт.
    Нічого з поточних файлів не змінює. Повертає шлях до скрипта."""
    tmp = Path(tempfile.mkdtemp(prefix=TMP_PREFIX))
    archive = tmp / info["name"]
    staging = tmp / "staging"
    download(info["url"], archive, progress=progress)
    stage_archive(archive, staging)
    if not (staging / "VERSION").exists() and not (staging / "tools").is_dir():
        raise RuntimeError("Downloaded archive does not look like this program.")
    try:
        archive.unlink()
    except OSError:
        pass
    return write_apply_script(staging, info["tag"], wait_pid=wait_pid, relaunch=relaunch)


def run_check():
    cur = current_version()
    try:
        tag, url, name = fetch_latest()
    except Exception as e:
        print(f"[Update] Cannot check: {e}")
        return 1
    if is_newer(tag, cur):
        print(f"[Update] Available: v{tag} (current v{cur}). Asset: {name}")
        print("  Run with --update to download and install.")
    else:
        print(f"[Update] You are up to date (v{cur}).")
    return 0


def run_update(yes=False):
    cur = current_version()
    if is_dev_checkout():
        print("[Update] This folder is a git checkout - update it with: git pull")
        return 0
    try:
        info = fetch_release_info()
    except Exception as e:
        print(f"[Update] Cannot check: {e}")
        return 1
    if not is_newer(info["tag"], cur):
        print(f"[Update] Already up to date (v{cur}).")
        return 0
    print(f"[Update] v{cur} -> v{info['tag']} ({info['name']})")
    if not yes and sys.stdin.isatty():
        ans = input("[Update] Download and install? [Y/n]: ").strip().lower()
        if ans in ("n", "no"):
            print("[Update] Cancelled.")
            return 0
    try:
        print("[Update] Downloading and unpacking...")
        script = prepare_update(info, wait_pid=os.getpid())
    except Exception as e:
        print(f"[Update] FAILED: {e}")
        return 1
    print(f"[Update] Staged. Applying via {script.name} after exit...")
    print("  Your old files are saved in backup_v<old>/")
    launch_apply(script)
    return 0
