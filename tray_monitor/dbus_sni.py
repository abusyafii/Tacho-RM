"""Pure Gio.DBus implementation of StatusNotifierItem + Canonical DBusMenu.

Works natively on Ubuntu GNOME (ubuntu-appindicators), KDE Plasma, XFCE,
Cinnamon, and Waybar on both Wayland and X11 without requiring libappindicator
typelibs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import gi

gi.require_version("GLib", "2.0")
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402


LOG = logging.getLogger(__name__)

SNI_OBJECT_PATH = "/StatusNotifierItem"
MENU_OBJECT_PATH = "/StatusNotifierMenu"
WATCHER_BUS_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_OBJECT_PATH = "/StatusNotifierWatcher"
WATCHER_INTERFACE = "org.kde.StatusNotifierWatcher"
SNI_INTERFACE = "org.kde.StatusNotifierItem"
DBUSMENU_INTERFACE = "com.canonical.dbusmenu"

SNI_INTROSPECTION_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="XAyatanaLabel" type="s" access="read"/>
    <property name="XAyatanaLabelGuide" type="s" access="read"/>
    <property name="XAyatanaOrderingIndex" type="u" access="read"/>
    <property name="IconAccessibleDesc" type="s" access="read"/>
    <property name="AttentionAccessibleDesc" type="s" access="read"/>

    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="XAyatanaSecondaryActivate">
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>

    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
    <signal name="NewIconThemePath">
      <arg name="icon_theme_path" type="s"/>
    </signal>
    <signal name="NewMenu"/>
    <signal name="XAyatanaNewLabel">
      <arg name="label" type="s"/>
      <arg name="guide" type="s"/>
    </signal>
  </interface>
</node>
"""

DBUSMENU_INTROSPECTION_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>

    <method name="GetLayout">
      <arg type="i" name="parentId" direction="in"/>
      <arg type="i" name="recursionDepth" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="u" name="revision" direction="out"/>
      <arg type="(ia{sv}av)" name="layout" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="a(ia{sv})" name="properties" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="name" direction="in"/>
      <arg type="v" name="value" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="eventId" direction="in"/>
      <arg type="v" name="data" direction="in"/>
      <arg type="u" name="timestamp" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg type="a(isvu)" name="events" direction="in"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg type="i" name="id" direction="in"/>
      <arg type="b" name="needUpdate" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="ai" name="updatesNeeded" direction="out"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>

    <signal name="ItemsPropertiesUpdated">
      <arg type="a(ia{sv})" name="updatedProps"/>
      <arg type="a(ias)" name="removedProps"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg type="u" name="revision"/>
      <arg type="i" name="parent"/>
    </signal>
    <signal name="ItemActivationRequested">
      <arg type="i" name="id"/>
      <arg type="u" name="timestamp"/>
    </signal>
  </interface>
</node>
"""


def escape_menu_label(text: str) -> str:
    """Escape underscores so DBusMenu clients don't treat them as mnemonics."""
    return text.replace("_", "__")


