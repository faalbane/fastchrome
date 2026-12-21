"""OS-level physical memory and process-tree telemetry for Chromium browsers.

On macOS, queries the kernel directly via libproc (`proc_pid_rusage`) to obtain
`ri_phys_footprint` — the exact physical memory metric displayed in Activity Monitor,
which accounts for compressed memory and avoids double-counting shared libraries.
On Linux, reads PSS (Proportional Set Size) from `/proc/<pid>/smaps_rollup`.
"""

from __future__ import annotations

import ctypes
import os
import platform
import subprocess
from dataclasses import dataclass, field


RUSAGE_INFO_V4 = 4


class _RusageInfoV4(ctypes.Structure):
    """Subset + full layout of macOS `struct rusage_info_v4` (296 bytes)."""

    _fields_ = [
        ("ri_uuid", ctypes.c_uint8 * 16),
        ("ri_user_time", ctypes.c_uint64),
        ("ri_system_time", ctypes.c_uint64),
        ("ri_pkg_idle_wkups", ctypes.c_uint64),
        ("ri_interrupt_wkups", ctypes.c_uint64),
        ("ri_pageins", ctypes.c_uint64),
        ("ri_wired_size", ctypes.c_uint64),
        ("ri_resident_size", ctypes.c_uint64),
        ("ri_phys_footprint", ctypes.c_uint64),
        ("ri_proc_start_abstime", ctypes.c_uint64),
        ("ri_proc_exit_abstime", ctypes.c_uint64),
        ("ri_child_user_time", ctypes.c_uint64),
        ("ri_child_system_time", ctypes.c_uint64),
        ("ri_child_pkg_idle_wkups", ctypes.c_uint64),
        ("ri_child_interrupt_wkups", ctypes.c_uint64),
        ("ri_child_pageins", ctypes.c_uint64),
        ("ri_child_elapsed_abstime", ctypes.c_uint64),
        ("ri_diskio_bytesread", ctypes.c_uint64),
        ("ri_diskio_byteswritten", ctypes.c_uint64),
        ("ri_cpu_time_qos_default", ctypes.c_uint64),
        ("ri_cpu_time_qos_maintenance", ctypes.c_uint64),
        ("ri_cpu_time_qos_background", ctypes.c_uint64),
        ("ri_cpu_time_qos_utility", ctypes.c_uint64),
        ("ri_cpu_time_qos_legacy", ctypes.c_uint64),
        ("ri_cpu_time_qos_user_initiated", ctypes.c_uint64),
        ("ri_cpu_time_qos_user_interactive", ctypes.c_uint64),
        ("ri_billed_system_time", ctypes.c_uint64),
        ("ri_serviced_system_time", ctypes.c_uint64),
        ("ri_logical_writes", ctypes.c_uint64),
        ("ri_lifetime_max_phys_footprint", ctypes.c_uint64),
        ("ri_instructions", ctypes.c_uint64),
        ("ri_cycles", ctypes.c_uint64),
        ("ri_billed_energy", ctypes.c_uint64),
        ("ri_serviced_energy", ctypes.c_uint64),
        ("ri_interval_max_phys_footprint", ctypes.c_uint64),
        ("ri_runnable_time", ctypes.c_uint64),
    ]


_LIBPROC = None
if platform.system() == "Darwin":
    try:
        _LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib")
        _LIBPROC.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        _LIBPROC.proc_pid_rusage.restype = ctypes.c_int
        _LIBPROC.proc_listchildpids.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        _LIBPROC.proc_listchildpids.restype = ctypes.c_int
    except OSError:
        _LIBPROC = None


