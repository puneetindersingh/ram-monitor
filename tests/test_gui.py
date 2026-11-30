"""Window tests. Opt-in (RAM_MONITOR_GUI_TESTS=1) and meant for a virtual display:

    RAM_MONITOR_GUI_TESTS=1 xvfb-run -a python3 -m unittest tests.test_gui

The End task test only ever signals a child process this test started, matched by exact PID.
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest

RUN = os.environ.get("RAM_MONITOR_GUI_TESTS") == "1" and bool(os.environ.get("DISPLAY"))


@unittest.skipUnless(RUN, "set RAM_MONITOR_GUI_TESTS=1 and run under xvfb-run")
class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = tempfile.TemporaryDirectory()
        os.environ["XDG_CONFIG_HOME"] = cls.cfg.name
        os.environ["RAM_MONITOR_NON_UNIQUE"] = "1"
        from ram_monitor import gui  # pins Gtk 3.0 before anything else imports Gtk
        from gi.repository import GLib, Gtk
        cls.GLib, cls.Gtk, cls.gui = GLib, Gtk, gui
        cls.app = gui.App()
        cls.app.register(None)
        cls.app.activate()
        cls.win = cls.app.window
        cls.pump_until(lambda: len(cls.win.rows) > 0)

    @classmethod
    def tearDownClass(cls):
        cls.win.destroy()
        cls.pump(0.2)
        cls.cfg.cleanup()

    @classmethod
    def pump(cls, seconds):
        end = time.monotonic() + seconds
        ctx = cls.GLib.MainContext.default()
        while time.monotonic() < end:
            ctx.iteration(False)
            time.sleep(0.01)

    @classmethod
    def pump_until(cls, cond, timeout=10):
        end = time.monotonic() + timeout
        ctx = cls.GLib.MainContext.default()
        while time.monotonic() < end:
            if cond():
                return True
            ctx.iteration(False)
            time.sleep(0.01)
        raise AssertionError("timed out waiting for the window")

    def refresh(self):
        before = self.win.sampler._prev_time
        self.win.refresh()
        self.pump_until(lambda: self.win.sampler._prev_time != before and not self.win._busy)
        self.pump(0.05)

    def top_rows(self):
        m = self.win.sorted
        it = m.get_iter_first()
        out = []
        while it is not None:
            out.append(m[it][self.gui.C_NODE])
            it = m.iter_next(it)
        return out

    def test_sections_and_header(self):
        rows = self.top_rows()
        self.assertTrue(rows)
        self.assertTrue(all(r.kind == "section" for r in rows))
        self.assertIn("in use", self.win.big.get_text())
        self.assertIn("processes", self.win.status.get_text())
        self.assertTrue(self.win.legend.get_text().startswith("■ Programs"))

    def test_sections_keep_their_order_when_sorting_by_name(self):
        Gtk = self.Gtk
        self.win.sorted.set_sort_column_id(self.gui.C_SORTNAME, Gtk.SortType.ASCENDING)
        try:
            order = [r.section for r in self.top_rows()]
            self.assertEqual(order, sorted(order))
            self.win.sorted.set_sort_column_id(self.gui.C_SORTNAME, Gtk.SortType.DESCENDING)
            order = [r.section for r in self.top_rows()]
            self.assertEqual(order, sorted(order))
        finally:
            self.win.sorted.set_sort_column_id(self.gui.C_MEM, Gtk.SortType.DESCENDING)

    def test_search_filters_and_numbers_match_pids_only(self):
        self.win.search.set_text(str(os.getpid()))
        self.pump(0.3)
        visible = self.win.visible_keys
        self.assertTrue(visible)
        nodes = [n for s in self.win.nodes for a in s.children for n in [a] + a.children]
        hits = [n for n in nodes if n.key in visible and (n.kind == "process" or n.count == 1)]
        self.assertTrue(hits)
        self.assertTrue(all(any(p.pid == os.getpid() for p in n.procs) for n in hits))
        self.win.search.set_text("zz-no-such-process-zz")
        self.pump(0.3)
        self.assertEqual(self.win.visible_keys, set())
        self.refresh()
        self.assertIn("No matches", self.win.status.get_text())
        self.win.search.set_text("")
        self.pump(0.3)
        self.assertIsNone(self.win.visible_keys)

    def test_flat_view_toggle(self):
        action = self.win.lookup_action("grouped")
        action.activate(None)
        try:
            self.refresh()
            rows = self.top_rows()
            self.assertTrue(rows)
            self.assertTrue(all(r.kind == "process" for r in rows))
        finally:
            action.activate(None)
            self.refresh()
        self.assertTrue(all(r.kind == "section" for r in self.top_rows()))

    def test_end_task_on_own_child_only(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        try:
            self.pump(0.5)
            self.refresh()

            def find(nodes):
                for n in nodes:
                    if n.kind != "section" and len(n.procs) == 1 and n.procs[0].pid == child.pid:
                        return n
                    hit = find(n.children)
                    if hit:
                        return hit
            node = find(self.win.nodes)
            self.assertIsNotNone(node)
            self.assertEqual([p.pid for p in node.procs], [child.pid])  # never more than our child
            self.win.lookup_action("collapse-all").activate(None)  # the row may sit inside a collapsed group
            self.pump(0.1)
            self.win._select_key(node.key)
            self.assertIs(self.win._selected_node(), node)
            original = self.Gtk.MessageDialog.run
            self.Gtk.MessageDialog.run = lambda dlg: self.Gtk.ResponseType.OK
            try:
                self.win.end_selected()
            finally:
                self.Gtk.MessageDialog.run = original
            self.assertEqual(child.wait(5), -15)
        finally:
            if child.poll() is None:
                child.kill()


if __name__ == "__main__":
    unittest.main()
