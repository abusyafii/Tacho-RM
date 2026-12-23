# Tacho RM

A lightweight Linux system tray monitor that displays real-time **CPU**, **RAM**, and **Storage** usage directly in your top panel (compatible with Ubuntu GNOME / AppIndicator, KDE Plasma, XFCE, Cinnamon, and Waybar on both Wayland and X11).

## Features

- **Zero extra dependencies**: Uses only standard Python 3 along with `PyGObject (Gio/GLib/Gtk3)`, `Cairo`, and `Pillow` (no `psutil`, `pystray`, or `gir1.2-ayatanaappindicator3` required).
- **Live Tray Bar Indicator**:
  - **Dynamic Tacho V2 Icon**: Minimalist dual-tone white + signal-orange tachometer whose needle moves in real time with system load, switching to alert red when any resource reaches `>= 85%`.
  - **Live Panel Text (`XAyatanaLabel`)** with 3 switchable modes right from the tray menu:
    - *Compact Percent*: `CPU 12%  RAM 48%  DSK 65%`
    - *Detailed Capacity*: `CPU 12% | RAM 3.8G/7.6G | DSK 300G/457G`
    - *Icon Only*: Saves panel space
- **Interactive Tray Dropdown (`com.canonical.dbusmenu`)**:
  - Clean section dividers (`CPU`, `MEMORY`, `STORAGE`, `CONTROLS`) with live progress bars (`██████░░░░`) and color-coded mini radial ring gauges
  - CPU summary (usage, core count, 1/5/15m load averages, CPU temperature when available)
  - RAM & Swap breakdown (used, total, available, cache)
  - All mounted physical storage partitions (used, total, free space, filesystem type)
  - Quick controls for tray label format, update interval (`1s / 2s / 5s / 10s`), primary storage mount, and *Start Automatically on Login*
- **Detailed Monitor Window (GTK3 + Cairo)**:
  - Live 60-sample rolling sparkline charts for CPU & RAM
  - Per-core CPU usage bars
  - Memory, Swap, and full storage partition overview
- **Reliable by Design**:
  - Single-instance D-Bus guard prevents duplicate tray icons
  - Automatic re-registration if GNOME Shell or the panel restarts
  - Preferences persisted to `~/.config/tacho-rm/config.json`

## Quick Start

```bash
# 1. Run directly in the system tray (background)
~/Projects/Tacho-RM/tacho-rm &

# Or start with the GTK3 detailed monitor window open
~/Projects/Tacho-RM/tacho-rm --window &

# Print a one-shot resource snapshot in the terminal
~/Projects/Tacho-RM/tacho-rm --once

# 2. (Optional) Install CLI symlink (~/.local/bin) & desktop app launcher
cd ~/Projects/Tacho-RM && ./install.sh install
```

After running `./install.sh install`, you can launch `~/.local/bin/tacho-rm &` or search for **Tacho RM** in your application launcher.

## CLI Options

```text
--interval SECONDS            Update interval in seconds (default: 2)
--format compact|detailed|icon-only
                              Tray label format
--mount PATH                  Primary storage mountpoint shown in tray (default: /)
--window                      Open the GTK3 detailed monitor window on startup
--once                        Print a one-shot CPU/RAM/Storage snapshot and exit
--install-autostart           Enable autostart on login (~/.config/autostart/)
--remove-autostart            Disable autostart on login
--debug                       Enable debug logging to stderr
--version                     Show version and exit
```

## Installation & Autostart

```bash
cd ~/Projects/Tacho-RM

# Install ~/.local/bin symlink & application launcher
./install.sh install

# Enable autostart on login (also toggleable from the tray menu)
./install.sh autostart

# Disable autostart
./install.sh no-autostart

# Uninstall launcher, symlink, and autostart entry
./install.sh uninstall
```

## Testing

```bash
cd ~/Projects/Tacho-RM
python3 -m unittest discover -s tests -v
```
