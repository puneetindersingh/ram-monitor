"""Builders for fake processes, /proc trees and .desktop folders."""
import os
import tempfile

from ram_monitor.procfs import Proc


def proc(pid, exe="", cmd=None, ppid=1, unit="session-2.scope", uid=None, pss=10 << 20, uss=None, rss=None,
         start=None, cpu=0.0, disk=0.0, name=None):
    cmd = list(cmd) if cmd is not None else ([exe] if exe else [])
    p = Proc(pid=pid, ppid=ppid, start=start if start is not None else pid * 10,
             name=name or (os.path.basename(exe)[:15] if exe else "x"), exe=exe, cmdline=cmd,
             uid=os.getuid() if uid is None else uid, unit=unit)
    p.pss = pss
    p.uss = uss if uss is not None else pss
    p.rss = rss if rss is not None else pss
    p.cpu, p.disk = cpu, disk
    return p


def stat_line(pid, comm, state="S", ppid=1, utime=0, stime=0, start=100):
    # fields 1..22 of /proc/PID/stat; only the ones the sampler reads matter
    rest = [state, str(ppid)] + ["0"] * 9 + [str(utime), str(stime)] + ["0"] * 6 + [str(start)] + ["0"] * 30
    return f"{pid} ({comm}) " + " ".join(rest) + "\n"


class FakeProc:
    """A throwaway /proc tree the Sampler can read."""

    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name
        self.write("uptime", "1000.00 900.00\n")
        self.write("stat", "cpu  100 0 100 800 0 0 0 0 0 0\n")

    def write(self, rel, text, mode="w"):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, mode) as f:
            f.write(text)

    def add(self, pid, comm, cmd, ppid=1, state="S", ticks=0, start=100, rss_pages=256, smaps=None, io=None,
            cgroup="0::/user.slice/session-2.scope", exe=None):
        base = str(pid)
        self.write(f"{base}/stat", stat_line(pid, comm, state, ppid, ticks, 0, start))
        self.write(f"{base}/cmdline", b"\0".join(c.encode() for c in cmd) + (b"\0" if cmd else b""), "wb")
        self.write(f"{base}/statm", f"1000 {rss_pages} 100 1 0 50 0\n")
        self.write(f"{base}/cgroup", cgroup + "\n")
        if smaps is not None:
            self.write(f"{base}/smaps_rollup", smaps)
        if io is not None:
            self.write(f"{base}/io", f"rchar: 0\nwchar: 0\nread_bytes: {io[0]}\nwrite_bytes: {io[1]}\n")
        if exe:
            os.symlink(exe, os.path.join(self.root, base, "exe"))

    def close(self):
        self.dir.cleanup()


def smaps(rss_kb, pss_kb, clean_kb, dirty_kb, swap_kb=0):
    return (f"00400000-7fff [rollup]\nRss:  {rss_kb} kB\nPss:  {pss_kb} kB\nShared_Clean: 0 kB\n"
            f"Private_Clean:  {clean_kb} kB\nPrivate_Dirty:  {dirty_kb} kB\nSwap:  {swap_kb} kB\n"
            f"SwapPss:  {swap_kb} kB\n")


def desktop_dir(entries):
    """entries: {file name: text}. Returns (TemporaryDirectory, data_dir) with an applications/ folder."""
    d = tempfile.TemporaryDirectory()
    apps = os.path.join(d.name, "applications")
    os.makedirs(apps)
    for name, text in entries.items():
        with open(os.path.join(apps, name), "w") as f:
            f.write("[Desktop Entry]\nType=Application\n" + text.strip() + "\n")
    return d, d.name
