"""A standardized bottom action bar shared by every tab.

Layout, left to right:

    [ options… ]  ……spacer……  [ progress ]  [ Cancel ]  [ Primary ]

The options slot is where a tab drops its per-run controls (or an "Options ▾"
popover button). Cancel is optional; when present it is only sensitive while a
run is in flight. The primary button is the suggested pill (Download / Start).
"""

from __future__ import annotations

from typing import Callable

from gi.repository import Gtk


class ActionBar(Gtk.Box):
    def __init__(
        self,
        *,
        primary_label: str,
        on_primary: Callable[[], None],
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12,
            margin_top=8,
            margin_bottom=8,
            margin_start=12,
            margin_end=12,
        )
        self.add_css_class("subby-actionbar")

        self._options = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.append(self._options)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        self.append(spacer)

        self.progress = Gtk.ProgressBar()
        self.progress.set_show_text(True)
        self.progress.set_valign(Gtk.Align.CENTER)
        self.progress.set_size_request(220, -1)
        self._progress_revealer = Gtk.Revealer()
        self._progress_revealer.set_transition_type(
            Gtk.RevealerTransitionType.SLIDE_LEFT
        )
        self._progress_revealer.set_child(self.progress)
        self._progress_revealer.set_reveal_child(False)
        self.append(self._progress_revealer)

        self.cancel_btn: Gtk.Button | None = None
        if on_cancel is not None:
            self.cancel_btn = Gtk.Button(label="Cancel")
            self.cancel_btn.add_css_class("pill")
            self.cancel_btn.set_sensitive(False)
            self.cancel_btn.connect("clicked", lambda *_: on_cancel())
            self.append(self.cancel_btn)

        self.primary_btn = Gtk.Button(label=primary_label)
        self.primary_btn.add_css_class("suggested-action")
        self.primary_btn.add_css_class("pill")
        self.primary_btn.set_sensitive(False)
        self.primary_btn.connect("clicked", lambda *_: on_primary())
        self.append(self.primary_btn)

    # -- options slot --------------------------------------------------
    def add_option(self, widget: Gtk.Widget) -> None:
        self._options.append(widget)

    # -- progress / run lifecycle -------------------------------------
    def reveal_progress(self, text: str = "Starting…") -> None:
        self.progress.set_fraction(0.0)
        self.progress.set_text(text)
        self._progress_revealer.set_reveal_child(True)

    def hide_progress(self) -> None:
        self._progress_revealer.set_reveal_child(False)

    def begin(self, text: str = "Starting…") -> None:
        self.reveal_progress(text)
        if self.cancel_btn is not None:
            self.cancel_btn.set_sensitive(True)

    def end(self) -> None:
        self.hide_progress()
        if self.cancel_btn is not None:
            self.cancel_btn.set_sensitive(False)

    def set_progress(self, fraction: float, text: str | None = None) -> None:
        self.progress.set_fraction(max(0.0, min(1.0, fraction)))
        if text is not None:
            self.progress.set_text(text)

    def set_progress_text(self, text: str) -> None:
        self.progress.set_text(text)


def options_button(tooltip: str = "Per-run options") -> tuple[Gtk.MenuButton, Gtk.Box]:
    """Build an "Options" menu button. Returns (button, content_box); append
    option rows to the box."""
    button = Gtk.MenuButton()
    button.set_tooltip_text(tooltip)
    inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    inner.append(Gtk.Image.new_from_icon_name("emblem-system-symbolic"))
    inner.append(Gtk.Label(label="Options"))
    inner.append(Gtk.Image.new_from_icon_name("pan-down-symbolic"))
    button.set_child(inner)

    popover = Gtk.Popover()
    content = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL,
        spacing=8,
        margin_top=10,
        margin_bottom=10,
        margin_start=10,
        margin_end=10,
    )
    content.set_size_request(260, -1)
    popover.set_child(content)
    button.set_popover(popover)
    return button, content
