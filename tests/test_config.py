"""Unit tests for configuration persistence and XDG autostart helpers."""

from pathlib import Path
import tempfile
import unittest

from tray_monitor.config import (
    AppConfig,
    get_autostart_path,
    get_config_path,
    is_autostart_enabled,
    load_config,
    save_config,
    set_autostart,
)


class TestConfigAndAutostart(unittest.TestCase):
    def test_sanitize_invalid_values(self) -> None:
        cfg = AppConfig(interval_seconds=-5, label_format="bogus", primary_mount="   ").sanitize()
        self.assertEqual(cfg.interval_seconds, 2)
        self.assertEqual(cfg.label_format, "compact")
        self.assertEqual(cfg.primary_mount, "/")

    def test_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(interval_seconds=5, label_format="detailed", primary_mount="/home")
            self.assertTrue(save_config(cfg, base_dir=tmp))
            loaded = load_config(base_dir=tmp)
            self.assertEqual(loaded, cfg)

    def test_corrupt_config_falls_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = get_config_path(base_dir=tmp)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{not valid json", encoding="utf-8")
            loaded = load_config(base_dir=tmp)
            self.assertEqual(loaded, AppConfig())

    def test_autostart_toggle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(is_autostart_enabled(base_dir=tmp))
            ok = set_autostart(True, exec_path="/usr/bin/trm", icon_path="/tmp/trm.png", base_dir=tmp)
            self.assertTrue(ok)
            self.assertTrue(is_autostart_enabled(base_dir=tmp))

            content = Path(get_autostart_path(base_dir=tmp)).read_text(encoding="utf-8")
            self.assertIn("Exec=/usr/bin/trm", content)
            self.assertIn("Icon=/tmp/trm.png", content)
            self.assertIn("X-GNOME-Autostart-enabled=true", content)

            ok = set_autostart(False, exec_path="/usr/bin/trm", icon_path="/tmp/trm.png", base_dir=tmp)
            self.assertTrue(ok)
            self.assertFalse(is_autostart_enabled(base_dir=tmp))


if __name__ == "__main__":
    unittest.main()
