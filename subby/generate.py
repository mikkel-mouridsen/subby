from __future__ import annotations

import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import youtube
from .transcribe import Backend, TranscriptionCancelled, TranscriptionError
from .transcribe.srt_writer import format_srt

SRT_SUFFIX = ".ja.srt"
# Most Linux/macOS filesystems cap a single name component at 255 bytes. We
# query the real limit per output dir but fall back to this when unavailable.
_DEFAULT_NAME_MAX = 255


@dataclass
class LongFilename:
    """Passed to the `on_long_filename` policy when a name won't fit on disk."""

    proposed_stem: str  # the full (sanitized) title, before truncation
    suffix: str  # e.g. ".ja.srt"
    max_bytes: int  # filesystem limit for the whole name component
    video_id: str | None  # YouTube id when the job is a URL, else None
    kind: str  # "url" | "audio" | "video"


def _name_max_bytes(directory: Path) -> int:
    try:
        n = os.pathconf(directory, "PC_NAME_MAX")
        return int(n) if n and n > 0 else _DEFAULT_NAME_MAX
    except (OSError, ValueError, AttributeError):
        return _DEFAULT_NAME_MAX


def fit_filename(stem: str, suffix: str, max_bytes: int) -> str:
    """Trim `stem` so that `stem + suffix` fits in `max_bytes`, without
    splitting a multi-byte UTF-8 character. Always returns a non-empty stem."""
    budget = max_bytes - len(suffix.encode("utf-8"))
    if budget < 1:
        budget = 1
    encoded = stem.encode("utf-8")
    if len(encoded) <= budget:
        return stem or "audio"
    trimmed = encoded[:budget].decode("utf-8", "ignore").rstrip()
    return trimmed or "audio"


def _build_output_path(output_dir: Path, stem: str, suffix: str, max_bytes: int) -> Path:
    """Return a unique, length-safe path under `output_dir`. Truncates the name
    to fit the filesystem and suffixes with -2, -3, ... to avoid clobbering.

    The dedupe marker is reserved *before* truncation so it can't be trimmed off
    the end (which would make every candidate collapse to the same name)."""
    base = fit_filename(stem, suffix, max_bytes)
    out = output_dir / f"{base}{suffix}"
    if not out.exists():
        return out
    i = 2
    while True:
        marker = f"-{i}"
        trimmed = fit_filename(stem, f"{marker}{suffix}", max_bytes)
        candidate = output_dir / f"{trimmed}{marker}{suffix}"
        if not candidate.exists():
            return candidate
        i += 1

AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".flac", ".opus", ".ogg", ".aac"}
# Re-used from episodes for consistency but inlined to avoid the import cycle.
VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".webm"}


