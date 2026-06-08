#!/usr/bin/env bash
# Install subby as a user-level app: a dedicated uv venv (with access to the
# system PyGObject/GTK4 bindings), a launcher on PATH, and a desktop entry.
# No root required. Re-running is safe (idempotent).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="$HOME/.local/share/subby"
VENV="$INSTALL_DIR/.venv"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"
DESKTOP="$APP_DIR/dev.subby.Subby.desktop"

export PATH="$HOME/.local/bin:$PATH"

command -v uv >/dev/null || { echo "error: 'uv' not found on PATH" >&2; exit 1; }

echo "==> Creating venv (system-site-packages, for GTK4/libadwaita)"
mkdir -p "$INSTALL_DIR" "$BIN_DIR" "$APP_DIR"
uv venv --allow-existing --system-site-packages "$VENV"

echo "==> Installing subby into $VENV"
uv pip install --python "$VENV/bin/python" "$REPO_DIR"

echo "==> Linking launcher: $BIN_DIR/subby"
ln -sf "$VENV/bin/subby" "$BIN_DIR/subby"

echo "==> Writing desktop entry: $DESKTOP"
# Exec uses the venv's absolute path: graphical sessions (esp. Wayland) often
# do not have ~/.local/bin on PATH, so a bare "Exec=subby" would not launch.
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Subby
GenericName=Subtitle Downloader
Comment=Download and sync Japanese anime subtitles from Jimaku
Exec=$VENV/bin/subby
Icon=application-x-subrip
Terminal=false
Categories=AudioVideo;
Keywords=subtitle;anime;jimaku;subbing;ffsubsync;whisper;
StartupNotify=true
StartupWMClass=dev.subby.Subby
EOF

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APP_DIR" || true
fi

echo
echo "Done. Run 'subby' from a terminal, or launch 'Subby' from your app menu."
echo "(If the menu entry is missing, log out/in or restart your shell so the"
echo " desktop database refreshes.)"
