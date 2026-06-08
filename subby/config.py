from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path


def _xdg_config_home() -> Path:
    raw = os.environ.get("XDG_CONFIG_HOME")
    if raw:
        return Path(raw)
    return Path.home() / ".config"


CONFIG_DIR = _xdg_config_home() / "subby"
CONFIG_FILE = CONFIG_DIR / "config.json"


def atomic_write_text(path: Path, text: str, *, mode: int | None = None) -> None:
    """Write `text` to `path` so a crash mid-write can't leave a truncated file.

    Writes to a temp file in the same directory, fsyncs it, then atomically
    renames it over the target. Used for config.json and library.json so a
    power loss or kill never corrupts the user's settings or subtitle index.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@dataclass
class Config:
    api_key: str = ""
    # False until the first-run welcome / health check has been dismissed.
    onboarded: bool = False
    last_folder: str = ""
    sync_by_default: bool = False
    prefer_ass: bool = False
    language_tag: str = "ja"
    # Subtitle generation (Generate tab).
    # whisper_model "" means the first-run picker has not been shown yet.
    whisper_model: str = ""
    whisper_device: str = "auto"
    generate_output_dir: str = ""
    # Getting past YouTube's "confirm you're not a bot" needs a signed-in session.
    # Two ways to supply it (a file wins if both are set):
    #   youtube_cookies_file    - path to a Netscape cookies.txt exported from a
    #                             browser where you're logged into YouTube. This is
    #                             the most reliable option on minimal Linux setups
    #                             where the browser's cookie DB is keyring-encrypted.
    #   youtube_cookies_browser - browser name for yt-dlp --cookies-from-browser,
    #                             optionally "browser+keyring:profile". Chromium
    #                             browsers must be fully closed when read, and their
    #                             cookies are unreadable without a reachable keyring.
    youtube_cookies_file: str = ""
    youtube_cookies_browser: str = ""
    # What to do when a generated subtitle name is too long for the filesystem:
    #   "truncate"  - automatically trim the title to fit (default)
    #   "video_id"  - name YouTube outputs after the video id (trim for files)
    #   "ask"       - pop a dialog to choose per-file
    long_filename_mode: str = "truncate"
    # asbplayer integration. Subby hosts a WebSocket server that asbplayer's
    # WebSocket client connects to (point it at ws://127.0.0.1:<port>/ws). The
    # "Send to asbplayer" buttons then push a subtitle straight down that socket.
    asbplayer_port: int = 8766
    # Read-Along (SubPlz) tab
    subplz_path: str = ""
    subplz_model: str = "tiny"
    subplz_lang_ext: str = "ja"
    subplz_overwrite: bool = True
    subplz_respect_grouping: bool = True
    subplz_last_folder: str = ""

    @classmethod
    def load(cls) -> "Config":
        if not CONFIG_FILE.exists():
            return cls()
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self) -> None:
        # 0o600: the file holds the Jimaku API key, so keep it owner-only.
        atomic_write_text(
            CONFIG_FILE, json.dumps(asdict(self), indent=2), mode=0o600
        )
