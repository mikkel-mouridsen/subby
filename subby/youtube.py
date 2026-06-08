from __future__ import annotations

import re
from pathlib import Path
from typing import Callable


class YoutubeError(RuntimeError):
    pass


YOUTUBE_URL_RE = re.compile(
    r"^https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?|shorts/|live/|embed/)|youtu\.be/)",
    re.IGNORECASE,
)

GENERIC_URL_RE = re.compile(r"^https?://", re.IGNORECASE)


def looks_like_url(text: str) -> bool:
    return bool(GENERIC_URL_RE.match(text.strip()))


def is_youtube_url(text: str) -> bool:
    return bool(YOUTUBE_URL_RE.match(text.strip()))


def is_playlist_url(text: str) -> bool:
    t = text.lower()
    return ("list=" in t and "watch?" not in t) or "/playlist?" in t


# Matches the path-style id forms: youtu.be/<id>, /shorts/<id>, /live/<id>, /embed/<id>.
_PATH_ID_RE = re.compile(
    r"(?:youtu\.be/|/shorts/|/live/|/embed/)([A-Za-z0-9_-]{11})",
    re.IGNORECASE,
)


def youtube_video_id(text: str) -> str | None:
    """Return the 11-char YouTube video id from a watch/shorts/live/embed/youtu.be
    URL, or None if it can't be determined (e.g. a non-YouTube URL)."""
    from urllib.parse import parse_qs, urlparse

    text = text.strip()
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    vid = parse_qs(parsed.query).get("v", [None])[0]
    if vid and re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
        return vid
    m = _PATH_ID_RE.search(text)
    return m.group(1) if m else None


# Filenames must round-trip through Linux, macOS and Windows filesystems.
_FORBIDDEN = re.compile(r'[\x00-\x1f<>:"/\\|?*]')


def sanitize_filename(name: str, *, fallback: str = "audio") -> str:
    cleaned = _FORBIDDEN.sub(" ", name).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return fallback
    return cleaned[:160]


def _parse_cookies_browser(spec: str) -> tuple:
    """Parse yt-dlp's BROWSER[+KEYRING][:PROFILE][::CONTAINER] spec into the
    tuple `cookiesfrombrowser` expects: (browser, profile, keyring, container)."""
    container = None
    if "::" in spec:
        spec, container = spec.split("::", 1)
    profile = None
    if ":" in spec:
        spec, profile = spec.split(":", 1)
    keyring = None
    if "+" in spec:
        spec, keyring = spec.split("+", 1)
    browser = spec.strip().lower()
    return (browser, profile or None, (keyring or None) and keyring.upper(), container or None)


def download_audio(
    url: str,
    dest_dir: Path,
    *,
    on_progress: Callable[[float, str], None] | None = None,
    cookies_browser: str | None = None,
    cookies_file: str | None = None,
) -> tuple[Path, str]:
    """Download the audio track from a YouTube URL to `dest_dir`.

    Returns (audio_path, video_title). Raises YoutubeError on failure.

    To get past YouTube's bot check, supply a signed-in session:
      `cookies_file`    - path to a Netscape cookies.txt (takes precedence).
      `cookies_browser` - browser spec for yt-dlp, e.g. "brave" or
                          "brave+kwallet:Default". Chromium browsers must be
                          closed and need a reachable keyring to be decryptable.
    """
    if is_playlist_url(url):
        raise YoutubeError(
            "Playlist URLs aren't supported yet — paste a single video URL."
        )
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadError
    except ImportError as exc:
        raise YoutubeError(
            "yt-dlp is not installed. Reinstall the app with `uv pip install -e .`."
        ) from exc

    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    def _hook(d: dict) -> None:
        if not on_progress:
            return
        status = d.get("status")
        if status == "downloading":
            downloaded = d.get("downloaded_bytes") or 0
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            frac = (downloaded / total) if total else 0.0
            on_progress(min(0.99, frac), "downloading audio")
        elif status == "finished":
            on_progress(1.0, "downloaded; extracting audio")

    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(dest_dir / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [_hook],
        # Convert to a Whisper-friendly format. Requires ffmpeg in PATH.
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "0",
            }
        ],
    }

    # A cookies file is the most robust option and wins if both are set.
    if cookies_file:
        cf = Path(cookies_file).expanduser()
        if not cf.exists():
            raise YoutubeError(f"cookies file not found: {cf}")
        opts["cookiefile"] = str(cf)
    elif cookies_browser:
        opts["cookiesfrombrowser"] = _parse_cookies_browser(cookies_browser)

    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except DownloadError as exc:
        msg = str(exc)
        if "not a bot" in msg.lower() or "sign in to confirm" in msg.lower():
            if cookies_file:
                hint = (
                    f"Used cookies from {cookies_file}, but YouTube still rejected "
                    "them. Re-export a fresh cookies.txt while signed into YouTube."
                )
            elif cookies_browser:
                hint = (
                    f"Tried reading cookies from {cookies_browser}, but couldn't get "
                    "a valid signed-in session (often the browser's cookies are "
                    "keyring-encrypted and unreadable). Export a cookies.txt while "
                    "signed into YouTube and set it as the cookies file instead."
                )
            else:
                hint = (
                    "YouTube wants a signed-in session. Export a cookies.txt while "
                    "signed into YouTube and set it as the cookies file in settings."
                )
            raise YoutubeError(f"{msg}\n\n{hint}") from exc
        raise YoutubeError(msg) from exc
    except Exception as exc:  # noqa: BLE001
        raise YoutubeError(f"yt-dlp failed: {exc}") from exc

    if info is None:
        raise YoutubeError("yt-dlp returned no info for that URL")

    title = str(info.get("title") or info.get("id") or "audio")
    vid_id = str(info.get("id") or "")

    # After postprocessing the path on disk is the id with .mp3 (regardless of source codec).
    candidate = dest_dir / f"{vid_id}.mp3"
    if not candidate.exists():
        # Fall back to whatever yt-dlp tells us, accommodating future format changes.
        rp = info.get("requested_downloads") or []
        if rp and isinstance(rp, list) and rp[0].get("filepath"):
            candidate = Path(rp[0]["filepath"])
    if not candidate.exists():
        raise YoutubeError(
            "audio download finished but the extracted file isn't where expected"
        )
    return candidate, title
