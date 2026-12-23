"""GTK 3 + Cairo live resource monitor detail window.

Opened on demand from the tray dropdown menu ("Open Detailed Monitor...") or
via the `--window` CLI flag. Closing the window hides it without exiting the
tray monitor.
"""

from __future__ import annotations

import os
from typing import Callable, List, Optional, Sequence

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from . import __app_name__, __version__
from .metrics import MetricsHistory, ResourceSnapshot, format_bytes


CSS_STYLE = b"""
window.rm-window {
    background-color: #0f172a;
    color: #e2e8f0;
}
.rm-card {
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 10px;
    padding: 12px 14px;
}
.rm-section-title {
    font-weight: 700;
    font-size: 13px;
    color: #94a3b8;
}
.rm-big-value {
    font-weight: 800;
    font-size: 20px;
    color: #f8fafc;
}
.rm-meta {
    font-size: 12px;
    color: #94a3b8;
}
.rm-disk-title {
    font-weight: 600;
    font-size: 12px;
    color: #e2e8f0;
}
.rm-core-label {
    font-size: 11px;
    color: #cbd5e1;
}
progressbar trough {
    min-height: 7px;
    border-radius: 4px;
    background-color: #0f172a;
}
progressbar progress {
    min-height: 7px;
    border-radius: 4px;
}
progressbar.level-ok progress {
    background-color: #22c55e;
}
progressbar.level-warn progress {
    background-color: #f59e0b;
}
progressbar.level-crit progress {
    background-color: #ef4444;
}
progressbar.level-swap progress {
    background-color: #a855f7;
}
"""


def _apply_level_class(bar: Gtk.ProgressBar, percent: float, override: Optional[str] = None) -> None:
    ctx = bar.get_style_context()
    for cls in ("level-ok", "level-warn", "level-crit", "level-swap"):
        ctx.remove_class(cls)
    if override:
        ctx.add_class(override)
    elif percent >= 85.0:
        ctx.add_class("level-crit")
    elif percent >= 60.0:
        ctx.add_class("level-warn")
    else:
        ctx.add_class("level-ok")


class SparklineChart(Gtk.DrawingArea):
    """Smooth Cairo rolling area/line graph for 0..100% resource history."""

    def __init__(self, line_rgb: tuple[float, float, float], maxlen: int = 60) -> None:
        super().__init__()
        self._line_rgb = line_rgb
        self._maxlen = maxlen
        self._samples: List[float] = []
        self.set_size_request(-1, 68)
        self.connect("draw", self._on_draw)

    def set_samples(self, samples: Sequence[float]) -> None:
        self._samples = list(samples)
        self.queue_draw()

    def _on_draw(self, _widget: Gtk.Widget, cr: cairo.Context) -> bool:
        alloc = self.get_allocation()
        w = max(1, alloc.width)
        h = max(1, alloc.height)
        pad_x = 4.0
        pad_y = 6.0
        plot_w = max(1.0, w - 2 * pad_x)
        plot_h = max(1.0, h - 2 * pad_y)

        # Rounded dark chart background
        r = 6.0
        cr.new_sub_path()
        cr.arc(w - r, r, r, -1.5708, 0)
        cr.arc(w - r, h - r, r, 0, 1.5708)
        cr.arc(r, h - r, r, 1.5708, 3.1416)
        cr.arc(r, r, r, 3.1416, 4.7124)
        cr.close_path()
        cr.set_source_rgba(0.059, 0.090, 0.165, 1.0)
        cr.fill_preserve()
        cr.set_source_rgba(0.20, 0.255, 0.333, 0.8)
        cr.set_line_width(1.0)
        cr.stroke()

        # Subtle horizontal grid lines (25%, 50%, 75%)
        cr.set_source_rgba(0.39, 0.45, 0.55, 0.22)
        cr.set_line_width(1.0)
        for frac in (0.25, 0.5, 0.75):
            gy = pad_y + plot_h * (1.0 - frac)
            cr.move_to(pad_x, gy)
            cr.line_to(w - pad_x, gy)
            cr.stroke()

        if len(self._samples) < 2:
            return False

        count = len(self._samples)
        step = plot_w / max(1, self._maxlen - 1)
        start_x = pad_x + plot_w - (count - 1) * step

        points = []
        for idx, val in enumerate(self._samples):
            clamped = max(0.0, min(100.0, val))
            px = start_x + idx * step
            py = pad_y + plot_h * (1.0 - clamped / 100.0)
            points.append((px, py))

        red, green, blue = self._line_rgb

        # Gradient fill under curve
        grad = cairo.LinearGradient(0, pad_y, 0, pad_y + plot_h)
        grad.add_color_stop_rgba(0.0, red, green, blue, 0.35)
        grad.add_color_stop_rgba(1.0, red, green, blue, 0.03)

        cr.move_to(points[0][0], pad_y + plot_h)
        for px, py in points:
            cr.line_to(px, py)
        cr.line_to(points[-1][0], pad_y + plot_h)
        cr.close_path()
        cr.set_source(grad)
        cr.fill()

        # Crisp line stroke
        cr.move_to(points[0][0], points[0][1])
        for px, py in points[1:]:
            cr.line_to(px, py)
        cr.set_source_rgba(red, green, blue, 0.95)
        cr.set_line_width(2.0)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.stroke()

        # Latest point dot
        lx, ly = points[-1]
        cr.arc(lx, ly, 3.0, 0, 6.2832)
        cr.set_source_rgba(red, green, blue, 1.0)
        cr.fill()
        return False


