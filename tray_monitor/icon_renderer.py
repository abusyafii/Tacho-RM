"""Dynamic Tacho V2 tray icon and static app icon renderer for Tacho RM."""

from __future__ import annotations

from functools import lru_cache
import io
import math
from typing import List, Optional, Tuple

import cairo
from PIL import Image


# Status palette (R, G, B, A)
COLOR_OK = (34, 197, 94, 255)      # Green  (< 60%)
COLOR_WARN = (245, 158, 11, 255)   # Amber  (60% - 84.9%)
COLOR_CRIT = (239, 68, 68, 255)    # Red    (>= 85%)

# Tacho V2 dual-tone palette (0..1 floats for Cairo)
TACHO_BG_RGB = (0.11, 0.115, 0.125)
TACHO_WHITE_RGB = (0.95, 0.96, 0.97)
TACHO_ORANGE_RGB = (1.0, 0.36, 0.12)
TACHO_CRIT_RGB = (0.937, 0.267, 0.267)


def usage_color_rgba(percent: float) -> Tuple[int, int, int, int]:
    """Return RGBA status color for a utilization percentage (0..100)."""
    if percent >= 85.0:
        return COLOR_CRIT
    if percent >= 60.0:
        return COLOR_WARN
    return COLOR_OK


def usage_color_hex(percent: float) -> str:
    """Return hex RGB color string for a utilization percentage (0..100)."""
    r, g, b, _ = usage_color_rgba(percent)
    return f"#{r:02x}{g:02x}{b:02x}"


