"""Small, GTK-agnostic helpers shared across the UI."""

from __future__ import annotations

import threading
from typing import Callable

from gi.repository import GLib


def run_in_thread(
    work: Callable[[], object],
    on_done: Callable[[object, Exception | None], None],
) -> None:
    """Run `work` on a background thread; deliver `on_done(result, error)` on the
    GTK main loop."""

    def runner() -> None:
        try:
            result = work()
            err: Exception | None = None
        except Exception as exc:  # noqa: BLE001
            result = None
            err = exc
        GLib.idle_add(lambda: (on_done(result, err) or False))

    threading.Thread(target=runner, daemon=True).start()


def fmt_duration(seconds: float) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def human_size(n: int) -> str:
    units = ["B", "KB", "MB", "GB"]
    s = float(n)
    for u in units:
        if s < 1024 or u == units[-1]:
            return f"{s:.1f} {u}" if u != "B" else f"{int(s)} {u}"
        s /= 1024
    return f"{n} B"
