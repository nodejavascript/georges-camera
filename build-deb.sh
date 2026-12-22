#!/usr/bin/env bash
# Build the George's Camera .deb into dist/.
# Usage: ./build-deb.sh [version]   (default 1.0.0)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
VERSION="${1:-1.0.0}"
APP_PATH="/usr/lib/georges-camera/georges_camera.py"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

install -d "$STAGE/DEBIAN" \
           "$STAGE/usr/bin" \
           "$STAGE/usr/lib/georges-camera" \
           "$STAGE/usr/share/applications" \
           "$STAGE/usr/share/icons/hicolor/256x256/apps" \
           "$STAGE/usr/share/metainfo" \
           "$STAGE/usr/share/doc/georges-camera"

# the app and its command
install -m 755 "$HERE/georges_camera.py" "$STAGE$APP_PATH"
ln -s "$APP_PATH" "$STAGE/usr/bin/georges-camera"

# icon, menu entry, AppStream metadata
install -m 644 "$HERE/georges-camera.png" \
    "$STAGE/usr/share/icons/hicolor/256x256/apps/georges-camera.png"

sed "s|@APP_PATH@|$APP_PATH|g" "$HERE/georges-camera.desktop.in" \
    > "$STAGE/usr/share/applications/io.github.nodejavascript.GeorgesCamera.desktop"
chmod 644 "$STAGE/usr/share/applications/io.github.nodejavascript.GeorgesCamera.desktop"

sed "s|@VERSION@|$VERSION|g" \
    "$HERE/packaging/io.github.nodejavascript.GeorgesCamera.metainfo.xml" \
    > "$STAGE/usr/share/metainfo/io.github.nodejavascript.GeorgesCamera.metainfo.xml"
chmod 644 "$STAGE/usr/share/metainfo/io.github.nodejavascript.GeorgesCamera.metainfo.xml"

# documentation
install -m 644 "$HERE/packaging/copyright" "$STAGE/usr/share/doc/georges-camera/copyright"
sed "s|@VERSION@|$VERSION|g" "$HERE/packaging/changelog" \
    | gzip -9n > "$STAGE/usr/share/doc/georges-camera/changelog.Debian.gz"
chmod 644 "$STAGE/usr/share/doc/georges-camera/changelog.Debian.gz"

# Debian wants every directory 0755, whatever the umask
chmod 755 "$STAGE"
find "$STAGE" -type d -exec chmod 755 {} +

# package control and maintainer scripts
sed "s|@VERSION@|$VERSION|g" "$HERE/packaging/control" > "$STAGE/DEBIAN/control"
chmod 644 "$STAGE/DEBIAN/control"
install -m 755 "$HERE/packaging/postinst" "$STAGE/DEBIAN/postinst"
install -m 755 "$HERE/packaging/postrm" "$STAGE/DEBIAN/postrm"

mkdir -p "$HERE/dist"
OUT="$HERE/dist/georges-camera_${VERSION}_all.deb"
dpkg-deb --root-owner-group --build "$STAGE" "$OUT" >/dev/null
echo "$OUT"
