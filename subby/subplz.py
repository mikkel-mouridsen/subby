from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

# Audio/video formats SubPlz can read for the audiobook side.
AUDIO_EXTS = {
    ".m4b",
    ".mp3",
    ".m4a",
    ".wav",
    ".flac",
    ".opus",
    ".ogg",
    ".aac",
    ".mkv",
    ".mp4",
    ".webm",
}
# Text/subtitle formats SubPlz pairs against the audio.
TEXT_EXTS = {".epub", ".txt", ".srt", ".vtt", ".ass"}

# ANSI escape sequences (CSI / OSC) so we can strip them from tqdm output.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
# tqdm bars typically end with "  42%|..." or "12/50 [..."
_PCT = re.compile(r"(\d{1,3})\s*%")
_RATIO = re.compile(r"(\d+)\s*/\s*(\d+)")


class SubPlzMissing(RuntimeError):
    """SubPlz binary cannot be located."""


class SubPlzError(RuntimeError):
    """SubPlz exited non-zero or otherwise failed mid-run."""


class InstallError(RuntimeError):
    """`uv tool install` failed."""


# The Python version SubPlz pins to (>=3.10,<3.12), used by `uv tool install`.
SUBPLZ_PY_VERSION = "3.11"
SUBPLZ_GIT_URL = "git+https://github.com/kanjieater/SubPlz.git"


ProgressFn = Callable[[float, str], None]
LogFn = Callable[[str], None]


# ---------------------------------------------------------------------------
# Discovery — mirrors subby/sync.py
# ---------------------------------------------------------------------------


def _venv_binary() -> str | None:
    """The `subplz` console script shipped next to sys.executable."""
    bindir = Path(sys.executable).parent
    candidate = bindir / ("subplz.exe" if os.name == "nt" else "subplz")
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return None


def _path_binary() -> str | None:
    return shutil.which("subplz")


def _bundled_module() -> bool:
    return importlib.util.find_spec("subplz") is not None


def _subplz_command(override_path: str = "") -> list[str] | None:
    """Pick the best way to invoke subplz, honouring an explicit override path."""
    if override_path:
        op = override_path.strip()
        if op:
            p = Path(op).expanduser()
            if p.is_file() and os.access(p, os.X_OK):
                return [str(p)]
            # Allow override to be a shell-style command (e.g. "docker run ...")
            return op.split()

    bundled = _venv_binary()
    if bundled:
        return [bundled]
    on_path = _path_binary()
    if on_path:
        return [on_path]
    if _bundled_module():
        return [sys.executable, "-m", "subplz"]
    return None


def is_available(override_path: str = "") -> bool:
    return _subplz_command(override_path) is not None


def status_message(override_path: str = "") -> str:
    cmd = _subplz_command(override_path)
    if cmd is None:
        if uv_available():
            return "SubPlz not installed. Click Install to fetch it via uv."
        return (
            "SubPlz not installed and `uv` is missing. "
            "Install uv first (https://docs.astral.sh/uv/) or set a path."
        )
    if not shutil.which("ffmpeg"):
        return "SubPlz ready, but ffmpeg is missing (install via your package manager)."
    return "Ready."


def uv_available() -> bool:
    return shutil.which("uv") is not None


def install_via_uv(
    *,
    on_log: LogFn | None = None,
    cancel_event: threading.Event | None = None,
) -> None:
    """Install SubPlz with `uv tool install --python 3.11`.

    Streams combined stdout/stderr to `on_log`. Raises InstallError on
    non-zero exit or when uv is missing.
    """
    uv = shutil.which("uv")
    if uv is None:
        raise InstallError(
            "uv binary not found. Install uv (https://docs.astral.sh/uv/) first."
        )
    argv = [
        uv, "tool", "install",
        "--python", SUBPLZ_PY_VERSION,
        "--force",  # idempotent — replace any half-installed state
        SUBPLZ_GIT_URL,
    ]
    tail: list[str] = []
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        assert proc.stdout is not None
        for raw in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise InstallError("install cancelled")
            line = raw.rstrip("\n")
            if on_log is not None and line:
                on_log(line)
            tail.append(line)
            if len(tail) > 40:
                del tail[: len(tail) - 40]
        rc = proc.wait()
    except FileNotFoundError as exc:
        raise InstallError(f"failed to launch uv: {exc}") from exc
    if rc != 0:
        snippet = "\n".join(tail[-20:]) or f"exit code {rc}"
        raise InstallError(f"uv tool install exited with code {rc}.\n{snippet}")


# ---------------------------------------------------------------------------
# Folder scanning
# ---------------------------------------------------------------------------


def scan_folder(folder: Path) -> tuple[list[Path], list[Path]]:
    """Return (audio_files, text_files) directly inside `folder`.

    Non-recursive on purpose: SubPlz pairs by same-stem within one directory.
    """
    audio: list[Path] = []
    text: list[Path] = []
    if not folder.is_dir():
        return audio, text
    for p in sorted(folder.iterdir()):
        if not p.is_file():
            continue
        suf = p.suffix.lower()
        if suf in AUDIO_EXTS:
            audio.append(p)
        elif suf in TEXT_EXTS:
            text.append(p)
    return audio, text


# ---------------------------------------------------------------------------
# Job + options
# ---------------------------------------------------------------------------


