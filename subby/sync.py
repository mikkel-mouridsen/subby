from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path


class FfsubsyncMissing(RuntimeError):
    pass


class FfmpegMissing(RuntimeError):
    """ffsubsync itself is present but the ffmpeg binary it needs is not."""


def _bundled_module() -> bool:
    """True when ffsubsync is importable from this venv."""
    return importlib.util.find_spec("ffsubsync") is not None


def _venv_binary() -> str | None:
    """The `ffsubsync` console script shipped next to sys.executable.

    `uv pip install ffsubsync` generates this script in the venv's bin dir.
    It is the canonical way to invoke ffsubsync's CLI — the package itself
    has no `__main__.py`, so `python -m ffsubsync` does not work.
    """
    bindir = Path(sys.executable).parent
    candidate = bindir / ("ffsubsync.exe" if os.name == "nt" else "ffsubsync")
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return None


def _path_binary() -> str | None:
    for name in ("ffsubsync", "ffs", "subsync"):
        path = shutil.which(name)
        if path:
            return path
    return None


def _ffsubsync_command() -> list[str] | None:
    """Pick the best way to invoke ffsubsync.

    Prefers the venv-bundled console script (so a fresh `./run.sh` always
    works); falls back to PATH for setups where the user installed it
    system-wide. If only the Python package is importable, runs it via
    `python -c` since ffsubsync has no `__main__.py`.
    """
    bundled = _venv_binary()
    if bundled:
        return [bundled]
    on_path = _path_binary()
    if on_path:
        return [on_path]
    if _bundled_module():
        return [
            sys.executable,
            "-c",
            "import sys; from ffsubsync import main; sys.exit(main())",
        ]
    return None


def is_available() -> bool:
    return _ffsubsync_command() is not None


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def status_message() -> str:
    """Short message describing whether sync is usable, for the UI."""
    cmd = _ffsubsync_command()
    if cmd is None:
        return "ffsubsync not available."
    if not ffmpeg_available():
        return "ffsubsync ready, but ffmpeg is missing (install via your package manager)."
    return "Ready."


def sync_subtitle(video: Path, subtitle: Path, *, output: Path | None = None) -> Path:
    """Synchronize `subtitle` against `video`. Overwrites `subtitle` in-place
    unless `output` is supplied.

    Returns the path to the synced subtitle. Raises CalledProcessError on
    failure, FfsubsyncMissing if neither bundled nor system-installed,
    FfmpegMissing if ffmpeg is unavailable.
    """
    cmd = _ffsubsync_command()
    if cmd is None:
        raise FfsubsyncMissing(
            "ffsubsync is not installed. Reinstall the app with "
            "`uv pip install -e .` to pull it in."
        )
    if not ffmpeg_available():
        raise FfmpegMissing(
            "ffmpeg binary not found. Install it via your distro package manager "
            "(e.g. `pacman -S ffmpeg`)."
        )

    target = output or subtitle
    # Preserve the subtitle extension so ffsubsync's output-format detection works
    # (it picks the writer based on the suffix). `.syncing` slotted *before* the
    # extension survives that check.
    tmp = target.parent / f".{target.stem}.syncing{target.suffix}"
    try:
        subprocess.run(
            [*cmd, str(video), "-i", str(subtitle), "-o", str(tmp)],
            check=True,
            capture_output=True,
            text=True,
        )
        tmp.replace(target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return target
