"""The GtkApplication entry point."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio  # noqa: E402

from ..config import Config  # noqa: E402
from .window import SubbyWindow  # noqa: E402

APP_ID = "io.github.mikkel_mouridsen.Subby"

_ACCELS = {
    "win.open-folder": ["<Ctrl>o"],
    "win.open-files": ["<Ctrl><Shift>o"],
    "win.show-log": ["<Ctrl>l"],
    "win.preferences": ["<Ctrl>comma"],
    "win.show-help-overlay": ["<Ctrl>question"],
    "window.close": ["<Ctrl>w"],
}


class SubbyApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.config = Config.load()

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        for action, accels in _ACCELS.items():
            self.set_accels_for_action(action, accels)

    def do_activate(self) -> None:
        win = self.get_active_window()
        if win is None:
            win = SubbyWindow(self)
        win.present()
