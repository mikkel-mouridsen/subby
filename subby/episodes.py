from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".webm"}
SUBTITLE_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sub"}
ARCHIVE_EXTS = {".zip", ".7z"}


class ArchiveError(RuntimeError):
    pass

_SXXEXX_RE = re.compile(r"[Ss](\d{1,2})[._ ]?[Ee](\d{1,3})(?:[._ ]?[Ee](\d{1,3}))?")
_DASH_NUM_RE = re.compile(r"-\s*(\d{1,3})(?:v\d+)?(?:[\s._]|$)")
_E_PREFIX_RE = re.compile(r"(?:^|[\s._\[\]])[Ee][Pp]?\.?[\s_]?(\d{1,3})(?:v\d+)?(?:[\s._\]]|$)")
# Trailing boundary is a lookahead so two adjacent numbers (e.g. "03 07") are
# both found — otherwise the separator is consumed and the second is missed,
# making a genuinely ambiguous name look like it has a single episode number.
_BARE_NUM_RE = re.compile(r"(?:^|[\s._\[\]])(\d{1,3})(?:v\d+)?(?=[\s._\]]|$)")

# Common noise tokens that look like numbers but are not episode numbers.
# Resolutions (480..4320) are noise even bare — nobody numbers an episode 1080.
# Bit-depths (8/10/12/14/16) are only noise when they carry a unit suffix, so a
# bare "12" in "Show - 12" stays a candidate episode number instead of being
# swallowed as if it were "12bit".
_NOISE_TOKENS = re.compile(
    r"\b(?:(?:480|540|720|1080|1440|2160|4320)(?:bit|p|i)?|(?:8|10|12|14|16)(?:bit|p|i))\b",
    re.IGNORECASE,
)


def strip_noise(name: str) -> str:
    """Strip release-tag noise that contains numbers (resolutions, bit-depth, hashes)."""
    out = name
    # Drop bracketed tags: [Group], [hash], [1080p]
    out = re.sub(r"\[[^\]]*\]", " ", out)
    # Drop parenthetical tags
    out = re.sub(r"\([^)]*\)", " ", out)
    # Drop common resolution/bit-depth markers
    out = _NOISE_TOKENS.sub(" ", out)
    # Crunchyroll/release codecs
    out = re.sub(r"\b(?:x264|x265|h264|h265|hevc|aac|flac|opus|dts|av1)\b", " ", out, flags=re.I)
    out = re.sub(r"\b(?:bluray|bdrip|webrip|web-?dl|hdtv|dvdrip)\b", " ", out, flags=re.I)
    return out


def parse_episode_number(filename: str) -> int | None:
    """Extract an episode number from an anime-style filename, best-effort."""
    stem = Path(filename).stem
    cleaned = strip_noise(stem)

    m = _SXXEXX_RE.search(cleaned)
    if m:
        return int(m.group(2))

    m = _DASH_NUM_RE.search(cleaned)
    if m:
        n = int(m.group(1))
        if 0 <= n <= 999:
            return n

    m = _E_PREFIX_RE.search(cleaned)
    if m:
        return int(m.group(1))

    # Last resort: a standalone number with at most one occurrence in the cleaned name.
    numbers = _BARE_NUM_RE.findall(cleaned)
    if len(numbers) == 1:
        return int(numbers[0])
    return None


def parse_season_number(filename: str) -> int | None:
    m = _SXXEXX_RE.search(Path(filename).stem)
    if m:
        return int(m.group(1))
    return None


@dataclass(frozen=True)
class VideoFile:
    path: Path
    episode: int | None

    @property
    def name(self) -> str:
        return self.path.name


def videos_from_paths(paths) -> list[VideoFile]:
    """Build VideoFile entries from an iterable of paths, skipping non-videos."""
    out: list[VideoFile] = []
    seen: set[Path] = set()
    for raw in sorted(paths, key=lambda p: Path(p).name.lower()):
        p = Path(raw)
        if p in seen:
            continue
        seen.add(p)
        if not p.is_file():
            continue
        if p.suffix.lower() not in VIDEO_EXTS:
            continue
        out.append(VideoFile(path=p, episode=parse_episode_number(p.name)))
    return out


