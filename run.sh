#!/usr/bin/env bash
# Launch subby through uv. PyGObject comes from the system site-packages
# (see the `system-site-packages` line in .venv/pyvenv.cfg created on first run).
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$PATH"

if [[ ! -d .venv ]]; then
    uv venv --system-site-packages
fi
uv pip install -q -e . >/dev/null
exec uv run --no-sync python -m subby "$@"