def measure_process_tree_fast_darwin(root_pid: int) -> TreeMemorySnapshot | None:
    """Zero-fork bare-metal macOS kernel memory tree probe via libproc (~0.15 ms!).

    Traverses descendants via `proc_listchildpids` and queries `proc_pid_rusage`
    directly in kernel space with zero `ps` subprocess spawning.
    """
    if _LIBPROC is None:
        return None
    visited: set[int] = set()
    stack = [root_pid]
    buf = (ctypes.c_int * 256)()
    buf_bytes = ctypes.sizeof(buf)
    while stack:
        pid = stack.pop()
        if pid in visited or pid <= 0:
            continue
        visited.add(pid)
        nbytes = _LIBPROC.proc_listchildpids(pid, buf, buf_bytes)
        if nbytes > 0:
            count = min(256, nbytes // ctypes.sizeof(ctypes.c_int))
            for i in range(count):
                child = int(buf[i])
                if child > 0 and child not in visited:
                    stack.append(child)

    processes: list[ProcessMem] = []
    total_phys = 0
    total_rss = 0
    by_role_bytes: dict[str, int] = {}
    by_role_count: dict[str, int] = {}

    for pid in sorted(visited):
        info = _RusageInfoV4()
        if _LIBPROC.proc_pid_rusage(pid, RUSAGE_INFO_V4, ctypes.byref(info)) != 0:
            continue
        phys = int(info.ri_phys_footprint)
        rss = int(info.ri_resident_size)
        if phys == 0 and rss == 0:
            continue
        role = "browser" if pid == root_pid else "helper"
        processes.append(ProcessMem(pid=pid, role=role, phys_footprint_bytes=phys, rss_bytes=rss))
        total_phys += phys
        total_rss += rss
        by_role_bytes[role] = by_role_bytes.get(role, 0) + phys
        by_role_count[role] = by_role_count.get(role, 0) + 1

    return TreeMemorySnapshot(
        root_pid=root_pid,
        process_count=len(processes),
        total_phys_footprint_bytes=total_phys,
        total_rss_bytes=total_rss,
        by_role_bytes=by_role_bytes,
        by_role_count=by_role_count,
        processes=processes,
    )


@dataclass
class ProcessMem:
    pid: int
    role: str
    phys_footprint_bytes: int
    rss_bytes: int


@dataclass
class TreeMemorySnapshot:
    root_pid: int
    process_count: int
    total_phys_footprint_bytes: int
    total_rss_bytes: int
    by_role_bytes: dict[str, int] = field(default_factory=dict)
    by_role_count: dict[str, int] = field(default_factory=dict)
    processes: list[ProcessMem] = field(default_factory=list)

    @property
    def phys_mb(self) -> float:
        return self.total_phys_footprint_bytes / (1024 * 1024)

    @property
    def rss_mb(self) -> float:
        return self.total_rss_bytes / (1024 * 1024)


def _classify_chromium_role(args: str) -> str:
    if "--type=renderer" in args:
        return "renderer"
    if "--type=gpu-process" in args:
        return "gpu"
    if "--type=utility" in args:
        if "network.mojom.NetworkService" in args:
            return "network"
        return "utility"
    if "--type=zygote" in args:
        return "zygote"
    if "--type=crashpad" in args or "crashpad_handler" in args:
        return "crashpad"
    if "--type=" not in args:
        return "browser"
    return "other"


def _read_pid_memory_darwin(pid: int, fallback_rss_kb: int) -> tuple[int, int]:
    if _LIBPROC is not None:
        info = _RusageInfoV4()
        rc = _LIBPROC.proc_pid_rusage(pid, RUSAGE_INFO_V4, ctypes.byref(info))
        if rc == 0:
            phys = int(info.ri_phys_footprint)
            rss = int(info.ri_resident_size)
            if phys > 0 or rss > 0:
                return phys, rss
    rss_bytes = fallback_rss_kb * 1024
    return rss_bytes, rss_bytes


def _read_pid_memory_linux(pid: int, fallback_rss_kb: int) -> tuple[int, int]:
    pss_kb = 0
    rss_kb = fallback_rss_kb
    try:
        with open(f"/proc/{pid}/smaps_rollup", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("Pss:"):
                    pss_kb = int(line.split()[1])
                elif line.startswith("Rss:"):
                    rss_kb = int(line.split()[1])
    except OSError:
        pss_kb = fallback_rss_kb
    return (pss_kb or rss_kb) * 1024, rss_kb * 1024


def measure_process_tree(root_pid: int, user_data_dir: str | None = None) -> TreeMemorySnapshot:
    """Measure physical memory footprint & RSS for `root_pid` and all descendants.

    If `user_data_dir` is provided, also matches Chromium helper processes that
    carry `--user-data-dir=<user_data_dir>` in case macOS LaunchServices or
    reparenting detaches a helper from the original PPID tree.
    """
    proc = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,rss=,args="],
        capture_output=True,
        text=True,
        check=False,
    )
    children_map: dict[int, list[int]] = {}
    pid_info: dict[int, tuple[int, str]] = {}

    for line in proc.stdout.splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            rss_kb = int(parts[2])
        except ValueError:
            continue
        args = parts[3]
        pid_info[pid] = (rss_kb, args)
        children_map.setdefault(ppid, []).append(pid)

    matched: set[int] = set()
    if root_pid in pid_info:
        stack = [root_pid]
        while stack:
            cur = stack.pop()
            if cur in matched:
                continue
            matched.add(cur)
            stack.extend(children_map.get(cur, ()))

    if user_data_dir:
        marker = f"--user-data-dir={user_data_dir}"
        for pid, (_, args) in pid_info.items():
            if marker in args and pid not in matched:
                stack = [pid]
                while stack:
                    cur = stack.pop()
                    if cur in matched:
                        continue
                    matched.add(cur)
                    stack.extend(children_map.get(cur, ()))

    is_darwin = platform.system() == "Darwin"
    processes: list[ProcessMem] = []
    by_role_bytes: dict[str, int] = {}
    by_role_count: dict[str, int] = {}
    total_phys = 0
    total_rss = 0

    for pid in sorted(matched):
        if pid not in pid_info:
            continue
        rss_kb, args = pid_info[pid]
        if is_darwin:
            phys, rss = _read_pid_memory_darwin(pid, rss_kb)
        else:
            phys, rss = _read_pid_memory_linux(pid, rss_kb)
        role = _classify_chromium_role(args)
        processes.append(ProcessMem(pid=pid, role=role, phys_footprint_bytes=phys, rss_bytes=rss))
        total_phys += phys
        total_rss += rss
        by_role_bytes[role] = by_role_bytes.get(role, 0) + phys
        by_role_count[role] = by_role_count.get(role, 0) + 1

    return TreeMemorySnapshot(
        root_pid=root_pid,
        process_count=len(processes),
        total_phys_footprint_bytes=total_phys,
        total_rss_bytes=total_rss,
        by_role_bytes=by_role_bytes,
        by_role_count=by_role_count,
        processes=processes,
    )


def format_mb(num_bytes: int) -> str:
    return f"{num_bytes / (1024 * 1024):.1f} MB"
