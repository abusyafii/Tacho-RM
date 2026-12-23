<div align="center">

<img src="assets/tacho-rm.svg" alt="Tacho RM Logo" width="112" height="112" />

# Tacho RM

**Real-time CPU, RAM, and Storage usage in your Linux system tray.**  
Lightweight, zero `pip` dependencies, Wayland & X11 ready.

[![Python](https://img.shields.io/badge/Python-3.8%2B-3776ab?style=flat-square&logo=python&logoColor=white)](#requirements)
[![Platform](https://img.shields.io/badge/Linux-Wayland%20%7C%20X11-111827?style=flat-square&logo=linux&logoColor=white)](#desktop-compatibility)
[![Zero Deps](https://img.shields.io/badge/Dependencies-Zero%20pip%20packages-10b981?style=flat-square)](#requirements)
[![UI](https://img.shields.io/badge/UI-SNI%20%2B%20DBusMenu%20%2B%20GTK3-ff5c1f?style=flat-square)](#features)

</div>

---

## Overview

**Tacho RM** (`tacho-rm`) is a fast, minimal system resource monitor built natively for modern Linux desktops. Instead of relying on `psutil`, `pystray`, or legacy X11 tray hacks, it reads kernel metrics directly from `/proc` and `/sys` and speaks native **StatusNotifierItem (`org.kde.StatusNotifierItem`)** + **DBusMenu (`com.canonical.dbusmenu`)** over `Gio.DBus`.

The result is a crisp, responsive tray indicator that works out of the box on **Ubuntu GNOME (AppIndicator)**, **KDE Plasma**, **XFCE**, **Cinnamon**, and **Waybar** with near-zero CPU and memory overhead.

---

## Features

- **Live Tacho V2 Tray Icon** — Minimalist dual-tone white & signal-orange tachometer icon whose needle moves dynamically with system load, switching to alert red when any resource hits `>= 85%`.
- **Live Top-Bar Readout (`XAyatanaLabel`)** — Switch display modes on the fly from the tray menu:
  - **Compact Percent**: `CPU 14%  RAM 52%  DSK 68%`
  - **Detailed Capacity**: `CPU 14% | RAM 4.0G/7.6G | DSK 299G/457G`
  - **Icon Only**: Keeps your top panel ultra-clean
- **Clean, Scannable Dropdown Menu** — Structured native sections (`CPU`, `MEMORY`, `STORAGE`, `CONTROLS`) with live Unicode progress bars (`██████░░░░`), color-coded radial ring gauges (green `< 60%`, amber `60–84%`, red `>= 85%`), load averages, CPU temperature, Swap, and all mounted physical disks.
- **GTK3 + Cairo Detailed Monitor Window** — Click any metric row or *Open Detailed Monitor...* for live 60-sample rolling sparkline charts, per-core CPU bars, memory/cache/swap breakdown, and a full partition list.
- **Built for Daily Use** — Single-instance D-Bus guard prevents duplicate tray icons, automatic re-registration survives GNOME Shell / panel restarts, and preferences persist cleanly in `~/.config/tacho-rm/config.json`.

### Dropdown Preview

```text
  Tacho RM   v1.0.0                               [Tacho Icon]
── CPU ───────────────────────────────────────────────────────
  CPU    24.5%   ███░░░░░░░                        [Live Ring]
     4 Cores  ·  Load 1.24 · 1.15 · 0.98  ·  52°C
── MEMORY ────────────────────────────────────────────────────
  RAM    58.2%   ██████░░░░   4.4 GiB / 7.6 GiB    [Live Ring]
     Available 3.2 GiB  ·  Cache 2.8 GiB
  Swap   68.7%   ███████░░░   1.4 GiB / 2.0 GiB    [Live Ring]
── STORAGE ───────────────────────────────────────────────────
  ★ /    69.0%   ███████░░░   299 GiB / 457 GiB    [Live Ring]
     Free 134 GiB  ·  ext4  (/dev/sda3)
── CONTROLS ──────────────────────────────────────────────────
  Open Detailed Monitor...
  Tray Label Format  ▸
  Update Interval    ▸
  Primary Storage Mount  ▸
  ☑ Start Automatically on Login
──────────────────────────────────────────────────────────────
  Refresh Now
  Quit
```

---

## Desktop Compatibility

| Desktop / Bar | Wayland | X11 | Live Tray Text (`XAyatanaLabel`) | Dynamic Icon & Menu |
| :--- | :---: | :---: | :---: | :---: |
| **Ubuntu GNOME** (`ubuntu-appindicators`) | Yes | Yes | Yes | Yes |
| **KDE Plasma** | Yes | Yes | Tooltip + Menu | Yes |
| **XFCE / Cinnamon / MATE** | — | Yes | Panel-dependent | Yes |
| **Waybar / Swaybar** (`tray` module) | Yes | — | Tooltip + Menu | Yes |

---

## Requirements

Uses standard system packages pre-installed on most Ubuntu/Debian desktops (no `pip install` needed):

- **Python 3.8+**
- **PyGObject** (`python3-gi`, `gir1.2-gtk-3.0`)
- **PyCairo** (`python3-cairo`)
- **Pillow** (`python3-pil`)

On a minimal Debian/Ubuntu install, ensure they are present with:

```bash
sudo apt install python3-gi gir1.2-gtk-3.0 python3-cairo python3-pil
```

---

## Quick Start & Installation

```bash
# Clone the repository
git clone git@github.com:abusyafii/Tacho-RM.git
cd Tacho-RM

# Install CLI symlink (~/.local/bin/tacho-rm) and desktop app launcher
./install.sh install

# Run in the background
~/.local/bin/tacho-rm &
```

You can also launch **Tacho RM** directly from your desktop application menu, or run it straight from the repository without installing:

```bash
./tacho-rm &
```

### Autostart & Uninstall

```bash
# Enable autostart on login (also toggleable directly inside the tray menu)
./install.sh autostart

# Disable autostart
./install.sh no-autostart

# Remove symlink, desktop launcher, and autostart entry
./install.sh uninstall
```

---

## CLI Reference

| Flag | Description |
| :--- | :--- |
| `--interval SECONDS` | Override polling interval in seconds (default: `2`, menu presets: `1, 2, 5, 10`). |
| `--format MODE` | Override tray label format: `compact`, `detailed`, or `icon-only`. |
| `--mount PATH` | Primary storage mountpoint shown in the tray bar (default: `/`). |
| `--window` | Open the GTK3 detailed monitor window immediately on startup. |
| `--once` | Print a one-shot CPU, RAM, and Storage snapshot to stdout and exit. |
| `--install-autostart` | Create `~/.config/autostart/tacho-rm.desktop`. |
| `--remove-autostart` | Remove `~/.config/autostart/tacho-rm.desktop`. |
| `--debug` | Enable verbose debug logging to `stderr`. |
| `--version` | Print application version and exit. |

### Terminal Snapshot Example (`tacho-rm --once`)

```text
=== Tacho RM v1.0.0 ===
Tray Label : CPU 21%  RAM 65%  DSK 69%
CPU        :  20.7% (4 cores) | Load: 2.78, 3.12, 2.12 | Temp: 59°C
Per-Core   : C0:14.3%  C1:25.0%  C2:37.5%  C3:25.0%
RAM        : 5.0 GiB / 7.6 GiB (65.1%) | Available: 2.7 GiB | Cache: 2.5 GiB
Swap       : 1.3 GiB / 2.0 GiB (67.5%)
Storage    :
  * /                (/dev/sda3, ext4): 299 GiB / 457 GiB (69.0%) | Free: 134 GiB
```

---

## Configuration

User preferences are saved automatically whenever you change settings in the tray menu:

**Path:** `~/.config/tacho-rm/config.json`

```json
{
  "interval_seconds": 2,
  "label_format": "compact",
  "primary_mount": "/"
}
```

---

## Project Structure

```text
Tacho-RM/
├── tacho-rm                      # Executable entrypoint
├── install.sh                    # CLI, desktop launcher & autostart installer
├── assets/
│   ├── tacho-rm.png              # 256×256 transparent Tacho V2 app icon
│   └── tacho-rm.svg              # Scalable vector Tacho V2 icon
├── tray_monitor/
│   ├── __init__.py               # App metadata & D-Bus identity
│   ├── app.py                    # Main controller, DBusMenu layout & CLI
│   ├── config.py                 # JSON config persistence & XDG autostart
│   ├── dbus_sni.py               # Pure Gio.DBus StatusNotifierItem & DBusMenu server
│   ├── detail_window.py          # GTK3 + Cairo live sparkline dashboard
│   ├── icon_renderer.py          # Dynamic Tacho V2 ARGB32 icon & menu ring renderer
│   └── metrics.py                # Native /proc, /sys, and os.statvfs collector
└── tests/                        # Unit tests & end-to-end dbus-run-session tests
```

---

## Running Tests

The test suite covers `/proc` parsing, ARGB32 icon rendering, Cairo sparkline drawing, config/autostart helpers, and a real end-to-end D-Bus IPC test using `dbus-run-session`:

```bash
python3 -m unittest discover -s tests -v
```
