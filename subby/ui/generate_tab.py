"""The Generate (Whisper transcription) tab as a self-contained widget."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from .. import youtube as yt_mod
from ..generate import (
    GenerateCancelled,
    GenerateError,
    GenerateJob,
    LongFilename,
    classify_path,
    default_output_dir,
    fit_filename,
    run_job,
)
from ..library import LibraryEntry
from ..transcribe import AVAILABLE_MODELS, MODEL_INFO, FasterWhisperBackend
from . import cells
from .actionbar import ActionBar, options_button
from .helpers import fmt_duration, run_in_thread
from .models import (
    GENERATE_STATUS_ICONS,
    GENERATE_STATUS_LABELS,
    GenerateJobItem,
)


class GenerateTab(Gtk.Box):
    def __init__(self, win) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._win = win
        self.config = win.config

        self._jobs: list[GenerateJob] = []
        # id(job) -> row wrapper, so progress callbacks can bump the right row
        # without scanning the store every tick.
        self._items: dict[int, GenerateJobItem] = {}
        self._running = False
        self._cancel: threading.Event | None = None
        self._backend: FasterWhisperBackend | None = None
        self._prompt_shown = False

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
        top = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            margin_top=12,
            margin_bottom=12,
            margin_start=12,
            margin_end=12,
        )

        add_files_btn = Gtk.Button.new_with_label("Add files…")
        add_files_btn.add_css_class("suggested-action")
        add_files_btn.connect("clicked", lambda *_: self._on_add_files())
        top.append(add_files_btn)

        self._url_entry = Gtk.Entry()
        self._url_entry.set_hexpand(True)
        self._url_entry.set_placeholder_text("Paste a YouTube URL and press Enter…")
        self._url_entry.connect("activate", lambda *_: self._on_add_url())
        top.append(self._url_entry)

        add_url_btn = Gtk.Button.new_with_label("Add URL")
        add_url_btn.connect("clicked", lambda *_: self._on_add_url())
        top.append(add_url_btn)

        clear_btn = Gtk.Button.new_from_icon_name("edit-clear-all-symbolic")
        clear_btn.set_tooltip_text("Clear the queue")
        clear_btn.add_css_class("flat")
        clear_btn.connect("clicked", lambda *_: self._on_clear())
        top.append(clear_btn)
        self.append(top)

        # Queue table ---------------------------------------------------
        self._store = Gio.ListStore.new(GenerateJobItem)
        self._view = Gtk.ColumnView(model=Gtk.NoSelection.new(self._store))
        self._view.add_css_class("data-table")
        self._view.set_show_row_separators(True)
        self._view.set_vexpand(True)
        cells.add_reactive_column(self._view, "Source", self._render_source, expand=True)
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
            icon_name="audio-input-microphone-symbolic",
            title="Generate Japanese subtitles",
            description=(
                "Add local video/audio files or paste a YouTube URL, "
                "then click Start to transcribe with Whisper. "
                "Output is plain .srt — drop it into ASBPlayer, mpv, or anywhere."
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
        opt_btn, opt_box = options_button("Output folder & model")

        out_row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        out_row.append(Gtk.Label(label="Output folder", xalign=0))
        out_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._outdir_label = Gtk.Label(xalign=0)
        self._outdir_label.set_ellipsize(2)
        self._outdir_label.set_hexpand(True)
        self._outdir_label.add_css_class("dim-label")
        out_inner.append(self._outdir_label)
        outdir_btn = Gtk.Button.new_from_icon_name("folder-open-symbolic")
        outdir_btn.add_css_class("flat")
        outdir_btn.set_tooltip_text("Change output folder")
        outdir_btn.connect("clicked", lambda *_: self._on_change_output_dir())
        out_inner.append(outdir_btn)
        out_row.append(out_inner)
        opt_box.append(out_row)

        model_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        model_row.append(Gtk.Label(label="Model"))
        self._model_drop = Gtk.DropDown.new_from_strings(list(AVAILABLE_MODELS))
        self._model_drop.set_hexpand(True)
        self._model_drop.connect("notify::selected", lambda *_: self._on_model_changed())
        model_row.append(self._model_drop)
        opt_box.append(model_row)

        self._bar.add_option(opt_btn)
        self.append(self._bar)

        self._sync_outdir_label()
        self._sync_model_drop()

    # ------------------------------------------------------------------
    # Column renderers
    # ------------------------------------------------------------------

    def _render_source(self, item: Gtk.ListItem, gi: GenerateJobItem) -> None:
        active = gi.job.status in ("preparing", "transcribing")
        cells.set_label(
            item, gi.job.display_name, tooltip=gi.job.source, heading=active
        )

    def _render_status(self, item: Gtk.ListItem, gi: GenerateJobItem) -> None:
        status = gi.job.status
        icon_name, css = GENERATE_STATUS_ICONS.get(
            status, ("dialog-question-symbolic", None)
        )
        label_text = GENERATE_STATUS_LABELS.get(status, status)
        if status == "done":
            label_text = f"Done · {fmt_duration(gi.job.elapsed)}"
        elif status == "failed" and gi.job.error:
            label_text = "Failed"
        elif status in ("preparing", "transcribing") and gi.job.elapsed > 0:
            label_text = f"{label_text}  {fmt_duration(gi.job.elapsed)}"
        tooltip = gi.job.error if status == "failed" and gi.job.error else ""
        cells.set_status(item, icon_name, css, label_text, tooltip=tooltip)

    # Per-status text for the Progress column when no live bar is shown, so a
    # finished row reads cleanly instead of leaving a stale full/empty bar.
    _PROGRESS_IDLE_TEXT = {
        "pending": "Queued",
        "done": "Complete",
        "cached": "From cache",
        "failed": "—",
        "cancelled": "—",
    }

    def _render_progress(self, item: Gtk.ListItem, gi: GenerateJobItem) -> None:
        box: Gtk.Box = item.get_child()
        cells.clear(box)
        job = gi.job
        if job.status in ("preparing", "transcribing"):
            bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True)
            bar.set_fraction(max(0.0, min(1.0, job.progress)))
            bar.set_show_text(True)
            bar.set_text(job.progress_message or "working…")
            box.append(bar)
            return
        label = Gtk.Label(label=self._PROGRESS_IDLE_TEXT.get(job.status, ""), xalign=0)
        label.add_css_class("dim-label")
        box.append(label)

    def _render_actions(self, item: Gtk.ListItem, gi: GenerateJobItem) -> None:
        box: Gtk.Box = item.get_child()
        cells.clear(box)
        job = gi.job
        # The active job is governed by the bottom Cancel button, not per-row.
        if self._running and job.status in ("preparing", "transcribing"):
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

    def _remove_job(self, job: GenerateJob) -> None:
        if self._running and job.status in ("preparing", "transcribing"):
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

    def _retry_job(self, job: GenerateJob) -> None:
        job.status = "pending"
        job.progress = 0.0
        job.progress_message = ""
        job.error = ""
        job.output_path = None
        job.started_at = 0.0
        job.finished_at = 0.0
        self._refresh_row(job)
        # If a run is in flight the worker re-scans for pending jobs and will
        # pick this one up; otherwise the user just clicks Start.
        self._update_state()

    def _render_output(self, item: Gtk.ListItem, gi: GenerateJobItem) -> None:
        box: Gtk.Box = item.get_child()
        cells.clear(box)
        if gi.job.output_path is None:
            label = Gtk.Label(label="—", xalign=0)
            label.add_css_class("dim-label")
            box.append(label)
            return
        label = Gtk.Label(label=gi.job.output_path.name, xalign=0)
        label.set_ellipsize(2)
        label.set_hexpand(True)
        label.add_css_class("subby-filename")
        label.set_tooltip_text(str(gi.job.output_path))
        box.append(label)
        box.append(
            self._asbplayer_button(
                lambda p=gi.job.output_path: self._send_to_asbplayer(p)
            )
        )
        box.append(
            cells.reveal_button(
                "Reveal in file manager",
                lambda p=gi.job.output_path: self._win.reveal_path(p),
            )
        )

    # ------------------------------------------------------------------
    # Queue handlers
    # ------------------------------------------------------------------

    def _on_add_files(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Pick video or audio files")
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
            self.add_paths(paths)

    def _enqueue(self, job: GenerateJob) -> None:
        """Append a job to the model and the id→row map in one place."""
        item = GenerateJobItem(job)
        self._jobs.append(job)
        self._items[id(job)] = item
        self._store.append(item)

    def add_paths(self, paths: list[Path]) -> None:
        added = 0
        for p in paths:
            if not p.is_file():
                continue
            kind = classify_path(p)
            if kind == "media":
                kind = "video"
            self._enqueue(GenerateJob(source=str(p), kind=kind))
            added += 1
        if added:
            self._toast(f"Queued {added} item(s).")
        self._update_state()

    def _on_add_url(self) -> None:
        url = self._url_entry.get_text().strip()
        if not url:
            return
        if not yt_mod.looks_like_url(url):
            self._toast("That doesn't look like a URL.")
            return
        if yt_mod.is_playlist_url(url):
            self._toast("Playlist URLs aren't supported — paste a single video URL.")
            return

        # Cache hit: if this video has already been generated, add it as a done
        # job pointing at the existing .srt instead of re-transcribing it.
        cached = self._win.library.find_by_video_id(yt_mod.youtube_video_id(url))
        if cached is not None:
            job = GenerateJob(
                source=url,
                kind="url",
                status="cached",
                progress=1.0,
                title=cached.title,
                video_id=cached.video_id,
                output_path=cached.path,
            )
            self._enqueue(job)
            self._url_entry.set_text("")
            self._toast("Already generated — loaded from cache.")
            self._update_state()
            return

        self._enqueue(GenerateJob(source=url, kind="url"))
        self._url_entry.set_text("")
        self._update_state()

    def _on_clear(self) -> None:
        if self._running:
            self._toast("Wait for the current run to finish first.")
            return
        self._jobs.clear()
        self._items.clear()
        self._store.remove_all()
        self._update_state()

    def _on_change_output_dir(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Pick output folder")
        current = self._get_output_dir()
        try:
            dialog.set_initial_folder(Gio.File.new_for_path(str(current)))
        except GLib.Error:
            pass
        dialog.select_folder(self._win, None, self._on_outdir_picked)

    def _on_outdir_picked(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            f = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if f is None:
            return
        path = f.get_path()
        if not path:
            return
        self.config.generate_output_dir = path
        self.config.save()
        self._sync_outdir_label()

    def _on_model_changed(self) -> None:
        idx = self._model_drop.get_selected()
        if idx == Gtk.INVALID_LIST_POSITION:
            return
        if 0 <= idx < len(AVAILABLE_MODELS):
            chosen = AVAILABLE_MODELS[idx]
            if chosen != self.config.whisper_model:
                self.config.whisper_model = chosen
                self.config.save()
                self._backend = None

    def _sync_outdir_label(self) -> None:
        path = self._get_output_dir()
        self._outdir_label.set_text(str(path))
        self._outdir_label.set_tooltip_text(str(path))

    def _sync_model_drop(self) -> None:
        model = self.config.whisper_model
        if model in AVAILABLE_MODELS:
            self._model_drop.set_selected(AVAILABLE_MODELS.index(model))

    def _get_output_dir(self) -> Path:
        if self.config.generate_output_dir:
            return Path(self.config.generate_output_dir)
        return default_output_dir()

    def _update_state(self) -> None:
        has_jobs = len(self._jobs) > 0
        self._stack.set_visible_child_name("queue" if has_jobs else "empty")
        any_pending = any(j.status == "pending" for j in self._jobs)
        self._bar.primary_btn.set_sensitive(
            any_pending and not self._running and bool(self.config.whisper_model)
        )

    def _refresh_row(self, job: GenerateJob) -> None:
        item = self._items.get(id(job))
        if item is not None:
            item.bump()

    def _ensure_backend(self) -> FasterWhisperBackend | None:
        if not self.config.whisper_model:
            self._show_model_picker(first_run=True)
            return None
        if self._backend is not None:
            return self._backend
        self._backend = FasterWhisperBackend(
            model=self.config.whisper_model,
            device=self.config.whisper_device or "auto",
        )
        return self._backend

    # ------------------------------------------------------------------
    # Library + asbplayer
    # ------------------------------------------------------------------

    def _record_in_library(self, job: GenerateJob) -> None:
        """Persist a finished job to the shared library index. Called on the
        worker thread right after run_job succeeds."""
        if job.output_path is None:
            return
        self._win.library.add(
            LibraryEntry(
                srt_path=str(job.output_path),
                title=job.display_name,
                kind=job.kind,
                created_at=time.time(),
                url=job.source if job.kind == "url" else None,
                video_id=job.video_id,
            )
        )

    def _asbplayer_button(self, on_click) -> Gtk.Button:
        btn = Gtk.Button.new_from_icon_name("send-to-symbolic")
        btn.add_css_class("flat")
        btn.set_valign(Gtk.Align.CENTER)
        btn.set_tooltip_text("Send to asbplayer")
        btn.connect("clicked", lambda *_: on_click())
        return btn

    def _send_to_asbplayer(self, srt_path: Path) -> None:
        self._win.send_to_asbplayer(srt_path)

    # ------------------------------------------------------------------
    # Run lifecycle
    # ------------------------------------------------------------------

    def on_shown(self) -> None:
        if not self._prompt_shown:
            self._prompt_shown = True
            if not self.config.whisper_model:
                self._show_model_picker(first_run=True)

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
        backend = self._ensure_backend()
        if backend is None:
            return
        if not any(j.status == "pending" for j in self._jobs):
            self._toast("Queue is empty.")
            return
        output_dir = self._get_output_dir()
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._toast(f"Output folder error: {exc}")
            return

        self._running = True
        self._cancel = threading.Event()
        run_done_at_start = sum(
            1 for j in self._jobs if j.status in ("done", "failed")
        )
        self._update_state()
        self._bar.begin()

        def tick() -> bool:
            if not self._running:
                return False
            for j in self._jobs:
                if j.status in ("preparing", "transcribing"):
                    self._refresh_row(j)
            return True

        GLib.timeout_add(500, tick)

        def progress_for(job: GenerateJob):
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
                    run_job(
                        next_job,
                        backend,
                        output_dir,
                        on_progress=progress_for(next_job),
                        cookies_browser=self.config.youtube_cookies_browser or None,
                        cookies_file=self.config.youtube_cookies_file or None,
                        on_long_filename=self._long_filename_policy(),
                        should_cancel=(
                            self._cancel.is_set if self._cancel is not None else None
                        ),
                    )
                    self._record_in_library(next_job)
                    GLib.idle_add(self._log, f"generated {next_job.output_path}")
                except GenerateCancelled:
                    GLib.idle_add(
                        self._log, f"generate cancelled: {next_job.display_name}"
                    )
                except GenerateError as exc:
                    GLib.idle_add(
                        self._log,
                        f"generate failed: {next_job.display_name}: {exc}",
                    )
                except Exception as exc:  # noqa: BLE001
                    next_job.status = "failed"
                    next_job.error = f"{type(exc).__name__}: {exc}"
                    GLib.idle_add(
                        self._log,
                        f"generate crashed: {next_job.display_name}: {exc}",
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
            settled = [j for j in self._jobs if j.status in ("done", "failed")]
            n_ok = max(0, sum(1 for j in settled if j.status == "done") - run_done_at_start)
            n_fail = sum(1 for j in settled if j.status == "failed")
            n_cancel = sum(1 for j in self._jobs if j.status == "cancelled")
            msg = f"{n_ok} generated"
            if n_fail:
                msg += f", {n_fail} failed"
            if n_cancel:
                msg += f", {n_cancel} cancelled"
            toast = Adw.Toast(title=msg, timeout=5)
            toast.set_button_label("Open folder")
            toast.connect(
                "button-clicked",
                lambda *_: self._win.reveal_path(self._get_output_dir()),
            )
            self._win.toaster.add_toast(toast)

        run_in_thread(work, on_done)

    # ------------------------------------------------------------------
    # Model picker + long-filename policy
    # ------------------------------------------------------------------

    def _show_model_picker(self, *, first_run: bool = False) -> None:
        dialog = Adw.AlertDialog(
            heading="Pick a Whisper model",
            body=(
                "Larger models are more accurate but slower and bigger to download. "
                "You can change this later from the Generate tab."
                if first_run
                else "Pick a different Whisper model. Models download on first use."
            ),
        )
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=4,
            margin_top=8,
            margin_bottom=8,
            margin_start=8,
            margin_end=8,
        )
        group = None
        radios: dict[str, Gtk.CheckButton] = {}
        for info in MODEL_INFO:
            radio = Gtk.CheckButton(
                label=f"{info.name}  ·  {info.size_label}  —  {info.notes}"
            )
            if group is None:
                group = radio
            else:
                radio.set_group(group)
            if info.name == (self.config.whisper_model or "small"):
                radio.set_active(True)
            box.append(radio)
            radios[info.name] = radio
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Use model")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def on_response(_d, response: str) -> None:
            if response != "save":
                return
            picked = next((n for n, r in radios.items() if r.get_active()), None)
            if not picked:
                return
            self.config.whisper_model = picked
            self.config.save()
            self._backend = None
            self._sync_model_drop()
            self._update_state()
            self._toast(f"Using Whisper '{picked}'.")

        dialog.connect("response", on_response)
        dialog.present(self._win)

    def _long_filename_policy(self):
        mode = self.config.long_filename_mode
        if mode == "video_id":
            return lambda req: (req.video_id or req.proposed_stem)
        if mode == "ask":
            return self._resolve_long_filename
        return None

    def _resolve_long_filename(self, req: LongFilename) -> str:
        """Ask the user how to name a too-long file. Called on the worker thread;
        blocks it while the dialog runs on the GTK main loop."""
        result: dict[str, str] = {}
        done = threading.Event()

        def show() -> bool:
            preview = fit_filename(req.proposed_stem, req.suffix, req.max_bytes)
            dialog = Adw.AlertDialog(
                heading="Filename too long",
                body=(
                    "This title is too long for the output folder’s filesystem. "
                    "Choose how to name the subtitle file (you can edit it below)."
                ),
            )
            entry = Gtk.Entry()
            entry.set_text(preview)
            entry.set_margin_top(8)
            entry.set_margin_bottom(8)
            entry.set_margin_start(8)
            entry.set_margin_end(8)
            dialog.set_extra_child(entry)

            dialog.add_response("truncate", "Truncate")
            if req.video_id:
                dialog.add_response("videoid", "Use video ID")
            dialog.add_response("save", "Save as typed")
            dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response("save")
            dialog.set_close_response("truncate")

            def on_response(_d: Adw.AlertDialog, resp: str) -> None:
                if resp == "videoid" and req.video_id:
                    result["stem"] = req.video_id
                elif resp == "save":
                    result["stem"] = entry.get_text().strip() or req.proposed_stem
                else:
                    result["stem"] = req.proposed_stem
                done.set()

            dialog.connect("response", on_response)
            dialog.present(self._win)
            return False

        GLib.idle_add(show)
        done.wait()
        return result.get("stem", req.proposed_stem)
