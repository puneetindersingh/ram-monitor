"""Read process and memory figures straight from /proc.

No third-party modules: everything here is plain file reads, so the sampler
works on any Linux box with Python 3.8+ and costs a few milliseconds per
hundred processes.
"""
import os
import time
from dataclasses import dataclass, field

PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")
CLOCK_TICKS = os.sysconf("SC_CLK_TCK")
STATIC_REFRESH_SECONDS = 5  # re-read argv and exe of young processes (they often rename themselves)
PSS_MAX_AGE = 15  # seconds before an unchanged process gets an exact PSS read again
PSS_BUDGET = 0.06  # seconds of smaps_rollup reading per sample after the first one


@dataclass
class Proc:
    pid: int
    ppid: int
    start: int  # start time in clock ticks since boot; (pid, start) is unique for the boot
    name: str  # kernel comm, max 15 chars
    exe: str = ""  # resolved /proc/PID/exe, "" when not readable
    cmdline: list = field(default_factory=list)
    uid: int = -1
    unit: str = ""  # deepest systemd .scope/.service cgroup the process lives in
    rss: int = 0
    pss: int = 0
    uss: int = 0
    swap: int = 0
    exact: bool = True  # False when smaps_rollup was not readable and RSS stands in for PSS
    cpu: float = 0.0  # percent of total CPU capacity (all cores = 100)
    disk: float = 0.0  # bytes per second read + written, -1 when unknown


def parse_stat(text):
    """Return (comm, state, ppid, cpu_ticks, start) from /proc/PID/stat text.

    The comm field sits in parentheses and may itself contain spaces and ")",
    so split on the LAST closing parenthesis.
    """
    left = text.index("(")
    right = text.rindex(")")
    comm = text[left + 1:right]
    f = text[right + 2:].split()
    # f[0] is field 3 (state); field n is f[n - 3]
    return comm, f[0], int(f[1]), int(f[11]) + int(f[12]), int(f[19])


def parse_kb_table(text):
    """Parse 'Key:   1234 kB' lines (meminfo, smaps_rollup, status) into bytes."""
    out = {}
    for line in text.splitlines():
        key, sep, rest = line.partition(":")
        if not sep:
            continue
        parts = rest.split()
        if not parts:
            continue
        try:
            value = int(parts[0])
        except ValueError:
            continue
        out[key.strip()] = value * 1024 if len(parts) > 1 and parts[1] == "kB" else value
    return out


def parse_smaps_rollup(text):
    """Return (rss, pss, uss, swap) in bytes."""
    t = parse_kb_table(text)
    uss = t.get("Private_Clean", 0) + t.get("Private_Dirty", 0) + t.get("Private_Hugetlb", 0)
    return t.get("Rss", 0), t.get("Pss", 0), uss, t.get("SwapPss", t.get("Swap", 0))


def parse_cmdline(raw):
    """argv list. Chrome, Electron and Node children often rewrite their title
    into one space-separated string padded with NULs; split that on spaces."""
    parts = [p.decode("utf-8", "replace") for p in raw.split(b"\0") if p]
    if len(parts) == 1 and " " in parts[0]:
        return parts[0].split()
    return parts


def unit_from_cgroup(text):
    """Deepest .scope or .service component of the cgroup v2 path ('' if none)."""
    path = ""
    for line in text.splitlines():
        if line.startswith("0::"):
            path = line[3:]
            break
    else:
        if text:
            path = text.splitlines()[0].rpartition(":")[2]
    for comp in reversed(path.split("/")):
        if comp.endswith(".scope") or comp.endswith(".service"):
            return comp
    return ""


def start_time(pid, root="/proc"):
    """Start time of a running process (clock ticks since boot), or None if it is gone."""
    try:
        return parse_stat(_read(f"{root}/{pid}/stat"))[4]
    except (OSError, ValueError, IndexError):
        return None


def signal_procs(targets, sig, root="/proc"):
    """Send sig to each (pid, start) that still names the same process.

    A PID whose start time changed belongs to a new process and is skipped,
    so a stale row can never hit an unrelated program.
    Returns (sent, gone, denied) lists of pids.
    """
    sent, gone, denied = [], [], []
    for pid, start in targets:
        if start_time(pid, root) != start:
            gone.append(pid)
            continue
        try:
            os.kill(pid, sig)
            sent.append(pid)
        except ProcessLookupError:
            gone.append(pid)
        except PermissionError:
            denied.append(pid)
    return sent, gone, denied


