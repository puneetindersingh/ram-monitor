import os
import unittest

from ram_monitor import apps, grouping
from tests.helpers import desktop_dir, proc

CHROME = "/opt/google/chrome/chrome"
SCOPE = "app-com.google.Chrome-100.scope"
DESKTOP = {
    "com.google.Chrome.desktop": "Name=Google Chrome\nExec=/usr/bin/google-chrome-stable %U\nIcon=google-chrome",
    "com.example.Emote.desktop": "Name=Emote\nExec=/usr/bin/flatpak run com.example.Emote\nIcon=com.example.Emote",
}
MB = 1 << 20


def chrome_family():
    return [
        proc(100, CHROME, [CHROME], unit=SCOPE, pss=300 * MB),
        proc(101, CHROME, [CHROME, "--type=zygote"], ppid=100, unit=SCOPE, pss=20 * MB),
        proc(102, CHROME, [CHROME, "--type=renderer"], ppid=101, unit=SCOPE, pss=400 * MB),
        proc(103, CHROME, [CHROME, "--type=renderer", "--extension-process"], ppid=101, unit=SCOPE, pss=90 * MB),
        proc(104, CHROME, [CHROME, "--type=gpu-process"], ppid=100, unit=SCOPE, pss=120 * MB),
        # crash reporter: reparented to init, but ships beside the chrome binary and sits in the same scope
        proc(105, "/opt/google/chrome/chrome_crashpad_handler", ["chrome_crashpad_handler"], ppid=1, unit=SCOPE,
             pss=5 * MB),
        # a native-messaging host Chrome started: same scope, different program, must stay separate
        proc(106, "/home/u/.local/share/agent/versions/2.1.3", ["agent"], ppid=100, unit=SCOPE, pss=200 * MB),
    ]


class GroupingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp, data = desktop_dir(DESKTOP)
        cls.desktop = apps.DesktopIndex([data])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def build(self, procs, **kw):
        kw.setdefault("my_uid", os.getuid())
        tree = grouping.build_tree(procs, self.desktop, **kw)
        return {n.name: n for s in tree for n in s.children}, tree

    def test_chrome_is_one_app_with_roles(self):
        apps_by_name, tree = self.build(chrome_family())
        chrome = apps_by_name["Google Chrome"]
        self.assertEqual(chrome.count, 6)
        self.assertEqual(chrome.mem, (300 + 20 + 400 + 90 + 120 + 5) * MB)
        roles = sorted(c.name for c in chrome.children)
        self.assertEqual(roles, ["Crash reporter", "Extension", "GPU", "Main process", "Tab or page", "Zygote"])
        self.assertIn("agent", apps_by_name)
        self.assertEqual(apps_by_name["agent"].count, 1)

    def test_scope_app_counts_as_app_when_window_info_is_unknown(self):
        _, tree = self.build(chrome_family(), window_pids=None)
        self.assertEqual(tree[0].name, "Apps")
        self.assertEqual([n.name for n in tree[0].children], ["Google Chrome"])

    def test_window_ownership_decides_apps(self):
        _, tree = self.build(chrome_family(), window_pids={106}, window_classes=set())
        sections = {s.name: [n.name for n in s.children] for s in tree}
        self.assertEqual(sections["Apps"], ["agent"])
        self.assertIn("Google Chrome", sections["Background processes"])

    def test_second_browser_instance_gets_its_own_level(self):
        headless = [
            proc(500, CHROME, [CHROME, "--headless=new", "--user-data-dir=/tmp/scraper"], pss=100 * MB),
            proc(501, CHROME, [CHROME, "--type=renderer"], ppid=500, pss=50 * MB),
        ]
        apps_by_name, _ = self.build(chrome_family() + headless)
        chrome = apps_by_name["Google Chrome"]
        self.assertEqual(chrome.count, 8)
        self.assertEqual([c.kind for c in chrome.children], ["instance", "instance"])
        labels = sorted(c.name for c in chrome.children)
        self.assertEqual(labels, ["Instance: default profile", "Instance: headless, /tmp/scraper"])

    def test_flatpak_scope_is_one_app(self):
        unit = "app-flatpak-com.example.Emote-700.scope"
        procs = [proc(700, "/usr/bin/bwrap", ["bwrap"], unit=unit), proc(701, "/usr/bin/python3.12",
                 ["python3", "/app/bin/emote"], ppid=700, unit=unit), proc(702, "/usr/bin/xdg-dbus-proxy",
                 ["xdg-dbus-proxy"], ppid=700, unit=unit)]
        apps_by_name, _ = self.build(procs)
        self.assertEqual(list(apps_by_name), ["Emote"])
        self.assertEqual(apps_by_name["Emote"].count, 3)

    def test_service_groups_by_unit_and_dbus_does_not(self):
        procs = [proc(800, "/usr/bin/python3.12", ["python3", "web.py"], unit="example-web.service"),
                 proc(801, CHROME, [CHROME, "--headless"], ppid=800, unit="example-web.service"),
                 proc(810, "/usr/libexec/goa-daemon", ["goa-daemon"], unit="dbus.service"),
                 proc(811, "/usr/bin/kded5", ["kded5"], unit="dbus.service")]
        apps_by_name, _ = self.build(procs)
        self.assertEqual(apps_by_name["example-web"].count, 2)
        self.assertIn("goa-daemon", apps_by_name)
        self.assertIn("kded5", apps_by_name)

    def test_other_users_go_to_system(self):
        procs = [proc(900, "/usr/sbin/cupsd", ["cupsd"], uid=0), proc(901, "/usr/bin/htop", ["htop"])]
        _, tree = self.build(procs, my_uid=1000 if os.getuid() == 0 else os.getuid())
        sections = {s.name: [n.name for n in s.children] for s in tree}
        self.assertIn("cupsd", sections.get("System processes", []))

    def test_kernel_row(self):
        mem = {"SUnreclaim": 100 * MB, "KernelStack": 10 * MB, "PageTables": 40 * MB}
        apps_by_name, _ = self.build([proc(1000, "/usr/bin/htop")], meminfo=mem)
        self.assertEqual(apps_by_name["Linux kernel"].mem, 150 * MB)
        self.assertTrue(apps_by_name["Linux kernel"].pseudo)

    def test_flat_mode_one_row_per_process(self):
        tree = grouping.build_tree(chrome_family(), self.desktop, os.getuid(), grouped=False)
        self.assertEqual(len(tree), 7)
        self.assertTrue(all(n.kind == "process" for n in tree))
        self.assertIn("Google Chrome: Tab or page", [n.name for n in tree])

    def test_sort_keeps_section_order(self):
        procs = chrome_family() + [proc(900, "/usr/bin/big", ["big"], pss=9000 * MB)]
        tree = grouping.sort_tree(grouping.build_tree(procs, self.desktop, os.getuid(), window_pids=None))
        self.assertEqual([s.name for s in tree], ["Apps", "Background processes"])
        self.assertEqual(tree[1].children[0].name, "big")

    def test_keys_are_unique(self):
        _, tree = self.build(chrome_family())
        keys = []

        def walk(n):
            keys.append(n.key)
            for c in n.children:
                walk(c)
        for n in tree:
            walk(n)
        self.assertEqual(len(keys), len(set(keys)))


if __name__ == "__main__":
    unittest.main()
