import os
import signal
import subprocess
import sys
import time
import unittest

from ram_monitor import procfs
from tests.helpers import FakeProc, smaps, stat_line


class ParseTests(unittest.TestCase):
    def test_stat_with_spaces_and_parens_in_name(self):
        comm, state, ppid, ticks, start = procfs.parse_stat(stat_line(42, "Web (Content) x", "R", 7, 30, 12, 999))
        self.assertEqual((comm, state, ppid, ticks, start), ("Web (Content) x", "R", 7, 42, 999))

    def test_kb_table(self):
        t = procfs.parse_kb_table("MemTotal:  1000 kB\nHugePages_Total:  4\nbad line\n")
        self.assertEqual(t["MemTotal"], 1024000)
        self.assertEqual(t["HugePages_Total"], 4)

    def test_smaps_rollup_private_is_clean_plus_dirty(self):
        rss, pss, uss, swap = procfs.parse_smaps_rollup(smaps(400, 300, 50, 150, 8))
        self.assertEqual((rss, pss, uss, swap), (400 * 1024, 300 * 1024, 200 * 1024, 8 * 1024))

    def test_cmdline_nul_separated(self):
        self.assertEqual(procfs.parse_cmdline(b"/usr/bin/python3\0app.py\0--port\0 5000\0"),
                         ["/usr/bin/python3", "app.py", "--port", " 5000"])

    def test_cmdline_rewritten_title_is_split_on_spaces(self):
        raw = b"/opt/google/chrome/chrome --type=renderer --lang=en" + b"\0" * 40
        self.assertEqual(procfs.parse_cmdline(raw), ["/opt/google/chrome/chrome", "--type=renderer", "--lang=en"])

    def test_cmdline_empty(self):
        self.assertEqual(procfs.parse_cmdline(b""), [])

    def test_unit_from_cgroup(self):
        cg = "0::/user.slice/user-1000.slice/user@1000.service/app.slice/app-com.google.Chrome-8639.scope\n"
        self.assertEqual(procfs.unit_from_cgroup(cg), "app-com.google.Chrome-8639.scope")
        self.assertEqual(procfs.unit_from_cgroup("0::/system.slice/docker.service/sub\n"), "docker.service")
        self.assertEqual(procfs.unit_from_cgroup("0::/\n"), "")

    def test_breakdown_adds_up_to_total(self):
        kb = {"MemTotal": 16000000, "MemFree": 2000000, "AnonPages": 6000000, "Shmem": 500000,
              "Cached": 5000000, "Buffers": 100000, "SReclaimable": 400000, "SUnreclaim": 200000,
              "KernelStack": 30000, "PageTables": 90000}
        mem = {k: v * 1024 for k, v in kb.items()}
        parts = procfs.memory_breakdown(mem, zram_pool=300000 * 1024)
        self.assertEqual(sum(v for _, v, _ in parts), mem["MemTotal"])
        self.assertEqual(dict((k, v) for k, v, _ in parts)["Cache"], (4500000 + 100000 + 400000) * 1024)

    def test_memory_pressure(self):
        fake = FakeProc()
        try:
            fake.write("pressure/memory", "some avg10=1.25 avg60=0.50 avg300=0.10 total=123\n"
                                          "full avg10=0.00 avg60=0.00 avg300=0.00 total=0\n")
            self.assertEqual(procfs.memory_pressure(fake.root), 1.25)
            self.assertIsNone(procfs.memory_pressure(os.path.join(fake.root, "missing")))
        finally:
            fake.close()


class SamplerTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeProc()

    def tearDown(self):
        self.fake.close()

    def test_sampler_reads_memory_and_skips_kernel_threads_and_zombies(self):
        f = self.fake
        f.add(10, "app", ["/usr/bin/app", "--x"], smaps=smaps(4000, 3000, 1000, 1500), io=(0, 0))
        f.add(11, "kworker/0:1", [], ppid=2)
        f.add(12, "dead", ["dead"], state="Z")
        f.add(13, "other", ["/usr/bin/other"], rss_pages=512)  # no smaps_rollup: like another user's process
        procs = {p.pid: p for p in procfs.Sampler(f.root).sample()}
        self.assertEqual(sorted(procs), [10, 13])
        self.assertEqual(procs[10].pss, 3000 * 1024)
        self.assertEqual(procs[10].uss, 2500 * 1024)
        self.assertTrue(procs[10].exact)
        self.assertEqual(procs[13].pss, 512 * procfs.PAGE_SIZE)
        self.assertFalse(procs[13].exact)
        self.assertEqual(procs[10].unit, "session-2.scope")

    def test_cpu_and_disk_rates(self):
        f = self.fake
        f.add(20, "busy", ["busy"], ticks=0, smaps=smaps(100, 100, 50, 50), io=(0, 0))
        s = procfs.Sampler(f.root)
        s.sample()
        time.sleep(0.2)
        f.add_ticks = None
        f.write("20/stat", stat_line(20, "busy", "R", 1, procfs.CLOCK_TICKS // 10, 0, 100))
        f.write("20/io", f"read_bytes: {1 << 20}\nwrite_bytes: {1 << 20}\n")
        p = s.sample()[0]
        self.assertGreater(p.cpu, 0)
        self.assertGreater(p.disk, 0)
        self.assertLess(p.disk, 20 << 20)

    def test_new_process_in_same_pid_is_a_new_entry(self):
        f = self.fake
        f.add(30, "first", ["first"], start=100, smaps=smaps(100, 100, 50, 50))
        s = procfs.Sampler(f.root)
        self.assertEqual(s.sample()[0].cmdline, ["first"])
        f.write("30/stat", stat_line(30, "second", "S", 1, 0, 0, 200))
        f.write("30/cmdline", b"second\0", "wb")
        self.assertEqual(s.sample()[0].cmdline, ["second"])


class LiveTests(unittest.TestCase):
    def test_live_sample_sees_this_process(self):
        procs = procfs.Sampler().sample()
        me = [p for p in procs if p.pid == os.getpid()]
        self.assertEqual(len(me), 1)
        self.assertGreater(me[0].pss, 0)
        self.assertGreater(len(procfs.read_meminfo()), 10)

    def test_signal_procs_only_hits_the_same_process(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            start = procfs.start_time(child.pid)
            self.assertIsNotNone(start)
            # a stale start time (PID reused by someone else) must be skipped
            sent, gone, denied = procfs.signal_procs([(child.pid, start + 1)], signal.SIGTERM)
            self.assertEqual((sent, gone), ([], [child.pid]))
            self.assertIsNone(child.poll())
            sent, gone, denied = procfs.signal_procs([(child.pid, start)], signal.SIGTERM)
            self.assertEqual(sent, [child.pid])
            self.assertEqual(child.wait(5), -signal.SIGTERM)
        finally:
            if child.poll() is None:
                child.kill()


if __name__ == "__main__":
    unittest.main()
