"""First-run welcome + dependency health check.

Shown once on first launch (and reachable later from the menu). It checks the
external programs Subby needs, surfaces missing ones with install hints, and
lets the user paste their Jimaku API key without hunting through Settings.
"""

from __future__ import annotations

from gi.repository import Adw, Gtk

from ..deps import DepStatus, check_all


def _status_row(dep: DepStatus) -> Adw.ActionRow:
    row = Adw.ActionRow(title=dep.name)
    subtitle = dep.detail
    if not dep.ok and dep.hint:
        subtitle = f"{dep.detail} · {dep.hint}"
    row.set_subtitle(subtitle)
    row.set_subtitle_lines(3)

    if dep.ok:
        icon = Gtk.Image.new_from_icon_name("emblem-ok-symbolic")
        icon.add_css_class("success")
    elif dep.required:
        icon = Gtk.Image.new_from_icon_name("dialog-error-symbolic")
        icon.add_css_class("error")
    else:
        icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        icon.add_css_class("warning")
    icon.set_valign(Gtk.Align.CENTER)
    row.add_prefix(icon)

    if not dep.ok and not dep.required:
        tag = Gtk.Label(label="optional")
        tag.add_css_class("dim-label")
        tag.add_css_class("caption")
        tag.set_valign(Gtk.Align.CENTER)
        row.add_suffix(tag)
    return row


def present_setup(window, *, first_run: bool) -> None:
    """Show the welcome / health-check dialog as a child of `window`.

    On first run, dismissing it marks the config as onboarded so it doesn't pop
    again. Re-runnable any time from the menu (first_run=False).
    """
    config = window.config

    dialog = Adw.PreferencesDialog()
    dialog.set_title("Welcome to Subby" if first_run else "Setup check")
    dialog.set_search_enabled(False)

    page = Adw.PreferencesPage(title="Setup", icon_name="emblem-system-symbolic")

    if first_run:
        intro = Adw.PreferencesGroup(
            description=(
                "Subby downloads Japanese anime subtitles from Jimaku, generates "
                "them from audio with Whisper, and syncs them for asbplayer. Let's "
                "make sure everything it needs is in place."
            )
        )
        page.add(intro)

    # -- Dependencies -------------------------------------------------------
    statuses = check_all()
    n_missing_req = sum(1 for s in statuses if s.required and not s.ok)
    dep_group = Adw.PreferencesGroup(
        title="Dependencies",
        description=(
            "Everything required is installed."
            if n_missing_req == 0
            else "Some required programs are missing — install them, then reopen this."
        ),
    )
    for dep in statuses:
        dep_group.add(_status_row(dep))
    page.add(dep_group)

    # -- API key ------------------------------------------------------------
    key_group = Adw.PreferencesGroup(
        title="Jimaku API key",
        description=(
            "Needed to download subtitles. Generate one on your jimaku.cc account "
            "page (the Generate and Read-Along tabs work without it)."
        ),
    )
    key_row = Adw.PasswordEntryRow(title="API key")
    key_row.set_text(config.api_key or "")

    def on_key_changed(row: Adw.PasswordEntryRow) -> None:
        new_key = row.get_text().strip()
        if new_key != config.api_key:
            config.api_key = new_key
            config.save()
            # Drop any client built with the old key so it's rebuilt on next use.
            window.jimaku._client = None

    key_row.connect("changed", on_key_changed)
    key_group.add(key_row)
    page.add(key_group)

    dialog.add(page)

    if first_run and not config.onboarded:
        config.onboarded = True
        config.save()

    dialog.present(window)
