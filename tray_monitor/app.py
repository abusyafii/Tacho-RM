"""Main application controller for Tacho RM."""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import signal
import sys
import time
from typing import Dict, List, Optional, Tuple

import gi

gi.require_version("GLib", "2.0")
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from . import __app_id__, __app_name__, __bus_name__, __version__
from .config import (
    VALID_INTERVALS,
    VALID_LABEL_FORMATS,
    AppConfig,
    is_autostart_enabled,
    load_config,
    save_config,
    set_autostart,
)
from .dbus_sni import DBusMenuServer, MenuItem, StatusNotifierItemServer
from .icon_renderer import (
    format_progress_bar,
    render_icon_pixmaps,
    render_menu_gauge_png,
    render_menu_logo_png,
    save_static_app_icon,
)
from .metrics import (
    ResourceSnapshot,
    SystemMetricsCollector,
    format_bytes,
    format_tray_label,
)


LOG = logging.getLogger(__name__)

# Stable DBusMenu item IDs
ID_HEADER = 1
ID_SEP_CPU = 10
ID_CPU = 2
ID_CPU_META = 11
ID_SEP_MEM = 12
ID_RAM = 3
ID_RAM_META = 13
ID_SWAP = 4
ID_SEP_DISKS = 5
ID_DISK_BASE = 100       # 100..149 for mounted disk primary rows
ID_DISK_META_BASE = 150  # 150..199 for mounted disk secondary metadata rows
ID_SEP_ACTIONS = 200
ID_OPEN_WINDOW = 201
ID_FORMAT_MENU = 210
ID_FORMAT_COMPACT = 211
ID_FORMAT_DETAILED = 212
ID_FORMAT_ICON_ONLY = 213
ID_INTERVAL_MENU = 220
ID_INTERVAL_BASE = 221   # + index in VALID_INTERVALS
ID_MOUNT_MENU = 240
ID_MOUNT_BASE = 241      # 241..299 for selectable primary mounts
ID_AUTOSTART = 300
ID_SEP_QUIT = 310
ID_REFRESH = 311
ID_QUIT = 312

LABEL_GUIDES = {
    "compact": "CPU 100%  RAM 100%  DSK 100%",
    "detailed": "CPU 100% | RAM 16.0G/16.0G | DSK 999G/999G",
    "icon-only": "",
}


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def default_exec_path() -> str:
    local_bin = Path.home() / ".local" / "bin" / __app_id__
    if local_bin.exists():
        return str(local_bin)
    return str(project_root() / __app_id__)


def default_icon_path() -> str:
    assets_icon = project_root() / "assets" / f"{__app_id__}.png"
    if not assets_icon.exists():
        try:
            assets_icon.parent.mkdir(parents=True, exist_ok=True)
            save_static_app_icon(str(assets_icon), size=128)
        except OSError:
            pass
    return str(assets_icon)


