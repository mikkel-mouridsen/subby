"""The Read-Along (SubPlz) alignment tab as a self-contained widget."""

from __future__ import annotations

import threading
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from .. import subplz as subplz_mod
from ..subplz import (
    InstallError,
    SubPlzError,
    SubPlzJob,
    SubPlzMissing,
    SubPlzOptions,
)
from . import cells
from .actionbar import ActionBar, options_button
from .helpers import fmt_duration, run_in_thread
from .models import (
    SUBPLZ_MODELS,
    SUBPLZ_STATUS_ICONS,
    SUBPLZ_STATUS_LABELS,
    SubPlzJobItem,
)


class SubPlzTab(Gtk.Box):
    def __init__(self, win) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._win = win
        self.config = win.config

        self._jobs: list[SubPlzJob] = []
        self._items: dict[int, SubPlzJobItem] = {}
        self._running = False
        self._cancel: threading.Event | None = None
        self._installing = False

        self._build()
        self._sync_status_label()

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
        top = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            margin_top=12,
            margin_bottom=12,
            margin_start=12,
            margin_end=12,
        )

        add_btn = Gtk.Button.new_with_label("Add folder…")
        add_btn.add_css_class("suggested-action")
        add_btn.connect("clicked", lambda *_: self._on_add_folder())
        top.append(add_btn)

        clear_btn = Gtk.Button.new_from_icon_name("edit-clear-all-symbolic")
        clear_btn.set_tooltip_text("Clear the queue")
        clear_btn.add_css_class("flat")
        clear_btn.connect("clicked", lambda *_: self._on_clear())
        top.append(clear_btn)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        top.append(spacer)

        self._status_label = Gtk.Label(label="")
        self._status_label.add_css_class("dim-label")
        self._status_label.set_ellipsize(2)
        self._status_label.set_max_width_chars(60)
        top.append(self._status_label)

        self._install_btn = Gtk.Button.new_with_label("Install SubPlz")
        self._install_btn.add_css_class("suggested-action")
        self._install_btn.set_tooltip_text(
            "Run `uv tool install --python 3.11 git+…/SubPlz.git` "
            "(downloads ~1–2 GB of model + ML deps)"
        )
        self._install_btn.set_visible(False)
        self._install_btn.connect("clicked", lambda *_: self._on_install())
        top.append(self._install_btn)
        self.append(top)

        # Queue table ---------------------------------------------------
        self._store = Gio.ListStore.new(SubPlzJobItem)
        self._view = Gtk.ColumnView(model=Gtk.NoSelection.new(self._store))
        self._view.add_css_class("data-table")
        self._view.set_show_row_separators(True)
        self._view.set_vexpand(True)
        cells.add_reactive_column(self._view, "Folder", self._render_folder, expand=True)
        cells.add_column(self._view, "Pair", self._render_pair, fixed_width=170)
        cells.add_reactive_column(self._view, "Status", self._render_status, fixed_width=170)
        cells.add_reactive_column(self._view, "Progress", self._render_progress, fixed_width=230)
        cells.add_reactive_column(self._view, "Output", self._render_output, expand=True)
        cells.add_reactive_column(self._view, "", self._render_actions, fixed_width=84)

        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
        )
        scroll.set_child(self._view)

        self._stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        empty = Adw.StatusPage(
            icon_name="accessories-text-editor-symbolic",
            title="Generate read-along subtitles",
            description=(
                "Drop a folder containing an audiobook (m4b, mp3, …) and a "
                "matching ebook or text file (epub, txt, srt) — SubPlz will "
                "align them and produce a synced .srt next to the audio."
            ),
        )
        empty.set_vexpand(True)
        self._stack.add_named(empty, "empty")
        self._stack.add_named(scroll, "queue")
        self._stack.set_vexpand(True)
        self.append(self._stack)

        # Action bar ----------------------------------------------------
        self._bar = ActionBar(
            primary_label="Start",
            on_primary=self._on_start,
            on_cancel=self._on_cancel,
        )
        opt_btn, opt_box = options_button("Alignment options")

        model_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        model_row.append(Gtk.Label(label="Model"))
        self._model_drop = Gtk.DropDown.new_from_strings(list(SUBPLZ_MODELS))
        self._model_drop.set_hexpand(True)
        if self.config.subplz_model in SUBPLZ_MODELS:
            self._model_drop.set_selected(SUBPLZ_MODELS.index(self.config.subplz_model))
        self._model_drop.connect("notify::selected", lambda *_: self._on_model_changed())
        model_row.append(self._model_drop)
        opt_box.append(model_row)

        lang_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        lang_row.append(Gtk.Label(label="Language suffix"))
        self._lang_entry = Gtk.Entry()
        self._lang_entry.set_text(self.config.subplz_lang_ext or "ja")
        self._lang_entry.set_max_length(8)
        self._lang_entry.set_width_chars(6)
        self._lang_entry.set_tooltip_text(
            "Language extension suffix for the produced .srt (e.g. ja, en)"
        )
        self._lang_entry.connect("changed", lambda *_: self._on_lang_changed())
        lang_row.append(self._lang_entry)
        opt_box.append(lang_row)

        self._overwrite_chk = Gtk.CheckButton(label="Overwrite existing")
        self._overwrite_chk.set_active(self.config.subplz_overwrite)
        self._overwrite_chk.connect("toggled", lambda *_: self._on_toggle_overwrite())
        opt_box.append(self._overwrite_chk)

        self._grouping_chk = Gtk.CheckButton(label="Respect grouping")
        self._grouping_chk.set_active(self.config.subplz_respect_grouping)
        self._grouping_chk.set_tooltip_text(
            "Keep SubPlz's default sentence/line grouping; uncheck to allow "
            "finer-grained splits."
        )
        self._grouping_chk.connect("toggled", lambda *_: self._on_toggle_grouping())
        opt_box.append(self._grouping_chk)

        self._bar.add_option(opt_btn)
        self.append(self._bar)

    # ------------------------------------------------------------------
    # Column renderers
    # ------------------------------------------------------------------

    def _render_folder(self, item: Gtk.ListItem, gi: SubPlzJobItem) -> None:
        cells.set_label(
            item,
            gi.job.display_name,
            tooltip=str(gi.job.folder),
            heading=gi.job.status == "running",
        )

    def _render_pair(self, item: Gtk.ListItem, gi: SubPlzJobItem) -> None:
        audio, text = subplz_mod.scan_folder(gi.job.folder)
        a_exts = sorted({p.suffix.lower().lstrip(".") for p in audio}) or ["—"]
        t_exts = sorted({p.suffix.lower().lstrip(".") for p in text}) or ["—"]
        cells.set_label(
            item,
            f"{', '.join(a_exts)} · {', '.join(t_exts)}",
            tooltip=f"audio: {len(audio)} file(s)\ntext: {len(text)} file(s)",
            dim=True,
        )

    def _render_status(self, item: Gtk.ListItem, gi: SubPlzJobItem) -> None:
        status = gi.job.status
        icon_name, css = SUBPLZ_STATUS_ICONS.get(
            status, ("dialog-question-symbolic", None)
        )
        label_text = SUBPLZ_STATUS_LABELS.get(status, status)
        if status == "done":
            label_text = f"Done · {fmt_duration(gi.job.elapsed)}"
        elif status == "running" and gi.job.elapsed > 0:
            label_text = f"{label_text}  {fmt_duration(gi.job.elapsed)}"
        elif status == "failed":
            label_text = "Failed"
        tooltip = gi.job.error if status == "failed" and gi.job.error else ""
        cells.set_status(item, icon_name, css, label_text, tooltip=tooltip)

    _PROGRESS_IDLE_TEXT = {
        "pending": "Queued",
        "done": "Complete",
        "failed": "—",
        "cancelled": "—",
    }

    def _render_progress(self, item: Gtk.ListItem, gi: SubPlzJobItem) -> None:
        box: Gtk.Box = item.get_child()
        cells.clear(box)
        job = gi.job
        if job.status == "running":
            bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True)
            bar.set_fraction(max(0.0, min(1.0, job.progress)))
            bar.set_show_text(True)
            bar.set_text(job.progress_message or "aligning…")
            box.append(bar)
            return
        label = Gtk.Label(label=self._PROGRESS_IDLE_TEXT.get(job.status, ""), xalign=0)
        label.add_css_class("dim-label")
        box.append(label)

    def _render_actions(self, item: Gtk.ListItem, gi: SubPlzJobItem) -> None:
        box: Gtk.Box = item.get_child()
        cells.clear(box)
        job = gi.job
        if self._running and job.status == "running":
            return
        if job.status in ("failed", "cancelled"):
            box.append(
                self._row_button(
                    "view-refresh-symbolic", "Retry", lambda j=job: self._retry_job(j)
                )
            )
        box.append(
            self._row_button(
                "list-remove-symbolic",
                "Remove from queue",
                lambda j=job: self._remove_job(j),
            )
        )

    def _row_button(self, icon: str, tooltip: str, on_click) -> Gtk.Button:
        btn = Gtk.Button.new_from_icon_name(icon)
        btn.add_css_class("flat")
        btn.set_valign(Gtk.Align.CENTER)
        btn.set_tooltip_text(tooltip)
        btn.connect("clicked", lambda *_: on_click())
        return btn

    def _remove_job(self, job: SubPlzJob) -> None:
        if self._running and job.status == "running":
            self._toast("That job is running — cancel the run first.")
            return
        item = self._items.pop(id(job), None)
        if job in self._jobs:
            self._jobs.remove(job)
        if item is not None:
            found, pos = self._store.find(item)
            if found:
                self._store.remove(pos)
        self._update_state()

    def _retry_job(self, job: SubPlzJob) -> None:
        job.status = "pending"
        job.progress = 0.0
        job.progress_message = ""
        job.error = ""
        job.output_paths = []
        job.started_at = 0.0
        job.finished_at = 0.0
        self._refresh_row(job)
        self._update_state()

    def _render_output(self, item: Gtk.ListItem, gi: SubPlzJobItem) -> None:
        box: Gtk.Box = item.get_child()
        cells.clear(box)
        if not gi.job.output_paths:
            label = Gtk.Label(label="—", xalign=0)
            label.add_css_class("dim-label")
            box.append(label)
            return
        first = gi.job.output_paths[0]
        more = len(gi.job.output_paths) - 1
        text = first.name + (f"  (+{more} more)" if more else "")
        label = Gtk.Label(label=text, xalign=0)
        label.set_ellipsize(2)
        label.set_hexpand(True)
        label.add_css_class("subby-filename")
        label.set_tooltip_text("\n".join(str(p) for p in gi.job.output_paths))
        box.append(label)
        box.append(
            cells.reveal_button(
                "Reveal in file manager", lambda p=first: self._win.reveal_path(p)
            )
        )

    # ------------------------------------------------------------------
    # Queue handlers
    # ------------------------------------------------------------------

    def _on_add_folder(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Pick an audiobook folder")
        if self.config.subplz_last_folder:
            try:
                dialog.set_initial_folder(
                    Gio.File.new_for_path(self.config.subplz_last_folder)
                )
            except GLib.Error:
                pass
        dialog.select_folder(self._win, None, self._on_folder_picked)

    def _on_folder_picked(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            f = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if f is None:
            return
        path = f.get_path()
        if not path:
            return
        self.add_folders([Path(path)])

    def add_folders(self, folders: list[Path]) -> None:
        added = 0
        for folder in folders:
            if not folder.is_dir():
                self._toast(f"Not a folder: {folder}")
                continue
            if any(j.folder == folder and j.status == "pending" for j in self._jobs):
                continue
            audio, text = subplz_mod.scan_folder(folder)
            if not audio:
                self._toast(f"No audio in {folder.name}")
                continue
            if not text:
                self._toast(f"No text/ebook in {folder.name}")
                continue
            job = SubPlzJob(folder=folder)
            item = SubPlzJobItem(job)
            self._jobs.append(job)
            self._items[id(job)] = item
            self._store.append(item)
            added += 1
            self.config.subplz_last_folder = str(folder.parent)
        if added:
            self.config.save()
            self._toast(f"Queued {added} folder(s).")
        self._update_state()

    def _on_clear(self) -> None:
        if self._running:
            self._toast("Wait for the current run to finish first.")
            return
        self._jobs.clear()
        self._items.clear()
        self._store.remove_all()
        self._update_state()

    def _on_model_changed(self) -> None:
        idx = self._model_drop.get_selected()
        if idx == Gtk.INVALID_LIST_POSITION or not (0 <= idx < len(SUBPLZ_MODELS)):
            return
        chosen = SUBPLZ_MODELS[idx]
        if chosen != self.config.subplz_model:
            self.config.subplz_model = chosen
            self.config.save()

    def _on_lang_changed(self) -> None:
        text = self._lang_entry.get_text().strip()
        if text and text != self.config.subplz_lang_ext:
            self.config.subplz_lang_ext = text
            self.config.save()

    def _on_toggle_overwrite(self) -> None:
        val = self._overwrite_chk.get_active()
        if val != self.config.subplz_overwrite:
            self.config.subplz_overwrite = val
            self.config.save()

    def _on_toggle_grouping(self) -> None:
        val = self._grouping_chk.get_active()
        if val != self.config.subplz_respect_grouping:
            self.config.subplz_respect_grouping = val
            self.config.save()

    def _sync_status_label(self) -> None:
        msg = subplz_mod.status_message(self.config.subplz_path)
        if self._installing:
            msg = "Installing SubPlz via uv… (see Show log for output)"
        self._status_label.set_text(f"SubPlz: {msg}")
        self._status_label.set_tooltip_text(msg)
        self._update_state()

    def on_shown(self) -> None:
        self._sync_status_label()

    def _update_state(self) -> None:
        has_jobs = len(self._jobs) > 0
        self._stack.set_visible_child_name("queue" if has_jobs else "empty")
        any_pending = any(j.status == "pending" for j in self._jobs)
        available = subplz_mod.is_available(self.config.subplz_path)
        self._bar.primary_btn.set_sensitive(
            any_pending and not self._running and available and not self._installing
        )
        if self._bar.cancel_btn is not None:
            self._bar.cancel_btn.set_sensitive(
                self._running and not self._installing
            )
        show_install = (
            not available
            and subplz_mod.uv_available()
            and not self._installing
        )
        self._install_btn.set_visible(show_install)
        self._install_btn.set_sensitive(show_install)

    def _refresh_row(self, job: SubPlzJob) -> None:
        item = self._items.get(id(job))
        if item is not None:
            item.bump()

    # ------------------------------------------------------------------
    # Install
    # ------------------------------------------------------------------

    def _on_install(self) -> None:
        if self._installing:
            return
        if not subplz_mod.uv_available():
            self._toast("uv binary not found — install uv first.")
            return
        self._installing = True
        self._sync_status_label()
        self._log("subplz: installing via `uv tool install --python 3.11 …`")
        self._toast("Installing SubPlz — this can take several minutes.")
        self._bar.reveal_progress("Installing SubPlz…")
        self._bar.progress.pulse()

        def pulse() -> bool:
            if not self._installing:
                return False
            self._bar.progress.pulse()
            return True

        GLib.timeout_add(200, pulse)

        def work() -> None:
            subplz_mod.install_via_uv(
                on_log=lambda line: GLib.idle_add(
                    self._log, f"[subplz install] {line}"
                ),
            )

        def on_done(_v, error: Exception | None) -> None:
            self._installing = False
            self._bar.hide_progress()
            self._sync_status_label()
            if isinstance(error, InstallError):
                self._toast(f"Install failed: {error}")
                self._log(f"subplz install failed: {error}")
                return
            if error is not None:
                self._handle_error(error)
                return
            self._toast("SubPlz installed.")
            self._log("subplz install complete")

        run_in_thread(work, on_done)

    # ------------------------------------------------------------------
    # Run lifecycle
    # ------------------------------------------------------------------

    def _on_cancel(self) -> None:
        if not self._running:
            return
        if self._cancel is not None:
            self._cancel.set()
        self._toast("Cancelling…")
        if self._bar.cancel_btn is not None:
            self._bar.cancel_btn.set_sensitive(False)

    def _on_start(self) -> None:
        if self._running:
            return
        if not subplz_mod.is_available(self.config.subplz_path):
            self._toast(subplz_mod.status_message(self.config.subplz_path))
            return
        if not any(j.status == "pending" for j in self._jobs):
            self._toast("Queue is empty.")
            return

        opts = SubPlzOptions(
            model=self.config.subplz_model or "tiny",
            lang_ext=(self.config.subplz_lang_ext or "ja"),
            overwrite=self.config.subplz_overwrite,
            respect_grouping=self.config.subplz_respect_grouping,
        )
        override = self.config.subplz_path

        self._running = True
        self._cancel = threading.Event()
        self._update_state()
        self._bar.begin()

        def tick() -> bool:
            if not self._running:
                return False
            for j in self._jobs:
                if j.status == "running":
                    self._refresh_row(j)
            return True

        GLib.timeout_add(500, tick)

        def progress_for(job: SubPlzJob):
            def report(frac: float, msg: str) -> None:
                GLib.idle_add(self._refresh_row, job)
                GLib.idle_add(self._bar.set_progress, max(0.0, min(1.0, frac)))
                queued_left = sum(1 for j in self._jobs if j.status == "pending")
                tail = f" · {queued_left} queued" if queued_left else ""
                GLib.idle_add(
                    self._bar.set_progress_text,
                    f"{job.display_name[:48]} · {msg}{tail}",
                )

            return report

        def log_for(job: SubPlzJob):
            prefix = f"[subplz {job.display_name}] "

            def emit(line: str) -> None:
                GLib.idle_add(self._log, prefix + line)

            return emit

        def work() -> None:
            while True:
                if self._cancel is not None and self._cancel.is_set():
                    break
                next_job = next(
                    (j for j in self._jobs if j.status == "pending"), None
                )
                if next_job is None:
                    break
                GLib.idle_add(self._refresh_row, next_job)
                try:
                    subplz_mod.run_job(
                        next_job,
                        opts,
                        override_path=override,
                        on_progress=progress_for(next_job),
                        on_log=log_for(next_job),
                        cancel_event=self._cancel,
                    )
                    if next_job.status == "done":
                        GLib.idle_add(
                            self._log,
                            f"subplz produced {len(next_job.output_paths)} file(s) "
                            f"in {next_job.folder}",
                        )
                except SubPlzMissing as exc:
                    next_job.status = "failed"
                    next_job.error = str(exc)
                    GLib.idle_add(self._log, f"subplz missing: {exc}")
                except SubPlzError as exc:
                    GLib.idle_add(
                        self._log,
                        f"subplz failed: {next_job.display_name}: {exc}",
                    )
                except Exception as exc:  # noqa: BLE001
                    next_job.status = "failed"
                    next_job.error = f"{type(exc).__name__}: {exc}"
                    GLib.idle_add(
                        self._log,
                        f"subplz crashed: {next_job.display_name}: {exc}",
                    )
                GLib.idle_add(self._refresh_row, next_job)

        def on_done(_v, error: Exception | None) -> None:
            self._running = False
            self._cancel = None
            self._bar.end()
            self._update_state()
            if error is not None:
                self._handle_error(error)
                return
            n_ok = sum(1 for j in self._jobs if j.status == "done")
            n_fail = sum(1 for j in self._jobs if j.status == "failed")
            n_cancel = sum(1 for j in self._jobs if j.status == "cancelled")
            parts = [f"{n_ok} done"]
            if n_fail:
                parts.append(f"{n_fail} failed")
            if n_cancel:
                parts.append(f"{n_cancel} cancelled")
            self._toast(", ".join(parts))

        run_in_thread(work, on_done)