class DetailMonitorWindow(Gtk.Window):
    """Live GTK3 window showing CPU, RAM, and Storage charts & details."""

    def __init__(
        self,
        icon_path: Optional[str] = None,
        on_refresh_request: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(title=__app_name__)
        self._on_refresh_request = on_refresh_request
        self._core_bars: List[tuple[Gtk.Label, Gtk.ProgressBar]] = []
        self._disk_signature: tuple[str, ...] = ()
        self._disk_rows: List[tuple[Gtk.Label, Gtk.ProgressBar, Gtk.Label]] = []

        self._install_css()
        self.get_style_context().add_class("rm-window")
        self.set_default_size(560, 560)
        self.set_border_width(12)
        self.set_position(Gtk.WindowPosition.CENTER)

        if icon_path and os.path.exists(icon_path):
            try:
                self.set_icon_from_file(icon_path)
            except Exception:
                pass

        # HeaderBar
        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.props.title = __app_name__
        header.props.subtitle = f"CPU • RAM • Storage (v{__version__})"
        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        refresh_btn.set_tooltip_text("Refresh now")
        refresh_btn.connect("clicked", self._on_refresh_clicked)
        header.pack_end(refresh_btn)
        self.set_titlebar(header)

        # Hide on close instead of terminating the tray daemon
        self.connect("delete-event", self._on_delete_event)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.add(scroll)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll.add(main_box)

        # --- CPU Card ---
        cpu_card = self._make_card()
        cpu_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cpu_title = Gtk.Label(label="CPU")
        cpu_title.set_xalign(0.0)
        cpu_title.get_style_context().add_class("rm-section-title")
        self._cpu_value = Gtk.Label(label="0.0%")
        self._cpu_value.get_style_context().add_class("rm-big-value")
        cpu_head.pack_start(cpu_title, True, True, 0)
        cpu_head.pack_end(self._cpu_value, False, False, 0)
        cpu_card.pack_start(cpu_head, False, False, 0)

        self._cpu_meta = Gtk.Label(label="Load avg: —")
        self._cpu_meta.set_xalign(0.0)
        self._cpu_meta.get_style_context().add_class("rm-meta")
        cpu_card.pack_start(self._cpu_meta, False, False, 0)

        self._cpu_chart = SparklineChart(line_rgb=(0.22, 0.74, 0.97))
        cpu_card.pack_start(self._cpu_chart, False, False, 4)

        self._cores_grid = Gtk.Grid()
        self._cores_grid.set_column_spacing(12)
        self._cores_grid.set_row_spacing(6)
        self._cores_grid.set_column_homogeneous(True)
        cpu_card.pack_start(self._cores_grid, False, False, 2)
        main_box.pack_start(cpu_card, False, False, 0)

        # --- RAM & Swap Card ---
        ram_card = self._make_card()
        ram_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ram_title = Gtk.Label(label="RAM & SWAP")
        ram_title.set_xalign(0.0)
        ram_title.get_style_context().add_class("rm-section-title")
        self._ram_value = Gtk.Label(label="0.0%")
        self._ram_value.get_style_context().add_class("rm-big-value")
        ram_head.pack_start(ram_title, True, True, 0)
        ram_head.pack_end(self._ram_value, False, False, 0)
        ram_card.pack_start(ram_head, False, False, 0)

        self._ram_meta = Gtk.Label(label="Used: —")
        self._ram_meta.set_xalign(0.0)
        self._ram_meta.get_style_context().add_class("rm-meta")
        ram_card.pack_start(self._ram_meta, False, False, 0)

        self._ram_chart = SparklineChart(line_rgb=(0.66, 0.33, 0.97))
        ram_card.pack_start(self._ram_chart, False, False, 4)

        self._ram_bar = Gtk.ProgressBar()
        ram_card.pack_start(self._ram_bar, False, False, 2)

        self._swap_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._swap_label = Gtk.Label(label="Swap: —")
        self._swap_label.set_xalign(0.0)
        self._swap_label.get_style_context().add_class("rm-meta")
        self._swap_bar = Gtk.ProgressBar()
        self._swap_box.pack_start(self._swap_label, False, False, 0)
        self._swap_box.pack_start(self._swap_bar, False, False, 0)
        ram_card.pack_start(self._swap_box, False, False, 4)
        main_box.pack_start(ram_card, False, False, 0)

        # --- Storage Card ---
        disk_card = self._make_card()
        disk_title = Gtk.Label(label="STORAGE")
        disk_title.set_xalign(0.0)
        disk_title.get_style_context().add_class("rm-section-title")
        disk_card.pack_start(disk_title, False, False, 0)

        self._disk_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        disk_card.pack_start(self._disk_list_box, False, False, 4)
        main_box.pack_start(disk_card, False, False, 0)

        self.show_all()
        self.hide()

    @staticmethod
    def _install_css() -> None:
        screen = Gdk.Screen.get_default()
        if screen is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS_STYLE)
        Gtk.StyleContext.add_provider_for_screen(
            screen,
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    @staticmethod
    def _make_card() -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.get_style_context().add_class("rm-card")
        return box

    def _on_delete_event(self, _widget: Gtk.Widget, _event: Gdk.Event) -> bool:
        self.hide()
        return True

    def _on_refresh_clicked(self, _btn: Gtk.Button) -> None:
        if self._on_refresh_request is not None:
            self._on_refresh_request()

    def present_window(self) -> None:
        self.show_all()
        self.present()

    def _ensure_core_bars(self, count: int) -> None:
        if len(self._core_bars) == count:
            return
        for child in self._cores_grid.get_children():
            self._cores_grid.remove(child)
        self._core_bars.clear()

        cols = 2 if count <= 8 else 4
        for idx in range(count):
            cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            lbl = Gtk.Label(label=f"Core {idx}: 0%")
            lbl.set_xalign(0.0)
            lbl.get_style_context().add_class("rm-core-label")
            bar = Gtk.ProgressBar()
            cell.pack_start(lbl, False, False, 0)
            cell.pack_start(bar, False, False, 0)
            self._cores_grid.attach(cell, idx % cols, idx // cols, 1, 1)
            self._core_bars.append((lbl, bar))
        self._cores_grid.show_all()

    def _ensure_disk_rows(self, snapshot: ResourceSnapshot) -> None:
        sig = tuple(d.mountpoint for d in snapshot.disks)
        if sig == self._disk_signature:
            return
        self._disk_signature = sig
        for child in self._disk_list_box.get_children():
            self._disk_list_box.remove(child)
        self._disk_rows.clear()

        for disk in snapshot.disks:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            top = Gtk.Label(label=f"{disk.mountpoint}  ({disk.device} • {disk.fstype})")
            top.set_xalign(0.0)
            top.get_style_context().add_class("rm-disk-title")
            bar = Gtk.ProgressBar()
            meta = Gtk.Label(label="")
            meta.set_xalign(0.0)
            meta.get_style_context().add_class("rm-meta")
            row.pack_start(top, False, False, 0)
            row.pack_start(bar, False, False, 0)
            row.pack_start(meta, False, False, 0)
            self._disk_list_box.pack_start(row, False, False, 0)
            self._disk_rows.append((top, bar, meta))
        self._disk_list_box.show_all()

    def update(self, snapshot: ResourceSnapshot, history: MetricsHistory) -> None:
        """Update all widgets from the latest ResourceSnapshot."""
        # CPU
        cpu = snapshot.cpu
        self._cpu_value.set_text(f"{cpu.percent:.1f}%")
        l1, l5, l15 = cpu.load_avg
        temp_str = f"  •  Temp: {cpu.temperature_c:.0f}°C" if cpu.temperature_c is not None else ""
        cores_word = "Core" if cpu.core_count == 1 else "Cores"
        self._cpu_meta.set_text(
            f"{cpu.core_count} {cores_word}  •  Load: {l1:.2f}, {l5:.2f}, {l15:.2f}{temp_str}"
        )
        self._cpu_chart.set_samples(history.cpu)

        if cpu.per_core:
            self._ensure_core_bars(len(cpu.per_core))
            for idx, pct in enumerate(cpu.per_core):
                lbl, bar = self._core_bars[idx]
                lbl.set_text(f"Core {idx}: {pct:4.1f}%")
                bar.set_fraction(max(0.0, min(1.0, pct / 100.0)))
                _apply_level_class(bar, pct)

        # RAM & Swap
        mem = snapshot.memory
        self._ram_value.set_text(f"{mem.percent:.1f}%")
        self._ram_meta.set_text(
            f"Used: {format_bytes(mem.used_bytes)} / {format_bytes(mem.total_bytes)}  •  "
            f"Available: {format_bytes(mem.available_bytes)}  •  "
            f"Cache: {format_bytes(mem.cached_bytes)}"
        )
        self._ram_chart.set_samples(history.ram)
        self._ram_bar.set_fraction(max(0.0, min(1.0, mem.percent / 100.0)))
        _apply_level_class(self._ram_bar, mem.percent)

        if mem.swap_total_bytes > 0:
            self._swap_box.set_visible(True)
            self._swap_label.set_text(
                f"Swap: {format_bytes(mem.swap_used_bytes)} / {format_bytes(mem.swap_total_bytes)} "
                f"({mem.swap_percent:.1f}%)"
            )
            self._swap_bar.set_fraction(max(0.0, min(1.0, mem.swap_percent / 100.0)))
            _apply_level_class(self._swap_bar, mem.swap_percent, override="level-swap")
        else:
            self._swap_box.set_visible(False)

        # Storage
        self._ensure_disk_rows(snapshot)
        for idx, disk in enumerate(snapshot.disks):
            top, bar, meta = self._disk_rows[idx]
            primary_tag = " [Primary]" if snapshot.primary_disk and disk.mountpoint == snapshot.primary_disk.mountpoint else ""
            top.set_text(f"{disk.mountpoint}{primary_tag}  ({disk.device} • {disk.fstype})")
            bar.set_fraction(max(0.0, min(1.0, disk.percent / 100.0)))
            _apply_level_class(bar, disk.percent)
            meta.set_text(
                f"Used: {format_bytes(disk.used_bytes)} / {format_bytes(disk.total_bytes)} "
                f"({disk.percent:.1f}%)  •  Free: {format_bytes(disk.free_bytes)}"
            )