class TrayResourceMonitorApp:
    """Coordinates metrics polling, tray icon/label updates, DBusMenu, and GTK detail window."""

    def __init__(
        self,
        config: AppConfig,
        bus_name: str = __bus_name__,
        open_window_on_start: bool = False,
        config_base_dir: Optional[str] = None,
    ) -> None:
        self._config = config.sanitize()
        self._bus_name = bus_name
        self._open_window_on_start = open_window_on_start
        self._config_base_dir = config_base_dir

        self._collector = SystemMetricsCollector(primary_mount=self._config.primary_mount)
        self._last_snapshot: Optional[ResourceSnapshot] = None
        self._disk_signature: Tuple[str, ...] = ()
        self._has_swap: bool = False
        self._disk_item_ids: Dict[str, int] = {}
        self._disk_meta_ids: Dict[str, int] = {}
        self._mount_choice_ids: Dict[str, int] = {}

        self._loop: Optional[GLib.MainLoop] = None
        self._conn: Optional[Gio.DBusConnection] = None
        self._bus_owner_id: int = 0
        self._timer_id: int = 0
        self._menu: Optional[DBusMenuServer] = None
        self._sni: Optional[StatusNotifierItemServer] = None
        self._detail_window = None
        self._gtk_ready = False
        self._already_running = False
        self._stopping = False

    def run(self) -> int:
        """Start the GLib main loop and register the tray monitor on session D-Bus."""
        try:
            self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error as exc:
            LOG.error("Failed to connect to session D-Bus: %s", exc)
            print(
                f"Error: Unable to connect to session D-Bus ({exc}).\n"
                "Make sure the app is running inside a Linux desktop session (GNOME/KDE/XFCE/Wayland/X11).",
                file=sys.stderr,
            )
            return 1

        self._loop = GLib.MainLoop()

        # Clean Ctrl+C / SIGTERM exit
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self._on_unix_signal)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._on_unix_signal)

        # Single-instance guard via well-known D-Bus name
        self._bus_owner_id = Gio.bus_own_name_on_connection(
            self._conn,
            self._bus_name,
            Gio.BusNameOwnerFlags.NONE,
            self._on_name_acquired,
            self._on_name_lost,
        )

        self._loop.run()
        self._cleanup()
        return 0 if not self._already_running else 0

    def _on_unix_signal(self) -> bool:
        self.quit()
        return False

    def _on_name_acquired(self, conn: Gio.DBusConnection, _name: str) -> None:
        LOG.info("Acquired bus name %s", self._bus_name)
        self._menu = DBusMenuServer(conn)
        self._menu.set_about_to_show_callback(self._on_menu_about_to_show)
        self._sni = StatusNotifierItemServer(
            connection=conn,
            app_id=__app_id__,
            title=__app_name__,
            menu_server=self._menu,
            on_activate=self.open_detail_window,
            on_secondary_activate=self.refresh_now,
            auto_watch=False,
        )

        # Populate initial IconPixmap, XAyatanaLabel, and full DBusMenu BEFORE
        # registering with StatusNotifierWatcher so GNOME Shell never sees an empty icon.
        self.refresh_now()
        self._sni.start_watching_watcher()

        # Brief 150ms follow-up sample so CPU delta settles immediately after startup
        GLib.timeout_add(150, self._first_tick)
        self._schedule_timer()

        if self._open_window_on_start:
            GLib.timeout_add(200, self._open_window_once)

    def _on_name_lost(self, _conn: Gio.DBusConnection, name: str) -> None:
        if self._sni is None:
            # Another instance already owns the bus name
            self._already_running = True
            print(f"{__app_name__} is already running in the system tray ({name}).")
        self.quit()

    def _first_tick(self) -> bool:
        self.refresh_now()
        return False

    def _open_window_once(self) -> bool:
        self.open_detail_window()
        return False

    def _schedule_timer(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        self._timer_id = GLib.timeout_add_seconds(self._config.interval_seconds, self._on_timer_tick)

    def _on_timer_tick(self) -> bool:
        if self._stopping:
            return False
        self.refresh_now()
        return True

    def _on_menu_about_to_show(self) -> None:
        # Refresh autostart checkbox state if user changed it externally
        if self._menu is not None:
            enabled = 1 if is_autostart_enabled(self._config_base_dir) else 0
            self._menu.update_toggle_states({ID_AUTOSTART: enabled})

    def _build_menu_items(self, snapshot: ResourceSnapshot) -> List[MenuItem]:
        self._disk_item_ids.clear()
        self._disk_meta_ids.clear()
        self._mount_choice_ids.clear()

        items: List[MenuItem] = [
            MenuItem(
                item_id=ID_HEADER,
                label=f"{__app_name__}   v{__version__}",
                enabled=True,
                icon_data=render_menu_logo_png(32),
                on_click=self.open_detail_window,
            ),
            # --- CPU section ---
            MenuItem(item_id=ID_SEP_CPU, item_type="separator", label="CPU"),
            MenuItem(
                item_id=ID_CPU,
                label=self._format_cpu_menu(snapshot),
                enabled=True,
                icon_data=render_menu_gauge_png(snapshot.cpu.percent),
                on_click=self.open_detail_window,
            ),
            MenuItem(
                item_id=ID_CPU_META,
                label=self._format_cpu_meta(snapshot),
                enabled=False,
            ),
            # --- Memory section ---
            MenuItem(item_id=ID_SEP_MEM, item_type="separator", label="MEMORY"),
            MenuItem(
                item_id=ID_RAM,
                label=self._format_ram_menu(snapshot),
                enabled=True,
                icon_data=render_menu_gauge_png(snapshot.memory.percent),
                on_click=self.open_detail_window,
            ),
            MenuItem(
                item_id=ID_RAM_META,
                label=self._format_ram_meta(snapshot),
                enabled=False,
            ),
        ]

        if snapshot.memory.swap_total_bytes > 0:
            items.append(
                MenuItem(
                    item_id=ID_SWAP,
                    label=self._format_swap_menu(snapshot),
                    enabled=True,
                    icon_data=render_menu_gauge_png(snapshot.memory.swap_percent, accent="swap"),
                    on_click=self.open_detail_window,
                )
            )

        # --- Storage section ---
        items.append(MenuItem(item_id=ID_SEP_DISKS, item_type="separator", label="STORAGE"))

        if snapshot.disks:
            for idx, disk in enumerate(snapshot.disks):
                item_id = ID_DISK_BASE + idx
                meta_id = ID_DISK_META_BASE + idx
                self._disk_item_ids[disk.mountpoint] = item_id
                self._disk_meta_ids[disk.mountpoint] = meta_id
                items.append(
                    MenuItem(
                        item_id=item_id,
                        label=self._format_disk_menu(disk, snapshot.primary_disk),
                        enabled=True,
                        icon_data=render_menu_gauge_png(disk.percent),
                        on_click=self.open_detail_window,
                    )
                )
                items.append(
                    MenuItem(
                        item_id=meta_id,
                        label=self._format_disk_meta(disk),
                        enabled=False,
                    )
                )
        else:
            items.append(MenuItem(item_id=ID_DISK_BASE, label="   No storage partitions detected", enabled=False))

        # --- Controls section ---
        items.append(MenuItem(item_id=ID_SEP_ACTIONS, item_type="separator", label="CONTROLS"))

        items.append(
            MenuItem(
                item_id=ID_OPEN_WINDOW,
                label="Open Detailed Monitor...",
                icon_name="utilities-system-monitor-symbolic",
                on_click=self.open_detail_window,
            )
        )

        # Format submenu
        format_children = [
            MenuItem(
                item_id=ID_FORMAT_COMPACT,
                label="Compact Percent  (CPU 12%  RAM 48%  DSK 65%)",
                toggle_type="radio",
                toggle_state=1 if self._config.label_format == "compact" else 0,
                on_click=lambda: self.set_label_format("compact"),
            ),
            MenuItem(
                item_id=ID_FORMAT_DETAILED,
                label="Detailed Capacity  (CPU | RAM | DSK)",
                toggle_type="radio",
                toggle_state=1 if self._config.label_format == "detailed" else 0,
                on_click=lambda: self.set_label_format("detailed"),
            ),
            MenuItem(
                item_id=ID_FORMAT_ICON_ONLY,
                label="Icon Only  (Save Panel Space)",
                toggle_type="radio",
                toggle_state=1 if self._config.label_format == "icon-only" else 0,
                on_click=lambda: self.set_label_format("icon-only"),
            ),
        ]
        items.append(
            MenuItem(
                item_id=ID_FORMAT_MENU,
                label="Tray Label Format",
                children=format_children,
            )
        )

        # Interval submenu
        interval_children = []
        for idx, sec in enumerate(VALID_INTERVALS):
            unit = "second" if sec == 1 else "seconds"
            interval_children.append(
                MenuItem(
                    item_id=ID_INTERVAL_BASE + idx,
                    label=f"{sec} {unit}",
                    toggle_type="radio",
                    toggle_state=1 if self._config.interval_seconds == sec else 0,
                    on_click=lambda s=sec: self.set_interval(s),
                )
            )
        items.append(
            MenuItem(
                item_id=ID_INTERVAL_MENU,
                label="Update Interval",
                children=interval_children,
            )
        )

        # Primary storage mount selector (if >= 1 mount)
        if snapshot.disks:
            active_mount = snapshot.primary_disk.mountpoint if snapshot.primary_disk else self._config.primary_mount
            mount_children = []
            for idx, disk in enumerate(snapshot.disks):
                cid = ID_MOUNT_BASE + idx
                self._mount_choice_ids[disk.mountpoint] = cid
                mount_children.append(
                    MenuItem(
                        item_id=cid,
                        label=f"{disk.mountpoint}  ({format_bytes(disk.total_bytes, short=True)})",
                        toggle_type="radio",
                        toggle_state=1 if disk.mountpoint == active_mount else 0,
                        on_click=lambda m=disk.mountpoint: self.set_primary_mount(m),
                    )
                )
            items.append(
                MenuItem(
                    item_id=ID_MOUNT_MENU,
                    label="Primary Storage Mount",
                    children=mount_children,
                )
            )

        # Autostart checkbox
        items.append(
            MenuItem(
                item_id=ID_AUTOSTART,
                label="Start Automatically on Login",
                toggle_type="checkmark",
                toggle_state=1 if is_autostart_enabled(self._config_base_dir) else 0,
                on_click=self.toggle_autostart,
            )
        )

        items.append(MenuItem(item_id=ID_SEP_QUIT, item_type="separator"))
        items.append(
            MenuItem(
                item_id=ID_REFRESH,
                label="Refresh Now",
                icon_name="view-refresh-symbolic",
                on_click=self.refresh_now,
            )
        )
        items.append(
            MenuItem(
                item_id=ID_QUIT,
                label="Quit",
                icon_name="application-exit-symbolic",
                on_click=self.quit,
            )
        )
        return items

    @staticmethod
    def _format_cpu_menu(snapshot: ResourceSnapshot) -> str:
        cpu = snapshot.cpu
        bar = format_progress_bar(cpu.percent, width=10)
        return f"CPU   {cpu.percent:5.1f}%   {bar}"

    @staticmethod
    def _format_cpu_meta(snapshot: ResourceSnapshot) -> str:
        cpu = snapshot.cpu
        l1, l5, l15 = cpu.load_avg
        temp = f"  ·  {cpu.temperature_c:.0f}°C" if cpu.temperature_c is not None else ""
        cores = "Core" if cpu.core_count == 1 else "Cores"
        return f"   {cpu.core_count} {cores}  ·  Load {l1:.2f} · {l5:.2f} · {l15:.2f}{temp}"

    @staticmethod
    def _format_ram_menu(snapshot: ResourceSnapshot) -> str:
        m = snapshot.memory
        bar = format_progress_bar(m.percent, width=10)
        return (
            f"RAM   {m.percent:5.1f}%   {bar}   "
            f"{format_bytes(m.used_bytes)} / {format_bytes(m.total_bytes)}"
        )

    @staticmethod
    def _format_ram_meta(snapshot: ResourceSnapshot) -> str:
        m = snapshot.memory
        return f"   Available {format_bytes(m.available_bytes)}  ·  Cache {format_bytes(m.cached_bytes)}"

    @staticmethod
    def _format_swap_menu(snapshot: ResourceSnapshot) -> str:
        m = snapshot.memory
        bar = format_progress_bar(m.swap_percent, width=10)
        return (
            f"Swap  {m.swap_percent:5.1f}%   {bar}   "
            f"{format_bytes(m.swap_used_bytes)} / {format_bytes(m.swap_total_bytes)}"
        )

    @staticmethod
    def _format_disk_menu(disk, primary_disk) -> str:
        star = "★ " if primary_disk and disk.mountpoint == primary_disk.mountpoint else ""
        bar = format_progress_bar(disk.percent, width=10)
        return (
            f"{star}{disk.mountpoint}   {disk.percent:5.1f}%   {bar}   "
            f"{format_bytes(disk.used_bytes)} / {format_bytes(disk.total_bytes)}"
        )

    @staticmethod
    def _format_disk_meta(disk) -> str:
        return f"   Free {format_bytes(disk.free_bytes)}  ·  {disk.fstype}  ({disk.device})"

    @staticmethod
    def _format_tooltip_body(snapshot: ResourceSnapshot) -> str:
        lines = [
            f"CPU: {snapshot.cpu.percent:.1f}% (Load {snapshot.cpu.load_avg[0]:.2f})",
            f"RAM: {format_bytes(snapshot.memory.used_bytes)} / {format_bytes(snapshot.memory.total_bytes)} ({snapshot.memory.percent:.1f}%)",
        ]
        if snapshot.primary_disk:
            d = snapshot.primary_disk
            lines.append(
                f"Storage ({d.mountpoint}): {format_bytes(d.used_bytes)} / {format_bytes(d.total_bytes)} ({d.percent:.1f}%)"
            )
        return "\n".join(lines)

    def refresh_now(self) -> None:
        """Collect fresh metrics and push updates to SNI tray, DBusMenu, and detail window."""
        snapshot = self._collector.collect(record_history=True)
        self._last_snapshot = snapshot

        disk_pct = snapshot.primary_disk.percent if snapshot.primary_disk else 0.0
        label = format_tray_label(snapshot, mode=self._config.label_format)
        guide = LABEL_GUIDES.get(self._config.label_format, LABEL_GUIDES["compact"])
        pixmaps = render_icon_pixmaps(snapshot.cpu.percent, snapshot.memory.percent, disk_pct)
        tooltip = self._format_tooltip_body(snapshot)

        if self._menu is not None:
            new_sig = tuple(d.mountpoint for d in snapshot.disks)
            has_swap = snapshot.memory.swap_total_bytes > 0
            if new_sig != self._disk_signature or has_swap != self._has_swap or not self._disk_item_ids:
                self._disk_signature = new_sig
                self._has_swap = has_swap
                self._menu.set_items(self._build_menu_items(snapshot), emit_layout=True)
            else:
                label_updates = {
                    ID_CPU: self._format_cpu_menu(snapshot),
                    ID_CPU_META: self._format_cpu_meta(snapshot),
                    ID_RAM: self._format_ram_menu(snapshot),
                    ID_RAM_META: self._format_ram_meta(snapshot),
                }
                icon_updates = {
                    ID_CPU: render_menu_gauge_png(snapshot.cpu.percent),
                    ID_RAM: render_menu_gauge_png(snapshot.memory.percent),
                }
                if has_swap:
                    label_updates[ID_SWAP] = self._format_swap_menu(snapshot)
                    icon_updates[ID_SWAP] = render_menu_gauge_png(
                        snapshot.memory.swap_percent, accent="swap"
                    )
                for disk in snapshot.disks:
                    item_id = self._disk_item_ids.get(disk.mountpoint)
                    meta_id = self._disk_meta_ids.get(disk.mountpoint)
                    if item_id is not None:
                        label_updates[item_id] = self._format_disk_menu(disk, snapshot.primary_disk)
                        icon_updates[item_id] = render_menu_gauge_png(disk.percent)
                    if meta_id is not None:
                        label_updates[meta_id] = self._format_disk_meta(disk)
                self._menu.update_item_views(
                    label_updates=label_updates,
                    icon_data_updates=icon_updates,
                )

        if self._sni is not None:
            self._sni.update(
                label=label,
                label_guide=guide,
                icon_pixmaps=pixmaps,
                tooltip_body=tooltip,
                accessible_desc=label or tooltip.replace("\n", ", "),
            )

        if self._detail_window is not None and self._detail_window.get_visible():
            self._detail_window.update(snapshot, self._collector.history)

    def set_label_format(self, mode: str) -> None:
        if mode not in VALID_LABEL_FORMATS:
            return
        self._config.label_format = mode
        save_config(self._config, self._config_base_dir)
        if self._menu is not None:
            self._menu.update_toggle_states({
                ID_FORMAT_COMPACT: 1 if mode == "compact" else 0,
                ID_FORMAT_DETAILED: 1 if mode == "detailed" else 0,
                ID_FORMAT_ICON_ONLY: 1 if mode == "icon-only" else 0,
            })
        self.refresh_now()

    def set_interval(self, seconds: int) -> None:
        if seconds < 1:
            return
        self._config.interval_seconds = seconds
        save_config(self._config, self._config_base_dir)
        self._schedule_timer()
        if self._menu is not None:
            self._menu.update_toggle_states({
                ID_INTERVAL_BASE + idx: 1 if sec == seconds else 0
                for idx, sec in enumerate(VALID_INTERVALS)
            })

    def set_primary_mount(self, mountpoint: str) -> None:
        self._config.primary_mount = mountpoint
        self._collector.primary_mount = mountpoint
        save_config(self._config, self._config_base_dir)
        if self._menu is not None:
            self._menu.update_toggle_states({
                cid: 1 if m == mountpoint else 0
                for m, cid in self._mount_choice_ids.items()
            })
        self.refresh_now()

    def toggle_autostart(self) -> None:
        currently = is_autostart_enabled(self._config_base_dir)
        new_state = not currently
        ok = set_autostart(
            enabled=new_state,
            exec_path=default_exec_path(),
            icon_path=default_icon_path(),
            base_dir=self._config_base_dir,
        )
        if ok and self._menu is not None:
            self._menu.update_toggle_states({ID_AUTOSTART: 1 if new_state else 0})

    def open_detail_window(self) -> None:
        """Lazily initialize GTK3 and present the live detail window."""
        try:
            if not self._gtk_ready:
                gi.require_version("Gtk", "3.0")
                from gi.repository import Gtk  # noqa: E402

                ok, _ = Gtk.init_check([])
                if not ok:
                    LOG.warning("GTK display is unavailable; cannot open detailed monitor window.")
                    return
                self._gtk_ready = True

            if self._detail_window is None:
                from .detail_window import DetailMonitorWindow

                self._detail_window = DetailMonitorWindow(
                    icon_path=default_icon_path(),
                    on_refresh_request=self.refresh_now,
                )

            if self._last_snapshot is not None:
                self._detail_window.update(self._last_snapshot, self._collector.history)
            self._detail_window.present_window()
        except Exception as exc:
            LOG.warning("Failed to open GTK3 detailed monitor window: %s", exc)

    def quit(self) -> None:
        self._stopping = True
        if self._loop is not None and self._loop.is_running():
            self._loop.quit()

    def _cleanup(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        if self._detail_window is not None:
            self._detail_window.destroy()
            self._detail_window = None
        if self._sni is not None:
            self._sni.close()
            self._sni = None
        if self._menu is not None:
            self._menu.close()
            self._menu = None
        if self._bus_owner_id:
            Gio.bus_unown_name(self._bus_owner_id)
            self._bus_owner_id = 0


def print_snapshot_cli(primary_mount: str = "/", label_format: str = "compact") -> int:
    """Print a one-shot CPU, RAM, and Storage summary to stdout."""
    collector = SystemMetricsCollector(primary_mount=primary_mount)
    time.sleep(0.15)
    snap = collector.collect(record_history=False)

    print(f"=== {__app_name__} v{__version__} ===")
    print(f"Tray Label : {format_tray_label(snap, mode=label_format) or '(icon-only)'}")
    temp = f" | Temp: {snap.cpu.temperature_c:.0f}°C" if snap.cpu.temperature_c is not None else ""
    l1, l5, l15 = snap.cpu.load_avg
    cores = "core" if snap.cpu.core_count == 1 else "cores"
    print(
        f"CPU        : {snap.cpu.percent:5.1f}% ({snap.cpu.core_count} {cores}) "
        f"| Load: {l1:.2f}, {l5:.2f}, {l15:.2f}{temp}"
    )
    if snap.cpu.per_core:
        cores_str = "  ".join(f"C{i}:{p:4.1f}%" for i, p in enumerate(snap.cpu.per_core))
        print(f"Per-Core   : {cores_str}")

    m = snap.memory
    print(
        f"RAM        : {format_bytes(m.used_bytes)} / {format_bytes(m.total_bytes)} "
        f"({m.percent:.1f}%) | Available: {format_bytes(m.available_bytes)} "
        f"| Cache: {format_bytes(m.cached_bytes)}"
    )
    if m.swap_total_bytes > 0:
        print(
            f"Swap       : {format_bytes(m.swap_used_bytes)} / {format_bytes(m.swap_total_bytes)} "
            f"({m.swap_percent:.1f}%)"
        )

    print("Storage    :")
    for d in snap.disks:
        star = "*" if snap.primary_disk and d.mountpoint == snap.primary_disk.mountpoint else " "
        print(
            f"  {star} {d.mountpoint:<16} ({d.device}, {d.fstype}): "
            f"{format_bytes(d.used_bytes)} / {format_bytes(d.total_bytes)} "
            f"({d.percent:.1f}%) | Free: {format_bytes(d.free_bytes)}"
        )
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=__app_id__,
        description="Display real-time CPU, RAM, and Storage usage in the Linux system tray.",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=None,
        help="Update interval in seconds (e.g. 1, 2, 5, 10).",
    )
    parser.add_argument(
        "--format",
        choices=VALID_LABEL_FORMATS,
        default=None,
        help="Tray label format: compact, detailed, or icon-only.",
    )
    parser.add_argument(
        "--mount",
        type=str,
        default=None,
        help="Primary storage mountpoint displayed in the tray bar (default: /).",
    )
    parser.add_argument(
        "--window",
        action="store_true",
        help="Open the GTK3 detailed monitor window immediately on startup.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Print a single CPU/RAM/Storage snapshot to stdout and exit.",
    )
    parser.add_argument(
        "--install-autostart",
        action="store_true",
        help="Enable autostart on login (~/.config/autostart/).",
    )
    parser.add_argument(
        "--remove-autostart",
        action="store_true",
        help="Disable autostart on login.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug logging to stderr.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{__app_name__} {__version__}",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    cfg = load_config()
    if args.interval is not None:
        cfg.interval_seconds = args.interval
    if args.format is not None:
        cfg.label_format = args.format
    if args.mount is not None:
        cfg.primary_mount = args.mount
    cfg.sanitize()

    if args.install_autostart:
        ok = set_autostart(True, exec_path=default_exec_path(), icon_path=default_icon_path())
        print("Autostart enabled." if ok else "Failed to enable autostart.", file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1

    if args.remove_autostart:
        ok = set_autostart(False, exec_path=default_exec_path(), icon_path=default_icon_path())
        print("Autostart disabled." if ok else "Failed to disable autostart.", file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1

    if args.once:
        return print_snapshot_cli(primary_mount=cfg.primary_mount, label_format=cfg.label_format)

    app = TrayResourceMonitorApp(config=cfg, open_window_on_start=args.window)
    return app.run()