def read_meminfo(root="/proc"):
    with open(f"{root}/meminfo") as f:
        return parse_kb_table(f.read())


def zram_pool_bytes(sys_root="/sys"):
    """RAM used by zram's compressed pool (third field of mm_stat), summed over devices."""
    total = 0
    try:
        names = os.listdir(f"{sys_root}/block")
    except OSError:
        return 0
    for name in names:
        if name.startswith("zram"):
            try:
                total += int(_read(f"{sys_root}/block/{name}/mm_stat").split()[2])
            except (OSError, ValueError, IndexError):
                pass
    return total


def memory_breakdown(meminfo, zram_pool=0):
    """Split physical RAM into parts that add up to MemTotal, largest meaning first.

    Returns a list of (label, bytes, explanation).
    """
    m = meminfo
    total = m.get("MemTotal", 0)
    free = m.get("MemFree", 0)
    programs = m.get("AnonPages", 0)
    shared = m.get("Shmem", 0)
    kernel = sum(m.get(k, 0) for k in ("SUnreclaim", "KernelStack", "PageTables", "SecPageTables"))
    cache = max(0, m.get("Cached", 0) - shared) + m.get("Buffers", 0) + m.get("SReclaimable", 0)
    other = max(0, total - free - programs - shared - kernel - cache - zram_pool)
    return [
        ("Programs", programs, "Memory programs allocated for themselves (anonymous pages)"),
        ("Shared and tmpfs", shared, "Shared memory segments, tmpfs files and some GPU buffers"),
        ("Kernel", kernel, "Unreclaimable kernel memory, kernel stacks and page tables"),
        ("Compressed swap", zram_pool, "RAM holding zram's compressed swap"),
        ("Other", other, "Drivers, GPU and anything the kernel does not itemise"),
        ("Cache", cache, "File cache and reclaimable kernel caches: freed automatically when programs need it"),
        ("Free", free, "Not used at all"),
    ]


def memory_pressure(root="/proc"):
    """PSI 'some avg10' for memory: % of the last 10 s some task waited on memory. None if unsupported."""
    try:
        for line in _read(f"{root}/pressure/memory").splitlines():
            if line.startswith("some"):
                for part in line.split():
                    if part.startswith("avg10="):
                        return float(part[6:])
    except (OSError, ValueError):
        return None
    return None


def zram_in_use(root="/proc"):
    try:
        with open(f"{root}/swaps") as f:
            return any(line.startswith("/dev/zram") for line in f)
    except OSError:
        return False


def _read(path, mode="r"):
    with open(path, mode) as f:
        return f.read()


