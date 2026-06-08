#!/usr/bin/env bash
# Remove the user-level subby install created by install.sh.
set -euo pipefail

INSTALL_DIR="$HOME/.local/share/subby"
LAUNCHER="$HOME/.local/bin/subby"
APP_DIR="$HOME/.local/share/applications"
DESKTOP="$APP_DIR/dev.subby.Subby.desktop"

echo "==> Removing launcher: $LAUNCHER"
rm -f "$LAUNCHER"

echo "==> Removing desktop entry: $DESKTOP"
rm -f "$DESKTOP"

echo "==> Removing venv/install dir: $INSTALL_DIR"
rm -rf "$INSTALL_DIR"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APP_DIR" || true
fi

echo "Done. subby has been uninstalled."
