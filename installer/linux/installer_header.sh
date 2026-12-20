#!/bin/sh
# scrcpy-wifi-module installer for Linux (self-extracting).
# scripts/build_installer.py appends the program archive (tar.gz) after the
# __ARCHIVE_BELOW__ line and fills in the version.
#
#   sh scrcpy-wifi-module-linux-installer.run [--dir DIR] [--yes] [--no-deps] [--uninstall]
#
# Installs for the current user (no sudo) into ~/.local/share/scrcpy-wifi-module,
# so the in-app updater can replace files later. Paired phones and settings
# (build/) are kept when installing over an older version.
set -eu

APP="scrcpy-wifi-module"
VERSION="@VERSION@"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
DEST="$DATA_HOME/$APP"
BIN_DIR="$HOME/.local/bin"
BIN_LINK="$BIN_DIR/scrcpy-wifi"
DESKTOP_FILE="$DATA_HOME/applications/$APP.desktop"
ASSUME_YES=0
NO_DEPS=0
UNINSTALL=0

usage() {
  echo "Usage: sh $(basename "$0") [--dir DIR] [--yes] [--no-deps] [--uninstall]"
  echo "  --dir DIR    install into DIR (default: $DEST)"
  echo "  --yes, -y    no questions (dependency setup runs too, unless --no-deps)"
  echo "  --no-deps    do not run scripts/setup_linux.sh (adb, scrcpy, Node.js...)"
  echo "  --uninstall  remove the program, its command and menu entry"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) [ $# -ge 2 ] || { usage; exit 2; }; DEST="$2"; shift 2 ;;
    --dir=*) DEST="${1#--dir=}"; shift ;;
    --yes|-y) ASSUME_YES=1; shift ;;
    --no-deps) NO_DEPS=1; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1"; usage; exit 2 ;;
  esac
done

ask() {
  # ask "question" -> 0 for yes. Default: yes. Without a terminal: the --yes answer.
  if [ "$ASSUME_YES" -eq 1 ]; then return 0; fi
  if [ ! -t 0 ]; then return 1; fi
  printf '%s [Y/n]: ' "$1"
  read -r answer || answer="n"
  case "$answer" in n|N|no|NO|No) return 1 ;; *) return 0 ;; esac
}

if [ "$UNINSTALL" -eq 1 ]; then
  echo "Removing $APP from $DEST ..."
  if [ -f "$DEST/VERSION" ] && [ -f "$DEST/START.sh" ]; then
    rm -rf "$DEST"
  elif [ -e "$DEST" ]; then
    echo "$DEST does not look like a $APP install, left as is."
  fi
  if [ -L "$BIN_LINK" ] || [ -f "$BIN_LINK" ]; then rm -f "$BIN_LINK"; fi
  rm -f "$DESKTOP_FILE"
  echo "Done."
  exit 0
fi

echo "=== $APP $VERSION installer ==="
for tool in tar gzip awk; do
  command -v "$tool" >/dev/null 2>&1 || { echo "ERROR: '$tool' is required."; exit 1; }
done

ARCHIVE_LINE=$(awk '/^__ARCHIVE_BELOW__$/ { print NR + 1; exit 0 }' "$0")
[ -n "$ARCHIVE_LINE" ] || { echo "ERROR: the installer is damaged (no archive)."; exit 1; }

TMP=$(mktemp -d "${TMPDIR:-/tmp}/$APP.XXXXXX")
trap 'rm -rf "$TMP"' EXIT INT TERM
tail -n +"$ARCHIVE_LINE" "$0" | tar -xzf - -C "$TMP"
SRC="$TMP/$APP-linux"
[ -d "$SRC" ] || { echo "ERROR: unexpected archive layout."; exit 1; }

if [ -f "$DEST/VERSION" ]; then
  echo "Updating $DEST (was $(cat "$DEST/VERSION")) - paired phones and settings are kept."
else
  echo "Installing into $DEST"
fi
mkdir -p "$DEST"
cp -R "$SRC/." "$DEST/"
chmod +x "$DEST"/START*.sh "$DEST"/scripts/*.sh 2>/dev/null || true

# Command: scrcpy-wifi [args] = START.sh [args]
mkdir -p "$BIN_DIR"
cat > "$BIN_LINK" <<EOF
#!/bin/sh
exec "$DEST/START.sh" "\$@"
EOF
chmod +x "$BIN_LINK"

# Menu entry (runs in a terminal: the log and questions are shown there).
mkdir -p "$(dirname "$DESKTOP_FILE")"
cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=scrcpy-wifi-module
Comment=Mirror an Android phone over Wi-Fi with scrcpy
Exec="$DEST/START.sh"
Path=$DEST
Icon=smartphone
Terminal=true
Categories=Utility;
EOF
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$(dirname "$DESKTOP_FILE")" >/dev/null 2>&1 || true

# Uninstaller that works without the .run file (remembers --dir).
cat > "$DEST/uninstall.sh" <<EOF
#!/bin/sh
# Removes $APP: the program folder, the scrcpy-wifi command and the menu entry.
rm -f "$BIN_LINK" "$DESKTOP_FILE"
rm -rf "$DEST"
echo "$APP removed."
EOF
chmod +x "$DEST/uninstall.sh"

echo
echo "Installed $APP $VERSION."
echo "  Start:     scrcpy-wifi   (or the menu entry, or $DEST/START.sh)"
echo "  Uninstall: sh $DEST/uninstall.sh"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "  Note: $BIN_DIR is not in PATH; add it, or run $DEST/START.sh" ;;
esac

if [ "$NO_DEPS" -eq 0 ]; then
  echo
  echo "The program needs python3, adb and scrcpy (Node.js for the window)."
  if ask "Install them now with scripts/setup_linux.sh (uses sudo)?"; then
    bash "$DEST/scripts/setup_linux.sh" || echo "Dependency setup reported a problem; run it again: bash $DEST/scripts/setup_linux.sh"
  else
    echo "Skipped. Later: bash $DEST/scripts/setup_linux.sh"
  fi
fi
exit 0
__ARCHIVE_BELOW__
