"""Memory: what the computer has and what a process tree uses, for the
memory guard that stops a mesh or solve before the computer runs out.

Everything works with the standard library on Linux, macOS and Windows; the
optional ``psutil`` package is used when it is installed (and is needed for
the per-job readout on Windows).
"""
from __future__ import annotations

import os
import subprocess
import sys

GB = 1024 ** 3
MB = 1024 ** 2


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return None


def _cgroup_limit():
    """Memory limit of the container (Linux cgroups), or None."""
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        s = _read(p)
        if s:
            s = s.strip()
            if s.isdigit() and int(s) < 1 << 60:
                return int(s)
    return None


def system() -> dict:
    """{total, available} in bytes (available = what new processes can use
    without swapping), plus how it was found."""
    try:
        import psutil
        vm = psutil.virtual_memory()
        tot, avail, how = vm.total, vm.available, "psutil"
    except ImportError:
        tot = avail = None
        how = "unknown"
        if sys.platform.startswith("linux"):
            info = {}
            for line in (_read("/proc/meminfo") or "").splitlines():
                k, _, v = line.partition(":")
                info[k] = int(v.split()[0]) * 1024 if v.strip() else 0
            tot, avail, how = info.get("MemTotal"), info.get("MemAvailable", info.get("MemFree")), "/proc/meminfo"
        elif sys.platform == "darwin":
            try:
                tot = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                         timeout=5).stdout)
                vm = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
                page = 4096
                pages = {}
                for line in vm.splitlines():
                    if "page size of" in line:
                        page = int(line.split("page size of")[1].split()[0])
                    k, _, v = line.partition(":")
                    v = v.strip().rstrip(".")
                    if v.isdigit():
                        pages[k.strip()] = int(v)
                avail = page * sum(pages.get(k, 0) for k in ("Pages free", "Pages inactive", "Pages speculative",
                                                            "Pages purgeable"))
                how = "sysctl/vm_stat"
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        elif os.name == "nt":
            try:
                import ctypes

                class MS(ctypes.Structure):
                    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
                m = MS()
                m.dwLength = ctypes.sizeof(MS)
                ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
                tot, avail, how = m.ullTotalPhys, m.ullAvailPhys, "GlobalMemoryStatusEx"
            except (OSError, AttributeError):
                pass
    lim = _cgroup_limit()
    if lim and tot and lim < tot:
        used = int((_read("/sys/fs/cgroup/memory.current") or "0").strip() or 0)
        tot, avail, how = lim, min(avail or lim, lim - used), how + " + cgroup limit"
    return dict(total=tot, available=avail, source=how)


_LIBPROC = None


def footprint(pid: int) -> int | None:
    """macOS: a process's physical footprint (bytes), what Activity Monitor
    shows as its memory: resident plus compressed pages. RSS alone drops when
    macOS compresses or swaps a job under memory pressure (a 9 GB solve read
    28 MB at 94 % in use). None elsewhere or when it can't be read."""
    global _LIBPROC
    if sys.platform != "darwin":
        return None
    try:
        import ctypes
        if _LIBPROC is None:
            _LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib")
        buf = ctypes.create_string_buffer(512)            # rusage_info_v2 and later fit
        if _LIBPROC.proc_pid_rusage(ctypes.c_int(pid), ctypes.c_int(2), buf) != 0:     # RUSAGE_INFO_V2
            return None
        # ri_uuid (16 bytes), then uint64: user, system, pkg idle, interrupt,
        # pageins, wired, resident, phys_footprint
        return int.from_bytes(buf.raw[72:80], "little")
    except (OSError, AttributeError, ValueError):
        return None


def _proc_mem(pid: int, rss: int) -> int:
    f = footprint(pid)
    return f if f else rss


def tree_rss(pid: int) -> int | None:
    """Memory (bytes) of a process and all its children, or None: resident
    memory, on macOS the physical footprint (compressed pages included)."""
    try:
        import psutil
        try:
            p = psutil.Process(pid)
            procs = [p] + p.children(recursive=True)
            return sum(_proc_mem(q.pid, q.memory_info().rss) for q in procs if q.is_running())
        except psutil.Error:
            return None
    except ImportError:
        pass
    if sys.platform.startswith("linux"):
        kids, rss = {}, {}
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            st = _read(f"/proc/{d}/stat")
            sm = _read(f"/proc/{d}/statm")
            if not st or not sm:
                continue
            ppid = int(st.rsplit(")", 1)[1].split()[1])
            kids.setdefault(ppid, []).append(int(d))
            rss[int(d)] = int(sm.split()[1]) * os.sysconf("SC_PAGE_SIZE")
        todo, tot = [pid], 0
        while todo:
            q = todo.pop()
            tot += rss.get(q, 0)
            todo += kids.get(q, [])
        return tot if pid in rss else None
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,rss="], capture_output=True, text=True,
                                 timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        kids, rss = {}, {}
        for line in out.splitlines():
            a = line.split()
            if len(a) == 3:
                kids.setdefault(int(a[1]), []).append(int(a[0]))
                rss[int(a[0])] = int(a[2]) * 1024
        tree, todo = [], [pid]
        while todo:
            q = todo.pop()
            tree.append(q)
            todo += kids.get(q, [])
        for q in tree:
            if q in rss:
                rss[q] = _proc_mem(q, rss[q])
        todo, tot = [pid], 0
        while todo:
            q = todo.pop()
            tot += rss.get(q, 0)
            todo += kids.get(q, [])
        return tot if pid in rss else None
    return None                      # Windows without psutil: not measured


def peak_self() -> int | None:
    """Peak resident memory of this process (bytes)."""
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r if sys.platform == "darwin" else r * 1024
    except (ImportError, OSError):
        return None


def peak_children() -> int | None:
    """Largest peak resident memory of the finished child processes (bytes)."""
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        return r if sys.platform == "darwin" else r * 1024
    except (ImportError, OSError):
        return None


def fmt(b) -> str:
    if b is None:
        return "?"
    return f"{b / GB:.1f} GB" if b >= 0.95 * GB else f"{b / MB:.0f} MB"


DEFAULT_LIMIT_PCT = 90
GUARD_ACTIONS = ("stop", "warn")          # Settings › Memory: what the guard does above the limit


def guard_action() -> str:
    """"stop" (the default: the job is stopped above the limit) or "warn" (a
    warning in the log, the job keeps going and the computer may swap):
    KT_MEMORY_GUARD, else the setting "memory_guard_action"."""
    from .elmer import load_settings
    a = (os.environ.get("KT_MEMORY_GUARD") or str(load_settings().get("memory_guard_action") or "")).strip().lower()
    return a if a in GUARD_ACTIONS else "stop"


def limit_pct() -> float:
    """Stop a running mesh or solve when the computer's memory in use goes
    above this share of the total (setting "memory_limit_pct"; 0 = off)."""
    from .elmer import load_settings
    try:
        return float(load_settings().get("memory_limit_pct", DEFAULT_LIMIT_PCT))
    except (TypeError, ValueError):
        return DEFAULT_LIMIT_PCT
