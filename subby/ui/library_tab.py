"""The Library tab: browse every subtitle the Generate tab has produced, jump
back to the source video, re-send it to asbplayer, or reveal/remove it."""

from __future__ import annotations

import time
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from ..generate import default_output_dir
from ..library import LibraryEntry, parse_srt_name
from . import cells
from .helpers import run_in_thread
from .models import LibraryEntryItem


def _fmt_date(epoch: float) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(epoch))
    except (ValueError, OSError):
        return "—"


class LibraryTab(Gtk.Box):
    def __init__(self, win) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._win = win
        self.config = win.config
        self._filter = ""
        self._build()

    # -- service proxies ----------------------------------------------
    def _toast(self, msg: str) -> None:
        self._win.toast(msg)

    def _log(self, msg: str) -> None:
        self._win.log(msg)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        top = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            margin_top=12,
            margin_bottom=12,
            margin_start=12,
            margin_end=12,
        )
        self._search = Gtk.SearchEntry()
        self._search.set_hexpand(True)
        self._search.set_placeholder_text("Filter by title…")
        self._search.connect("search-changed", lambda e: self._on_search(e.get_text()))
        top.append(self._search)

        import_btn = Gtk.Button.new_with_label("Import…")
        import_btn.set_tooltip_text("Scan a folder for existing .srt files")
        import_btn.connect("clicked", lambda *_: self._on_import())
        top.append(import_btn)

        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.set_tooltip_text("Reload from disk")
        refresh_btn.add_css_class("flat")
        refresh_btn.connect("clicked", lambda *_: self.reload())
        top.append(refresh_btn)
        self.append(top)

        self._store = Gio.ListStore.new(LibraryEntryItem)
        self._view = Gtk.ColumnView(model=Gtk.NoSelection.new(self._store))
        self._view.add_css_class("data-table")
        self._view.set_show_row_separators(True)
        self._view.set_vexpand(True)
        cells.add_column(self._view, "Title", self._render_title, expand=True)
        cells.add_column(self._view, "Source", self._render_source, fixed_width=120)
        cells.add_column(self._view, "Generated", self._render_date, fixed_width=160)
        cells.add_column(self._view, "Actions", self._render_actions, fixed_width=180)

        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
        )
        scroll.set_child(self._view)

        self._stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        empty = Adw.StatusPage(
            icon_name="folder-documents-symbolic",
            title="No generated subtitles yet",
            description=(
                "Subtitles you create in the Generate tab show up here. "
                "From here you can re-open the source video, send the subtitle "
                "to asbplayer, or reveal it in your file manager."
            ),
        )
        empty.set_vexpand(True)
        import_existing = Gtk.Button.new_with_label("Import existing subtitles…")
        import_existing.add_css_class("suggested-action")
        import_existing.add_css_class("pill")
        import_existing.set_halign(Gtk.Align.CENTER)
        import_existing.connect("clicked", lambda *_: self._on_import())
        empty.set_child(import_existing)
        self._stack.add_named(empty, "empty")
        self._stack.add_named(scroll, "list")
        self._stack.set_vexpand(True)
        self.append(self._stack)

    # ------------------------------------------------------------------
    # Data flow
    # ------------------------------------------------------------------

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self._win.library.reload()
        self._repopulate()

    def _on_search(self, text: str) -> None:
        self._filter = text.strip().lower()
        self._repopulate()

    def _repopulate(self) -> None:
        self._store.remove_all()
        entries = self._win.library.entries()
        if self._filter:
            entries = [e for e in entries if self._filter in e.title.lower()]
        for entry in entries:
            self._store.append(LibraryEntryItem(entry))
        has_any = bool(self._win.library.entries())
        self._stack.set_visible_child_name("list" if has_any else "empty")

    # ------------------------------------------------------------------
    # Column renderers
    # ------------------------------------------------------------------

    def _render_title(self, item: Gtk.ListItem, it: LibraryEntryItem) -> None:
        entry = it.entry
        missing = not entry.exists
        label = cells.set_label(
            item,
            entry.title + ("  (file missing)" if missing else ""),
            tooltip=entry.srt_path,
            dim=missing,
        )
        if missing:
            label.add_css_class("warning")

    def _render_source(self, item: Gtk.ListItem, it: LibraryEntryItem) -> None:
        kind = {"url": "YouTube", "audio": "Audio file", "video": "Video file"}.get(
            it.entry.kind, it.entry.kind
        )
        cells.set_label(item, kind, tooltip=it.entry.url or "", dim=True)

    def _render_date(self, item: Gtk.ListItem, it: LibraryEntryItem) -> None:
        cells.set_label(item, _fmt_date(it.entry.created_at), dim=True)

    def _render_actions(self, item: Gtk.ListItem, it: LibraryEntryItem) -> None:
        box: Gtk.Box = item.get_child()
        cells.clear(box)
        entry = it.entry

        if entry.url:
            open_btn = Gtk.Button.new_from_icon_name("video-display-symbolic")
            open_btn.add_css_class("flat")
            open_btn.set_valign(Gtk.Align.CENTER)
            open_btn.set_tooltip_text("Open source video")
            open_btn.connect("clicked", lambda *_, u=entry.url: self._open_url(u))
            box.append(open_btn)

        send_btn = Gtk.Button.new_from_icon_name("send-to-symbolic")
        send_btn.add_css_class("flat")
        send_btn.set_valign(Gtk.Align.CENTER)
        send_btn.set_tooltip_text("Send to asbplayer")
        send_btn.set_sensitive(entry.exists)
        send_btn.connect("clicked", lambda *_, e=entry: self._send_to_asbplayer(e))
        box.append(send_btn)

        reveal_btn = Gtk.Button.new_from_icon_name("folder-open-symbolic")
        reveal_btn.add_css_class("flat")
        reveal_btn.set_valign(Gtk.Align.CENTER)
        reveal_btn.set_tooltip_text("Reveal in file manager")
        reveal_btn.set_sensitive(entry.exists)
        reveal_btn.connect("clicked", lambda *_, e=entry: self._win.reveal_path(e.path))
        box.append(reveal_btn)

        remove_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        remove_btn.add_css_class("flat")
        remove_btn.set_valign(Gtk.Align.CENTER)
        remove_btn.set_tooltip_text("Remove from library (keeps the file)")
        remove_btn.connect("clicked", lambda *_, e=entry: self._remove(e))
        box.append(remove_btn)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _open_url(self, url: str) -> None:
        try:
            Gio.AppInfo.launch_default_for_uri(url, None)
        except GLib.Error as exc:
            self._toast(f"Couldn't open the video: {exc.message}")

    def _send_to_asbplayer(self, entry: LibraryEntry) -> None:
        self._win.send_to_asbplayer(entry.path)

    def _remove(self, entry: LibraryEntry) -> None:
        self._win.library.remove(entry)
        self._repopulate()
        self._toast("Removed from library.")

    # ------------------------------------------------------------------
    # Import existing subtitles
    # ------------------------------------------------------------------

    def _on_import(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Pick a folder of existing subtitles")
        start = self.config.generate_output_dir or str(default_output_dir())
        try:
            dialog.set_initial_folder(Gio.File.new_for_path(start))
        except GLib.Error:
            pass
        dialog.select_folder(self._win, None, self._on_import_folder_picked)

    def _on_import_folder_picked(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder is None or not folder.get_path():
            return
        root = Path(folder.get_path())
        lang = self.config.language_tag or "ja"

        def work() -> list[LibraryEntry]:
            entries: list[LibraryEntry] = []
            for srt in sorted(root.rglob("*.srt")):
                if not srt.is_file() or self._win.library.has_path(srt):
                    continue
                title, vid = parse_srt_name(srt, lang)
                try:
                    created = srt.stat().st_mtime
                except OSError:
                    created = 0.0
                entries.append(
                    LibraryEntry(
                        srt_path=str(srt),
                        title=title,
                        kind="url" if vid else "video",
                        created_at=created,
                        url=f"https://youtu.be/{vid}" if vid else None,
                        video_id=vid,
                    )
                )
            return entries

        def on_done(found, error: Exception | None) -> None:
            if error is not None:
                self._toast(f"Import failed: {error}")
                return
            added = self._win.library.add_many(found or [])
            self._repopulate()
            if added:
                self._toast(f"Imported {added} subtitle(s).")
            else:
                self._toast("Nothing new to import — already in the library.")

        run_in_thread(work, on_done)