@dataclass
class MenuItem:
    """Declarative menu item for com.canonical.dbusmenu."""

    item_id: int
    label: str = ""
    item_type: str = "standard"  # "standard" or "separator"
    enabled: bool = True
    visible: bool = True
    toggle_type: Optional[str] = None  # "checkmark", "radio", or None
    toggle_state: int = 0
    icon_name: Optional[str] = None
    icon_data: Optional[bytes] = None
    children: List["MenuItem"] = field(default_factory=list)
    on_click: Optional[Callable[[], None]] = None

    def to_dbus_properties(self, property_names: Optional[Sequence[str]] = None) -> Dict[str, GLib.Variant]:
        """Serialize item properties to a{sv} dict of GLib.Variants."""
        props: Dict[str, GLib.Variant] = {}

        if self.item_type == "separator":
            props["type"] = GLib.Variant("s", "separator")
            props["visible"] = GLib.Variant("b", self.visible)
            if self.label:
                props["label"] = GLib.Variant("s", escape_menu_label(self.label))
        else:
            props["type"] = GLib.Variant("s", "standard")
            props["label"] = GLib.Variant("s", escape_menu_label(self.label))
            props["enabled"] = GLib.Variant("b", self.enabled)
            props["visible"] = GLib.Variant("b", self.visible)
            if self.children:
                props["children-display"] = GLib.Variant("s", "submenu")
            if self.toggle_type in ("checkmark", "radio"):
                props["toggle-type"] = GLib.Variant("s", self.toggle_type)
                props["toggle-state"] = GLib.Variant("i", 1 if self.toggle_state else 0)
            if self.icon_name:
                props["icon-name"] = GLib.Variant("s", self.icon_name)
            elif self.icon_data:
                props["icon-data"] = GLib.Variant.new_from_bytes(
                    GLib.VariantType.new("ay"),
                    GLib.Bytes.new(self.icon_data),
                    True,
                )

        if property_names:
            wanted = set(property_names)
            return {k: v for k, v in props.items() if k in wanted}
        return props


