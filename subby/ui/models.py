"""GObject row wrappers and per-status icon/label tables for the list views."""

from __future__ import annotations

from gi.repository import GObject

from ..episodes import Match, parse_episode_number
from ..generate import GenerateJob
from ..jimaku import Entry, FileEntry
from ..library import LibraryEntry
from ..subplz import SubPlzJob


# ---------------------------------------------------------------------------
# Row wrappers — Gio.ListStore holds GObjects, so each domain object gets one.
# ---------------------------------------------------------------------------


class EntryItem(GObject.Object):
    def __init__(self, entry: Entry) -> None:
        super().__init__()
        self.entry = entry


class MatchItem(GObject.Object):
    def __init__(self, match: Match) -> None:
        super().__init__()
        self.match = match


class FileItem(GObject.Object):
    def __init__(self, file: FileEntry) -> None:
        super().__init__()
        self.file = file
        self.episode = parse_episode_number(file.name)


class _Reactive(GObject.Object):
    """Base for queue row wrappers.

    Carries a `revision` property that the tab bumps on the main thread whenever
    the wrapped job changes. Cells subscribe to notify::revision and re-render —
    a reliable per-row update signal that, unlike model items-changed, can't be
    coalesced or skipped by the view's diffing.
    """

    revision = GObject.Property(type=int, default=0)

    def bump(self) -> None:
        self.revision += 1


class GenerateJobItem(_Reactive):
    def __init__(self, job: GenerateJob) -> None:
        super().__init__()
        self.job = job


class SubPlzJobItem(_Reactive):
    def __init__(self, job: SubPlzJob) -> None:
        super().__init__()
        self.job = job


class LibraryEntryItem(GObject.Object):
    def __init__(self, entry: LibraryEntry) -> None:
        super().__init__()
        self.entry = entry


# ---------------------------------------------------------------------------
# Status -> (icon-name, css color class) and status -> human label
# ---------------------------------------------------------------------------

STATUS_ICONS: dict[str, tuple[str, str | None]] = {
    "pending": ("content-loading-symbolic", "dim-label"),
    "matched": ("emblem-default-symbolic", "accent"),
    "missing": ("dialog-question-symbolic", "warning"),
    "downloading": ("folder-download-symbolic", "accent"),
    "downloaded": ("emblem-ok-symbolic", "success"),
    "syncing": ("emblem-synchronizing-symbolic", "accent"),
    "synced": ("object-select-symbolic", "success"),
    "failed": ("dialog-error-symbolic", "error"),
}

STATUS_LABELS: dict[str, str] = {
    "pending": "Pending",
    "matched": "Matched",
    "missing": "No subtitle",
    "downloading": "Downloading…",
    "downloaded": "Downloaded",
    "syncing": "Syncing…",
    "synced": "Synced",
    "failed": "Failed",
}

GENERATE_STATUS_ICONS: dict[str, tuple[str, str | None]] = {
    "pending": ("content-loading-symbolic", "dim-label"),
    "preparing": ("folder-download-symbolic", "accent"),
    "transcribing": ("audio-input-microphone-symbolic", "accent"),
    "done": ("emblem-ok-symbolic", "success"),
    "cached": ("document-open-recent-symbolic", "success"),
    "failed": ("dialog-error-symbolic", "error"),
    "cancelled": ("process-stop-symbolic", "warning"),
}

GENERATE_STATUS_LABELS: dict[str, str] = {
    "pending": "Pending",
    "preparing": "Downloading…",
    "transcribing": "Transcribing…",
    "done": "Done",
    "cached": "From cache",
    "failed": "Failed",
    "cancelled": "Cancelled",
}

SUBPLZ_STATUS_ICONS: dict[str, tuple[str, str | None]] = {
    "pending": ("content-loading-symbolic", "dim-label"),
    "running": ("emblem-synchronizing-symbolic", "accent"),
    "done": ("emblem-ok-symbolic", "success"),
    "failed": ("dialog-error-symbolic", "error"),
    "cancelled": ("process-stop-symbolic", "warning"),
}

SUBPLZ_STATUS_LABELS: dict[str, str] = {
    "pending": "Pending",
    "running": "Aligning…",
    "done": "Done",
    "failed": "Failed",
    "cancelled": "Cancelled",
}

SUBPLZ_MODELS: tuple[str, ...] = ("tiny", "small", "medium", "turbo", "large")