class Sampler:
    """Takes snapshots of every user-space process.

    CPU and disk figures are rates, so the first sample reports 0 for them.
    """

    def __init__(self, root="/proc"):
        self.root = root
        self.ncpu = os.cpu_count() or 1
        self._static = {}  # (pid, start) -> (exe, cmdline, uid, unit, settled)
        self._prev = {}  # (pid, start) -> (cpu_ticks, io_bytes)
        self._mem = {}  # (pid, start) -> (rss_at_read, pss, uss, swap, read_at)
        self._prev_time = None
        self._cpu_prev = None
        self.cpu_total = 0.0  # percent busy of all CPUs since the last sample

    def _read_cpu_total(self):
        try:
            fields = [int(x) for x in _read(f"{self.root}/stat").split("\n", 1)[0].split()[1:]]
        except (OSError, ValueError):
            return
        idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
        total = sum(fields[:8])
        if self._cpu_prev:
            dt, di = total - self._cpu_prev[0], idle - self._cpu_prev[1]
            self.cpu_total = max(0.0, min(100.0, 100.0 * (dt - di) / dt)) if dt > 0 else 0.0
        self._cpu_prev = (total, idle)

    def _static_info(self, pid, start, uptime):
        """argv, exe, owner and cgroup unit, cached per process.

        Processes younger than a few seconds are re-read on every sample,
        because many rewrite their own title just after start.
        """
        key = (pid, start)
        cached = self._static.get(key)
        if cached and cached[4]:
            return cached
        base = f"{self.root}/{pid}"
        try:
            exe = os.readlink(base + "/exe")
            if exe.endswith(" (deleted)"):
                exe = exe[:-10]
        except OSError:
            exe = ""
        try:
            cmdline = parse_cmdline(_read(base + "/cmdline", "rb"))
        except OSError:
            cmdline = []
        try:
            uid = os.stat(base).st_uid
        except OSError:
            uid = -1
        try:
            unit = unit_from_cgroup(_read(base + "/cgroup"))
        except OSError:
            unit = ""
        settled = uptime is None or uptime - start / CLOCK_TICKS > STATIC_REFRESH_SECONDS
        info = (exe, cmdline, uid, unit, settled)
        self._static[key] = info
        return info

    def sample(self):
        now = time.monotonic()
        elapsed = (now - self._prev_time) if self._prev_time else None
        try:
            uptime = float(_read(f"{self.root}/uptime").split()[0])
        except (OSError, ValueError, IndexError):
            uptime = None
        procs = []
        prev = {}
        try:
            entries = os.listdir(self.root)
        except OSError:
            entries = []
        for entry in entries:
            if not entry.isdigit():
                continue
            pid = int(entry)
            base = f"{self.root}/{pid}"
            try:
                comm, state, ppid, ticks, start = parse_stat(_read(base + "/stat"))
            except (OSError, ValueError, IndexError):
                continue
            if pid == 2 or ppid == 2 or state in ("Z", "X"):
                continue  # kernel threads and zombies hold no user memory
            exe, cmdline, uid, unit, _ = self._static_info(pid, start, uptime)
            if not cmdline and not exe and ppid == 0 and pid != 1:
                continue
            p = Proc(pid=pid, ppid=ppid, start=start, name=comm, exe=exe,
                     cmdline=cmdline, uid=uid, unit=unit)
            try:
                p.rss = int(_read(base + "/statm").split()[1]) * PAGE_SIZE
            except (OSError, ValueError, IndexError):
                continue
            p.pss = p.rss
            p.uss = 0
            p.exact = False
            io = None
            try:
                t = parse_kb_table(_read(base + "/io"))
                io = t.get("read_bytes", 0) + t.get("write_bytes", 0)
            except (OSError, ValueError):
                pass
            key = (pid, start)
            before = self._prev.get(key)
            if before and elapsed:
                p.cpu = max(0.0, (ticks - before[0]) / CLOCK_TICKS / elapsed * 100 / self.ncpu)
                if io is not None and before[1] is not None:
                    p.disk = max(0.0, (io - before[1]) / elapsed)
                else:
                    p.disk = -1
            elif io is None:
                p.disk = -1
            prev[key] = (ticks, io)
            procs.append(p)
        self._fill_pss(procs, now, budget=None if self._prev_time is None else PSS_BUDGET)
        self._read_cpu_total()
        self._prev = prev
        self._prev_time = now
        for cache in (self._static, self._mem):
            for key in [k for k in cache if k not in prev]:
                del cache[key]
        return procs

    def _fill_pss(self, procs, now, budget):
        """Exact PSS from smaps_rollup where it is worth the cost, estimates elsewhere.

        smaps_rollup makes the kernel walk the page tables, about 1 ms per 60 MB
        of RSS, so a full pass over a busy desktop costs ~0.3 s. Processes whose
        RSS has not moved reuse their last reading; the rest are read
        biggest-change first until the time budget runs out.
        """
        todo = []
        for p in procs:
            m = self._mem.get((p.pid, p.start))
            if m is None:
                todo.append((float("inf"), p))
                continue
            rss_then, pss, uss, swap, read_at = m
            if rss_then is None:
                continue  # smaps_rollup not readable for this process
            change = abs(p.rss - rss_then)
            p.pss = max(0, pss + (p.rss - rss_then))
            p.uss = max(0, uss + (p.rss - rss_then))
            p.swap = swap
            p.exact = True
            if change > max(1 << 20, rss_then // 50) or now - read_at > PSS_MAX_AGE:
                todo.append((change + (now - read_at) * 1e6, p))
        todo.sort(key=lambda t: t[0], reverse=True)
        t0 = time.perf_counter()
        for _, p in todo:
            if budget is not None and time.perf_counter() - t0 > budget:
                break
            key = (p.pid, p.start)
            try:
                rss, pss, uss, swap = parse_smaps_rollup(_read(f"{self.root}/{p.pid}/smaps_rollup"))
            except (OSError, ValueError):
                if key not in self._mem:
                    self._mem[key] = (None, 0, 0, 0, now)
                continue
            p.rss, p.pss, p.uss, p.swap, p.exact = rss, pss, uss, swap, True
            self._mem[key] = (rss, pss, uss, swap, now)