def _draw_squircle(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _draw_tacho_v2(
    cr: cairo.Context,
    size: int,
    needle_percent: float = 68.0,
    critical: bool = False,
) -> None:
    """Draw the minimalist Tacho V2 dual-tone logo onto a Cairo context."""
    s = float(size)
    m = s * 0.02
    bx, by = m, m
    bw, bh = s - 2 * m, s - 2 * m
    rad = bw * 0.24

    # Matte obsidian rounded square
    _draw_squircle(cr, bx, by, bw, bh, rad)
    cr.set_source_rgb(*TACHO_BG_RGB)
    cr.fill_preserve()
    cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
    cr.set_line_width(max(1.0, bw * 0.018))
    cr.stroke()

    cx = bx + bw * 0.50
    cy = by + bh * 0.53
    r = bw * 0.30
    sw = max(1.8, bw * 0.082)

    cr.set_line_cap(cairo.LINE_CAP_ROUND)

    # Crisp white main arc (145° -> 305°)
    cr.arc(cx, cy, r, math.radians(145), math.radians(305))
    cr.set_source_rgb(*TACHO_WHITE_RGB)
    cr.set_line_width(sw)
    cr.stroke()

    # Signal-orange (or critical red) redline segment (325° -> 395°)
    accent = TACHO_CRIT_RGB if critical else TACHO_ORANGE_RGB
    cr.arc(cx, cy, r, math.radians(325), math.radians(395))
    cr.set_source_rgb(*accent)
    cr.set_line_width(sw)
    cr.stroke()

    # Dynamic needle sweeping 145° (0%) -> 395° (100%)
    clamped = max(0.0, min(100.0, needle_percent))
    angle = math.radians(145.0 + (clamped / 100.0) * 250.0)
    cr.move_to(cx, cy)
    cr.line_to(cx + math.cos(angle) * (r * 0.72), cy + math.sin(angle) * (r * 0.72))
    cr.set_source_rgb(*accent)
    cr.set_line_width(max(1.6, bw * 0.066))
    cr.stroke()

    # Crisp white center pivot dot
    cr.arc(cx, cy, max(1.6, bw * 0.066), 0, 2 * math.pi)
    cr.set_source_rgb(*TACHO_WHITE_RGB)
    cr.fill()


def _cairo_surface_to_rgba_image(surface: cairo.ImageSurface) -> Image.Image:
    """Convert a premultiplied Cairo ARGB32 (little-endian BGRA) surface to PIL RGBA."""
    width = surface.get_width()
    height = surface.get_height()
    # Cairo FORMAT_ARGB32 stores premultiplied pixels as native-endian 32-bit (BGRA on x86_64)
    raw = bytes(surface.get_data())
    bgra = Image.frombuffer("RGBA", (width, height), raw, "raw", "BGRA", surface.get_stride(), 1)
    # Un-premultiply alpha for crisp Pillow RGBA output
    rgba = bgra.copy()
    px = rgba.load()
    for y in range(height):
        for x in range(width):
            r, g, b, a = px[x, y]
            if 0 < a < 255:
                px[x, y] = (
                    min(255, (r * 255 + a // 2) // a),
                    min(255, (g * 255 + a // 2) // a),
                    min(255, (b * 255 + a // 2) // a),
                    a,
                )
    return rgba


def render_tray_image(
    cpu_pct: float,
    ram_pct: float,
    disk_pct: float,
    size: int = 24,
) -> Image.Image:
    """Render a live Tacho V2 tray icon whose needle reflects current resource load."""
    # Needle follows primary active load (CPU), with critical alert color if any resource >= 85%
    peak = max(cpu_pct, ram_pct, disk_pct)
    needle_val = max(cpu_pct, ram_pct * 0.65)
    critical = peak >= 85.0

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    _draw_tacho_v2(cr, size=size, needle_percent=needle_val, critical=critical)
    return _cairo_surface_to_rgba_image(surface)


def rgba_image_to_argb32_bytes(img: Image.Image) -> bytes:
    """Convert a PIL RGBA image to network byte-order ARGB32 bytes for StatusNotifierItem."""
    rgba = img.convert("RGBA")
    r, g, b, a = rgba.split()
    argb = Image.merge("RGBA", (a, r, g, b))
    return argb.tobytes()


def render_icon_pixmaps(
    cpu_pct: float,
    ram_pct: float,
    disk_pct: float,
    sizes: Tuple[int, ...] = (24, 48),
) -> List[Tuple[int, int, bytes]]:
    """Render StatusNotifierItem IconPixmap array: list of (width, height, argb32_bytes)."""
    pixmaps: List[Tuple[int, int, bytes]] = []
    for sz in sizes:
        img = render_tray_image(cpu_pct, ram_pct, disk_pct, size=sz)
        pixmaps.append((sz, sz, rgba_image_to_argb32_bytes(img)))
    return pixmaps


def save_static_app_icon(path: str, size: int = 256) -> None:
    """Save the official Tacho V2 PNG app icon for the desktop launcher and detail window."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    _draw_tacho_v2(cr, size=size, needle_percent=68.0, critical=False)
    surface.write_to_png(path)


def save_static_app_svg(path: str, size: int = 256) -> None:
    """Save the official Tacho V2 scalable SVG icon."""
    surface = cairo.SVGSurface(path, float(size), float(size))
    cr = cairo.Context(surface)
    _draw_tacho_v2(cr, size=size, needle_percent=68.0, critical=False)
    surface.finish()


@lru_cache(maxsize=64)
def _render_mini_ring_png_cached(bucket_pct: int, accent_override: Optional[str], size: int) -> bytes:
    """Render a crisp circular radial gauge PNG (cached in 5% buckets) for DBusMenu icon-data."""
    pct = max(0, min(100, bucket_pct))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    s = float(size)
    cx, cy = s / 2.0, s / 2.0
    r = s * 0.36
    sw = max(2.2, s * 0.14)

    # Subtle dark circular track
    cr.arc(cx, cy, r, 0, 2 * math.pi)
    cr.set_source_rgba(1.0, 1.0, 1.0, 0.18)
    cr.set_line_width(sw)
    cr.stroke()

    # Color selection: severity-based or explicit swap violet
    if accent_override == "swap" and pct < 85:
        rgb = (0.659, 0.333, 0.969)  # Electric Violet
    elif pct >= 85:
        rgb = (0.937, 0.267, 0.267)  # Critical Red
    elif pct >= 60:
        rgb = (0.961, 0.620, 0.043)  # Warning Amber
    else:
        rgb = (0.133, 0.773, 0.369)  # Healthy Emerald

    if pct > 0:
        start = -math.pi / 2.0
        end = start + (pct / 100.0) * 2.0 * math.pi
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.arc(cx, cy, r, start, end)
        cr.set_source_rgb(*rgb)
        cr.set_line_width(sw)
        cr.stroke()

    # Subtle center dot matching active color
    cr.arc(cx, cy, s * 0.11, 0, 2 * math.pi)
    cr.set_source_rgb(*rgb)
    cr.fill()

    buf = io.BytesIO()
    surface.write_to_png(buf)
    return buf.getvalue()


def render_menu_gauge_png(
    percent: float,
    accent: Optional[str] = None,
    size: int = 32,
) -> bytes:
    """Return PNG bytes for a crisp mini circular ring gauge in DBusMenu items."""
    clamped = max(0.0, min(100.0, percent))
    # Bucket to nearest 5% (with 0% and 100% preserved) so D-Bus updates only fire on visible change
    if clamped <= 0.5:
        bucket = 0
    elif clamped >= 99.5:
        bucket = 100
    else:
        bucket = max(5, min(95, int(round(clamped / 5.0) * 5)))
    return _render_mini_ring_png_cached(bucket, accent, size)


@lru_cache(maxsize=4)
def render_menu_logo_png(size: int = 32) -> bytes:
    """Return PNG bytes of the Tacho V2 emblem for the dropdown menu header."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    _draw_tacho_v2(cr, size=size, needle_percent=68.0, critical=False)
    buf = io.BytesIO()
    surface.write_to_png(buf)
    return buf.getvalue()


def format_progress_bar(percent: float, width: int = 10) -> str:
    """Render a crisp compact Unicode progress bar (e.g. '██████░░░░')."""
    clamped = max(0.0, min(100.0, percent))
    filled = int(round((clamped / 100.0) * width))
    filled = max(0, min(width, filled))
    if clamped > 0.5 and filled == 0:
        filled = 1
    return ("█" * filled) + ("░" * (width - filled))
