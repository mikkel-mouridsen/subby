#!/usr/bin/env bash
# Remove the user-level subby install created by install.sh.
set -euo pipefail

APP_ID="io.github.mikkel_mouridsen.Subby"
INSTALL_DIR="$HOME/.local/share/subby"
LAUNCHER="$HOME/.local/bin/subby"
DATA="$HOME/.local/share"
APP_DIR="$DATA/applications"
DESKTOP="$APP_DIR/$APP_ID.desktop"
ICON="$DATA/icons/hicolor/scalable/apps/$APP_ID.svg"
METAINFO="$DATA/metainfo/$APP_ID.metainfo.xml"

echo "==> Removing launcher, desktop entry, icon, metadata"
rm -f "$LAUNCHER" "$DESKTOP" "$ICON" "$METAINFO"
# Clean up the pre-1.0 desktop entry id, if present.
rm -f "$APP_DIR/dev.subby.Subby.desktop"

echo "==> Removing venv/install dir: $INSTALL_DIR"
rm -rf "$INSTALL_DIR"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APP_DIR" || true
fi

echo "Done. subby has been uninstalled."
