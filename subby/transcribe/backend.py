from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Protocol


class TranscriptionError(RuntimeError):
    pass


class TranscriptionCancelled(TranscriptionError):
    """Raised when a transcription is aborted via a should_cancel callback."""


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str


ProgressFn = Callable[[float, str], None]


class Backend(Protocol):
    name: str

    def transcribe(
        self,
        media: Path,
        *,
        language: str = "ja",
        on_progress: ProgressFn | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> Iterable[Segment]: ...
