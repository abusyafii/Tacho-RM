"""End-to-end D-Bus integration tests for StatusNotifierItem + DBusMenu.

Uses an isolated D-Bus session (via dbus-run-session), a mock
org.kde.StatusNotifierWatcher, and spawns the real tacho-rm
process to verify full IPC compatibility with ubuntu-appindicators / KDE / Waybar.
"""

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest


INTEGRATION_DRIVER = textwrap.dedent(r"""
import os
import subprocess
import sys
import threading
import time

import gi
gi.require_version("GLib", "2.0")
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from tray_monitor import __bus_name__
from tray_monitor.app import (
    ID_FORMAT_DETAILED,
    ID_FORMAT_ICON_ONLY,
    ID_QUIT,
)
from tray_monitor.config import load_config
from tray_monitor.dbus_sni import (
    DBUSMENU_INTERFACE,
    MENU_OBJECT_PATH,
    SNI_INTERFACE,
    SNI_OBJECT_PATH,
    WATCHER_BUS_NAME,
    WATCHER_OBJECT_PATH,
)

WATCHER_XML = '''
<node>
  <interface name="org.kde.StatusNotifierWatcher">
    <method name="RegisterStatusNotifierItem">
      <arg name="service" type="s" direction="in"/>
    </method>
    <property name="RegisteredStatusNotifierItems" type="as" access="read"/>
    <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
    <property name="ProtocolVersion" type="i" access="read"/>
  </interface>
</node>
'''

project_dir = sys.argv[1]
config_dir = sys.argv[2]
exec_path = os.path.join(project_dir, "tacho-rm")

conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
registered = []
reg_event = threading.Event()
watcher_ready = threading.Event()

def handle_watcher_call(_conn, sender, _path, _iface, method, params, invocation):
    if method == "RegisterStatusNotifierItem":
        service = params.unpack()[0]
        registered.append((sender, service))
        reg_event.set()
        invocation.return_value(None)
    else:
        invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)

def handle_watcher_prop(_conn, _sender, _path, _iface, prop):
    if prop == "RegisteredStatusNotifierItems":
        return GLib.Variant("as", [f"{s}{p}" for s, p in registered])
    if prop == "IsStatusNotifierHostRegistered":
        return GLib.Variant("b", True)
    if prop == "ProtocolVersion":
        return GLib.Variant("i", 0)
    return None

node = Gio.DBusNodeInfo.new_for_xml(WATCHER_XML)
watcher_reg_id = conn.register_object(
    WATCHER_OBJECT_PATH,
    node.interfaces[0],
    handle_watcher_call,
    handle_watcher_prop,
    None,
)
watcher_owner_id = Gio.bus_own_name_on_connection(
    conn,
    WATCHER_BUS_NAME,
    Gio.BusNameOwnerFlags.NONE,
    lambda _c, _n: watcher_ready.set(),
    None,
)

loop = GLib.MainLoop()
loop_thread = threading.Thread(target=loop.run, daemon=True)
loop_thread.start()

assert watcher_ready.wait(timeout=3.0), "Mock StatusNotifierWatcher failed to acquire name"

child_env = os.environ.copy()
child_env["XDG_CONFIG_HOME"] = config_dir
child_env["PYTHONPATH"] = project_dir

app_proc = subprocess.Popen(
    [sys.executable, exec_path, "--interval", "1", "--format", "compact"],
    env=child_env,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
)

try:
    assert reg_event.wait(timeout=5.0), (
        f"App did not register with StatusNotifierWatcher (poll={app_proc.poll()})"
    )
    # Give initial 120ms metric tick time to run
    time.sleep(0.45)

    def get_sni_prop(prop_name):
        res = conn.call_sync(
            __bus_name__,
            SNI_OBJECT_PATH,
            "org.freedesktop.DBus.Properties",
            "Get",
            GLib.Variant("(ss)", (SNI_INTERFACE, prop_name)),
            GLib.VariantType.new("(v)"),
            Gio.DBusCallFlags.NONE,
            3000,
            None,
        )
        return res.unpack()[0]

    # 1. Verify SNI properties via GetAll immediately upon registration (no empty-icon race!)
    all_props = conn.call_sync(
        __bus_name__,
        SNI_OBJECT_PATH,
        "org.freedesktop.DBus.Properties",
        "GetAll",
        GLib.Variant("(s)", (SNI_INTERFACE,)),
        GLib.VariantType.new("(a{sv})"),
        Gio.DBusCallFlags.NONE,
        3000,
        None,
    ).unpack()[0]
    assert all_props["Id"] == "tacho-rm"
    assert all_props["Status"] == "Active"
    assert all_props["Menu"] == MENU_OBJECT_PATH
    assert all_props["IconName"] == ""
    assert len(all_props["IconPixmap"]) == 2

    assert registered[0][1] == SNI_OBJECT_PATH, f"Unexpected SNI path: {registered}"

    label_compact = get_sni_prop("XAyatanaLabel")
    assert "CPU" in label_compact and "RAM" in label_compact and "DSK" in label_compact, label_compact

    pixmaps = get_sni_prop("IconPixmap")
    assert len(pixmaps) == 2, f"Expected 2 pixmap sizes, got {len(pixmaps)}"
    assert pixmaps[0][0] == 24 and pixmaps[0][1] == 24 and len(pixmaps[0][2]) == 24 * 24 * 4
    assert pixmaps[1][0] == 48 and pixmaps[1][1] == 48 and len(pixmaps[1][2]) == 48 * 48 * 4

    tooltip = get_sni_prop("ToolTip")
    assert tooltip[2] == "Tacho RM"
    assert "CPU:" in tooltip[3] and "RAM:" in tooltip[3]

    # 2. Verify DBusMenu GetLayout (exact call made by ubuntu-appindicators) including submenus
    layout_res = conn.call_sync(
        __bus_name__,
        MENU_OBJECT_PATH,
        DBUSMENU_INTERFACE,
        "GetLayout",
        GLib.Variant("(iias)", (0, -1, ["type", "children-display"])),
        GLib.VariantType.new("(u(ia{sv}av))"),
        Gio.DBusCallFlags.NONE,
        3000,
        None,
    )
    revision, root_layout = layout_res.unpack()
    assert revision >= 1
    assert root_layout[0] == 0
    assert len(root_layout[2]) >= 8, f"Expected full menu tree, got {len(root_layout[2])}"
    submenu_map = {child[0]: child for child in root_layout[2]}
    assert 210 in submenu_map and len(submenu_map[210][2]) == 3, "Format submenu should have 3 options"
    assert 220 in submenu_map and len(submenu_map[220][2]) == 4, "Interval submenu should have 4 options"

    # 3. Verify GetGroupProperties & GetProperty & AboutToShow
    props_res = conn.call_sync(
        __bus_name__,
        MENU_OBJECT_PATH,
        DBUSMENU_INTERFACE,
        "GetGroupProperties",
        GLib.Variant("(aias)", ([2, 3, 200], [])),
        GLib.VariantType.new("(a(ia{sv}))"),
        Gio.DBusCallFlags.NONE,
        3000,
        None,
    )
    group_props = dict(props_res.unpack()[0])
    assert "CPU" in group_props[2]["label"] and "%" in group_props[2]["label"]
    assert "RAM" in group_props[3]["label"] and "%" in group_props[3]["label"]
    assert len(group_props[2]["label"]) <= 28, f"CPU label too wide: {group_props[2]['label']!r}"
    assert len(group_props[3]["label"]) <= 28, f"RAM label too wide: {group_props[3]['label']!r}"
    assert group_props[2]["enabled"] is True
    assert bytes(group_props[2]["icon-data"]).startswith(b"\x89PNG"), "CPU item must expose PNG icon-data"
    assert group_props[200]["type"] == "separator"

    prop_res = conn.call_sync(
        __bus_name__,
        MENU_OBJECT_PATH,
        DBUSMENU_INTERFACE,
        "GetProperty",
        GLib.Variant("(is)", (2, "label")),
        GLib.VariantType.new("(v)"),
        Gio.DBusCallFlags.NONE,
        3000,
        None,
    )
    assert "CPU" in prop_res.unpack()[0]

    about_res = conn.call_sync(
        __bus_name__,
        MENU_OBJECT_PATH,
        DBUSMENU_INTERFACE,
        "AboutToShow",
        GLib.Variant("(i)", (0,)),
        GLib.VariantType.new("(b)"),
        Gio.DBusCallFlags.NONE,
        3000,
        None,
    )
    assert about_res.unpack()[0] is False

    # 4. Trigger format change to "detailed" via DBusMenu Event("clicked")
    conn.call_sync(
        __bus_name__,
        MENU_OBJECT_PATH,
        DBUSMENU_INTERFACE,
        "Event",
        GLib.Variant("(isvu)", (ID_FORMAT_DETAILED, "clicked", GLib.Variant("i", 0), 0)),
        None,
        Gio.DBusCallFlags.NONE,
        3000,
        None,
    )
    time.sleep(0.25)
    label_detailed = get_sni_prop("XAyatanaLabel")
    assert "|" in label_detailed and "/" in label_detailed, f"Unexpected detailed label: {label_detailed}"
    assert load_config(base_dir=config_dir).label_format == "detailed"

    # 5. Trigger format change to "icon-only"
    conn.call_sync(
        __bus_name__,
        MENU_OBJECT_PATH,
        DBUSMENU_INTERFACE,
        "Event",
        GLib.Variant("(isvu)", (ID_FORMAT_ICON_ONLY, "clicked", GLib.Variant("i", 0), 0)),
        None,
        Gio.DBusCallFlags.NONE,
        3000,
        None,
    )
    time.sleep(0.25)
    assert get_sni_prop("XAyatanaLabel") == ""

    # 6. Verify single-instance guard rejects a second process cleanly
    second = subprocess.run(
        [sys.executable, exec_path],
        env=child_env,
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert second.returncode == 0, second.stderr
    assert "already running" in second.stdout, second.stdout

    # 7. Trigger Quit via DBusMenu Event("clicked")
    conn.call_sync(
        __bus_name__,
        MENU_OBJECT_PATH,
        DBUSMENU_INTERFACE,
        "Event",
        GLib.Variant("(isvu)", (ID_QUIT, "clicked", GLib.Variant("i", 0), 0)),
        None,
        Gio.DBusCallFlags.NONE,
        3000,
        None,
    )
    stdout, stderr = app_proc.communicate(timeout=5)
    assert app_proc.returncode == 0, f"Unexpected exit {app_proc.returncode}: {stderr}"
finally:
    if app_proc.poll() is None:
        app_proc.terminate()
        app_proc.wait(timeout=3)
    loop.quit()
    loop_thread.join(timeout=2)
    conn.unregister_object(watcher_reg_id)
    Gio.bus_unown_name(watcher_owner_id)

print("DBUS_INTEGRATION_OK")
""")


class TestDBusIntegration(unittest.TestCase):
    def test_sni_and_dbusmenu_end_to_end(self) -> None:
        project_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with tempfile.TemporaryDirectory() as tmp:
            driver_path = os.path.join(tmp, "driver.py")
            with open(driver_path, "w", encoding="utf-8") as f:
                f.write(INTEGRATION_DRIVER)

            env = os.environ.copy()
            env["PYTHONPATH"] = project_dir
            proc = subprocess.run(
                ["dbus-run-session", "--", sys.executable, driver_path, project_dir, tmp],
                capture_output=True,
                text=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(
                proc.returncode,
                0,
                msg=f"Integration test failed!\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertIn("DBUS_INTEGRATION_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
