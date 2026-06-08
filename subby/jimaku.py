from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Iterable

import requests

API_BASE = "https://jimaku.cc/api"
USER_AGENT = "subby/0.1 (+https://github.com/mikkel-mouridsen/subby)"


class JimakuError(RuntimeError):
    pass


class AuthError(JimakuError):
    pass


class NetworkError(JimakuError):
    """Raised when Jimaku can't be reached at all (offline, DNS, timeout)."""


class RateLimited(JimakuError):
    def __init__(self, retry_after: float) -> None:
        super().__init__(f"rate limited; retry in {retry_after:.1f}s")
        self.retry_after = retry_after


@dataclass(frozen=True)
class Entry:
    id: int
    name: str
    english_name: str | None
    japanese_name: str | None
    anilist_id: int | None
    is_movie: bool
    is_anime: bool

    @classmethod
    def from_json(cls, obj: dict) -> "Entry":
        flags = obj.get("flags") or {}
        return cls(
            id=int(obj["id"]),
            name=obj.get("name") or "",
            english_name=obj.get("english_name"),
            japanese_name=obj.get("japanese_name"),
            anilist_id=obj.get("anilist_id"),
            is_movie=bool(flags.get("movie")),
            is_anime=bool(flags.get("anime", True)),
        )

    @property
    def display_name(self) -> str:
        return self.english_name or self.name or self.japanese_name or f"Entry {self.id}"


@dataclass(frozen=True)
class FileEntry:
    name: str
    url: str
    size: int
    last_modified: str

    @classmethod
    def from_json(cls, obj: dict) -> "FileEntry":
        return cls(
            name=obj["name"],
            url=obj["url"],
            size=int(obj.get("size", 0)),
            last_modified=obj.get("last_modified", ""),
        )


_OFFLINE_HINT = (
    "Couldn't reach jimaku.cc — check your internet connection and try again."
)


class JimakuClient:
    def __init__(
        self,
        api_key: str,
        *,
        timeout: float = 30.0,
        connect_timeout: float = 8.0,
    ) -> None:
        if not api_key:
            raise AuthError("API key is required")
        self.api_key = api_key
        # requests accepts a (connect, read) tuple: fail fast when the host is
        # unreachable (offline / DNS), but allow a slow CDN to keep streaming.
        self.timeout: tuple[float, float] = (connect_timeout, timeout)
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Authorization": api_key,
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
            }
        )

    def _get(self, path: str, params: dict | None = None) -> requests.Response:
        url = f"{API_BASE}{path}"
        try:
            resp = self._session.get(url, params=params, timeout=self.timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise NetworkError(_OFFLINE_HINT) from exc
        if resp.status_code == 401:
            raise AuthError("invalid API key")
        if resp.status_code == 429:
            retry = float(resp.headers.get("x-ratelimit-reset-after", "1") or 1)
            raise RateLimited(retry)
        if not resp.ok:
            try:
                err = resp.json().get("error", resp.text)
            except Exception:  # noqa: BLE001
                err = resp.text
            raise JimakuError(f"HTTP {resp.status_code}: {err}")
        return resp

    def search(self, query: str, *, anime: bool = True) -> list[Entry]:
        resp = self._get(
            "/entries/search",
            params={"query": query, "anime": "true" if anime else "false"},
        )
        return [Entry.from_json(item) for item in resp.json()]

    def search_by_anilist(self, anilist_id: int) -> list[Entry]:
        resp = self._get("/entries/search", params={"anilist_id": anilist_id})
        return [Entry.from_json(item) for item in resp.json()]

    def files(self, entry_id: int, *, episode: int | None = None) -> list[FileEntry]:
        params: dict = {}
        if episode is not None:
            params["episode"] = episode
        resp = self._get(f"/entries/{entry_id}/files", params=params)
        return [FileEntry.from_json(f) for f in resp.json()]

    def download(self, url: str) -> bytes:
        # The download URL is a CDN URL — don't send the Authorization header to it.
        try:
            resp = requests.get(
                url, timeout=self.timeout, headers={"User-Agent": USER_AGENT}
            )
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise NetworkError(_OFFLINE_HINT) from exc
        if not resp.ok:
            raise JimakuError(f"download failed HTTP {resp.status_code}")
        return resp.content


def with_retries(fn, *, attempts: int = 3):
    """Retry helper for transient rate limits."""

    def inner(*args, **kwargs):
        last: Exception | None = None
        for _ in range(attempts):
            try:
                return fn(*args, **kwargs)
            except RateLimited as exc:
                last = exc
                time.sleep(min(exc.retry_after + 0.1, 5.0))
        if last is not None:
            raise last
        raise JimakuError("exhausted retries")

    return inner


def all_names(entry: Entry) -> Iterable[str]:
    """Yield display names of an entry in priority order."""
    for n in (entry.english_name, entry.name, entry.japanese_name):
        if n:
            yield n
