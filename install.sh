#!/usr/bin/env bash
# George's Camera — installer. Installs only this app; nothing else.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DATA_HOME/georges-camera"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/256x256/apps"

mkdir -p "$APP_DIR" "$BIN_DIR" "$APPS_DIR" "$ICON_DIR"
install -m 755 "$HERE/georges_camera.py" "$APP_DIR/georges_camera.py"
install -m 644 "$HERE/georges-camera.png" "$ICON_DIR/georges-camera.png"

sed "s|@APP_PATH@|$APP_DIR/georges_camera.py|g" "$HERE/georges-camera.desktop.in" \
  > "$APPS_DIR/io.github.nodejavascript.GeorgesCamera.desktop"
chmod 644 "$APPS_DIR/io.github.nodejavascript.GeorgesCamera.desktop"

ln -sf "$APP_DIR/georges_camera.py" "$BIN_DIR/georges-camera"

update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
gtk-update-icon-cache -q -f -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true

echo
echo "Installed George's Camera."
echo "  App        : $APP_DIR/georges_camera.py"
echo "  Menu entry : George's Camera"
echo "  Command    : georges-camera   (if ~/.local/bin is in your PATH)"
echo
echo "George's Camera needs Python 3 with GTK 4 and ffmpeg to run — see README."
echo "This installer installs George's Camera only; it installs nothing else."