class DBusMenuServer:
    """Exports a com.canonical.dbusmenu tree on Gio.DBusConnection."""

    def __init__(self, connection: Gio.DBusConnection, object_path: str = MENU_OBJECT_PATH) -> None:
        self._conn = connection
        self._object_path = object_path
        self._revision: int = 1
        self._root = MenuItem(item_id=0, label="")
        self._index: Dict[int, MenuItem] = {0: self._root}
        self._on_about_to_show: Optional[Callable[[], None]] = None

        node_info = Gio.DBusNodeInfo.new_for_xml(DBUSMENU_INTROSPECTION_XML)
        self._iface_info = node_info.interfaces[0]
        self._reg_id = self._conn.register_object(
            self._object_path,
            self._iface_info,
            self._handle_method_call,
            self._handle_get_property,
            None,
        )

    def set_about_to_show_callback(self, callback: Optional[Callable[[], None]]) -> None:
        self._on_about_to_show = callback

    def set_items(self, children: List[MenuItem], emit_layout: bool = True) -> None:
        """Replace the entire menu tree and optionally emit LayoutUpdated."""
        self._root = MenuItem(item_id=0, label="", children=children)
        self._index = {}
        self._index_tree(self._root)
        self._revision += 1
        if emit_layout:
            self._emit_layout_updated(0)

    def _index_tree(self, item: MenuItem) -> None:
        self._index[item.item_id] = item
        for child in item.children:
            self._index_tree(child)

    def update_labels(self, updates: Dict[int, str]) -> None:
        """Update labels of existing menu items smoothly in-place via ItemsPropertiesUpdated."""
        self.update_item_views(label_updates=updates)

    def update_item_views(
        self,
        label_updates: Optional[Dict[int, str]] = None,
        icon_data_updates: Optional[Dict[int, bytes]] = None,
    ) -> None:
        """Update labels and/or icon-data of existing menu items in a single signal."""
        label_updates = label_updates or {}
        icon_data_updates = icon_data_updates or {}
        all_ids = sorted(set(label_updates.keys()) | set(icon_data_updates.keys()))

        changed: List[Tuple[int, Dict[str, GLib.Variant]]] = []
        for item_id in all_ids:
            item = self._index.get(item_id)
            if item is None:
                continue
            item_changes: Dict[str, GLib.Variant] = {}
            if item_id in label_updates:
                new_label = label_updates[item_id]
                if item.label != new_label:
                    item.label = new_label
                    item_changes["label"] = GLib.Variant("s", escape_menu_label(new_label))
            if item_id in icon_data_updates:
                new_icon = icon_data_updates[item_id]
                if item.icon_data != new_icon:
                    item.icon_data = new_icon
                    item_changes["icon-data"] = GLib.Variant.new_from_bytes(
                        GLib.VariantType.new("ay"),
                        GLib.Bytes.new(new_icon),
                        True,
                    )
            if item_changes:
                changed.append((item_id, item_changes))

        if changed:
            self._emit_properties_updated(changed, [])

    def update_toggle_states(self, updates: Dict[int, int]) -> None:
        """Update toggle-state of existing radio/checkmark items in-place."""
        changed: List[Tuple[int, Dict[str, GLib.Variant]]] = []
        for item_id, state in updates.items():
            item = self._index.get(item_id)
            norm = 1 if state else 0
            if item is not None and item.toggle_state != norm:
                item.toggle_state = norm
                changed.append((item_id, {"toggle-state": GLib.Variant("i", norm)}))

        if changed:
            self._emit_properties_updated(changed, [])

    def _emit_layout_updated(self, parent_id: int = 0) -> None:
        try:
            self._conn.emit_signal(
                None,
                self._object_path,
                DBUSMENU_INTERFACE,
                "LayoutUpdated",
                GLib.Variant("(ui)", (self._revision, parent_id)),
            )
        except GLib.Error as exc:
            LOG.debug("LayoutUpdated emit error: %s", exc)

    def _emit_properties_updated(
        self,
        updated: List[Tuple[int, Dict[str, GLib.Variant]]],
        removed: List[Tuple[int, List[str]]],
    ) -> None:
        try:
            self._conn.emit_signal(
                None,
                self._object_path,
                DBUSMENU_INTERFACE,
                "ItemsPropertiesUpdated",
                GLib.Variant("(a(ia{sv})a(ias))", (updated, removed)),
            )
        except GLib.Error as exc:
            LOG.debug("ItemsPropertiesUpdated emit error: %s", exc)

    def _build_layout_variant(
        self,
        item: MenuItem,
        depth: int,
        property_names: Sequence[str],
    ) -> GLib.Variant:
        if item.item_id == 0:
            props: Dict[str, GLib.Variant] = {"children-display": GLib.Variant("s", "submenu")}
            if property_names:
                props = {k: v for k, v in props.items() if k in property_names}
        else:
            props = item.to_dbus_properties(property_names)

        child_variants: List[GLib.Variant] = []
        if depth != 0 and item.children:
            next_depth = -1 if depth < 0 else depth - 1
            for child in item.children:
                child_variants.append(self._build_layout_variant(child, next_depth, property_names))

        return GLib.Variant("(ia{sv}av)", (item.item_id, props, child_variants))

    def _handle_get_property(
        self,
        _connection: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        _interface_name: str,
        property_name: str,
    ) -> Optional[GLib.Variant]:
        if property_name == "Version":
            return GLib.Variant("u", 3)
        if property_name == "TextDirection":
            return GLib.Variant("s", "ltr")
        if property_name == "Status":
            return GLib.Variant("s", "normal")
        if property_name == "IconThemePath":
            return GLib.Variant("as", [])
        return None

    def _handle_method_call(
        self,
        _connection: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        _interface_name: str,
        method_name: str,
        parameters: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        try:
            if method_name == "GetLayout":
                parent_id, recursion_depth, prop_names = parameters.unpack()
                item = self._index.get(parent_id, self._root)
                layout = self._build_layout_variant(item, recursion_depth, prop_names)
                invocation.return_value(
                    GLib.Variant.new_tuple(GLib.Variant.new_uint32(self._revision), layout)
                )
            elif method_name == "GetGroupProperties":
                ids, prop_names = parameters.unpack()
                out: List[Tuple[int, Dict[str, GLib.Variant]]] = []
                for item_id in ids:
                    item = self._index.get(item_id)
                    if item is not None:
                        if item_id == 0:
                            props = {"children-display": GLib.Variant("s", "submenu")}
                            if prop_names:
                                props = {k: v for k, v in props.items() if k in prop_names}
                        else:
                            props = item.to_dbus_properties(prop_names)
                        out.append((item_id, props))
                invocation.return_value(GLib.Variant("(a(ia{sv}))", (out,)))
            elif method_name == "GetProperty":
                item_id, prop_name = parameters.unpack()
                item = self._index.get(item_id)
                props = item.to_dbus_properties([prop_name]) if item is not None else {}
                val = props.get(prop_name, GLib.Variant("s", ""))
                invocation.return_value(GLib.Variant.new_tuple(GLib.Variant.new_variant(val)))
            elif method_name == "Event":
                item_id, event_id, _data, _timestamp = parameters.unpack()
                self._dispatch_event(item_id, event_id)
                invocation.return_value(None)
            elif method_name == "EventGroup":
                events = parameters.unpack()[0]
                errors: List[int] = []
                for item_id, event_id, _data, _timestamp in events:
                    if item_id not in self._index:
                        errors.append(item_id)
                    else:
                        self._dispatch_event(item_id, event_id)
                invocation.return_value(GLib.Variant("(ai)", (errors,)))
            elif method_name == "AboutToShow":
                if self._on_about_to_show is not None:
                    self._on_about_to_show()
                invocation.return_value(GLib.Variant("(b)", (False,)))
            elif method_name == "AboutToShowGroup":
                if self._on_about_to_show is not None:
                    self._on_about_to_show()
                invocation.return_value(GLib.Variant("(aiai)", ([], [])))
            else:
                invocation.return_dbus_error(
                    "org.freedesktop.DBus.Error.UnknownMethod",
                    f"Unknown method: {method_name}",
                )
        except Exception as exc:  # pragma: no cover - defensive D-Bus guard
            LOG.exception("DBusMenu method %s failed", method_name)
            invocation.return_dbus_error("org.freedesktop.DBus.Error.Failed", str(exc))

    def _dispatch_event(self, item_id: int, event_id: str) -> None:
        if event_id == "clicked":
            item = self._index.get(item_id)
            if item is not None and item.enabled and item.on_click is not None:
                GLib.idle_add(self._invoke_click, item.on_click)
        elif event_id == "opened" and item_id == 0 and self._on_about_to_show is not None:
            GLib.idle_add(self._invoke_click, self._on_about_to_show)

    @staticmethod
    def _invoke_click(callback: Callable[[], None]) -> bool:
        try:
            callback()
        except Exception:  # pragma: no cover
            LOG.exception("Menu callback error")
        return False

    def close(self) -> None:
        if self._reg_id:
            self._conn.unregister_object(self._reg_id)
            self._reg_id = 0


def _pixmaps_to_variant(pixmaps: Sequence[Tuple[int, int, bytes]]) -> GLib.Variant:
    """Convert [(width, height, argb32_bytes), ...] to GLib.Variant of type a(iiay)."""
    builder = GLib.VariantBuilder.new(GLib.VariantType.new("a(iiay)"))
    for width, height, raw_bytes in pixmaps:
        item_builder = GLib.VariantBuilder.new(GLib.VariantType.new("(iiay)"))
        item_builder.add_value(GLib.Variant.new_int32(int(width)))
        item_builder.add_value(GLib.Variant.new_int32(int(height)))
        item_builder.add_value(
            GLib.Variant.new_from_bytes(
                GLib.VariantType.new("ay"),
                GLib.Bytes.new(raw_bytes),
                True,
            )
        )
        builder.add_value(item_builder.end())
    return builder.end()


class StatusNotifierItemServer:
    """Exports org.kde.StatusNotifierItem and auto-registers with StatusNotifierWatcher."""

    def __init__(
        self,
        connection: Gio.DBusConnection,
        app_id: str,
        title: str,
        menu_server: DBusMenuServer,
        on_activate: Optional[Callable[[], None]] = None,
        on_secondary_activate: Optional[Callable[[], None]] = None,
        auto_watch: bool = True,
    ) -> None:
        self._conn = connection
        self._app_id = app_id
        self._title = title
        self._status = "Active"
        self._label = ""
        self._label_guide = "CPU 100%  RAM 100%  DSK 100%"
        self._tooltip_title = title
        self._tooltip_body = ""
        self._accessible_desc = title
        self._icon_pixmaps: List[Tuple[int, int, bytes]] = []
        self._menu_server = menu_server
        self._on_activate = on_activate
        self._on_secondary_activate = on_secondary_activate
        self._watcher_watch_id: int = 0

        node_info = Gio.DBusNodeInfo.new_for_xml(SNI_INTROSPECTION_XML)
        self._iface_info = node_info.interfaces[0]
        self._reg_id = self._conn.register_object(
            SNI_OBJECT_PATH,
            self._iface_info,
            self._handle_method_call,
            self._handle_get_property,
            None,
        )

        if auto_watch:
            self.start_watching_watcher()

    def start_watching_watcher(self) -> None:
        """Watch org.kde.StatusNotifierWatcher so we register immediately and re-register
        automatically if GNOME Shell / panel restarts.
        """
        if self._watcher_watch_id:
            return
        self._watcher_watch_id = Gio.bus_watch_name_on_connection(
            self._conn,
            WATCHER_BUS_NAME,
            Gio.BusNameWatcherFlags.NONE,
            self._on_watcher_appeared,
            self._on_watcher_vanished,
        )

    def _on_watcher_appeared(self, _conn: Gio.DBusConnection, _name: str, _owner: str) -> None:
        LOG.info("StatusNotifierWatcher appeared; registering %s", SNI_OBJECT_PATH)
        self.register_with_watcher()

    def _on_watcher_vanished(self, _conn: Gio.DBusConnection, _name: str) -> None:
        LOG.info("StatusNotifierWatcher vanished; waiting for return")

    def register_with_watcher(self) -> None:
        """Register this StatusNotifierItem with org.kde.StatusNotifierWatcher."""
        self._conn.call(
            WATCHER_BUS_NAME,
            WATCHER_OBJECT_PATH,
            WATCHER_INTERFACE,
            "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (SNI_OBJECT_PATH,)),
            None,
            Gio.DBusCallFlags.NONE,
            3000,
            None,
            self._on_register_done,
        )

    def _on_register_done(self, conn: Gio.DBusConnection, res: Gio.AsyncResult) -> None:
        try:
            conn.call_finish(res)
            LOG.info("Registered StatusNotifierItem successfully")
        except GLib.Error as exc:
            LOG.warning("Failed to register with StatusNotifierWatcher: %s", exc)

    def update(
        self,
        *,
        label: str,
        label_guide: Optional[str] = None,
        icon_pixmaps: Sequence[Tuple[int, int, bytes]],
        tooltip_body: str,
        accessible_desc: Optional[str] = None,
    ) -> None:
        """Update tray label, dynamic icon pixmaps, and tooltip, emitting SNI signals."""
        label_changed = (label != self._label) or (
            label_guide is not None and label_guide != self._label_guide
        )
        self._label = label
        if label_guide is not None:
            self._label_guide = label_guide
        self._icon_pixmaps = list(icon_pixmaps)
        self._tooltip_body = tooltip_body
        self._accessible_desc = accessible_desc or tooltip_body or self._title

        if label_changed:
            self._emit_signal(
                "XAyatanaNewLabel",
                GLib.Variant("(ss)", (self._label, self._label_guide)),
            )
            self._emit_properties_changed({
                "XAyatanaLabel": GLib.Variant("s", self._label),
                "XAyatanaLabelGuide": GLib.Variant("s", self._label_guide),
                "IconAccessibleDesc": GLib.Variant("s", self._accessible_desc),
            })

        self._emit_signal("NewIcon", None)
        self._emit_signal("NewToolTip", None)

    def _emit_signal(self, name: str, params: Optional[GLib.Variant]) -> None:
        try:
            self._conn.emit_signal(None, SNI_OBJECT_PATH, SNI_INTERFACE, name, params)
        except GLib.Error as exc:
            LOG.debug("SNI signal %s emit error: %s", name, exc)

    def _emit_properties_changed(self, changed: Dict[str, GLib.Variant]) -> None:
        try:
            self._conn.emit_signal(
                None,
                SNI_OBJECT_PATH,
                "org.freedesktop.DBus.Properties",
                "PropertiesChanged",
                GLib.Variant("(sa{sv}as)", (SNI_INTERFACE, changed, [])),
            )
        except GLib.Error as exc:
            LOG.debug("SNI PropertiesChanged emit error: %s", exc)

    def _handle_get_property(
        self,
        _connection: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        _interface_name: str,
        property_name: str,
    ) -> Optional[GLib.Variant]:
        if property_name == "Category":
            return GLib.Variant("s", "SystemServices")
        if property_name == "Id":
            return GLib.Variant("s", self._app_id)
        if property_name == "Title":
            return GLib.Variant("s", self._title)
        if property_name == "Status":
            return GLib.Variant("s", self._status)
        if property_name == "WindowId":
            return GLib.Variant("i", 0)
        if property_name == "IconThemePath":
            return GLib.Variant("s", "")
        if property_name == "Menu":
            return GLib.Variant("o", MENU_OBJECT_PATH)
        if property_name == "ItemIsMenu":
            return GLib.Variant("b", False)
        if property_name == "IconName":
            return GLib.Variant("s", "")
        if property_name == "IconPixmap":
            return _pixmaps_to_variant(self._icon_pixmaps)
        if property_name in ("OverlayIconName", "AttentionIconName", "AttentionMovieName"):
            return GLib.Variant("s", "")
        if property_name in ("OverlayIconPixmap", "AttentionIconPixmap"):
            return _pixmaps_to_variant([])
        if property_name == "ToolTip":
            return GLib.Variant(
                "(sa(iiay)ss)",
                ("", [], self._tooltip_title, self._tooltip_body),
            )
        if property_name == "XAyatanaLabel":
            return GLib.Variant("s", self._label)
        if property_name == "XAyatanaLabelGuide":
            return GLib.Variant("s", self._label_guide)
        if property_name == "XAyatanaOrderingIndex":
            return GLib.Variant("u", 0)
        if property_name == "IconAccessibleDesc":
            return GLib.Variant("s", self._accessible_desc)
        if property_name == "AttentionAccessibleDesc":
            return GLib.Variant("s", "")
        return None

    def _handle_method_call(
        self,
        _connection: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        _interface_name: str,
        method_name: str,
        _parameters: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method_name == "Activate":
            if self._on_activate is not None:
                GLib.idle_add(self._invoke_cb, self._on_activate)
            invocation.return_value(None)
        elif method_name in ("SecondaryActivate", "XAyatanaSecondaryActivate"):
            if self._on_secondary_activate is not None:
                GLib.idle_add(self._invoke_cb, self._on_secondary_activate)
            invocation.return_value(None)
        elif method_name in ("ContextMenu", "Scroll"):
            invocation.return_value(None)
        else:
            invocation.return_dbus_error(
                "org.freedesktop.DBus.Error.UnknownMethod",
                f"Unknown method: {method_name}",
            )

    @staticmethod
    def _invoke_cb(callback: Callable[[], None]) -> bool:
        try:
            callback()
        except Exception:  # pragma: no cover
            LOG.exception("SNI callback error")
        return False

    def close(self) -> None:
        if self._watcher_watch_id:
            Gio.bus_unwatch_name(self._watcher_watch_id)
            self._watcher_watch_id = 0
        if self._reg_id:
            self._conn.unregister_object(self._reg_id)
            self._reg_id = 0
