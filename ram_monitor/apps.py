"""Work out which app a process belongs to and what to call it.

Sources, strongest first:
  1. the systemd cgroup the desktop put the app in (app-<id>-<n>.scope,
     app-flatpak-<id>-<n>.scope), matched to its .desktop file
  2. the executable, matched to a .desktop Exec= line
  3. the interpreter's script or module name (python3 app.py, node index.js)
  4. the executable's file name
"""
import os
import re
import shlex
from dataclasses import dataclass

INTERPRETERS = {"python", "python2", "python3", "node", "nodejs", "bash", "sh", "dash", "zsh", "fish",
                "perl", "ruby", "java", "php", "lua", "luajit", "gjs", "deno", "bun", "pypy", "pypy3"}
LAUNCHERS = {"env", "flatpak", "snap", "sh", "bash", "dbus-launch", "gtk-launch", "nohup", "setsid"}
# Shared system folders: two programs living here are not related to each other.
GENERIC_DIRS = {"/usr/bin", "/bin", "/usr/sbin", "/sbin", "/usr/local/bin", "/usr/local/sbin", "/usr/libexec",
                "/usr/lib", "/usr/lib64", "/usr/games", "/usr/local/libexec", os.path.expanduser("~/.local/bin"),
                os.path.expanduser("~/bin")}
# Executables whose name differs from the Exec= line of their .desktop file.
ALIASES = {
    "chrome": "google-chrome",
    "chromium": "chromium",
    "chromium-browser": "chromium",
    "msedge": "microsoft-edge",
    "brave": "brave-browser",
    "vivaldi-bin": "vivaldi",
    "opera": "opera",
    "firefox-bin": "firefox",
    "code": "code",
    "Xorg": None,
}
FRIENDLY = {
    "Xorg": "Display server (Xorg)",
    "Xwayland": "Display server (Xwayland)",
    "cinnamon": "Cinnamon desktop",
    "gnome-shell": "GNOME Shell",
    "plasmashell": "Plasma desktop",
    "systemd": "systemd",
}
# Script names that say nothing on their own; the project folder names them instead.
GENERIC_SCRIPTS = {"index.js", "index.mjs", "index.cjs", "main.js", "main.mjs", "server.js", "cli.js", "app.js",
                   "main.py", "app.py", "server.py", "run.py", "__main__.py", "cli.py", "manage.py", "start.js",
                   "main", "index", "server", "app", "cli"}
SKIP_DIRS = {"dist", "build", "lib", "src", "bin", "out", "scripts", "node_modules", "app", "server", "cli",
             "esm", "cjs", "site-packages", "dist-packages", "package", "driver"}
# Interpreter options that take the next argument as their value.
VALUE_FLAGS = {"-X", "-W", "-r", "--require", "--import", "--loader", "-cp", "-classpath", "--class-path",
               "--title"}
# Process roles for multi-process browsers and Electron apps.
CHROMIUM_TYPES = {"renderer": "Tab or page", "gpu-process": "GPU", "zygote": "Zygote",
                  "crashpad-handler": "Crash reporter", "broker": "Broker", "ppapi": "Plugin"}
FIREFOX_TYPES = {"tab": "Tab or page", "rdd": "Media decoder", "socket": "Network", "gpu": "GPU",
                 "utility": "Utility", "forkserver": "Fork server", "gmplugin": "Media plugin",
                 "extension": "Extension", "privilegedabout": "Browser pages", "web": "Tab or page"}
NOT_UNIT_GROUPS = {"dbus.service", "dbus-broker.service", "init.scope"}


@dataclass
class DesktopEntry:
    id: str
    name: str
    icon: str
    wm_class: str = ""
    terminal_emulator: bool = False
    hidden: bool = False


def _unescape_systemd(s):
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), s)


