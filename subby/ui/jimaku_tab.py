"""The Jimaku download workflow as a self-contained tab widget.

Owns its own state, list models, and Jimaku client. Talks to the host window
only through a small service surface (toast/log/handle_error/reveal_path and the
window itself as a dialog parent).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from .. import sync as sync_mod
from ..episodes import (
    ArchiveError,
    Match,
    VideoFile,
    extract_subtitle_members,
    guess_show_name,
    is_archive_file,
    is_subtitle_file,
    match_archive_subtitles,
    match_subtitles,
    scan_videos,
    subtitle_extension,
    target_subtitle_path,
    videos_from_paths,
)
from ..jimaku import AuthError, Entry, FileEntry, JimakuClient, with_retries
from . import cells
from .actionbar import ActionBar, options_button
from .helpers import human_size, run_in_thread
from .models import (
    STATUS_ICONS,
    STATUS_LABELS,
    EntryItem,
    FileItem,
    MatchItem,
)


@dataclass
class WorkState:
    folder: Path | None = None
    source_label: str = ""
    videos: list[VideoFile] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)
    chosen_entry: Entry | None = None
    matches: list[Match] = field(default_factory=list)
    active_archive: FileEntry | None = None


class JimakuTab(Gtk.Box):
    def __init__(self, win) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._win = win
        self.config = win.config

        self.state = WorkState()
        self._client: JimakuClient | None = None
        self._files_cache: list[FileEntry] = []
        self._archive_members_cache: dict[str, list[tuple[str, bytes]]] = {}
        self._running = False
        self._cancel: threading.Event | None = None

        self._build()
        self._update_state()

    # -- service proxies ----------------------------------------------
    def _toast(self, msg: str) -> None:
        self._win.toast(msg)

    def _log(self, msg: str) -> None:
        self._win.log(msg)

    def _handle_error(self, exc: BaseException) -> None:
        self._win.handle_error(exc)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        # Source toolbar: open buttons + folder summary -----------------
        source_bar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            margin_top=12,
            margin_bottom=0,
            margin_start=12,
            margin_end=12,
        )
        open_folder = Gtk.Button.new_with_label("Open folder…")
        open_folder.add_css_class("suggested-action")
        open_folder.connect("clicked", lambda *_: self.pick_folder())
        source_bar.append(open_folder)

        open_files = Gtk.Button.new_with_label("Open files…")
        open_files.connect("clicked", lambda *_: self.pick_files())
        source_bar.append(open_files)

        self._summary_label = Gtk.Label(xalign=0)
        self._summary_label.add_css_class("dim-label")
        self._summary_label.set_ellipsize(2)
        self._summary_label.set_hexpand(True)
        self._summary_label.set_margin_start(6)
        source_bar.append(self._summary_label)
        self.append(source_bar)

        # Search toolbar -----------------------------------------------
        search_bar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            margin_top=8,
            margin_bottom=12,
            margin_start=12,
            margin_end=12,
        )

        self._query_entry = Gtk.SearchEntry()
        self._query_entry.set_hexpand(True)
        self._query_entry.set_placeholder_text("Search Jimaku for the show…")
        self._query_entry.connect("activate", lambda *_: self._do_search())
        search_bar.append(self._query_entry)

        self._search_btn = Gtk.Button(label="Search")
        self._search_btn.add_css_class("suggested-action")
        self._search_btn.connect("clicked", lambda *_: self._do_search())
        search_bar.append(self._search_btn)

        self._entry_btn = Gtk.MenuButton()
        self._entry_btn.set_sensitive(False)
        self._entry_btn.set_tooltip_text("Choose a Jimaku entry from search results")
        self._entry_btn_label = Gtk.Label(label="No entry yet")
        self._entry_btn_label.set_ellipsize(2)
        self._entry_btn_label.set_max_width_chars(28)
        ebox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        ebox.append(Gtk.Image.new_from_icon_name("view-list-symbolic"))
        ebox.append(self._entry_btn_label)
        ebox.append(Gtk.Image.new_from_icon_name("pan-down-symbolic"))
        self._entry_btn.set_child(ebox)
        self._entry_btn.set_popover(self._build_entries_popover())
        search_bar.append(self._entry_btn)

        self._archive_btn = Gtk.Button()
        self._archive_btn.set_tooltip_text(
            "Pick a .zip / .7z bundle from the entry and match its subtitles to your episodes"
        )
        abox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        abox.append(Gtk.Image.new_from_icon_name("package-x-generic-symbolic"))
        self._archive_btn_label = Gtk.Label(label="Use archive…")
        self._archive_btn_label.set_ellipsize(2)
        self._archive_btn_label.set_max_width_chars(20)
        abox.append(self._archive_btn_label)
        self._archive_btn.set_child(abox)
        self._archive_btn.set_sensitive(False)
        self._archive_btn.connect("clicked", lambda *_: self._show_archive_picker())
        search_bar.append(self._archive_btn)
        self.append(search_bar)

        # Info banner ---------------------------------------------------
        self._info_banner = Adw.Banner()
        self._info_banner.set_revealed(False)
        self.append(self._info_banner)

        # Match table ---------------------------------------------------
        self._match_store = Gio.ListStore.new(MatchItem)
        self._match_view = Gtk.ColumnView(model=Gtk.NoSelection.new(self._match_store))
        self._match_view.add_css_class("data-table")
        self._match_view.set_show_row_separators(True)
        self._match_view.set_show_column_separators(False)
        self._match_view.set_vexpand(True)
        cells.add_column(self._match_view, "Ep", self._render_episode, fixed_width=56)
        cells.add_column(self._match_view, "Video", self._render_video, expand=True)
        cells.add_column(self._match_view, "Subtitle", self._render_subtitle, expand=True)
        cells.add_column(self._match_view, "Status", self._render_status, fixed_width=140)
        cells.add_column(self._match_view, "", self._render_actions, fixed_width=56)

        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
        )
        scroll.set_child(self._match_view)

        self._body = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self._body.set_vexpand(True)

        welcome = Adw.StatusPage(
            icon_name="folder-videos-symbolic",
            title="Pick episodes to subtitle",
            description=(
                "Open a folder of anime episodes, choose individual files, or drop "
                "them here. Subby searches Jimaku, matches subtitles, and renames "
                "them next to your videos."
            ),
        )
        welcome.set_vexpand(True)
        self._body.add_named(welcome, "welcome")

        empty = Adw.StatusPage(
            icon_name="folder-symbolic",
            title="No entry chosen",
            description="Search Jimaku above, then pick a result to see matched subtitles.",
        )
        empty.set_vexpand(True)
        self._body.add_named(empty, "empty")
        self._body.add_named(scroll, "table")
        self.append(self._body)

        # Action bar ----------------------------------------------------
        self._bar = ActionBar(
            primary_label="Download",
            on_primary=self._on_run_clicked,
            on_cancel=self._on_cancel,
        )
        opt_btn, opt_box = options_button("Matching & download options")
        self._prefer_ass_btn = Gtk.CheckButton(label="Prefer .ass subtitles")
        self._prefer_ass_btn.set_active(self.config.prefer_ass)
        self._prefer_ass_btn.connect("toggled", self._on_options_changed)
        opt_box.append(self._prefer_ass_btn)

        sync_ready = sync_mod.is_available() and sync_mod.ffmpeg_available()
        self._sync_btn = Gtk.CheckButton(label="Sync with ffsubsync")
        self._sync_btn.set_active(self.config.sync_by_default and sync_ready)
        self._sync_btn.set_sensitive(sync_ready)
        if not sync_ready:
            self._sync_btn.set_tooltip_text(sync_mod.status_message())
        opt_box.append(self._sync_btn)

        lang_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        lang_box.append(Gtk.Label(label="Language tag"))
        self._lang_entry = Gtk.Entry()
        self._lang_entry.set_text(self.config.language_tag)
        self._lang_entry.set_max_width_chars(8)
        self._lang_entry.set_width_chars(8)
        lang_box.append(self._lang_entry)
        opt_box.append(lang_box)

        self._bar.add_option(opt_btn)
        self.append(self._bar)

    def _build_entries_popover(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            margin_top=8,
            margin_bottom=8,
            margin_start=8,
            margin_end=8,
        )
        pop.set_child(box)
        pop.set_size_request(380, -1)

        self._entries_label = Gtk.Label(xalign=0)
        self._entries_label.add_css_class("dim-label")
        self._entries_label.set_text("Run a search to see Jimaku entries.")
        box.append(self._entries_label)

        self._entry_store = Gio.ListStore.new(EntryItem)
        self._entry_selection = Gtk.SingleSelection.new(self._entry_store)
        self._entry_selection.set_can_unselect(True)
        self._entry_selection.set_autoselect(False)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_entry_row)
        factory.connect("bind", self._bind_entry_row)
        listview = Gtk.ListView(model=self._entry_selection, factory=factory)
        listview.set_single_click_activate(True)
        listview.connect("activate", self._on_entry_activated)

        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            min_content_height=200,
            max_content_height=380,
            propagate_natural_height=True,
        )
        scroll.set_child(listview)
        frame = Gtk.Frame()
        frame.set_child(scroll)
        box.append(frame)
        return pop

    # ------------------------------------------------------------------
    # Column renderers
    # ------------------------------------------------------------------

    def _render_episode(self, item: Gtk.ListItem, m: MatchItem) -> None:
        ep = m.match.episode
        cells.set_label(item, "—" if ep is None else f"{ep:02d}")

    def _render_video(self, item: Gtk.ListItem, m: MatchItem) -> None:
        cells.set_label(item, m.match.video.name, tooltip=str(m.match.video.path), mono=True)

    def _render_subtitle(self, item: Gtk.ListItem, m: MatchItem) -> None:
        cells.set_label(
            item, m.match.sub_name or "—", tooltip=m.match.sub_name or "", mono=True
        )

    def _render_status(self, item: Gtk.ListItem, m: MatchItem) -> None:
        status = m.match.status
        icon_name, css = STATUS_ICONS.get(status, ("dialog-question-symbolic", None))
        cells.set_status(item, icon_name, css, STATUS_LABELS.get(status, status))

    def _render_actions(self, item: Gtk.ListItem, m: MatchItem) -> None:
        box: Gtk.Box = item.get_child()
        cells.clear(box)
        btn = Gtk.Button.new_from_icon_name("document-edit-symbolic")
        btn.set_tooltip_text("Pick a different subtitle for this episode")
        btn.add_css_class("flat")
        btn.set_valign(Gtk.Align.CENTER)
        btn.set_sensitive(bool(self._files_cache))
        btn.connect("clicked", lambda *_: self._show_override_dialog(m))
        box.append(btn)

    # ------------------------------------------------------------------
    # Entries popover rows
    # ------------------------------------------------------------------

    def _setup_entry_row(self, _factory, item: Gtk.ListItem) -> None:
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            margin_top=6,
            margin_bottom=6,
            margin_start=8,
            margin_end=8,
        )
        title = Gtk.Label(xalign=0)
        title.add_css_class("heading")
        title.set_ellipsize(2)
        sub = Gtk.Label(xalign=0)
        sub.add_css_class("caption")
        sub.add_css_class("dim-label")
        sub.set_ellipsize(2)
        box.append(title)
        box.append(sub)
        item.set_child(box)

    def _bind_entry_row(self, _factory, item: Gtk.ListItem) -> None:
        box: Gtk.Box = item.get_child()
        title: Gtk.Label = box.get_first_child()
        sub: Gtk.Label = box.get_last_child()
        e = item.get_item().entry
        title.set_text(e.display_name)
        parts: list[str] = []
        if e.japanese_name and e.japanese_name != e.display_name:
            parts.append(e.japanese_name)
        elif e.name and e.name != e.display_name:
            parts.append(e.name)
        if e.is_movie:
            parts.append("movie")
        if e.anilist_id:
            parts.append(f"AniList #{e.anilist_id}")
        sub.set_text(" · ".join(parts) or "anime entry")

    def _on_entry_activated(self, listview: Gtk.ListView, pos: int) -> None:
        item: EntryItem = self._entry_store.get_item(pos)
        if item is None:
            return
        self._select_entry(item.entry)
        self._entry_btn.get_popover().popdown()

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------

    def _update_state(self) -> None:
        has_folder = self.state.folder is not None
        if not has_folder:
            self._body.set_visible_child_name("welcome")
            self._summary_label.set_text("")
        else:
            self._body.set_visible_child_name(
                "table" if self.state.chosen_entry else "empty"
            )
            videos = self.state.videos
            n_ep = sum(1 for v in videos if v.episode is not None)
            label = self.state.source_label or self.state.folder.name
            self._summary_label.set_text(
                f"{label} · {len(videos)} videos · {n_ep} with episode numbers"
            )

        self._bar.primary_btn.set_sensitive(
            not self._running
            and any(
                m.status in ("matched", "downloaded", "synced") for m in self.state.matches
            )
            and self._can_download()
        )

        if self.state.chosen_entry:
            self._entry_btn_label.set_text(self.state.chosen_entry.display_name)
        elif self.state.entries:
            self._entry_btn_label.set_text(f"Pick from {len(self.state.entries)} results")
        else:
            self._entry_btn_label.set_text("No entry yet")
        self._entry_btn.set_sensitive(bool(self.state.entries))

    def _can_download(self) -> bool:
        return any(m.status == "matched" for m in self.state.matches)

    # ------------------------------------------------------------------
    # Folder / file picking (also called by the window's drop target)
    # ------------------------------------------------------------------

    def pick_folder(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Pick anime folder")
        if self.config.last_folder:
            try:
                dialog.set_initial_folder(Gio.File.new_for_path(self.config.last_folder))
            except GLib.Error:
                pass
        dialog.select_folder(self._win, None, self._on_folder_picked)

    def _on_folder_picked(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            file = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if file is None:
            return
        self.load_folder(Path(file.get_path()))

    def pick_files(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Pick anime files")
        if self.config.last_folder:
            try:
                dialog.set_initial_folder(Gio.File.new_for_path(self.config.last_folder))
            except GLib.Error:
                pass
        dialog.open_multiple(self._win, None, self._on_files_picked)

    def _on_files_picked(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            files = dialog.open_multiple_finish(result)
        except GLib.Error:
            return
        if files is None:
            return
        paths: list[Path] = []
        for i in range(files.get_n_items()):
            gfile = files.get_item(i)
            p = gfile.get_path() if gfile else None
            if p:
                paths.append(Path(p))
        if paths:
            self.load_files(paths)

    def load_folder(self, folder: Path) -> None:
        videos = scan_videos(folder)
        self._apply_loaded(
            videos=videos,
            base_folder=folder,
            title_subject=folder.name,
            search_seed=guess_show_name(folder),
            scan_log=f"Scanned {folder} — {len(videos)} videos",
            empty_message="This folder has no video files Subby recognises.",
        )

    def load_files(self, paths: list[Path]) -> None:
        videos = videos_from_paths(paths)
        base_folder = videos[0].path.parent if videos else paths[0].parent
        n_selected = len(paths)
        n_kept = len(videos)
        if n_kept == n_selected:
            log_msg = f"Loaded {n_kept} files from {base_folder}"
        else:
            log_msg = (
                f"Loaded {n_kept} of {n_selected} selected files from {base_folder} "
                "(non-video entries skipped)"
            )
        title_subject = (
            f"{n_kept} selected files"
            if n_kept > 1
            else (videos[0].name if videos else paths[0].name)
        )
        self._apply_loaded(
            videos=videos,
            base_folder=base_folder,
            title_subject=title_subject,
            search_seed=guess_show_name(base_folder),
            scan_log=log_msg,
            empty_message="None of the selected files are videos Subby recognises.",
        )

    def _apply_loaded(
        self,
        *,
        videos: list[VideoFile],
        base_folder: Path,
        title_subject: str,
        search_seed: str,
        scan_log: str,
        empty_message: str,
    ) -> None:
        self.state = WorkState(folder=base_folder)
        self.state.videos = videos
        self.state.source_label = title_subject
        self._files_cache = []

        self.config.last_folder = str(base_folder)
        self.config.save()

        self._entry_store.remove_all()
        self._match_store.remove_all()
        self._info_banner.set_revealed(False)
        self._query_entry.set_text(search_seed)
        self._log(scan_log)

        self._update_state()

        if not videos:
            self._info_banner.set_title(empty_message)
            self._info_banner.set_revealed(True)
            return

        if self._ensure_client() is not None:
            self._do_search(auto_select=True)

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def _do_search(self, *, auto_select: bool = False) -> None:
        query = self._query_entry.get_text().strip()
        if not query:
            self._toast("Type something to search.")
            return
        client = self._ensure_client()
        if client is None:
            return

        self._search_btn.set_sensitive(False)
        self._entries_label.set_text(f"Searching for “{query}”…")
        self._entry_store.remove_all()
        self._entry_btn_label.set_text("Searching…")
        self._entry_btn.set_sensitive(False)

        def work() -> list[Entry]:
            return with_retries(client.search)(query)

        def on_done(entries, error: Exception | None) -> None:
            self._search_btn.set_sensitive(True)
            if error is not None:
                self._entries_label.set_text("Search failed — see log.")
                self._entry_btn_label.set_text("Search failed")
                self._entry_btn.set_sensitive(False)
                self._handle_error(error)
                return
            assert entries is not None
            self.state.entries = entries
            self._entry_store.remove_all()
            for e in entries:
                self._entry_store.append(EntryItem(e))
            if not entries:
                self._entries_label.set_text("No Jimaku entries matched.")
                self._entry_btn_label.set_text("No results")
                self._entry_btn.set_sensitive(False)
                self._toast("No Jimaku entries matched.")
                return
            self._entries_label.set_text(
                f"{len(entries)} result(s) — pick the best match."
            )
            self._entry_btn.set_sensitive(True)
            self._entry_btn_label.set_text(f"Pick from {len(entries)} results")
            if auto_select:
                self._select_entry(entries[0])
            else:
                self._entry_btn.get_popover().popup()

        run_in_thread(work, on_done)

    def _select_entry(self, entry: Entry) -> None:
        self.state.chosen_entry = entry
        self._entry_btn_label.set_text(entry.display_name)
        self._load_files_for(entry)

    def _load_files_for(self, entry: Entry) -> None:
        client = self._ensure_client()
        if client is None:
            return
        self._info_banner.set_title(f"Loading files for {entry.display_name}…")
        self._info_banner.set_revealed(True)
        self._match_store.remove_all()
        self.state.active_archive = None
        self._archive_members_cache.clear()
        self._update_archive_btn()
        self._update_state()

        def work():
            return with_retries(client.files)(entry.id)

        def on_done(files, error: Exception | None) -> None:
            if error is not None:
                self._info_banner.set_title("Couldn't load files for this entry.")
                self._info_banner.set_revealed(True)
                self._handle_error(error)
                return
            self._files_cache = files or []
            self._update_archive_btn()
            self._rebuild_matches_from_cache()

        run_in_thread(work, on_done)

    def _archives_in_cache(self) -> list[FileEntry]:
        return [f for f in self._files_cache if is_archive_file(f.name)]

    def _update_archive_btn(self) -> None:
        archives = self._archives_in_cache()
        active = self.state.active_archive
        if active is not None:
            self._archive_btn_label.set_text(active.name)
            self._archive_btn.set_sensitive(True)
            self._archive_btn.set_tooltip_text(
                f"Currently using archive: {active.name} — click to pick a different one or clear."
            )
        elif archives:
            label = (
                f"Use archive ({len(archives)})…"
                if len(archives) > 1
                else "Use archive…"
            )
            self._archive_btn_label.set_text(label)
            self._archive_btn.set_sensitive(True)
            self._archive_btn.set_tooltip_text(
                "Pick a .zip / .7z bundle from the entry and match its subtitles to your episodes"
            )
        else:
            self._archive_btn_label.set_text("Use archive…")
            self._archive_btn.set_sensitive(False)
            self._archive_btn.set_tooltip_text("No .zip / .7z bundles in this entry.")

    def _rebuild_matches_from_cache(self) -> None:
        active = self.state.active_archive
        if active is not None and active.url in self._archive_members_cache:
            matches = match_archive_subtitles(
                self.state.videos,
                self._archive_members_cache[active.url],
                prefer_ass=self._prefer_ass_btn.get_active(),
                archive_name=active.name,
            )
            source_desc = f"archive {active.name}"
        else:
            matches = match_subtitles(
                self.state.videos,
                self._files_cache,
                prefer_ass=self._prefer_ass_btn.get_active(),
            )
            source_desc = f"{len(self._files_cache)} files in entry"
        self.state.matches = matches
        self._match_store.remove_all()
        for m in matches:
            self._match_store.append(MatchItem(m))
        n_matched = sum(1 for m in matches if m.status == "matched")
        n_missing = sum(1 for m in matches if m.status == "missing")
        chosen = self.state.chosen_entry.display_name if self.state.chosen_entry else "?"
        self._info_banner.set_title(
            f"{chosen}: {n_matched} matched, {n_missing} without a subtitle "
            f"({source_desc})."
        )
        self._info_banner.set_revealed(True)
        self._update_archive_btn()
        self._update_state()

    def _on_options_changed(self, *_args) -> None:
        if self.state.chosen_entry:
            self._rebuild_matches_from_cache()

    # ------------------------------------------------------------------
    # Manual override + archive picker
    # ------------------------------------------------------------------

    def _show_override_dialog(self, match_item: MatchItem) -> None:
        if not self._files_cache:
            self._toast("No file list cached for this entry.")
            return

        match = match_item.match

        # In archive mode the candidates are the extracted members, not the
        # entry's raw files. Build synthetic FileEntry rows (url is a stand-in
        # key) and keep the bytes on the side so "Use selected" writes the
        # extracted data instead of downloading a URL.
        active = self.state.active_archive
        members = (
            self._archive_members_cache.get(active.url) if active is not None else None
        )
        archive_data: dict[str, bytes] = {}
        archive_files: list[FileEntry] = []
        if members is not None:
            for idx, (name, data) in enumerate(members):
                key = f"archive://{idx}"
                archive_files.append(
                    FileEntry(name=name, url=key, size=len(data), last_modified="")
                )
                archive_data[key] = data

        dialog = Adw.Dialog()
        dialog.set_title(
            f"Subtitle for episode {match.episode:02d}" if match.episode is not None
            else "Pick subtitle"
        )
        dialog.set_content_width(560)
        dialog.set_content_height(540)

        toolbar = Adw.ToolbarView()
        dialog.set_child(toolbar)

        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: dialog.close())
        header.pack_start(cancel)
        apply_btn = Gtk.Button(label="Use selected")
        apply_btn.add_css_class("suggested-action")
        header.pack_end(apply_btn)
        toolbar.add_top_bar(header)

        content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            margin_top=8,
            margin_bottom=8,
            margin_start=8,
            margin_end=8,
        )
        toolbar.set_content(content)

        filter_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        filter_ep = Gtk.ToggleButton(label="Only this episode")
        filter_ep.set_active(match.episode is not None)
        filter_ep.set_sensitive(match.episode is not None)
        filter_row.append(filter_ep)
        content.append(filter_row)

        store = Gio.ListStore.new(FileItem)
        selection = Gtk.SingleSelection.new(store)
        selection.set_can_unselect(True)
        selection.set_autoselect(False)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_file_row)
        factory.connect("bind", self._bind_file_row)
        listview = Gtk.ListView(model=selection, factory=factory)
        listview.set_single_click_activate(False)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(listview)
        frame = Gtk.Frame()
        frame.set_child(scroll)
        content.append(frame)

        source_files = archive_files if members is not None else self._files_cache

        def refresh() -> None:
            store.remove_all()
            ep = match.episode
            only_ep = filter_ep.get_active() and ep is not None
            preselect_idx: int | None = None
            for f in source_files:
                if not is_subtitle_file(f.name):
                    continue
                fi = FileItem(f)
                if only_ep and fi.episode != ep:
                    continue
                store.append(fi)
                # Archive matches carry no url, so preselect by name in that mode.
                is_current = (
                    f.name == match.sub_name
                    if members is not None
                    else (match.sub_url and f.url == match.sub_url)
                )
                if is_current:
                    preselect_idx = store.get_n_items() - 1
            if preselect_idx is not None:
                selection.set_selected(preselect_idx)

        filter_ep.connect("toggled", lambda *_: refresh())
        refresh()

        def on_apply(*_args) -> None:
            pos = selection.get_selected()
            if pos == Gtk.INVALID_LIST_POSITION:
                dialog.close()
                return
            item: FileItem = store.get_item(pos)
            match.sub_name = item.file.name
            match.sub_ext = subtitle_extension(item.file.name)
            if members is not None:
                match.sub_url = None
                match.sub_data = archive_data.get(item.file.url)
                match.sub_archive = active.name if active is not None else None
            else:
                match.sub_url = item.file.url
                match.sub_data = None
                match.sub_archive = None
            match.status = "matched"
            self._refresh_match_row(match)
            self._update_state()
            dialog.close()

        apply_btn.connect("clicked", on_apply)
        listview.connect("activate", lambda _lv, _pos: on_apply())
        dialog.present(self._win)

    def _show_archive_picker(self) -> None:
        archives = self._archives_in_cache()
        if not archives and self.state.active_archive is None:
            self._toast("No archives in this entry.")
            return

        dialog = Adw.Dialog()
        dialog.set_title("Pick an archive for the batch")
        dialog.set_content_width(560)
        dialog.set_content_height(480)

        toolbar = Adw.ToolbarView()
        dialog.set_child(toolbar)

        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: dialog.close())
        header.pack_start(cancel)
        apply_btn = Gtk.Button(label="Extract & match")
        apply_btn.add_css_class("suggested-action")
        header.pack_end(apply_btn)
        toolbar.add_top_bar(header)

        content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            margin_top=8,
            margin_bottom=8,
            margin_start=8,
            margin_end=8,
        )
        toolbar.set_content(content)

        hint = Gtk.Label(
            label=(
                "Subby will download the chosen archive, extract its subtitles, "
                "and match them to your videos by episode number."
            ),
            xalign=0,
            wrap=True,
        )
        hint.add_css_class("dim-label")
        content.append(hint)

        store = Gio.ListStore.new(FileItem)
        selection = Gtk.SingleSelection.new(store)
        selection.set_can_unselect(True)
        selection.set_autoselect(False)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_file_row)
        factory.connect("bind", self._bind_archive_row)
        listview = Gtk.ListView(model=selection, factory=factory)
        listview.set_single_click_activate(False)

        preselect_idx: int | None = None
        for i, f in enumerate(archives):
            store.append(FileItem(f))
            if self.state.active_archive and self.state.active_archive.url == f.url:
                preselect_idx = i
        if preselect_idx is not None:
            selection.set_selected(preselect_idx)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(listview)
        frame = Gtk.Frame()
        frame.set_child(scroll)
        content.append(frame)

        if self.state.active_archive is not None:
            clear_btn = Gtk.Button(label="Clear archive — match raw subtitles instead")
            clear_btn.add_css_class("destructive-action")
            clear_btn.set_halign(Gtk.Align.START)

            def on_clear(*_args) -> None:
                self.state.active_archive = None
                self._rebuild_matches_from_cache()
                dialog.close()

            clear_btn.connect("clicked", on_clear)
            content.append(clear_btn)

        def on_apply(*_args) -> None:
            pos = selection.get_selected()
            if pos == Gtk.INVALID_LIST_POSITION:
                dialog.close()
                return
            item: FileItem = store.get_item(pos)
            dialog.close()
            self._apply_archive(item.file)

        apply_btn.connect("clicked", on_apply)
        listview.connect("activate", lambda *_: on_apply())
        dialog.present(self._win)

    def _bind_archive_row(self, _factory, item: Gtk.ListItem) -> None:
        row: Adw.ActionRow = item.get_child()
        fi: FileItem = item.get_item()
        row.set_title(GLib.markup_escape_text(fi.file.name))
        ext = subtitle_extension(fi.file.name).lstrip(".").upper() or "ARCHIVE"
        row.set_subtitle(f"{ext} · {human_size(fi.file.size)}")

    def _apply_archive(self, archive: FileEntry) -> None:
        client = self._ensure_client()
        if client is None:
            return

        cached = self._archive_members_cache.get(archive.url)
        if cached is not None:
            self.state.active_archive = archive
            self._rebuild_matches_from_cache()
            self._toast(
                f"Using cached extract of {archive.name} ({len(cached)} subtitles)."
            )
            return

        self._info_banner.set_title(f"Downloading & extracting {archive.name}…")
        self._info_banner.set_revealed(True)
        self._archive_btn.set_sensitive(False)

        def work() -> list[tuple[str, bytes]]:
            blob = with_retries(client.download)(archive.url)
            return extract_subtitle_members(blob, archive.name)

        def on_done(result, error: Exception | None) -> None:
            self._archive_btn.set_sensitive(True)
            if error is not None:
                if isinstance(error, ArchiveError):
                    self._toast(f"Couldn't read archive: {error}")
                    self._log(f"archive error: {archive.name}: {error}")
                    self._info_banner.set_title(
                        f"Couldn't extract {archive.name} — see log."
                    )
                else:
                    self._handle_error(error)
                self._update_archive_btn()
                return
            members = result or []
            if not members:
                self._toast(f"No subtitles found inside {archive.name}.")
                self._log(f"archive {archive.name}: 0 subtitles")
                self._update_archive_btn()
                return
            self._archive_members_cache[archive.url] = members
            self.state.active_archive = archive
            self._log(f"extracted {len(members)} subtitles from {archive.name}")
            self._rebuild_matches_from_cache()

        run_in_thread(work, on_done)

    def _setup_file_row(self, _factory, item: Gtk.ListItem) -> None:
        row = Adw.ActionRow()
        item.set_child(row)

    def _bind_file_row(self, _factory, item: Gtk.ListItem) -> None:
        row: Adw.ActionRow = item.get_child()
        fi: FileItem = item.get_item()
        row.set_title(GLib.markup_escape_text(fi.file.name))
        ep_part = f"Ep {fi.episode:02d} · " if fi.episode is not None else "no episode · "
        size_part = human_size(fi.file.size)
        row.set_subtitle(f"{ep_part}{size_part}")

    # ------------------------------------------------------------------
    # Download / sync
    # ------------------------------------------------------------------

    def _on_cancel(self) -> None:
        if not self._running:
            return
        if self._cancel is not None:
            self._cancel.set()
        self._toast("Cancelling…")
        if self._bar.cancel_btn is not None:
            self._bar.cancel_btn.set_sensitive(False)

    def _on_run_clicked(self) -> None:
        matches = [
            m for m in self.state.matches
            if m.status == "matched" and (m.sub_url or m.sub_data is not None)
        ]
        if not matches:
            self._toast("Nothing to download.")
            return
        client = self._ensure_client()
        if client is None:
            return
        lang_tag = self._lang_entry.get_text().strip() or "jpn"
        do_sync = (
            self._sync_btn.get_active()
            and sync_mod.is_available()
            and sync_mod.ffmpeg_available()
        )

        self.config.language_tag = lang_tag
        self.config.prefer_ass = self._prefer_ass_btn.get_active()
        self.config.sync_by_default = do_sync
        self.config.save()

        self._running = True
        self._cancel = threading.Event()
        self._bar.primary_btn.set_sensitive(False)
        self._bar.begin()

        def work() -> None:
            total = len(matches)
            for i, m in enumerate(matches, 1):
                if self._cancel is not None and self._cancel.is_set():
                    break
                m.status = "downloading"
                GLib.idle_add(self._refresh_match_row, m)
                GLib.idle_add(
                    self._bar.set_progress_text, f"{i}/{total} · {m.video.name}"
                )

                try:
                    if m.sub_data is not None:
                        blob = m.sub_data
                    else:
                        blob = with_retries(client.download)(m.sub_url)
                except Exception as exc:  # noqa: BLE001
                    m.status = "failed"
                    GLib.idle_add(self._log, f"download failed: {m.video.name}: {exc}")
                    GLib.idle_add(self._refresh_match_row, m)
                    GLib.idle_add(self._bar.set_progress, i / total)
                    continue

                target = target_subtitle_path(
                    m.video.path, m.sub_ext or ".srt", lang_tag
                )
                try:
                    target.write_bytes(blob)
                except OSError as exc:
                    m.status = "failed"
                    GLib.idle_add(self._log, f"write failed: {target}: {exc}")
                    GLib.idle_add(self._refresh_match_row, m)
                    GLib.idle_add(self._bar.set_progress, i / total)
                    continue

                m.status = "downloaded"
                GLib.idle_add(self._log, f"saved {target.name}")
                GLib.idle_add(self._refresh_match_row, m)

                if do_sync:
                    m.status = "syncing"
                    GLib.idle_add(self._refresh_match_row, m)
                    GLib.idle_add(
                        self._bar.set_progress_text,
                        f"{i}/{total} · syncing {m.video.name}",
                    )
                    try:
                        sync_mod.sync_subtitle(m.video.path, target)
                        m.status = "synced"
                        GLib.idle_add(self._log, f"synced {target.name}")
                    except Exception as exc:  # noqa: BLE001
                        m.status = "failed"
                        msg = getattr(exc, "stderr", "") or str(exc)
                        GLib.idle_add(self._log, f"sync failed: {target.name}: {msg}")
                    GLib.idle_add(self._refresh_match_row, m)

                GLib.idle_add(self._bar.set_progress, i / total)

        def on_done(_v, error: Exception | None) -> None:
            self._running = False
            self._cancel = None
            self._bar.end()
            if error is not None:
                self._handle_error(error)
                self._update_state()
                return
            n_ok = sum(
                1 for m in self.state.matches if m.status in ("downloaded", "synced")
            )
            n_fail = sum(1 for m in self.state.matches if m.status == "failed")
            msg = f"{n_ok} saved"
            if n_fail:
                msg += f", {n_fail} failed"
            toast = Adw.Toast(title=msg, timeout=5)
            if self.state.folder:
                toast.set_button_label("Open folder")
                toast.connect("button-clicked", lambda *_: self._open_in_filemanager())
            self._win.toaster.add_toast(toast)
            self._update_state()

        run_in_thread(work, on_done)

    def _refresh_match_row(self, match: Match) -> None:
        for i in range(self._match_store.get_n_items()):
            item: MatchItem = self._match_store.get_item(i)
            if item.match is match:
                self._match_store.items_changed(i, 1, 1)
                break

    def _open_in_filemanager(self) -> None:
        if not self.state.folder:
            return
        self._win.reveal_path(self.state.folder)

    # ------------------------------------------------------------------
    # API key & client
    # ------------------------------------------------------------------

    def _ensure_client(self) -> JimakuClient | None:
        if self._client is not None:
            return self._client
        if not self.config.api_key:
            self.prompt_for_api_key()
            return None
        try:
            self._client = JimakuClient(self.config.api_key)
        except AuthError as exc:
            self._handle_error(exc)
            return None
        return self._client

    def prompt_for_api_key(self) -> None:
        dialog = Adw.AlertDialog(
            heading="Jimaku API key",
            body=(
                "Subby uses jimaku.cc to fetch Japanese subtitles. "
                "Generate a key on your jimaku.cc account page and paste it below."
            ),
        )
        entry = Gtk.PasswordEntry(show_peek_icon=True)
        entry.set_text(self.config.api_key or "")
        entry.set_margin_top(8)
        entry.set_margin_bottom(8)
        entry.set_margin_start(8)
        entry.set_margin_end(8)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Save")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def on_response(_d: Adw.AlertDialog, response: str) -> None:
            if response != "save":
                return
            key = entry.get_text().strip()
            self.config.api_key = key
            self.config.save()
            self._client = None
            self._toast("API key saved." if key else "API key cleared.")

        dialog.connect("response", on_response)
        dialog.present(self._win)
