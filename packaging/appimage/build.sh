#!/usr/bin/env bash
# Build an experimental Subby AppImage.
#
# A portable GTK4 + libadwaita + PyGObject bundle is inherently fragile — the
# AUR package and the Flatpak are the primary supported routes. This recipe
# bundles the app, its pip deps, and the host's GTK4 stack via linuxdeploy, then
# packs an AppImage. Transcription runs on CPU. Run on a recent Linux x86_64
# host that already has gtk4/libadwaita/python-gobject installed.
set -euo pipefail

APP_ID="io.github.mikkel_mouridsen.Subby"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="${ROOT}/appimage-build"
APPDIR="${WORK}/AppDir"

rm -rf "${WORK}"
mkdir -p "${APPDIR}/usr/bin" "${APPDIR}/usr/lib/python3/site-packages"

echo "==> Installing subby + deps into the AppDir"
python3 -m pip install --no-warn-script-location \
  --target "${APPDIR}/usr/lib/python3/site-packages" "${ROOT}"

# Bundle the host Python interpreter.
cp "$(command -v python3)" "${APPDIR}/usr/bin/python3"

echo "==> Installing desktop integration files"
install -Dm644 "${ROOT}/data/icons/${APP_ID}.svg" \
  "${APPDIR}/usr/share/icons/hicolor/scalable/apps/${APP_ID}.svg"
install -Dm644 "${ROOT}/data/${APP_ID}.desktop" \
  "${APPDIR}/usr/share/applications/${APP_ID}.desktop"
install -Dm644 "${ROOT}/data/${APP_ID}.metainfo.xml" \
  "${APPDIR}/usr/share/metainfo/${APP_ID}.metainfo.xml"
install -Dm644 "${ROOT}/data/icons/${APP_ID}.svg" "${APPDIR}/${APP_ID}.svg"
install -m755 "${ROOT}/packaging/appimage/AppRun" "${APPDIR}/AppRun"

echo "==> Fetching tooling"
cd "${WORK}"
get() { [ -f "$1" ] || curl -fsSL "$2" -o "$1"; chmod +x "$1"; }
get linuxdeploy.AppImage \
  "https://github.com/linuxdeploy/linuxdeploy/releases/download/continuous/linuxdeploy-x86_64.AppImage"
get linuxdeploy-plugin-gtk.sh \
  "https://raw.githubusercontent.com/linuxdeploy/linuxdeploy-plugin-gtk/master/linuxdeploy-plugin-gtk.sh"

echo "==> Bundling GTK runtime + packing AppImage"
export DEPLOY_GTK_VERSION=4
./linuxdeploy.AppImage \
  --appdir "${APPDIR}" \
  --plugin gtk \
  --custom-apprun "${APPDIR}/AppRun" \
  --desktop-file "${APPDIR}/usr/share/applications/${APP_ID}.desktop" \
  --icon-file "${APPDIR}/${APP_ID}.svg" \
  --output appimage

echo "==> Done. AppImage(s) in ${WORK}:"
ls -1 "${WORK}"/*.AppImage
