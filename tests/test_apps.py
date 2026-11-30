import os
import unittest

from ram_monitor import apps
from tests.helpers import desktop_dir, proc

DESKTOP = {
    "google-chrome.desktop": "Name=Google Chrome\nExec=/usr/bin/google-chrome-stable %U\nIcon=google-chrome",
    "com.google.Chrome.desktop": "Name=Google Chrome\nExec=/usr/bin/google-chrome-stable %U\nIcon=google-chrome",
    "url-handler.desktop": "Name=Some URL Handler\nExec=some-agent --handle-uri %u\nNoDisplay=true",
    "agent-in-terminal.desktop": "Name=Agent in a terminal\nExec=tilix --working-directory=/tmp -e some-agent",
    "com.gexperts.Tilix.desktop": "Name=Tilix\nExec=tilix\nIcon=com.gexperts.Tilix\n"
                                  "Categories=System;TerminalEmulator;",
    "blueman-manager.desktop": "Name=Bluetooth Manager\nExec=python3 /usr/bin/blueman-manager\nIcon=blueman",
    "com.example.Emote.desktop": "Name=Emote\nExec=/usr/bin/flatpak run com.example.Emote\nIcon=com.example.Emote",
}


class DesktopIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp, data = desktop_dir(DESKTOP)
        cls.index = apps.DesktopIndex([data])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_ids_and_exec(self):
        self.assertEqual(self.index.lookup_id("com.google.Chrome").name, "Google Chrome")
        self.assertEqual(self.index.lookup_id("COM.GOOGLE.CHROME").name, "Google Chrome")
        self.assertEqual(self.index.by_exec["google-chrome-stable"].name, "Google Chrome")

    def test_hidden_entries_never_name_processes(self):
        self.assertNotIn("some-agent", self.index.by_exec)

    def test_plain_launcher_beats_one_that_runs_something_else(self):
        self.assertEqual(self.index.by_exec["tilix"].name, "Tilix")

    def test_interpreter_entries_index_the_script(self):
        self.assertEqual(self.index.by_exec["blueman-manager"].name, "Bluetooth Manager")

    def test_flatpak_exec_is_not_indexed(self):
        self.assertNotIn("flatpak", self.index.by_exec)


class ExecTests(unittest.TestCase):
    def test_exec_basenames(self):
        self.assertEqual(apps.exec_basenames("env FOO=1 /usr/bin/foo --x %U"), ["foo"])
        self.assertEqual(apps.exec_basenames("python3 /usr/bin/blueman-applet"), ["python3", "blueman-applet"])
        self.assertEqual(apps.exec_basenames("/usr/bin/flatpak run org.example.App"), [])
        self.assertEqual(apps.exec_basenames('sh -c "echo hi"'), ["echo"])


class UnitTests(unittest.TestCase):
    def test_app_scope(self):
        self.assertEqual(apps.parse_unit("app-com.google.Chrome-8639.scope"), ("app", ["com.google.Chrome"], 8639))

    def test_app_scope_with_launcher_and_escape(self):
        kind, ids, leader = apps.parse_unit("app-gnome-google\\x2dchrome-4242.scope")
        self.assertEqual(kind, "app")
        self.assertIn("google-chrome", ids)
        self.assertEqual(leader, 4242)

    def test_app_service_with_random_suffix(self):
        kind, ids, leader = apps.parse_unit("app-gnome-org.gnome.Terminal@8f2c1a.service")
        self.assertEqual((kind, leader), ("app", None))
        self.assertIn("org.gnome.Terminal", ids)

    def test_flatpak(self):
        self.assertEqual(apps.parse_unit("app-flatpak-com.example.Emote-8691.scope"),
                         ("flatpak", "com.example.Emote", 8691))

    def test_services_and_others(self):
        self.assertEqual(apps.parse_unit("example-web.service")[0], "service")
        self.assertEqual(apps.parse_unit("dbus.service")[0], "other")
        self.assertEqual(apps.parse_unit("session-c2.scope")[0], "other")
        self.assertEqual(apps.parse_unit("")[0], "other")


class IdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp, data = desktop_dir(DESKTOP)
        cls.index = apps.DesktopIndex([data])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def ident(self, **kw):
        return apps.base_identity(proc(1, **kw), self.index)

    def test_chrome_binary_uses_desktop_name(self):
        self.assertEqual(self.ident(exe="/opt/google/chrome/chrome")[1], "Google Chrome")

    def test_python_script(self):
        self.assertEqual(self.ident(exe="/usr/bin/python3.12", cmd=["python3", "/srv/tool/report.py"])[1],
                         "python3 report.py")

    def test_generic_script_name_uses_project_folder(self):
        name = self.ident(exe="/usr/bin/node", cmd=["node", "/home/u/x/my-server/dist/index.js"])[1]
        self.assertEqual(name, "node my-server (index.js)")

    def test_module_and_value_flags(self):
        self.assertEqual(self.ident(exe="/usr/bin/python3.12", cmd=["python3", "-X", "dev", "-m", "http.server"])[1],
                         "python3 http.server")

    def test_self_is_named(self):
        self.assertEqual(self.ident(exe="/usr/bin/python3.12", cmd=["python3", "-m", "ram_monitor"])[1],
                         "RAM Monitor")

    def test_desktop_script_entry(self):
        self.assertEqual(self.ident(exe="/usr/bin/python3.12", cmd=["python3", "/usr/bin/blueman-manager"])[1],
                         "Bluetooth Manager")

    def test_rewritten_title(self):
        key, name, _ = self.ident(exe="/usr/bin/node", cmd=["chrome-devtools-mcp"])
        self.assertEqual(name, "chrome-devtools-mcp")
        self.assertTrue(key.startswith("title:"))

    def test_versioned_binary(self):
        name = self.ident(exe=os.path.expanduser("~/.local/share/some-tool/versions/2.1.3"), cmd=["some-tool"])[1]
        self.assertEqual(name, "some-tool")

    def test_plain_binary(self):
        self.assertEqual(self.ident(exe="/usr/bin/htop")[1], "htop")


class RoleTests(unittest.TestCase):
    def role(self, cmd, exe="/opt/google/chrome/chrome"):
        return apps.process_role(proc(1, exe=exe, cmd=cmd))

    def test_chromium_roles(self):
        c = "/opt/google/chrome/chrome"
        self.assertEqual(self.role([c, "--type=renderer"]), "Tab or page")
        self.assertEqual(self.role([c, "--type=renderer", "--extension-process"]), "Extension")
        self.assertEqual(self.role([c, "--type=gpu-process"]), "GPU")
        self.assertEqual(self.role([c, "--type=utility", "--utility-sub-type=network.mojom.NetworkService"]),
                         "Network service")
        self.assertIsNone(self.role([c]))

    def test_firefox_and_crashpad(self):
        ff = "/usr/lib/firefox/firefox"
        self.assertEqual(self.role([ff, "-contentproc", "-isForBrowser", "8", "tab"], exe=ff), "Tab or page")
        self.assertEqual(self.role(["chrome_crashpad_handler"], exe="/opt/google/chrome/chrome_crashpad_handler"),
                         "Crash reporter")


if __name__ == "__main__":
    unittest.main()
