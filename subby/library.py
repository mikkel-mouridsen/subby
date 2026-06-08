"""A small persistent index of subtitles produced by the Generate tab.

Each generated `.srt` is recorded here so the user can browse what they've made,
jump back to the source video, re-send it to asbplayer, and — for YouTube — skip
re-transcribing a video they've already done (a cache hit keyed by video id).

The index is a JSON file in the config dir. It stores absolute paths; entries
whose file has since been moved or deleted are flagged as missing rather than
silently dropped, so the user can notice and regenerate.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import CONFIG_DIR

LIBRARY_FILE = CONFIG_DIR / "library.json"

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def parse_srt_name(path: Path, lang: str = "ja") -> tuple[str, str | None]:
    """Infer (title, video_id|None) from a generated subtitle filename.

    Strips the trailing `.srt` and a `.<lang>` language tag (e.g. `.ja`). If what
    remains is an 11-char YouTube id — as produced by the `video_id` long-filename
    mode — it's surfaced as the video id so the entry behaves like a real YouTube
    job (Open-video button, cache-hit reuse)."""
    name = path.name
    stem = name[:-4] if name.lower().endswith(".srt") else path.stem
    if lang and stem.lower().endswith("." + lang.lower()):
        stem = stem[: -(len(lang) + 1)]
    stem = stem or path.stem
    vid = stem if _VIDEO_ID_RE.match(stem) else None
    return stem, vid


@dataclass
class LibraryEntry:
    srt_path: str  # absolute path to the generated .srt
    title: str  # display title (YouTube title or file stem)
    kind: str  # "url" | "audio" | "video"
    created_at: float  # epoch seconds when generated
    url: str | None = None  # source URL for YouTube jobs
    video_id: str | None = None  # YouTube video id, when known

    @property
    def path(self) -> Path:
        return Path(self.srt_path)

    @property
    def exists(self) -> bool:
        return self.path.exists()


class Library:
    """Load/modify/save the subtitle index. Cheap to construct; reloads from disk
    on demand so a freshly-opened tab always shows the latest."""

    def __init__(self, path: Path = LIBRARY_FILE) -> None:
        self._path = path
        self._entries: list[LibraryEntry] = []
        self.reload()

    def reload(self) -> None:
        self._entries = []
        if not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        known = {f for f in LibraryEntry.__dataclass_fields__}
        for raw in data if isinstance(data, list) else []:
            if not isinstance(raw, dict) or "srt_path" not in raw:
                continue
            try:
                self._entries.append(
                    LibraryEntry(**{k: v for k, v in raw.items() if k in known})
                )
            except TypeError:
                continue

    def save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps([asdict(e) for e in self._entries], indent=2),
            encoding="utf-8",
        )

    # -- queries -------------------------------------------------------
    def entries(self) -> list[LibraryEntry]:
        """Newest first."""
        return sorted(self._entries, key=lambda e: e.created_at, reverse=True)

    def has_path(self, path: Path | str) -> bool:
        s = str(path)
        return any(e.srt_path == s for e in self._entries)

    def find_by_video_id(self, video_id: str | None) -> LibraryEntry | None:
        if not video_id:
            return None
        for entry in self._entries:
            if entry.video_id == video_id and entry.exists:
                return entry
        return None

    # -- mutations -----------------------------------------------------
    def add(self, entry: LibraryEntry) -> None:
        """Insert `entry`, replacing any prior record for the same video id or
        the same output path so the index stays deduplicated."""
        def _same(e: LibraryEntry) -> bool:
            if entry.video_id and e.video_id == entry.video_id:
                return True
            return e.srt_path == entry.srt_path

        self._entries = [e for e in self._entries if not _same(e)]
        self._entries.append(entry)
        self.save()

    def add_many(self, entries: list[LibraryEntry]) -> int:
        """Add several entries, deduplicating by path, saving once. Returns the
        number that were genuinely new (not already present by path)."""
        existing = {e.srt_path for e in self._entries}
        added = 0
        for entry in entries:
            if entry.srt_path in existing:
                continue
            self._entries.append(entry)
            existing.add(entry.srt_path)
            added += 1
        if added:
            self.save()
        return added

    def remove(self, entry: LibraryEntry) -> None:
        self._entries = [e for e in self._entries if e.srt_path != entry.srt_path]
        self.save()