def data_dirs():
    home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    dirs = [home] + (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    extra = [os.path.expanduser("~/.local/share/flatpak/exports/share"), "/var/lib/flatpak/exports/share",
             "/var/lib/snapd/desktop"]
    out = []
    for d in dirs + extra:
        if d and d not in out:
            out.append(d)
    return out


def _parse_desktop_file(path):
    """Minimal [Desktop Entry] reader (configparser chokes on many real files)."""
    values = {}
    in_entry = False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("["):
                    if in_entry:
                        break
                    in_entry = line == "[Desktop Entry]"
                    continue
                if in_entry and "=" in line and not line.startswith("#"):
                    k, _, v = line.partition("=")
                    values.setdefault(k.strip(), v.strip())
    except OSError:
        return None
    return values


def exec_basenames(exec_line):
    """Program names an Exec= line starts, skipping env, launchers and interpreters."""
    try:
        tokens = shlex.split(exec_line)
    except ValueError:
        tokens = exec_line.split()
    tokens = [t for t in tokens if not t.startswith("%")]
    names = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        base = os.path.basename(t)
        if "=" in t and not t.startswith("-") and base == t:
            i += 1  # VAR=value
            continue
        if base in ("flatpak", "snap"):
            return names  # matched by cgroup instead
        if base in ("sh", "bash", "dash", "zsh") and i + 2 < len(tokens) and tokens[i + 1] == "-c":
            return exec_basenames(tokens[i + 2])  # sh -c "real command"
        if base in LAUNCHERS or t.startswith("-"):
            i += 1
            continue
        names.append(base)
        stem = re.sub(r"[\d.]+$", "", base)
        if stem in INTERPRETERS:
            for nxt in tokens[i + 1:]:
                if not nxt.startswith("-"):
                    names.append(os.path.basename(nxt))
                    break
        return names
    return names


class DesktopIndex:
    def __init__(self, dirs=None):
        self.by_id = {}
        self.by_exec = {}
        self.by_wm_class = {}
        self._exec_score = {}
        for d in dirs if dirs is not None else data_dirs():
            self._scan(os.path.join(d, "applications"), "")

    def _scan(self, folder, prefix):
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            return
        for fn in names:
            path = os.path.join(folder, fn)
            if os.path.isdir(path):
                self._scan(path, prefix + fn + "-")
                continue
            if not fn.endswith(".desktop"):
                continue
            desktop_id = prefix + fn[:-8]
            if desktop_id in self.by_id:
                continue  # earlier data dir wins, as in the XDG spec
            v = _parse_desktop_file(path)
            if not v or v.get("Type", "Application") != "Application" or "Name" not in v:
                continue
            hidden = v.get("NoDisplay", "").lower() == "true" or v.get("Hidden", "").lower() == "true"
            entry = DesktopEntry(id=desktop_id, name=v["Name"], icon=v.get("Icon", ""),
                                 wm_class=v.get("StartupWMClass", ""),
                                 terminal_emulator="TerminalEmulator" in v.get("Categories", ""),
                                 hidden=hidden)
            self.by_id[desktop_id] = entry
            if hidden:
                continue  # NoDisplay entries are URL handlers and helpers: never name a process after one
            argc = len(v.get("Exec", "").split())
            for base in exec_basenames(v.get("Exec", "")) + exec_basenames(v.get("TryExec", "")):
                score = (2 if base.lower() in desktop_id.lower() or base.lower() in entry.name.lower() else 0) \
                    + (1 if argc <= 2 else 0)
                if base not in self.by_exec or score > self._exec_score[base]:
                    self.by_exec[base] = entry
                    self._exec_score[base] = score
            if entry.wm_class:
                self.by_wm_class.setdefault(entry.wm_class.lower(), entry)

    def lookup_id(self, app_id):
        if app_id in self.by_id:
            return self.by_id[app_id]
        low = app_id.lower()
        for k, v in self.by_id.items():
            if k.lower() == low:
                return v
        return None


def parse_unit(unit):
    """Classify a cgroup leaf unit.

    Returns (kind, value, leader_pid):
      ("flatpak", app_id, pid|None)  sandboxed app, everything inside belongs to it
      ("app", [candidate ids], pid|None)  desktop-launched app scope or service
      ("service", unit, None)  a systemd service
      ("other", unit, None)  session scopes, init.scope, dbus and the like
    """
    if not unit:
        return ("other", "", None)
    if unit in NOT_UNIT_GROUPS:
        return ("other", unit, None)
    name = _unescape_systemd(unit)
    if name.startswith("app-"):
        body = name[4:].rsplit(".", 1)[0]
        body = body.split("@", 1)[0]
        leader = None
        m = re.match(r"^(.*)-([0-9a-fA-F]+)$", body)
        if m:
            body = m.group(1)
            if m.group(2).isdigit():
                leader = int(m.group(2))
        if body.startswith("flatpak-"):
            return ("flatpak", body[8:], leader)
        candidates = [body]
        if "-" in body:
            candidates.append(body.split("-", 1)[1])  # drop a launcher prefix (gnome-, cinnamon-, kde-)
        return ("app", candidates, leader)
    if name.endswith(".service"):
        return ("service", unit, None)
    return ("other", unit, None)


_SERVICE_DESC = {}
SERVICE_DIRS = [os.path.expanduser("~/.config/systemd/user"), "/etc/systemd/user", "/usr/lib/systemd/user",
                "/etc/systemd/system", "/usr/lib/systemd/system", "/lib/systemd/system", "/run/systemd/system"]


def service_description(unit):
    """Description= of a unit file, '' when not found. Cached."""
    if unit in _SERVICE_DESC:
        return _SERVICE_DESC[unit]
    desc = ""
    names = [unit]
    if "@" in unit:
        names.append(unit.split("@", 1)[0] + "@.service")
    for d in SERVICE_DIRS:
        for n in names:
            path = os.path.join(d, n)
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if line.startswith("Description="):
                            desc = line.split("=", 1)[1].strip()
                            break
            except OSError:
                continue
            if desc:
                break
        if desc:
            break
    _SERVICE_DESC[unit] = desc
    return desc


def short_path(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if home != "/" and path.startswith(home + "/") else path


def exe_base(p):
    if p.exe:
        return os.path.basename(p.exe)
    if p.cmdline:
        first = p.cmdline[0].split()[0] if p.cmdline[0].strip() else p.cmdline[0]
        return os.path.basename(first)
    return p.name


def _versioned_name(exe):
    """~/.local/share/some-tool/versions/2.1.3 -> some-tool"""
    parts = [x for x in exe.split("/") if x and not re.fullmatch(r"[\d.]+", x)
             and x not in ("versions", "bin", "lib", "share", "local", "libexec")]
    return parts[-1] if parts else os.path.basename(exe)


def script_label(path):
    """index.js -> its project folder: .../seo-audit-console/dist/index.js -> seo-audit-console"""
    name = os.path.basename(path)
    if name not in GENERIC_SCRIPTS:
        return name
    parts = [x for x in os.path.dirname(path).split("/") if x]
    for comp in reversed(parts):
        if comp not in SKIP_DIRS and not comp.startswith("."):
            if comp.startswith("@") or re.fullmatch(r"v?[\d.]+", comp):
                continue
            return f"{comp} ({name})"
    return name


def base_identity(p, desktop):
    """(key, display name, icon) from the executable alone."""
    base = exe_base(p)
    if re.fullmatch(r"[\d.]+", base) and p.exe:
        base = _versioned_name(p.exe)
    stem = re.sub(r"[\d.]+$", "", base) or base
    if stem in INTERPRETERS:
        cmd = p.cmdline
        first = os.path.basename(cmd[0].split()[0]) if cmd and cmd[0].strip() else ""
        if cmd and re.sub(r"[\d.]+$", "", first) not in INTERPRETERS:
            # the process rewrote its own title (setproctitle, process.title)
            words = [w.split("@")[0] for w in " ".join(cmd).split() if not w.startswith("-")][:3]
            label = " ".join(words) or base
            entry = desktop.by_exec.get(words[0]) if words else None
            if entry:
                return ("exe:" + entry.id, entry.name, entry.icon)
            return ("title:" + label, label, "")
        script = None
        args = cmd[1:]
        skip = False
        for i, a in enumerate(args):
            if skip:
                skip = False
                continue
            if a in VALUE_FLAGS:
                skip = True
                continue
            if a == "-m" and i + 1 < len(args):
                script = args[i + 1]
                break
            if a in ("-c", "-e", "--eval"):
                script = "(inline code)"
                break
            if a == "-":
                script = "(stdin)"
                break
            if not a.startswith("-"):
                script = a
                break
        shown = re.sub(r"\.\d+$", "", base)  # python3.12 -> python3
        if script and os.path.basename(script) in ("ram_monitor", "ram-monitor"):
            return ("exe:ram-monitor", "RAM Monitor", "io.github.puneetindersingh.RamMonitor")
        if script:
            entry = desktop.by_exec.get(os.path.basename(script))
            if entry:
                return ("exe:" + entry.id, entry.name, entry.icon)
            label = f"{shown} {script_label(script) if '/' in script or '.' in script else script}"
            return ("script:" + label, label, "")
        return ("exe:" + shown, shown, "")
    entry = desktop.by_exec.get(base)
    if entry is None and base in ALIASES and ALIASES[base]:
        entry = desktop.by_exec.get(ALIASES[base]) or desktop.lookup_id(ALIASES[base])
    if entry:
        return ("exe:" + base, entry.name, entry.icon)
    return ("exe:" + base, FRIENDLY.get(base, base), "")


def process_role(p):
    """Role of one process of a multi-process browser or Electron app, or None."""
    base = exe_base(p)
    if "crashpad" in base or "crashhelper" in base:
        return "Crash reporter"
    cmd = p.cmdline
    t = None
    for a in cmd:
        if a.startswith("--type="):
            t = a[7:]
            break
    if t is not None:
        if t == "utility":
            sub = next((a.split("=", 1)[1] for a in cmd if a.startswith("--utility-sub-type=")), "")
            sub = sub.split(".")[0] if sub else "other"
            return {"network": "Network service", "storage": "Storage service", "audio": "Audio service",
                    "video_capture": "Camera service", "data_decoder": "Data decoder"}.get(sub, "Utility: " + sub)
        if t == "renderer" and any(a.startswith("--extension-process") for a in cmd):
            return "Extension"
        return CHROMIUM_TYPES.get(t, t)
    if "-contentproc" in cmd:
        return FIREFOX_TYPES.get(cmd[-1], "Content: " + cmd[-1])
    return None


def is_multiprocess_main(p):
    """Main process of a Chromium, Electron or Firefox family (no --type, no -contentproc)."""
    return not any(a.startswith("--type=") for a in p.cmdline) and "-contentproc" not in p.cmdline \
        and "crashpad" not in exe_base(p)


def browser_profile(p):
    for a in p.cmdline:
        if a.startswith("--user-data-dir="):
            return short_path(a.split("=", 1)[1].rstrip("/"))
    if "-profile" in p.cmdline:
        i = p.cmdline.index("-profile")
        if i + 1 < len(p.cmdline):
            return short_path(p.cmdline[i + 1])
    return ""


def is_headless(p):
    return any(a.startswith("--headless") for a in p.cmdline) or "-headless" in p.cmdline


def short_command(p, limit=110):
    cmd = p.cmdline or [p.name]
    words = [os.path.basename(cmd[0])] + [short_path(a) for a in cmd[1:]]
    text = " ".join(words)
    return text if len(text) <= limit else text[:limit - 1] + "…"
