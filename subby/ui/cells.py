"""Reusable Gtk.ColumnView cell + column factories.

Every tab renders its rows as a horizontal box per cell, replacing the contents
on bind. These helpers centralize that boilerplate so the three tables stay
visually consistent.
"""

from __future__ import annotations

from typing import Callable
from weakref import WeakKeyDictionary

from gi.repository import Gtk

# Tracks the notify::revision handler connected for each bound list item so it
# can be disconnected when the item is recycled (see add_reactive_column).
_REACTIVE_HANDLERS: "WeakKeyDictionary" = WeakKeyDictionary()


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


def add_reactive_column(
    view: Gtk.ColumnView,
    title: str,
    bind: Callable[[Gtk.ListItem, object], None],
    *,
    fixed_width: int | None = None,
    expand: bool = False,
) -> Gtk.ColumnViewColumn:
    """Like add_column, but re-runs `bind` whenever the bound row object emits
    notify::revision. Row objects must expose a `revision` GObject property (see
    models._Reactive); calling `obj.bump()` on the main thread then refreshes
    every reactive cell for that row — without relying on the model emitting
    items-changed, which the view may coalesce or skip.
    """
    factory = Gtk.SignalListItemFactory()
    factory.connect("setup", lambda _f, item: item.set_child(make_cell()))

    def on_bind(_f, item: Gtk.ListItem) -> None:
        obj = item.get_item()
        bind(item, obj)
        handler = obj.connect("notify::revision", lambda *_: bind(item, obj))
        _REACTIVE_HANDLERS[item] = (obj, handler)

    def on_unbind(_f, item: Gtk.ListItem) -> None:
        record = _REACTIVE_HANDLERS.pop(item, None)
        if record is not None:
            obj, handler = record
            obj.disconnect(handler)

    factory.connect("bind", on_bind)
    factory.connect("unbind", on_unbind)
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