@dataclass
class SubPlzJob:
    folder: Path
    status: str = "pending"  # pending | running | done | failed | cancelled
    progress: float = 0.0
    progress_message: str = ""
    output_paths: list[Path] = field(default_factory=list)
    error: str = ""
    started_at: float = 0.0
    finished_at: float = 0.0

    @property
    def display_name(self) -> str:
        return self.folder.name or str(self.folder)

    @property
    def elapsed(self) -> float:
        if self.started_at == 0.0:
            return 0.0
        end = self.finished_at if self.finished_at else time.time()
        return max(0.0, end - self.started_at)


@dataclass
class SubPlzOptions:
    model: str = "tiny"
    lang_ext: str = "ja"
    overwrite: bool = True
    respect_grouping: bool = True
    extra_args: list[str] = field(default_factory=list)


AVAILABLE_MODELS: tuple[str, ...] = ("tiny", "small", "medium", "turbo", "large")


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def _build_argv(
    base: list[str], folder: Path, opts: SubPlzOptions
) -> list[str]:
    argv = [*base, "sync", "-d", str(folder)]
    if opts.model:
        argv += ["--model", opts.model]
    if opts.lang_ext:
        argv += ["--lang-ext", opts.lang_ext]
    if not opts.overwrite:
        argv.append("--no-overwrite")
    if not opts.respect_grouping:
        argv.append("--no-respect-grouping")
    argv.extend(opts.extra_args)
    return argv


def _parse_progress(line: str) -> tuple[float | None, str]:
    """Best-effort progress extraction from a SubPlz/tqdm line.

    Returns (fraction_or_None, short_message). The fraction is None if the
    line had no numeric progress indicator.
    """
    clean = _ANSI.sub("", line).strip()
    if not clean:
        return None, ""
    frac: float | None = None
    m = _PCT.search(clean)
    if m:
        try:
            frac = max(0.0, min(1.0, int(m.group(1)) / 100.0))
        except ValueError:
            frac = None
    if frac is None:
        m2 = _RATIO.search(clean)
        if m2:
            try:
                num = int(m2.group(1))
                den = int(m2.group(2))
                if den > 0:
                    frac = max(0.0, min(1.0, num / den))
            except ValueError:
                frac = None
    # Keep messages short for the row label.
    short = clean if len(clean) <= 80 else clean[:77] + "…"
    return frac, short


def _snapshot_outputs(folder: Path) -> dict[Path, float]:
    """Record .srt files in folder with their mtimes, so we can later detect
    which were created or updated by SubPlz.
    """
    snap: dict[Path, float] = {}
    try:
        for p in folder.iterdir():
            if p.is_file() and p.suffix.lower() == ".srt":
                try:
                    snap[p] = p.stat().st_mtime
                except OSError:
                    pass
    except OSError:
        pass
    return snap


def _diff_outputs(folder: Path, before: dict[Path, float]) -> list[Path]:
    result: list[Path] = []
    try:
        for p in folder.iterdir():
            if not (p.is_file() and p.suffix.lower() == ".srt"):
                continue
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            prev = before.get(p)
            if prev is None or mtime > prev + 0.001:
                result.append(p)
    except OSError:
        pass
    return sorted(result)


def run_job(
    job: SubPlzJob,
    opts: SubPlzOptions,
    *,
    override_path: str = "",
    on_progress: ProgressFn | None = None,
    on_log: LogFn | None = None,
    cancel_event: threading.Event | None = None,
) -> list[Path]:
    """Run `subplz sync -d <folder>` for one job; stream output.

    Mutates the job in place (status, progress, output_paths, error) and
    returns the list of newly-produced .srt paths. Raises SubPlzMissing or
    SubPlzError on failure.
    """
    cmd = _subplz_command(override_path)
    if cmd is None:
        raise SubPlzMissing(
            "subplz binary not found. Install it (e.g. "
            "`uv pip install git+https://github.com/kanjieater/SubPlz.git`) "
            "or set an explicit path in the Read-Along tab."
        )

    def report(frac: float | None, msg: str) -> None:
        if frac is not None:
            job.progress = frac
        if msg:
            job.progress_message = msg
        if on_progress is not None:
            on_progress(job.progress, job.progress_message)

    argv = _build_argv(cmd, job.folder, opts)
    job.started_at = time.time()
    job.finished_at = 0.0
    job.status = "running"
    job.progress = 0.0
    job.progress_message = "starting"
    if on_progress is not None:
        on_progress(0.0, "starting")

    snapshot = _snapshot_outputs(job.folder)
    tail: list[str] = []  # last few lines for error reporting
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            cwd=str(job.folder),
        )
        assert proc.stdout is not None
        for raw in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                job.status = "cancelled"
                job.finished_at = time.time()
                return []
            line = raw.rstrip("\n")
            if on_log is not None and line:
                on_log(line)
            tail.append(line)
            if len(tail) > 40:
                del tail[: len(tail) - 40]
            frac, msg = _parse_progress(line)
            if frac is not None or msg:
                report(frac, msg)
        rc = proc.wait()
    except FileNotFoundError as exc:
        job.status = "failed"
        job.error = f"binary not found: {exc}"
        raise SubPlzMissing(job.error) from exc
    except OSError as exc:
        job.status = "failed"
        job.error = f"failed to launch subplz: {exc}"
        raise SubPlzError(job.error) from exc
    finally:
        job.finished_at = time.time()

    if rc != 0:
        job.status = "failed"
        snippet = "\n".join(tail[-20:]) or f"exit code {rc}"
        job.error = f"subplz exited with code {rc}.\n{snippet}"
        raise SubPlzError(job.error)

    produced = _diff_outputs(job.folder, snapshot)
    job.output_paths = produced
    job.status = "done"
    job.progress = 1.0
    job.progress_message = "done"
    if on_progress is not None:
        on_progress(1.0, "done")
    return produced