def scan_videos(folder: Path) -> list[VideoFile]:
    return videos_from_paths(folder.iterdir())


def guess_show_name(folder: Path) -> str:
    """Guess a search query from the folder name."""
    raw = folder.name
    cleaned = strip_noise(raw)
    # Drop everything starting at the first '- NN' marker.
    cleaned = re.split(r"\s-\s*\d", cleaned, maxsplit=1)[0]
    # Drop trailing season markers like " S01"
    cleaned = re.sub(r"\s+[Ss]\d{1,2}\s*$", "", cleaned)
    cleaned = cleaned.replace(".", " ").replace("_", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or raw


def is_subtitle_file(name: str) -> bool:
    return Path(name).suffix.lower() in SUBTITLE_EXTS


def is_archive_file(name: str) -> bool:
    return Path(name).suffix.lower() in ARCHIVE_EXTS


def subtitle_extension(name: str) -> str:
    return Path(name).suffix.lower()


def archive_extension(name: str) -> str:
    return Path(name).suffix.lower()


@dataclass
class Match:
    video: VideoFile
    sub_name: str | None = None
    sub_url: str | None = None
    sub_ext: str | None = None  # ".srt" or ".ass"
    sub_data: bytes | None = None  # in-memory bytes (e.g. extracted from archive)
    sub_archive: str | None = None  # name of the source archive, if any
    status: str = "pending"  # pending | matched | missing | downloaded | failed | synced

    @property
    def episode(self) -> int | None:
        return self.video.episode


def match_subtitles(
    videos: list[VideoFile],
    files: list,  # list[FileEntry]
    *,
    prefer_ass: bool = False,
) -> list[Match]:
    """Match subtitle files to videos by episode number.

    Each episode picks the best file: subtitles over archives, preferred format,
    most-recently-modified as a tiebreaker.
    """
    by_episode: dict[int, list] = {}
    for f in files:
        if not is_subtitle_file(f.name):
            continue
        ep = parse_episode_number(f.name)
        if ep is None:
            continue
        by_episode.setdefault(ep, []).append(f)

    def score(file_entry, want_ext: str | None) -> tuple:
        ext = subtitle_extension(file_entry.name)
        ext_score = 0
        if want_ext and ext == want_ext:
            ext_score = 2
        elif ext in (".ass", ".srt"):
            ext_score = 1
        # Prefer more recently modified files
        return (ext_score, file_entry.last_modified or "")

    out: list[Match] = []
    for video in videos:
        m = Match(video=video)
        ep = video.episode
        if ep is None or ep not in by_episode:
            m.status = "missing"
            out.append(m)
            continue
        candidates = by_episode[ep]
        want = ".ass" if prefer_ass else ".srt"
        candidates.sort(key=lambda f: score(f, want), reverse=True)
        chosen = candidates[0]
        m.sub_name = chosen.name
        m.sub_url = chosen.url
        m.sub_ext = subtitle_extension(chosen.name)
        m.status = "matched"
        out.append(m)
    return out


def target_subtitle_path(video: Path, sub_ext: str, language_tag: str = "jpn") -> Path:
    """Return the target path for a downloaded subtitle next to the video."""
    return video.with_suffix("").with_name(f"{video.stem}.{language_tag}{sub_ext}")


def _is_junk_member(full_name: str) -> bool:
    """True for archive entries that aren't real content: macOS resource forks
    (`__MACOSX/...`, AppleDouble `._name`) and dotfiles."""
    parts = Path(full_name).parts
    if any(p == "__MACOSX" for p in parts):
        return True
    base = Path(full_name).name
    return base.startswith("._") or base in (".DS_Store",)


def _dedupe_members(
    raw: list[tuple[str, bytes]],
) -> list[tuple[str, bytes]]:
    """Collapse subtitle members extracted from (possibly nested) folders.

    Archives that ship the same track in several folders (e.g. `srt/` and
    `ass/`, or per-season subfolders) would otherwise surface duplicate
    candidates. We key on (basename, content): identical files collapse to one,
    while genuinely different tracks with the same name are both kept so the
    user can still choose between them.
    """
    out: list[tuple[str, bytes]] = []
    seen: set[tuple[str, int]] = set()
    for name, data in raw:
        key = (name, hash(data))
        if key in seen:
            continue
        seen.add(key)
        out.append((name, data))
    return out


def extract_subtitle_members(blob: bytes, archive_name: str) -> list[tuple[str, bytes]]:
    """Return [(basename, bytes), ...] for subtitle files inside the archive.

    Recurses into nested folders (names are flattened to their basename),
    skips macOS resource-fork junk, and dedupes identical members.

    Raises ArchiveError on unsupported formats or corrupt archives.
    """
    ext = archive_extension(archive_name)
    if ext == ".zip":
        raw = _extract_zip(blob)
    elif ext == ".7z":
        raw = _extract_7z(blob)
    else:
        raise ArchiveError(f"Unsupported archive format: {ext or archive_name}")
    return _dedupe_members(raw)


def _extract_zip(blob: bytes) -> list[tuple[str, bytes]]:
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            out: list[tuple[str, bytes]] = []
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if _is_junk_member(info.filename):
                    continue
                if not is_subtitle_file(info.filename):
                    continue
                with zf.open(info) as fh:
                    out.append((Path(info.filename).name, fh.read()))
            return out
    except zipfile.BadZipFile as exc:
        raise ArchiveError(f"corrupted zip archive: {exc}") from exc


def _extract_7z(blob: bytes) -> list[tuple[str, bytes]]:
    try:
        import py7zr
    except ImportError as exc:
        raise ArchiveError(
            "7z archives need the py7zr package; install it with `pip install py7zr`."
        ) from exc
    try:
        with py7zr.SevenZipFile(io.BytesIO(blob)) as zf:
            wanted = [
                name for name in zf.getnames()
                if is_subtitle_file(name)
                and not name.endswith("/")
                and not _is_junk_member(name)
            ]
            if not wanted:
                return []
            zf.reset()
            extracted = zf.read(targets=wanted) or {}
    except py7zr.exceptions.Bad7zFile as exc:  # type: ignore[attr-defined]
        raise ArchiveError(f"corrupted 7z archive: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise ArchiveError(f"failed to read 7z archive: {exc}") from exc
    out: list[tuple[str, bytes]] = []
    for name, bio in extracted.items():
        data = bio.read() if hasattr(bio, "read") else bytes(bio)
        out.append((Path(name).name, data))
    return out


def match_archive_subtitles(
    videos: list[VideoFile],
    members: list[tuple[str, bytes]],
    *,
    prefer_ass: bool = False,
    archive_name: str | None = None,
) -> list[Match]:
    """Match videos against in-memory subtitle members extracted from an archive."""
    by_episode: dict[int, list[tuple[str, bytes]]] = {}
    for name, data in members:
        if not is_subtitle_file(name):
            continue
        ep = parse_episode_number(name)
        if ep is None:
            continue
        by_episode.setdefault(ep, []).append((name, data))

    def score(name: str, want_ext: str) -> tuple[int, str]:
        ext = subtitle_extension(name)
        if ext == want_ext:
            return (2, name)
        if ext in (".ass", ".srt"):
            return (1, name)
        return (0, name)

    out: list[Match] = []
    want = ".ass" if prefer_ass else ".srt"
    for video in videos:
        m = Match(video=video)
        ep = video.episode
        if ep is None or ep not in by_episode:
            m.status = "missing"
            out.append(m)
            continue
        candidates = sorted(by_episode[ep], key=lambda nd: score(nd[0], want), reverse=True)
        name, data = candidates[0]
        m.sub_name = name
        m.sub_url = None
        m.sub_ext = subtitle_extension(name)
        m.sub_data = data
        m.sub_archive = archive_name
        m.status = "matched"
        out.append(m)
    return out
