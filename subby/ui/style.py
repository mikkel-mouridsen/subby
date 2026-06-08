"""A small application-level CSS provider for table/filename polish."""

from __future__ import annotations

from gi.repository import Gdk, Gtk

_CSS = b"""
/* Filenames and paths read better in a monospace-ish face. */
.subby-filename {
    font-family: monospace;
    font-size: 0.95em;
}

/* Slightly tighter rows in the data tables so more jobs fit on screen. */
columnview.data-table > listview > row {
    padding-top: 1px;
    padding-bottom: 1px;
}

/* The standardized per-tab bottom bar. */
.subby-actionbar {
    padding: 6px 12px;
}
"""

_installed = False


def install_css() -> None:
    """Install the app CSS once. Requires a default display (call after init)."""
    global _installed
    if _installed:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_CSS)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _installed = True
