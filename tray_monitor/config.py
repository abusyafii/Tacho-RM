"""Persistent user configuration and XDG autostart management."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import logging
import os
from pathlib import Path
from typing import Optional

from . import __app_id__, __app_name__


LOG = logging.getLogger(__name__)

VALID_LABEL_FORMATS = ("compact", "detailed", "icon-only")
VALID_INTERVALS = (1, 2, 5, 10)


@dataclass
class AppConfig:
    """User preferences persisted in ~/.config/tacho-rm/config.json."""

    interval_seconds: int = 2
    label_format: str = "compact"
    primary_mount: str = "/"

    def sanitize(self) -> "AppConfig":
        if not isinstance(self.interval_seconds, int) or self.interval_seconds < 1:
            self.interval_seconds = 2
        elif self.interval_seconds > 60:
            self.interval_seconds = 60

        if self.label_format not in VALID_LABEL_FORMATS:
            self.label_format = "compact"

        if not isinstance(self.primary_mount, str) or not self.primary_mount.strip():
            self.primary_mount = "/"
        return self


def get_config_dir(base_dir: Optional[str] = None) -> Path:
    if base_dir:
        return Path(base_dir) / __app_id__
    xdg = os.environ.get("XDG_CONFIG_HOME")
    root = Path(xdg) if xdg else Path.home() / ".config"
    return root / __app_id__


def get_config_path(base_dir: Optional[str] = None) -> Path:
    return get_config_dir(base_dir) / "config.json"


def load_config(base_dir: Optional[str] = None) -> AppConfig:
    path = get_config_path(base_dir)
    if not path.is_file():
        return AppConfig()
    try:
        with path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return AppConfig()
        cfg = AppConfig(
            interval_seconds=int(raw.get("interval_seconds", 2)),
            label_format=str(raw.get("label_format", "compact")),
            primary_mount=str(raw.get("primary_mount", "/")),
        )
        return cfg.sanitize()
    except (OSError, ValueError, TypeError) as exc:
        LOG.warning("Could not load config from %s: %s", path, exc)
        return AppConfig()


def save_config(cfg: AppConfig, base_dir: Optional[str] = None) -> bool:
    cfg.sanitize()
    path = get_config_path(base_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".json.tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(asdict(cfg), f, indent=2)
            f.write("\n")
        os.replace(tmp_path, path)
        return True
    except OSError as exc:
        LOG.warning("Could not save config to %s: %s", path, exc)
        return False


def get_autostart_path(base_dir: Optional[str] = None) -> Path:
    if base_dir:
        root = Path(base_dir)
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        root = Path(xdg) if xdg else Path.home() / ".config"
    return root / "autostart" / f"{__app_id__}.desktop"


def render_desktop_entry(exec_path: str, icon_path: str, autostart: bool = False) -> str:
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={__app_name__}",
        "Comment=Real-time CPU, RAM, and Storage usage monitor in the system tray",
        f"Exec={exec_path}",
        f"Icon={icon_path}",
        "Terminal=false",
        "Categories=System;Monitor;",
        "StartupNotify=false",
    ]
    if autostart:
        lines.append("X-GNOME-Autostart-enabled=true")
        lines.append("X-GNOME-Autostart-Delay=3")
    return "\n".join(lines) + "\n"


def is_autostart_enabled(base_dir: Optional[str] = None) -> bool:
    return get_autostart_path(base_dir).is_file()


def set_autostart(enabled: bool, exec_path: str, icon_path: str, base_dir: Optional[str] = None) -> bool:
    target = get_autostart_path(base_dir)
    try:
        if enabled:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                render_desktop_entry(exec_path=exec_path, icon_path=icon_path, autostart=True),
                encoding="utf-8",
            )
        else:
            if target.exists():
                target.unlink()
        return True
    except OSError as exc:
        LOG.warning("Failed to update autostart (%s): %s", target, exc)
        return False