def classify_path(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in AUDIO_EXTS:
        return "audio"
    if suffix in VIDEO_EXTS:
        return "video"
    return "media"


@dataclass
class GenerateJob:
    source: str  # path or URL
    kind: str  # "video" | "audio" | "url"
    status: str = "pending"  # pending | preparing | transcribing | done | failed | cancelled
    progress: float = 0.0
    progress_message: str = ""
    output_path: Path | None = None
    error: str = ""
    title: str | None = None  # set once known (e.g. YouTube title)
    video_id: str | None = None  # YouTube video id, set for url jobs
    started_at: float = 0.0
    finished_at: float = 0.0

    @property
    def display_name(self) -> str:
        if self.title:
            return self.title
        if self.kind == "url":
            return self.source
        return Path(self.source).name

    @property
    def elapsed(self) -> float:
        if self.started_at == 0.0:
            return 0.0
        end = self.finished_at if self.finished_at else time.time()
        return max(0.0, end - self.started_at)


class GenerateError(RuntimeError):
    pass


class GenerateCancelled(GenerateError):
    """Raised when a job is aborted via a cancel callback."""


ProgressFn = Callable[[float, str], None]


def run_job(
    job: GenerateJob,
    backend: Backend,
    output_dir: Path,
    *,
    on_progress: ProgressFn | None = None,
    cookies_browser: str | None = None,
    cookies_file: str | None = None,
    on_long_filename: Callable[[LongFilename], str] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> Path:
    """Execute one job: optionally fetch audio, transcribe, write .srt.

    Mutates the job (status, progress, title, output_path, error) as it goes.
    Returns the produced .srt path. Raises on failure (also reflected on job).
    """

    def report(frac: float, msg: str) -> None:
        job.progress = frac
        job.progress_message = msg
        if on_progress:
            on_progress(frac, msg)

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    job.started_at = time.time()
    job.finished_at = 0.0
    tmpdir_obj: tempfile.TemporaryDirectory | None = None
    try:
        if job.kind == "url":
            job.status = "preparing"
            report(0.0, "downloading audio")
            tmpdir_obj = tempfile.TemporaryDirectory(prefix="subby-yt-")
            try:
                audio, title = youtube.download_audio(
                    job.source,
                    Path(tmpdir_obj.name),
                    on_progress=lambda f, m: report(f * 0.2, m),
                    cookies_browser=cookies_browser,
                    cookies_file=cookies_file,
                )
            except youtube.YoutubeError as exc:
                raise GenerateError(str(exc)) from exc
            job.title = title
            job.video_id = audio.stem  # outtmpl is "%(id)s.<ext>", so stem == id
            stem = youtube.sanitize_filename(title)
        else:
            audio = Path(job.source)
            if not audio.exists():
                raise GenerateError(f"file not found: {audio}")
            stem = audio.stem

        job.status = "transcribing"
        report(0.2 if job.kind == "url" else 0.0, "transcribing")

        if should_cancel and should_cancel():
            raise GenerateCancelled("cancelled")

        try:
            segments = list(
                backend.transcribe(
                    audio,
                    language="ja",
                    on_progress=lambda f, m: report(
                        (0.2 + f * 0.8) if job.kind == "url" else f, m
                    ),
                    should_cancel=should_cancel,
                )
            )
        except TranscriptionCancelled as exc:
            raise GenerateCancelled("cancelled") from exc
        except TranscriptionError as exc:
            raise GenerateError(str(exc)) from exc

        # Decide the base name. If the full title won't fit on this filesystem,
        # let the caller's policy choose (truncate / use the video id / ask).
        # Without a policy we fall back to truncation so a long title can never
        # lose an already-transcribed result.
        max_bytes = _name_max_bytes(output_dir)
        base_stem = stem
        if (
            on_long_filename is not None
            and len(f"{stem}{SRT_SUFFIX}".encode("utf-8")) > max_bytes
        ):
            video_id = audio.stem if job.kind == "url" else None
            chosen = on_long_filename(
                LongFilename(
                    proposed_stem=stem,
                    suffix=SRT_SUFFIX,
                    max_bytes=max_bytes,
                    video_id=video_id,
                    kind=job.kind,
                )
            )
            if chosen and chosen.strip():
                base_stem = chosen.strip()

        out_path = _build_output_path(output_dir, base_stem, SRT_SUFFIX, max_bytes)
        out_path.write_text(format_srt(segments), encoding="utf-8")
        job.output_path = out_path
        job.status = "done"
        job.progress = 1.0
        job.progress_message = "done"
        return out_path
    except GenerateCancelled:
        job.status = "cancelled"
        job.progress_message = "cancelled"
        raise
    except GenerateError as exc:
        job.status = "failed"
        job.error = str(exc)
        raise
    except Exception as exc:  # noqa: BLE001
        job.status = "failed"
        job.error = f"{type(exc).__name__}: {exc}"
        raise GenerateError(str(exc)) from exc
    finally:
        job.finished_at = time.time()
        if tmpdir_obj is not None:
            tmpdir_obj.cleanup()


def default_output_dir() -> Path:
    return Path.home() / "Videos" / "subby-generated"
