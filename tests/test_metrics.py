"""Unit tests for native Linux resource metrics collection and formatting."""

import unittest

from tray_monitor.metrics import (
    CpuMetrics,
    CpuSample,
    DiskMetrics,
    MemoryMetrics,
    MetricsHistory,
    ResourceSnapshot,
    SystemMetricsCollector,
    compute_cpu_percent,
    format_bytes,
    format_tray_label,
    parse_proc_meminfo,
    parse_proc_mounts,
    parse_proc_stat,
)


SAMPLE_PROC_STAT = """\
cpu  1000 100 500 8000 400 0 0 0 0 0
cpu0 500 50 250 4000 200 0 0 0 0 0
cpu1 500 50 250 4000 200 0 0 0 0 0
intr 12345 0 0
"""

SAMPLE_PROC_MEMINFO = """\
MemTotal:        8000000 kB
MemFree:         1000000 kB
MemAvailable:    3000000 kB
Buffers:          200000 kB
Cached:          2500000 kB
SReclaimable:     300000 kB
Shmem:            100000 kB
SwapTotal:       2000000 kB
SwapFree:        1500000 kB
"""

SAMPLE_PROC_MOUNTS = """\
sysfs /sys sysfs rw,nosuid,nodev,noexec,relatime 0 0
proc /proc proc rw,nosuid,nodev,noexec,relatime 0 0
tmpfs /run tmpfs rw,nosuid,nodev 0 0
/dev/loop0 /snap/core20/1234 squashfs ro,nodev,relatime 0 0
/dev/sda3 / ext4 rw,relatime,errors=remount-ro 0 0
/dev/sda3 /var/lib/docker/overlay2 ext4 rw,relatime 0 0
/dev/sda3 /home/user/.cache ext4 rw,relatime 0 0
/dev/sda1 /boot/efi vfat rw,relatime 0 0
/dev/sdb1 /mnt/My\\040Data ext4 rw,relatime 0 0
"""


class TestMetricsParsing(unittest.TestCase):
    def test_parse_proc_stat(self) -> None:
        total, cores = parse_proc_stat(SAMPLE_PROC_STAT)
        self.assertIsNotNone(total)
        assert total is not None
        self.assertEqual(total.user, 1000)
        self.assertEqual(total.idle_total, 8400)
        self.assertEqual(total.active_total, 1600)
        self.assertEqual(total.total, 10000)
        self.assertEqual(sorted(cores.keys()), ["cpu0", "cpu1"])

    def test_compute_cpu_percent(self) -> None:
        s1 = CpuSample(100, 0, 50, 800, 50, 0, 0, 0)  # total=1000, idle=850
        s2 = CpuSample(150, 0, 100, 900, 50, 0, 0, 0)  # total=1200, idle=950 -> delta_total=200, busy=100 => 50%
        self.assertEqual(compute_cpu_percent(None, s1), 0.0)
        self.assertAlmostEqual(compute_cpu_percent(s1, s2), 50.0, places=3)
        self.assertEqual(compute_cpu_percent(s2, s2), 0.0)

    def test_parse_proc_meminfo(self) -> None:
        mem = parse_proc_meminfo(SAMPLE_PROC_MEMINFO)
        self.assertEqual(mem.total_bytes, 8000000 * 1024)
        self.assertEqual(mem.available_bytes, 3000000 * 1024)
        self.assertEqual(mem.used_bytes, 5000000 * 1024)
        self.assertAlmostEqual(mem.percent, 62.5, places=3)
        self.assertEqual(mem.swap_total_bytes, 2000000 * 1024)
        self.assertEqual(mem.swap_used_bytes, 500000 * 1024)
        self.assertAlmostEqual(mem.swap_percent, 25.0, places=3)

    def test_parse_proc_mounts_filters_and_deduplicates(self) -> None:
        mounts = parse_proc_mounts(SAMPLE_PROC_MOUNTS)
        self.assertEqual(
            mounts,
            [
                ("/dev/sda3", "/", "ext4"),
                ("/dev/sdb1", "/mnt/My Data", "ext4"),
            ],
        )

    def test_format_bytes(self) -> None:
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1024 * 1024 * 1536), "1.5 GiB")
        self.assertEqual(format_bytes(1024 * 1024 * 1536, short=True), "1.5G")
        self.assertEqual(format_bytes(250 * 1024**3, short=True), "250G")

    def test_format_tray_label_modes(self) -> None:
        snap = ResourceSnapshot(
            timestamp=1.0,
            cpu=CpuMetrics(percent=14.6, per_core=(10.0, 20.0), core_count=2, load_avg=(0.5, 0.4, 0.3), temperature_c=50.0),
            memory=MemoryMetrics(
                total_bytes=8 * 1024**3,
                available_bytes=4 * 1024**3,
                used_bytes=4 * 1024**3,
                free_bytes=1 * 1024**3,
                cached_bytes=2 * 1024**3,
                buffers_bytes=1 * 1024**3,
                percent=50.0,
                swap_total_bytes=0,
                swap_used_bytes=0,
                swap_percent=0.0,
            ),
            disks=(
                DiskMetrics("/dev/sda1", "/", "ext4", 500 * 1024**3, 300 * 1024**3, 200 * 1024**3, 60.0),
            ),
            primary_disk=DiskMetrics("/dev/sda1", "/", "ext4", 500 * 1024**3, 300 * 1024**3, 200 * 1024**3, 60.0),
        )
        self.assertEqual(format_tray_label(snap, "compact"), "CPU 15%  RAM 50%  DSK 60%")
        self.assertEqual(format_tray_label(snap, "detailed"), "CPU 15% | RAM 4.0G/8.0G | DSK 300G/500G")
        self.assertEqual(format_tray_label(snap, "icon-only"), "")

    def test_live_collector_and_history(self) -> None:
        collector = SystemMetricsCollector(history_size=3)
        for _ in range(5):
            snap = collector.collect()
            self.assertGreaterEqual(snap.cpu.percent, 0.0)
            self.assertLessEqual(snap.cpu.percent, 100.0)
            self.assertGreater(snap.memory.total_bytes, 0)
            self.assertGreater(len(snap.disks), 0)
        self.assertEqual(len(collector.history.cpu), 3)
        self.assertEqual(len(collector.history.ram), 3)
        self.assertEqual(len(collector.history.disk), 3)


if __name__ == "__main__":
    unittest.main()
