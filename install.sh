#!/usr/bin/env bash
# Install subby as a user-level app: a dedicated uv venv (with access to the
# system PyGObject/GTK4 bindings), a launcher on PATH, a desktop entry, the app
# icon and AppStream metadata. No root required. Re-running is safe (idempotent).
set -euo pipefail

APP_ID="io.github.mikkel_mouridsen.Subby"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="$HOME/.local/share/subby"
VENV="$INSTALL_DIR/.venv"
BIN_DIR="$HOME/.local/bin"
DATA="$HOME/.local/share"
APP_DIR="$DATA/applications"
ICON_DIR="$DATA/icons/hicolor/scalable/apps"
METAINFO_DIR="$DATA/metainfo"
DESKTOP="$APP_DIR/$APP_ID.desktop"

export PATH="$HOME/.local/bin:$PATH"

command -v uv >/dev/null || { echo "error: 'uv' not found on PATH" >&2; exit 1; }

echo "==> Creating venv (system-site-packages, for GTK4/libadwaita)"
mkdir -p "$INSTALL_DIR" "$BIN_DIR" "$APP_DIR" "$ICON_DIR" "$METAINFO_DIR"
uv venv --allow-existing --system-site-packages "$VENV"

echo "==> Installing subby into $VENV"
uv pip install --python "$VENV/bin/python" "$REPO_DIR"

echo "==> Linking launcher: $BIN_DIR/subby"
ln -sf "$VENV/bin/subby" "$BIN_DIR/subby"

echo "==> Installing icon + AppStream metadata"
install -m644 "$REPO_DIR/data/icons/$APP_ID.svg" "$ICON_DIR/$APP_ID.svg"
install -m644 "$REPO_DIR/data/$APP_ID.metainfo.xml" "$METAINFO_DIR/$APP_ID.metainfo.xml"

echo "==> Writing desktop entry: $DESKTOP"
# Exec uses the venv's absolute path: graphical sessions (esp. Wayland) often
# do not have ~/.local/bin on PATH, so a bare "Exec=subby" would not launch.
sed "s|^Exec=subby$|Exec=$VENV/bin/subby|" \
    "$REPO_DIR/data/$APP_ID.desktop" > "$DESKTOP"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APP_DIR" || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t "$DATA/icons/hicolor" 2>/dev/null || true
fi

echo
echo "Done. Run 'subby' from a terminal, or launch 'Subby' from your app menu."
echo "(If the menu entry or icon is missing, log out/in so the desktop database"
echo " and icon cache refresh.)"
