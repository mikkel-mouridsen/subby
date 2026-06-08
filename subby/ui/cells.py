"""Reusable Gtk.ColumnView cell + column factories.

Every tab renders its rows as a horizontal box per cell, replacing the contents
on bind. These helpers centralize that boilerplate so the three tables stay
visually consistent.
"""

from __future__ import annotations

from typing import Callable

from gi.repository import Gtk


def make_cell() -> Gtk.Widget:
    """A default cell: a horizontal box callers replace contents in on bind."""
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    box.set_margin_start(8)
    box.set_margin_end(8)
    box.set_margin_top(4)
    box.set_margin_bottom(4)
    return box


def clear(box: Gtk.Box) -> None:
    while child := box.get_first_child():
        box.remove(child)


def set_label(
    item: Gtk.ListItem,
    text: str,
    *,
    tooltip: str = "",
    mono: bool = False,
    dim: bool = False,
    heading: bool = False,
) -> Gtk.Label:
    box: Gtk.Box = item.get_child()
    clear(box)
    label = Gtk.Label(label=text, xalign=0)
    label.set_ellipsize(2)
    label.set_hexpand(True)
    if tooltip:
        label.set_tooltip_text(tooltip)
    if mono:
        label.add_css_class("subby-filename")
    if dim:
        label.add_css_class("dim-label")
    if heading:
        label.add_css_class("heading")
    box.append(label)
    return label


def set_status(
    item: Gtk.ListItem,
    icon_name: str,
    css: str | None,
    text: str,
    *,
    tooltip: str = "",
) -> None:
    box: Gtk.Box = item.get_child()
    clear(box)
    icon = Gtk.Image.new_from_icon_name(icon_name)
    if css:
        icon.add_css_class(css)
    label = Gtk.Label(label=text, xalign=0)
    label.set_hexpand(True)
    if css:
        label.add_css_class(css)
    if tooltip:
        label.set_tooltip_text(tooltip)
    box.append(icon)
    box.append(label)


def add_column(
    view: Gtk.ColumnView,
    title: str,
    bind: Callable[[Gtk.ListItem, object], None],
    *,
    fixed_width: int | None = None,
    expand: bool = False,
) -> Gtk.ColumnViewColumn:
    factory = Gtk.SignalListItemFactory()
    factory.connect("setup", lambda _f, item: item.set_child(make_cell()))
    factory.connect("bind", lambda _f, item: bind(item, item.get_item()))
    col = Gtk.ColumnViewColumn(title=title, factory=factory)
    if fixed_width:
        col.set_fixed_width(fixed_width)
    col.set_expand(expand)
    view.append_column(col)
    return col


def make_table(css_class: str = "data-table") -> tuple[Gtk.ColumnView, Gtk.ScrolledWindow]:
    """Build a NoSelection ColumnView wrapped in a scroller. Returns both so the
    caller can append columns to the view and place the scroller."""
    store_view = Gtk.ColumnView()
    store_view.add_css_class(css_class)
    store_view.set_show_row_separators(True)
    store_view.set_show_column_separators(False)
    store_view.set_vexpand(True)
    scroll = Gtk.ScrolledWindow(
        hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
        vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
        vexpand=True,
    )
    scroll.set_child(store_view)
    return store_view, scroll


def reveal_button(tooltip: str, on_click: Callable[[], None]) -> Gtk.Button:
    btn = Gtk.Button.new_from_icon_name("folder-open-symbolic")
    btn.add_css_class("flat")
    btn.set_valign(Gtk.Align.CENTER)
    btn.set_tooltip_text(tooltip)
    btn.connect("clicked", lambda *_: on_click())
    return btn
