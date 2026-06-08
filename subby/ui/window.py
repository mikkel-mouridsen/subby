"""The application window: the shell that hosts the three tabs and provides the
shared services (toasts, log, error handling, reveal-in-files) they call into.
"""

from __future__ import annotations

import traceback
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from ..asbplayer import AsbPlayerError, AsbPlayerServer
from ..jimaku import AuthError, JimakuError
from ..library import Library
from . import onboarding
from .generate_tab import GenerateTab
from .jimaku_tab import JimakuTab
from .library_tab import LibraryTab
from .style import install_css
from .subplz_tab import SubPlzTab


class SubbyWindow(Adw.ApplicationWindow):
    def __init__(self, app) -> None:
        super().__init__(application=app)
        self.app = app
        self.config = app.config
        self.library = Library()
        self.asbplayer = AsbPlayerServer(self.config.asbplayer_port)
        self._log_buf = Gtk.TextBuffer()

        install_css()
        self.set_title("Subby")
        self.set_default_size(1100, 740)

        self._build()
        self._start_asbplayer_server()

        # First launch: show the welcome + health check (which also collects the
        # API key). After that, only nudge for a missing key.
        if not self.config.onboarded:
            GLib.idle_add(lambda: onboarding.present_setup(self, first_run=True))
        elif not self.config.api_key:
            GLib.idle_add(self.jimaku.prompt_for_api_key)

    # ------------------------------------------------------------------
    # Shared services used by the tabs
    # ------------------------------------------------------------------

    def toast(self, msg: str) -> None:
        self.toaster.add_toast(Adw.Toast(title=msg, timeout=4))

    def log(self, msg: str) -> None:
        end = self._log_buf.get_end_iter()
        self._log_buf.insert(end, msg + "\n")

    def _start_asbplayer_server(self) -> None:
        try:
            used_fallback = self.asbplayer.start()
            self.log(f"asbplayer server listening on {self.asbplayer.ws_url}")
            if used_fallback:
                self.toast(
                    f"asbplayer port {self.asbplayer.preferred_port} was busy — "
                    f"using {self.asbplayer.port}. Point asbplayer at "
                    f"{self.asbplayer.ws_url}."
                )
        except AsbPlayerError as exc:
            self.log(f"asbplayer server: {exc}")
            self.toast(str(exc))

    def send_to_asbplayer(self, srt_path: Path) -> None:
        try:
            self.asbplayer.send_subtitle(Path(srt_path))
            self.toast("Sent to asbplayer.")
        except AsbPlayerError as exc:
            self.toast(str(exc))
            self.log(f"asbplayer send failed: {exc}")

    def reveal_path(self, path: Path) -> None:
        if path.is_dir():
            target = path
        elif path.exists():
            target = path.parent
        else:
            target = path
        try:
            Gio.AppInfo.launch_default_for_uri(
                Gio.File.new_for_path(str(target)).get_uri(), None
            )
        except GLib.Error as exc:
            self.toast(f"Couldn't open: {exc.message}")

    def handle_error(self, exc: BaseException) -> None:
        if isinstance(exc, AuthError):
            self.toast("Authentication failed — check API key.")
            self.jimaku.prompt_for_api_key()
            return
        if isinstance(exc, JimakuError):
            self.toast(str(exc))
            self.log(f"error: {exc}")
            return
        self.toast(f"Unexpected error: {exc}")
        self.log("error:\n" + "".join(traceback.format_exception(exc)))

    # ------------------------------------------------------------------
    # Structure
    # ------------------------------------------------------------------

    def _build(self) -> None:
        self.toaster = Adw.ToastOverlay()
        self.set_content(self.toaster)

        toolbar = Adw.ToolbarView()
        self.toaster.set_child(toolbar)

        self._view_stack = Adw.ViewStack()

        self._header = self._build_header()
        toolbar.add_top_bar(self._header)

        self.jimaku = JimakuTab(self)
        self.generate = GenerateTab(self)
        self.subplz = SubPlzTab(self)
        self.library_tab = LibraryTab(self)
        self._view_stack.add_titled_with_icon(
            self.jimaku, "jimaku", "Download", "folder-download-symbolic"
        )
        self._view_stack.add_titled_with_icon(
            self.generate, "generate", "Generate", "audio-input-microphone-symbolic"
        )
        self._view_stack.add_titled_with_icon(
            self.subplz, "subplz", "Read-Along", "accessories-text-editor-symbolic"
        )
        self._view_stack.add_titled_with_icon(
            self.library_tab, "library", "Library", "folder-documents-symbolic"
        )
        toolbar.set_content(self._view_stack)

        self._switcher.set_stack(self._view_stack)

        # Adaptive: on narrow windows, drop the header switcher and reveal a
        # bottom view-switcher bar instead.
        self._switcher_bar = Adw.ViewSwitcherBar()
        self._switcher_bar.set_stack(self._view_stack)
        toolbar.add_bottom_bar(self._switcher_bar)

        bp = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse("max-width: 600sp")
        )
        bp.add_setter(self._switcher, "visible", False)
        bp.add_setter(self._switcher_bar, "reveal", True)
        bp.add_setter(self._header, "title-widget", self._window_title)
        self.add_breakpoint(bp)

        self._view_stack.connect(
            "notify::visible-child-name", lambda *_: self._on_tab_changed()
        )

        self._install_actions()
        self._install_drop_target()

    def _build_header(self) -> Adw.HeaderBar:
        header = Adw.HeaderBar()

        self._switcher = Adw.ViewSwitcher()
        self._switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(self._switcher)
        self._window_title = Adw.WindowTitle(title="Subby", subtitle="")

        menu = Gio.Menu()
        menu.append("Open folder…", "win.open-folder")
        menu.append("Open files…", "win.open-files")
        menu.append("Show log…", "win.show-log")
        section = Gio.Menu()
        section.append("Set API key…", "win.set-api-key")
        section.append("Setup check…", "win.setup-check")
        section.append("Settings…", "win.preferences")
        section.append("Keyboard shortcuts", "win.show-help-overlay")
        section.append("About Subby", "win.about")
        menu.append_section(None, section)
        menu_btn = Gtk.MenuButton(icon_name="open-menu-symbolic")
        menu_btn.set_menu_model(menu)
        header.pack_end(menu_btn)

        return header

    def _install_actions(self) -> None:
        for name, handler in (
            ("open-folder", self._action_open_folder),
            ("open-files", self._action_open_files),
            ("set-api-key", lambda: self.jimaku.prompt_for_api_key()),
            ("setup-check", lambda: onboarding.present_setup(self, first_run=False)),
            ("preferences", self._show_settings),
            ("show-log", self._show_log),
            ("show-help-overlay", self._show_shortcuts),
            ("about", self._show_about),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_a, h=handler: h())
            self.add_action(action)

    def _action_open_folder(self) -> None:
        self._view_stack.set_visible_child_name("jimaku")
        self.jimaku.pick_folder()

    def _action_open_files(self) -> None:
        self._view_stack.set_visible_child_name("jimaku")
        self.jimaku.pick_files()

    def _install_drop_target(self) -> None:
        list_drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        list_drop.connect("drop", self._on_drop_files)
        self.add_controller(list_drop)

        file_drop = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        file_drop.connect("drop", self._on_drop)
        self.add_controller(file_drop)

    # ------------------------------------------------------------------
    # Drag-and-drop (routed to the active tab)
    # ------------------------------------------------------------------

    def _on_drop(self, _target: Gtk.DropTarget, value, _x: float, _y: float) -> bool:
        if not isinstance(value, Gio.File):
            return False
        path = value.get_path()
        if not path:
            return False
        p = Path(path)
        name = self._view_stack.get_visible_child_name()
        if name == "subplz":
            if p.is_dir():
                self.subplz.add_folders([p])
                return True
            return False
        if name == "generate":
            if p.is_file():
                self.generate.add_paths([p])
                return True
            return False
        if p.is_dir():
            self.jimaku.load_folder(p)
            return True
        if p.exists():
            self.jimaku.load_files([p])
            return True
        return False

    def _on_drop_files(self, _target: Gtk.DropTarget, value, _x: float, _y: float) -> bool:
        try:
            gfiles = list(value.get_files())
        except AttributeError:
            return False
        paths: list[Path] = []
        for gfile in gfiles:
            p = gfile.get_path() if gfile else None
            if p:
                paths.append(Path(p))
        if not paths:
            return False
        name = self._view_stack.get_visible_child_name()
        if name == "subplz":
            folders = [p for p in paths if p.is_dir()]
            if not folders:
                self.toast("Drop a folder containing audio + text.")
                return False
            self.subplz.add_folders(folders)
            return True
        if name == "generate":
            files = [p for p in paths if p.is_file()]
            if not files:
                return False
            self.generate.add_paths(files)
            return True
        if len(paths) == 1 and paths[0].is_dir():
            self.jimaku.load_folder(paths[0])
            return True
        files = [p for p in paths if p.is_file()]
        if not files:
            return False
        self.jimaku.load_files(files)
        return True

    def _on_tab_changed(self) -> None:
        name = self._view_stack.get_visible_child_name()
        if name == "generate":
            self.generate.on_shown()
        elif name == "subplz":
            self.subplz.on_shown()
        elif name == "library":
            self.library_tab.on_shown()

    # ------------------------------------------------------------------
    # Shared dialogs
    # ------------------------------------------------------------------

    def _show_settings(self) -> None:
        dialog = Adw.PreferencesDialog()
        dialog.set_title("Settings")

        page = Adw.PreferencesPage(title="General", icon_name="emblem-system-symbolic")

        fgroup = Adw.PreferencesGroup(
            title="Filenames",
            description=(
                "What to do when a generated subtitle name is too long for the "
                "filesystem."
            ),
        )
        modes = ["truncate", "video_id", "ask"]
        labels = ["Truncate to fit", "Use the video ID (YouTube)", "Ask each time"]
        combo = Adw.ComboRow(title="When a name is too long")
        combo.set_model(Gtk.StringList.new(labels))
        try:
            combo.set_selected(modes.index(self.config.long_filename_mode))
        except ValueError:
            combo.set_selected(0)

        def on_mode(row: Adw.ComboRow, _param) -> None:
            idx = row.get_selected()
            if 0 <= idx < len(modes):
                self.config.long_filename_mode = modes[idx]
                self.config.save()

        combo.connect("notify::selected", on_mode)
        fgroup.add(combo)
        page.add(fgroup)

        ygroup = Adw.PreferencesGroup(
            title="YouTube",
            description=(
                "Cookies used to get past YouTube’s “confirm you’re not a bot” "
                "check. A cookies file takes precedence over the browser."
            ),
        )
        browser_row = Adw.EntryRow(title="Cookies browser")
        browser_row.set_text(self.config.youtube_cookies_browser)

        def on_browser(row: Adw.EntryRow) -> None:
            self.config.youtube_cookies_browser = row.get_text().strip()
            self.config.save()

        browser_row.connect("changed", on_browser)

        file_row = Adw.EntryRow(title="Cookies file")
        file_row.set_text(self.config.youtube_cookies_file)

        def on_file(row: Adw.EntryRow) -> None:
            self.config.youtube_cookies_file = row.get_text().strip()
            self.config.save()

        file_row.connect("changed", on_file)

        ygroup.add(browser_row)
        ygroup.add(file_row)
        page.add(ygroup)

        connected = self.asbplayer.client_count
        status = (
            f"Connected ({connected} client{'s' if connected != 1 else ''})."
            if connected
            else "Waiting for asbplayer to connect."
            if self.asbplayer.is_running
            else "Server failed to start — the port may be in use."
        )
        agroup = Adw.PreferencesGroup(
            title="asbplayer",
            description=(
                "Subby hosts a WebSocket server that asbplayer connects to. In "
                "asbplayer’s settings, enable the WebSocket client and point it at "
                f"{self.asbplayer.ws_url}. Then “Send to asbplayer” pushes a "
                "subtitle onto the video asbplayer is attached to.\n\n"
                f"Status: {status}"
            ),
        )
        port_row = Adw.SpinRow(
            title="Server port",
            subtitle="Restart Subby after changing this.",
            adjustment=Gtk.Adjustment(
                lower=1024, upper=65535, step_increment=1, value=self.config.asbplayer_port
            ),
        )

        def on_port(row: Adw.SpinRow, _param) -> None:
            self.config.asbplayer_port = int(row.get_value())
            self.config.save()

        port_row.connect("notify::value", on_port)
        agroup.add(port_row)
        page.add(agroup)

        dialog.add(page)
        dialog.present(self)

    def _show_about(self) -> None:
        from .. import __version__
        from .app import APP_ID

        repo = "https://github.com/mikkel-mouridsen/subby"
        about = Adw.AboutDialog(
            application_name="Subby",
            application_icon=APP_ID,
            developer_name="Mikkel Mouridsen",
            version=__version__,
            comments=(
                "Download Japanese anime subtitles from Jimaku, generate them "
                "from audio with Whisper, sync them, and send them to asbplayer."
            ),
            website=repo,
            issue_url=f"{repo}/issues",
            license_type=Gtk.License.MIT_X11,
            developers=["Mikkel Mouridsen"],
            copyright="© 2026 Mikkel Mouridsen",
        )
        about.present(self)

    def _show_log(self) -> None:
        dialog = Adw.Dialog()
        dialog.set_title("Activity log")
        dialog.set_content_width(640)
        dialog.set_content_height(420)

        toolbar = Adw.ToolbarView()
        dialog.set_child(toolbar)
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        view = Gtk.TextView(
            buffer=self._log_buf,
            editable=False,
            cursor_visible=False,
            monospace=True,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
        )
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(view)
        toolbar.set_content(scroll)
        dialog.present(self)

    def _show_shortcuts(self) -> None:
        dialog = Adw.PreferencesDialog()
        dialog.set_title("Keyboard shortcuts")
        page = Adw.PreferencesPage(title="Shortcuts", icon_name="preferences-desktop-keyboard-symbolic")
        group = Adw.PreferencesGroup(title="General")
        for accel, title in (
            ("Ctrl + O", "Open folder"),
            ("Ctrl + Shift + O", "Open files"),
            ("Ctrl + L", "Show activity log"),
            ("Ctrl + ,", "Settings"),
            ("Ctrl + W", "Close window"),
        ):
            row = Adw.ActionRow(title=title)
            chip = Gtk.Label(label=accel)
            chip.add_css_class("dim-label")
            chip.add_css_class("subby-filename")
            chip.set_valign(Gtk.Align.CENTER)
            row.add_suffix(chip)
            group.add(row)
        page.add(group)
        dialog.add(page)
        dialog.present(self)
