#!/usr/bin/env bash
# Generate the vendored Python dependency module (python3-deps.yaml) that the
# Flathub offline builder needs. Run this once, and again whenever the runtime
# deps in pyproject.toml change, then commit the result.
#
# Requires flatpak-builder-tools' flatpak-pip-generator on PATH:
#   https://github.com/flatpak/flatpak-builder-tools/tree/master/pip
set -euo pipefail
cd "$(dirname "$0")"

command -v flatpak-pip-generator >/dev/null || {
  echo "error: flatpak-pip-generator not found." >&2
  echo "Get it from https://github.com/flatpak/flatpak-builder-tools" >&2
  exit 1
}

# CUDA wheels are Linux/x86_64 GPU-only and don't belong in the sandbox; the app
# falls back to CPU transcription. setuptools comes from the SDK.
flatpak-pip-generator \
  --output python3-deps \
  --yaml \
  requests \
  ffsubsync \
  py7zr \
  faster-whisper \
  yt-dlp \
  yt-dlp-ejs \
  srt

echo "Wrote python3-deps.yaml — review and commit it."
