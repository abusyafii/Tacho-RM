"""Native Linux resource metrics collector using /proc, /sys, and os.statvfs.

Zero external dependencies (no psutil required).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import glob
import os
import time
from typing import Deque, Dict, List, Optional, Tuple


# Filesystem types to exclude from real storage listings
IGNORED_FS_TYPES = frozenset({
    "autofs",
    "binfmt_misc",
    "bpf",
    "cgroup",
    "cgroup2",
    "configfs",
    "debugfs",
    "devpts",
    "devtmpfs",
    "efivarfs",
    "fuse.gvfsd-fuse",
    "fuse.portal",
    "fusectl",
    "hugetlbfs",
    "mqueue",
    "nsfs",
    "overlay",
    "proc",
    "pstore",
    "ramfs",
    "rpc_pipefs",
    "securityfs",
    "selinuxfs",
    "squashfs",
    "sysfs",
    "tmpfs",
    "tracefs",
})

# Mount prefixes that represent system/snap pseudo mounts rather than user storage
IGNORED_MOUNT_PREFIXES = (
    "/proc",
    "/sys",
    "/dev",
    "/run",
    "/snap",
    "/var/lib/docker",
    "/var/lib/containerd",
    "/boot/efi",
)


@dataclass(frozen=True)
class CpuSample:
    """Raw cumulative CPU jiffies parsed from a single line of /proc/stat."""

    user: int
    nice: int
    system: int
    idle: int
    iowait: int
    irq: int
    softirq: int
    steal: int

    @property
    def idle_total(self) -> int:
        return self.idle + self.iowait

    @property
    def active_total(self) -> int:
        return self.user + self.nice + self.system + self.irq + self.softirq + self.steal

    @property
    def total(self) -> int:
        return self.idle_total + self.active_total


@dataclass(frozen=True)
class CpuMetrics:
    """Calculated CPU utilization metrics."""

    percent: float
    per_core: Tuple[float, ...]
    core_count: int
    load_avg: Tuple[float, float, float]
    temperature_c: Optional[float]


@dataclass(frozen=True)
class MemoryMetrics:
    """RAM and Swap usage metrics in bytes."""

    total_bytes: int
    available_bytes: int
    used_bytes: int
    free_bytes: int
    cached_bytes: int
    buffers_bytes: int
    percent: float
    swap_total_bytes: int
    swap_used_bytes: int
    swap_percent: float


@dataclass(frozen=True)
class DiskMetrics:
    """Single mounted filesystem storage metrics in bytes."""

    device: str
    mountpoint: str
    fstype: str
    total_bytes: int
    used_bytes: int
    free_bytes: int  # Available to non-root users
    percent: float


@dataclass(frozen=True)
class ResourceSnapshot:
    """Complete point-in-time snapshot of CPU, RAM, and Storage."""

    timestamp: float
    cpu: CpuMetrics
    memory: MemoryMetrics
    disks: Tuple[DiskMetrics, ...]
    primary_disk: Optional[DiskMetrics]


def format_bytes(num_bytes: int, short: bool = False) -> str:
    """Format byte counts into human-readable binary units (GiB/MiB or G/M)."""
    value = float(max(0, num_bytes))
    units = ("B", "K", "M", "G", "T", "P") if short else ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    idx = 0
    while value >= 1024.0 and idx < len(units) - 1:
        value /= 1024.0
        idx += 1

    if idx == 0:
        return f"{int(value)}{units[idx]}" if short else f"{int(value)} {units[idx]}"
    decimals = 1 if value < 100.0 else 0
    if short:
        return f"{value:.{decimals}f}{units[idx]}"
    return f"{value:.{decimals}f} {units[idx]}"


def parse_proc_stat(content: str) -> Tuple[Optional[CpuSample], Dict[str, CpuSample]]:
    """Parse /proc/stat into total CPU sample and per-core samples."""
    total_sample: Optional[CpuSample] = None
    cores: Dict[str, CpuSample] = {}

    for line in content.splitlines():
        if not line.startswith("cpu"):
            if total_sample is not None:
                break
            continue
        parts = line.split()
        if len(parts) < 5:
            continue
        label = parts[0]
        nums = [int(x) for x in parts[1:9]]
        while len(nums) < 8:
            nums.append(0)
        sample = CpuSample(*nums)
        if label == "cpu":
            total_sample = sample
        elif label[3:].isdigit():
            cores[label] = sample

    return total_sample, cores


def compute_cpu_percent(prev: Optional[CpuSample], curr: CpuSample) -> float:
    """Compute CPU utilization percentage between two cumulative /proc/stat samples."""
    if prev is None:
        return 0.0
    delta_total = curr.total - prev.total
    delta_idle = curr.idle_total - prev.idle_total
    if delta_total <= 0:
        return 0.0
    busy = max(0, delta_total - delta_idle)
    pct = (busy / delta_total) * 100.0
    return max(0.0, min(100.0, pct))


def parse_proc_meminfo(content: str) -> MemoryMetrics:
    """Parse /proc/meminfo into MemoryMetrics (all values converted from KiB to bytes)."""
    fields: Dict[str, int] = {}
    for line in content.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        tokens = rest.strip().split()
        if not tokens:
            continue
        try:
            fields[key.strip()] = int(tokens[0]) * 1024
        except ValueError:
            continue

    total = fields.get("MemTotal", 0)
    free = fields.get("MemFree", 0)
    buffers = fields.get("Buffers", 0)
    cached = fields.get("Cached", 0) + fields.get("SReclaimable", 0) - fields.get("Shmem", 0)
    cached = max(0, cached)

    if "MemAvailable" in fields:
        available = min(total, max(0, fields["MemAvailable"]))
    else:
        available = min(total, free + buffers + cached)

    used = max(0, total - available)
    percent = (used / total * 100.0) if total > 0 else 0.0

    swap_total = fields.get("SwapTotal", 0)
    swap_free = fields.get("SwapFree", 0)
    swap_used = max(0, swap_total - swap_free)
    swap_percent = (swap_used / swap_total * 100.0) if swap_total > 0 else 0.0

    return MemoryMetrics(
        total_bytes=total,
        available_bytes=available,
        used_bytes=used,
        free_bytes=free,
        cached_bytes=cached,
        buffers_bytes=buffers,
        percent=max(0.0, min(100.0, percent)),
        swap_total_bytes=swap_total,
        swap_used_bytes=swap_used,
        swap_percent=max(0.0, min(100.0, swap_percent)),
    )


def _unescape_mount_path(path: str) -> str:
    """Decode octal escape sequences used in /proc/mounts (e.g. \\040 -> space)."""
    return (
        path.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\134", "\\")
    )


def parse_proc_mounts(content: str) -> List[Tuple[str, str, str]]:
    """Return deduplicated list of (device, mountpoint, fstype) for real storage filesystems."""
    candidates: List[Tuple[str, str, str]] = []

    for line in content.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        device, raw_mount, fstype = parts[0], parts[1], parts[2]
        mountpoint = _unescape_mount_path(raw_mount)

        if fstype in IGNORED_FS_TYPES:
            continue
        if not device.startswith("/dev/") and fstype not in ("zfs", "btrfs", "nfs", "nfs4", "cifs", "smb3"):
            continue
        if any(
            mountpoint == prefix or mountpoint.startswith(prefix + "/")
            for prefix in IGNORED_MOUNT_PREFIXES
        ):
            continue
        if device.startswith("/dev/loop"):
            continue
        candidates.append((device, mountpoint, fstype))

    # Deduplicate by device: keep shortest/most canonical mountpoint (e.g. "/" over bind mounts)
    by_device: Dict[str, Tuple[str, str, str]] = {}
    for device, mountpoint, fstype in candidates:
        existing = by_device.get(device)
        if existing is None:
            by_device[device] = (device, mountpoint, fstype)
        else:
            # Prefer "/" explicitly, otherwise shortest path depth then shortest string
            old_mount = existing[1]
            if mountpoint == "/":
                by_device[device] = (device, mountpoint, fstype)
            elif old_mount != "/" and (
                mountpoint.count("/") < old_mount.count("/")
                or (mountpoint.count("/") == old_mount.count("/") and len(mountpoint) < len(old_mount))
            ):
                by_device[device] = (device, mountpoint, fstype)

    result = list(by_device.values())
    # Sort so "/" comes first, then "/home", then alphabetical
    result.sort(key=lambda item: (0 if item[1] == "/" else 1 if item[1] == "/home" else 2, item[1]))
    return result


def read_cpu_temperature() -> Optional[float]:
    """Read CPU package temperature in Celsius from /sys/class/thermal or hwmon if available."""
    preferred_types = ("x86_pkg_temp", "coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz")
    found: Dict[str, float] = {}

    for zone in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
        type_path = os.path.join(zone, "type")
        temp_path = os.path.join(zone, "temp")
        try:
            with open(type_path, "r", encoding="utf-8") as tf:
                ztype = tf.read().strip().lower()
            with open(temp_path, "r", encoding="utf-8") as vf:
                raw = int(vf.read().strip())
            temp_c = raw / 1000.0 if raw > 200 else float(raw)
            if 0.0 < temp_c < 130.0:
                found.setdefault(ztype, temp_c)
        except OSError:
            continue
        except ValueError:
            continue

    for ptype in preferred_types:
        if ptype in found:
            return found[ptype]

    # Check hwmon for coretemp / k10temp if thermal_zone didn't have preferred sensor
    for hwmon in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        try:
            with open(os.path.join(hwmon, "name"), "r", encoding="utf-8") as nf:
                name = nf.read().strip().lower()
            if name in ("coretemp", "k10temp", "zenpower", "thinkpad"):
                temp_file = os.path.join(hwmon, "temp1_input")
                if os.path.exists(temp_file):
                    with open(temp_file, "r", encoding="utf-8") as vf:
                        temp_c = int(vf.read().strip()) / 1000.0
                    if 0.0 < temp_c < 130.0:
                        return temp_c
        except (OSError, ValueError):
            continue

    if found:
        return next(iter(found.values()))
    return None


@dataclass
class MetricsHistory:
    """Rolling ring-buffer of recent CPU, RAM, and primary Storage percentages."""

    maxlen: int = 60
    cpu: Deque[float] = field(init=False)
    ram: Deque[float] = field(init=False)
    disk: Deque[float] = field(init=False)

    def __post_init__(self) -> None:
        self.cpu = deque(maxlen=self.maxlen)
        self.ram = deque(maxlen=self.maxlen)
        self.disk = deque(maxlen=self.maxlen)

    def append(self, snapshot: ResourceSnapshot) -> None:
        self.cpu.append(snapshot.cpu.percent)
        self.ram.append(snapshot.memory.percent)
        disk_pct = snapshot.primary_disk.percent if snapshot.primary_disk else 0.0
        self.disk.append(disk_pct)


class SystemMetricsCollector:
    """Stateful collector for CPU, RAM, and Storage usage with rolling history."""

    def __init__(self, primary_mount: str = "/", history_size: int = 60) -> None:
        self.primary_mount = primary_mount
        self.history = MetricsHistory(maxlen=history_size)
        self._prev_cpu_total: Optional[CpuSample] = None
        self._prev_cpu_cores: Dict[str, CpuSample] = {}
        self._prime_cpu()

    def _prime_cpu(self) -> None:
        """Read initial /proc/stat sample so the first delta measurement is accurate."""
        try:
            with open("/proc/stat", "r", encoding="utf-8") as f:
                total, cores = parse_proc_stat(f.read())
            self._prev_cpu_total = total
            self._prev_cpu_cores = cores
        except OSError:
            pass

    def _collect_cpu(self) -> CpuMetrics:
        total_pct = 0.0
        per_core_list: List[float] = []

        try:
            with open("/proc/stat", "r", encoding="utf-8") as f:
                total, cores = parse_proc_stat(f.read())
            if total is not None:
                total_pct = compute_cpu_percent(self._prev_cpu_total, total)
                self._prev_cpu_total = total
            sorted_core_names = sorted(cores.keys(), key=lambda name: int(name[3:]))
            for cname in sorted_core_names:
                curr = cores[cname]
                prev = self._prev_cpu_cores.get(cname)
                per_core_list.append(compute_cpu_percent(prev, curr))
            self._prev_cpu_cores = cores
        except OSError:
            pass

        try:
            load_avg = os.getloadavg()
        except OSError:
            load_avg = (0.0, 0.0, 0.0)

        core_count = len(per_core_list) or (os.cpu_count() or 1)
        temp_c = read_cpu_temperature()

        return CpuMetrics(
            percent=total_pct,
            per_core=tuple(per_core_list),
            core_count=core_count,
            load_avg=(load_avg[0], load_avg[1], load_avg[2]),
            temperature_c=temp_c,
        )

    def _collect_memory(self) -> MemoryMetrics:
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                return parse_proc_meminfo(f.read())
        except OSError:
            return MemoryMetrics(0, 0, 0, 0, 0, 0, 0.0, 0, 0, 0.0)

    def _stat_mount(self, device: str, mountpoint: str, fstype: str) -> Optional[DiskMetrics]:
        try:
            st = os.statvfs(mountpoint)
        except OSError:
            return None

        total = st.f_blocks * st.f_frsize
        if total <= 0:
            return None

        free_root = st.f_bfree * st.f_frsize
        avail_user = st.f_bavail * st.f_frsize
        used = max(0, total - free_root)
        # Match `df` percentage convention: used / (used + available_to_user)
        usable_total = used + avail_user
        percent = (used / usable_total * 100.0) if usable_total > 0 else (used / total * 100.0)

        return DiskMetrics(
            device=device,
            mountpoint=mountpoint,
            fstype=fstype,
            total_bytes=total,
            used_bytes=used,
            free_bytes=avail_user,
            percent=max(0.0, min(100.0, percent)),
        )

    def _collect_disks(self) -> Tuple[Tuple[DiskMetrics, ...], Optional[DiskMetrics]]:
        disks: List[DiskMetrics] = []
        seen_mounts = set()

        try:
            with open("/proc/mounts", "r", encoding="utf-8") as f:
                entries = parse_proc_mounts(f.read())
        except OSError:
            entries = []

        for device, mountpoint, fstype in entries:
            if mountpoint in seen_mounts:
                continue
            metric = self._stat_mount(device, mountpoint, fstype)
            if metric is not None:
                disks.append(metric)
                seen_mounts.add(mountpoint)

        # Fallback if no real block mount found (e.g. containerized environment)
        if not disks:
            for fallback_path in (self.primary_mount, "/", os.path.expanduser("~")):
                if fallback_path and fallback_path not in seen_mounts:
                    metric = self._stat_mount("fs", fallback_path, "fs")
                    if metric is not None:
                        disks.append(metric)
                        seen_mounts.add(fallback_path)
                        break

        primary: Optional[DiskMetrics] = None
        for d in disks:
            if d.mountpoint == self.primary_mount:
                primary = d
                break
        if primary is None and disks:
            # Prefer "/" or home partition if configured primary_mount is not mounted
            home_dir = os.path.expanduser("~")
            for d in disks:
                if d.mountpoint == "/" or (home_dir.startswith(d.mountpoint) and d.mountpoint != "/"):
                    primary = d
                    break
            if primary is None:
                primary = disks[0]

        return tuple(disks), primary

    def collect(self, record_history: bool = True) -> ResourceSnapshot:
        """Collect a fresh snapshot of CPU, RAM, and Storage."""
        cpu = self._collect_cpu()
        memory = self._collect_memory()
        disks, primary_disk = self._collect_disks()
        snapshot = ResourceSnapshot(
            timestamp=time.time(),
            cpu=cpu,
            memory=memory,
            disks=disks,
            primary_disk=primary_disk,
        )
        if record_history:
            self.history.append(snapshot)
        return snapshot


def format_tray_label(snapshot: ResourceSnapshot, mode: str = "compact") -> str:
    """Format the live text label shown in the top tray bar (XAyatanaLabel)."""
    if mode == "icon-only":
        return ""

    cpu_pct = round(snapshot.cpu.percent)
    ram_pct = round(snapshot.memory.percent)
    disk = snapshot.primary_disk
    disk_pct = round(disk.percent) if disk else 0

    if mode == "detailed":
        ram_used = format_bytes(snapshot.memory.used_bytes, short=True)
        ram_total = format_bytes(snapshot.memory.total_bytes, short=True)
        if disk:
            dsk_used = format_bytes(disk.used_bytes, short=True)
            dsk_total = format_bytes(disk.total_bytes, short=True)
            dsk_part = f"DSK {dsk_used}/{dsk_total}"
        else:
            dsk_part = "DSK N/A"
        return f"CPU {cpu_pct:2d}% | RAM {ram_used}/{ram_total} | {dsk_part}"

    # Default: "compact"
    return f"CPU {cpu_pct:2d}%  RAM {ram_pct:2d}%  DSK {disk_pct:2d}%"
