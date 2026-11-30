"""GTK 3 window."""
import json
import os
import signal
import threading
from collections import deque

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

try:
    gi.require_version("Wnck", "3.0")
    from gi.repository import Wnck  # noqa: E402
except (ValueError, ImportError):
    Wnck = None

from . import APP_ID, APP_NAME, WEBSITE, __version__, apps, fmt, grouping, procfs  # noqa: E402

(C_KEY, C_GICON, C_NAME, C_COUNT, C_CPU, C_MEM, C_DISK, C_ORDER, C_NODE, C_SECTION, C_SORTNAME, C_NCOUNT) = range(12)
SPEEDS = {"1": "High (every second)", "2": "Normal (every 2 seconds)", "5": "Low (every 5 seconds)", "0": "Paused"}
HISTORY = 120
NEW_ROW_SECONDS = 6
CRITICAL = {"systemd", "init", "Xorg", "Xwayland", "cinnamon", "muffin", "gnome-shell", "kwin_x11", "kwin_wayland",
            "plasmashell", "xfwm4", "xfce4-session", "cinnamon-session", "gnome-session-binary", "lightdm", "gdm",
            "gdm3", "sddm", "dbus-daemon", "dbus-broker", "pipewire", "wireplumber", "pulseaudio", "NetworkManager",
            "polkitd", "systemd-logind", "mutter", "marco", "mate-session", "csd-keyboard"}
SETTINGS_PATH = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                             "ram-monitor", "settings.json")
DEFAULTS = {"interval": "2", "grouped": True, "on_top": False, "width": 960, "height": 680, "maximized": False,
            "sort_column": C_MEM, "sort_desc": True}


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH) as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    if s["interval"] not in SPEEDS:
        s["interval"] = "2"
    return s


def save_settings(s):
    try:
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        tmp = SETTINGS_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(s, f, indent=1)
        os.replace(tmp, SETTINGS_PATH)
    except OSError:
        pass


def window_info():
    """(pids, classes, titles, icons) of windows shown in the taskbar, or Nones when unknown (Wayland)."""
    if Wnck is None:
        return None, None, {}, {}
    display = Gdk.Display.get_default()
    if display is None or "X11" not in type(display).__name__:
        return None, None, {}, {}
    screen = Wnck.Screen.get_default()
    if screen is None:
        return None, None, {}, {}
    screen.force_update()
    pids, classes, titles, icons = set(), set(), {}, {}
    for w in screen.get_windows():
        if w.is_skip_tasklist():
            continue
        pid = w.get_pid()
        for c in (w.get_class_group_name(), w.get_class_instance_name()):
            if c:
                classes.add(c)
        if pid:
            pids.add(pid)
            titles.setdefault(pid, w.get_name() or "")
            if pid not in icons and not w.get_icon_is_fallback():
                icons[pid] = w.get_mini_icon()
    if not pids and not classes:
        return None, None, {}, {}  # no EWMH window manager: window ownership is unknown, not "no apps"
    return pids, classes, titles, icons


class Graph(Gtk.DrawingArea):
    """Memory in use over the last few minutes, like the Performance tab sparkline."""

    def __init__(self):
        super().__init__()
        self.mem = deque(maxlen=HISTORY)
        self.swap = deque(maxlen=HISTORY)
        self.set_size_request(260, 56)
        self.set_hexpand(True)
        self.connect("draw", self.on_draw)

    def push(self, mem_frac, swap_frac):
        self.mem.append(mem_frac)
        self.swap.append(swap_frac)
        self.queue_draw()

    def on_draw(self, widget, cr):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        ctx = self.get_style_context()
        fg = ctx.get_color(ctx.get_state())
        accent = Gdk.RGBA()
        accent.parse(PROGRAMS_BLUE)
        r = 6
        cr.new_sub_path()
        cr.arc(w - r - 0.5, r + 0.5, r, -1.5708, 0)
        cr.arc(w - r - 0.5, h - r - 0.5, r, 0, 1.5708)
        cr.arc(r + 0.5, h - r - 0.5, r, 1.5708, 3.1416)
        cr.arc(r + 0.5, r + 0.5, r, 3.1416, 4.7124)
        cr.close_path()
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.05)
        cr.fill_preserve()
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.18)
        cr.set_line_width(1)
        cr.stroke()
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.08)
        for q in (0.25, 0.5, 0.75):
            y = round(h * q) + 0.5
            cr.move_to(2, y)
            cr.line_to(w - 2, y)
        cr.stroke()
        if len(self.mem) < 2:
            return
        step = (w - 2) / (HISTORY - 1)
        x0 = w - 1 - step * (len(self.mem) - 1)

        def path(values):
            for i, v in enumerate(values):
                x, y = x0 + i * step, 1 + (h - 2) * (1 - max(0.0, min(1.0, v)))
                cr.line_to(x, y) if i else cr.move_to(x, y)
        path(self.mem)
        cr.line_to(w - 1, h - 1)
        cr.line_to(x0, h - 1)
        cr.close_path()
        cr.set_source_rgba(accent.red, accent.green, accent.blue, 0.25)
        cr.fill()
        path(self.mem)
        cr.set_source_rgba(accent.red, accent.green, accent.blue, 0.95)
        cr.set_line_width(1.5)
        cr.stroke()
        if any(self.swap):
            path(self.swap)
            cr.set_source_rgba(0.95, 0.55, 0.1, 0.9)
            cr.set_dash([3, 2])
            cr.stroke()


PROGRAMS_BLUE = "#3584e4"  # fixed: some themes (Mint-L grey) have a grey accent that reads as "free"
BREAKDOWN_COLORS = {"Programs": PROGRAMS_BLUE, "Shared and tmpfs": "#9141ac", "Kernel": "#e01b24",
                    "Compressed swap": "#ff7800", "Other": "#986a44", "Cache": "#2ec27e", "Free": ""}


class BreakdownBar(Gtk.DrawingArea):
    """One bar that splits physical RAM into programs, shared, kernel, zram, other, cache and free."""

    def __init__(self):
        super().__init__(has_tooltip=True)
        self.parts = []
        self.total = 1
        self.set_size_request(-1, 12)
        self.connect("draw", self.on_draw)
        self.connect("query-tooltip", self.on_tooltip)

    def accent(self):
        ok, c = self.get_style_context().lookup_color("theme_selected_bg_color")
        return c if ok else Gdk.RGBA(0.21, 0.52, 0.89, 1)

    def color(self, label):
        spec = BREAKDOWN_COLORS.get(label)
        if spec is None:
            return self.accent()
        if spec == "":
            fg = self.get_style_context().get_color(Gtk.StateFlags.NORMAL)
            return Gdk.RGBA(fg.red, fg.green, fg.blue, 0.12)
        c = Gdk.RGBA()
        c.parse(spec)
        return c

    def set_parts(self, parts, total):
        self.parts, self.total = parts, max(1, total)
        self.queue_draw()

    def _spans(self):
        w = self.get_allocated_width()
        x = 0.0
        for label, value, why in self.parts:
            width = w * value / self.total
            yield label, value, why, x, width
            x += width

    def on_draw(self, widget, cr):
        h = self.get_allocated_height()
        for label, _value, _why, x, width in self._spans():
            c = self.color(label)
            cr.set_source_rgba(c.red, c.green, c.blue, c.alpha)
            cr.rectangle(x, 0, width, h)
            cr.fill()

    def on_tooltip(self, widget, x, y, keyboard, tooltip):
        for label, value, why, sx, width in self._spans():
            if sx <= x < sx + width:
                pct = 100 * value / self.total
                tooltip.set_markup(f"<b>{label}</b>: {fmt.size(value)} ({pct:.0f}%)\n"
                                   f"{GLib.markup_escape_text(why)}")
                return True
        return False

    def legend_markup(self):
        bits = []
        for label, value, _why in self.parts:
            if value <= 0 and label not in ("Programs", "Free"):
                continue
            c = self.color(label)
            hexc = f"#{int(c.red * 255):02x}{int(c.green * 255):02x}{int(c.blue * 255):02x}"
            alpha = "" if c.alpha >= 0.99 else " alpha='35%'"
            bits.append(f"<span foreground='{hexc}'{alpha}>\u25a0</span> {label} {fmt.size(value)}")
        return "<small>" + "    ".join(bits) + "</small>"


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=APP_NAME)
        self.settings = load_settings()
        self.set_default_size(self.settings["width"], self.settings["height"])
        if self.settings["maximized"]:
            self.maximize()
        self.set_keep_above(self.settings["on_top"])
        self.sampler = procfs.Sampler()
        self.desktop = apps.DesktopIndex()
        self.my_uid = os.getuid()
        self.mem_total = 1
        self.rows = {}  # node key -> Gtk.TreeRowReference into self.store
        self.expanded = {("section", 0), ("section", 1), ("section", 2)}
        self.visible_keys = None
        self.nodes = []
        self.window_icons = {}
        self.icon_cache = {}
        self._busy = False
        self._timer = None
        self._closing = False
        self._loaded = False
        self.first_seen = {}  # key -> monotonic time a row appeared after the first load

        self._build_header()
        self._build_body()
        self._build_actions()
        self.connect("key-press-event", self.on_key)
        self.connect("delete-event", self.on_close)
        self.connect("window-state-event", self.on_state)
        self.refresh()
        self._set_timer()

    # ------------------------------------------------------------------ layout
    def _build_header(self):
        hb = Gtk.HeaderBar(show_close_button=True, title=APP_NAME)
        self.set_titlebar(hb)
        self.search = Gtk.SearchEntry(placeholder_text="Search by name, PID or command", width_chars=36)
        self.search.connect("search-changed", self.on_search)
        self.search.connect("stop-search", lambda *_: self.search.set_text(""))
        self.search.connect("key-press-event", self.on_search_key)
        hb.set_custom_title(self.search)
        title = Gtk.Box(spacing=8, margin_start=4)
        title.pack_start(Gtk.Image.new_from_icon_name(
            APP_ID if Gtk.IconTheme.get_default().has_icon(APP_ID) else "utilities-system-monitor",
            Gtk.IconSize.LARGE_TOOLBAR), False, False, 0)
        lbl = Gtk.Label()
        lbl.set_markup(f"<b>{APP_NAME}</b>")
        title.pack_start(lbl, False, False, 0)
        hb.pack_start(title)

        menu = Gio.Menu()
        speed = Gio.Menu()
        for k, label in SPEEDS.items():
            speed.append(label, f"win.speed::{k}")
        menu.append_submenu("Update speed", speed)
        view = Gio.Menu()
        view.append("Group by app", "win.grouped")
        view.append("Always on top", "win.on-top")
        view.append("Expand all", "win.expand-all")
        view.append("Collapse all", "win.collapse-all")
        menu.append_section(None, view)
        other = Gio.Menu()
        other.append("Refresh now", "win.refresh")
        other.append(f"About {APP_NAME}", "win.about")
        menu.append_section(None, other)
        mb = Gtk.MenuButton(menu_model=menu, tooltip_text="Menu")
        mb.add(Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON))
        hb.pack_end(mb)

        self.end_button = Gtk.Button(label="End task", tooltip_text="End the selected app or process (Delete)")
        self.end_button.set_sensitive(False)
        self.end_button.connect("clicked", lambda *_: self.end_selected())
        hb.pack_end(self.end_button)
        hb.show_all()

    def _build_body(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(box)

        top = Gtk.Box(spacing=16, margin_start=14, margin_end=14, margin_top=10, margin_bottom=10)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        self.big = Gtk.Label(xalign=0)
        self.sub = Gtk.Label(xalign=0)
        self.sub.get_style_context().add_class("dim-label")
        left.pack_start(self.big, False, False, 0)
        left.pack_start(self.sub, False, False, 0)
        top.pack_start(left, False, False, 0)
        self.graph = Graph()
        self.graph.set_tooltip_text("Memory in use over the last few minutes. Dashed line: swap.")
        top.pack_start(self.graph, True, True, 0)
        box.pack_start(top, False, False, 0)
        self.bar = BreakdownBar()
        self.bar.set_margin_start(14)
        self.bar.set_margin_end(14)
        box.pack_start(self.bar, False, False, 0)
        self.legend = Gtk.Label(xalign=0, margin_start=14, margin_end=14, margin_top=5, margin_bottom=8)
        self.legend.set_line_wrap(True)
        self.legend.set_tooltip_text("Where physical RAM is going right now. Hover the bar for details.")
        box.pack_start(self.legend, False, False, 0)
        box.pack_start(Gtk.Separator(), False, False, 0)

        self.store = Gtk.TreeStore(object, Gio.Icon, str, str, float, float, float, int, object, bool, str, int)
        self.filter = self.store.filter_new()
        self.filter.set_visible_func(self._visible)
        self.sorted = Gtk.TreeModelSort(model=self.filter)
        for col in (C_SORTNAME, C_NCOUNT, C_CPU, C_MEM, C_DISK):
            self.sorted.set_sort_func(col, self._compare, col)
        self.sorted.set_sort_column_id(self.settings["sort_column"],
                                       Gtk.SortType.DESCENDING if self.settings["sort_desc"]
                                       else Gtk.SortType.ASCENDING)
        self.sorted.connect("sort-column-changed", self.on_sort_changed)

        tv = self.view = Gtk.TreeView(model=self.sorted, enable_search=False, has_tooltip=True)
        tv.get_selection().connect("changed", self.on_selection)
        tv.connect("button-press-event", self.on_button)
        tv.connect("query-tooltip", self.on_tooltip)
        tv.connect("row-expanded", lambda v, it, path: self.expanded.add(self.sorted[it][C_KEY]))
        tv.connect("row-collapsed", lambda v, it, path: self.expanded.discard(self.sorted[it][C_KEY]))
        tv.connect("row-activated", self.on_activated)
        tv.connect("key-press-event", self.on_tree_key)

        col = Gtk.TreeViewColumn("Name")
        icon = Gtk.CellRendererPixbuf(stock_size=Gtk.IconSize.MENU)
        text = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        col.pack_start(icon, False)
        col.pack_start(text, True)
        col.add_attribute(icon, "gicon", C_GICON)
        col.set_cell_data_func(text, self._name_cell)
        col.set_expand(True)
        col.set_resizable(True)
        col.set_sort_column_id(C_SORTNAME)
        tv.append_column(col)

        r = Gtk.CellRendererText(xalign=1)
        c = Gtk.TreeViewColumn("Processes", r, text=C_COUNT)
        c.set_sort_column_id(C_NCOUNT)
        c.set_alignment(1)
        tv.append_column(c)

        self.headers = {}
        for title, data_col, kind in (("CPU", C_CPU, "cpu"), ("Memory", C_MEM, "mem"), ("Disk", C_DISK, "disk")):
            r = Gtk.CellRendererText(xalign=1)
            c = Gtk.TreeViewColumn()
            c.pack_start(r, True)
            c.set_cell_data_func(r, self._metric_cell, kind)
            c.set_sort_column_id(data_col)
            c.set_alignment(1)
            c.set_min_width(96)
            lbl = Gtk.Label(justify=Gtk.Justification.RIGHT, xalign=1)
            lbl.set_markup(f"<b>0%</b>\n<small>{title}</small>")
            lbl.show()
            c.set_widget(lbl)
            self.headers[kind] = (lbl, title)
            tv.append_column(c)

        sc = Gtk.ScrolledWindow(vexpand=True)
        sc.add(tv)
        box.pack_start(sc, True, True, 0)

        foot = Gtk.Box(spacing=8, margin_start=14, margin_end=14, margin_top=4, margin_bottom=5)
        self.status = Gtk.Label(xalign=0)
        self.status.get_style_context().add_class("dim-label")
        note = Gtk.Label(xalign=1)
        note.set_markup("<small>Memory is PSS: shared pages are split between the processes sharing them</small>")
        note.get_style_context().add_class("dim-label")
        note.set_ellipsize(Pango.EllipsizeMode.END)
        foot.pack_start(self.status, False, False, 0)
        foot.pack_end(note, True, True, 0)
        box.pack_start(Gtk.Separator(), False, False, 0)
        box.pack_start(foot, False, False, 0)
        box.show_all()

    def _build_actions(self):
        speed = Gio.SimpleAction.new_stateful("speed", GLib.VariantType.new("s"),
                                              GLib.Variant("s", self.settings["interval"]))
        speed.connect("activate", self.on_speed)
        self.add_action(speed)
        for name, key, handler in (("grouped", "grouped", self.on_grouped), ("on-top", "on_top", self.on_top)):
            a = Gio.SimpleAction.new_stateful(name, None, GLib.Variant("b", self.settings[key]))
            a.connect("activate", handler)
            self.add_action(a)
        for name, handler in (("refresh", lambda *_: self.refresh()), ("about", self.on_about),
                              ("expand-all", lambda *_: self.view.expand_all()),
                              ("collapse-all", lambda *_: self._collapse_all())):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", handler)
            self.add_action(a)
        app = self.get_application()
        app.set_accels_for_action("win.refresh", ["F5", "<Control>r"])
        app.set_accels_for_action("app.quit", ["<Control>q"])
        app.set_accels_for_action("win.close", ["<Control>w"])
        close = Gio.SimpleAction.new("close", None)
        close.connect("activate", lambda *_: self.close())
        self.add_action(close)

    # ------------------------------------------------------------------ refresh
    def _set_timer(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = None
        secs = int(self.settings["interval"])
        if secs:
            self._timer = GLib.timeout_add_seconds(secs, self._tick)

    def _tick(self):
        self.refresh()
        return True

    def refresh(self):
        if self._busy or self._closing:
            return
        self._busy = True
        wpids, wclasses, wtitles, self.window_icons = window_info()
        grouped = self.settings["grouped"]
        threading.Thread(target=self._work, args=(wpids, wclasses, wtitles, grouped), daemon=True).start()

    def _work(self, wpids, wclasses, wtitles, grouped):
        try:
            procs = self.sampler.sample()
            meminfo = procfs.read_meminfo()
            nodes = grouping.build_tree(procs, self.desktop, self.my_uid, window_pids=wpids,
                                        window_classes=wclasses, window_titles=wtitles, grouped=grouped,
                                        meminfo=meminfo)
            result = (nodes, meminfo, procs, grouped)
        except Exception as e:  # one bad sample must not kill the window
            print("ram-monitor: sample failed:", repr(e))
            result = None
        GLib.idle_add(self._apply, result)

    def _apply(self, result):
        self._busy = False
        if result is None or self._closing:
            return False
        nodes, meminfo, procs, grouped = result
        if grouped != self.settings["grouped"]:
            self.refresh()  # view mode changed while sampling
            return False
        self.nodes = nodes
        total = meminfo.get("MemTotal", 1) or 1
        self.mem_total = total
        avail = meminfo.get("MemAvailable", 0)
        used = total - avail
        cache = meminfo.get("Cached", 0) + meminfo.get("Buffers", 0) + meminfo.get("SReclaimable", 0)
        swap_t = meminfo.get("SwapTotal", 0)
        swap_u = swap_t - meminfo.get("SwapFree", 0)
        pct = 100 * used / total
        self.big.set_markup(f"<span size='x-large' weight='bold'>{fmt.size(used)}</span>"
                            f"  <span alpha='70%'>of {fmt.size(total)} in use ({pct:.0f}%)</span>")
        swap_kind = " (zram)" if procfs.zram_in_use() else ""
        psi = procfs.memory_pressure()
        bits = [f"Available {fmt.size(avail)}", f"Cache {fmt.size(cache)}",
                f"Swap{swap_kind} {fmt.size(swap_u)} of {fmt.size(swap_t)}"]
        if psi is not None:
            bits.append(f"Pressure {psi:.1f}%")
        self.sub.set_text("   ".join(bits))
        self.sub.set_tooltip_text("Pressure: share of the last 10 seconds in which programs had to wait for "
                                  "memory. 0% means RAM is fine even if it looks full (that is cache). Above "
                                  "a few percent, RAM is really short and things slow down."
                                  if psi is not None else None)
        self.graph.push(used / total, swap_u / swap_t if swap_t else 0)
        self.bar.set_parts(procfs.memory_breakdown(meminfo, procfs.zram_pool_bytes()), total)
        self.legend.set_markup(self.bar.legend_markup())

        disk = sum(p.disk for p in procs if p.disk > 0)
        for kind, value in (("cpu", fmt.percent(self.sampler.cpu_total)), ("mem", f"{pct:.0f}%"),
                            ("disk", fmt.rate(disk))):
            lbl, title = self.headers[kind]
            lbl.set_markup(f"<b>{value}</b>\n<small>{title}</small>")

        selected = self._selected_key()
        wanted = set()
        self._sync(None, nodes, wanted)
        for key in [k for k in self.rows if k not in wanted]:
            ref = self.rows.pop(key)
            if ref.valid():
                self.store.remove(self.store.get_iter(ref.get_path()))
        self._loaded = True
        if self.search.get_text().strip():
            self._update_visible()
            self.filter.refilter()
            self.view.expand_all()
            self._select_key(selected)
        else:
            self._apply_expansion()

        n_apps = next((len(s.children) for s in nodes if s.kind == "section" and s.section == grouping.APPS), 0)
        speed = SPEEDS[self.settings["interval"]].split(" (")[0]
        bits = [f"{len(procs)} processes"]
        if grouped:
            bits.append(f"{n_apps} apps")
        bits.append("Updates paused" if self.settings["interval"] == "0" else f"Update speed: {speed}")
        q = self.search.get_text().strip()
        if q and not self.visible_keys:
            bits.append(f"No matches for \"{q}\"")
        self.status.set_text("   ".join(bits))
        self.on_selection(self.view.get_selection())
        return False

    def _gicon(self, node):
        name = node.icon
        if not name and node.pid in self.window_icons:
            return self.window_icons[node.pid]
        if not name and node.kind == "app":
            for p in node.procs:
                if p.pid in self.window_icons:
                    return self.window_icons[p.pid]
        if not name:
            if node.kind == "section" or node.kind == "instance":
                return None
            if node.pseudo:
                name = "computer"
            elif node.key and str(node.key[0]).startswith("unit:"):
                name = "system-run"
            elif node.kind == "process":
                return None
            else:
                name = "application-x-executable"
        if name in self.icon_cache:
            return self.icon_cache[name]
        icon = None
        if os.path.isabs(name):
            if os.path.exists(name):
                icon = Gio.FileIcon.new(Gio.File.new_for_path(name))
        elif Gtk.IconTheme.get_default().has_icon(name):
            icon = Gio.ThemedIcon.new(name)
        if icon is None:
            icon = Gio.ThemedIcon.new("application-x-executable")
        self.icon_cache[name] = icon
        return icon

    def _row_values(self, node):
        esc = GLib.markup_escape_text
        if node.kind == "section":
            name = f"<b>{esc(node.name)}</b> <span alpha='60%'>({node.count})</span>"
            count = ""
        else:
            name = esc(node.name)
            if node.window_title:
                name += f"  <span alpha='60%'>{esc(node.window_title[:90])}</span>"
            if node.kind == "process":
                name += f"  <span alpha='45%' size='small'>{node.pid}</span>"
            count = "" if node.kind == "process" or node.pseudo else str(node.count)
        return {C_KEY: node.key, C_GICON: self._gicon(node), C_NAME: name, C_COUNT: count, C_CPU: node.cpu,
                C_MEM: float(node.mem), C_DISK: node.disk, C_ORDER: node.section, C_NODE: node,
                C_SECTION: node.kind == "section", C_SORTNAME: node.name.lower(), C_NCOUNT: node.count}

    def _sync(self, parent, nodes, wanted):
        for node in nodes:
            wanted.add(node.key)
            vals = self._row_values(node)
            ref = self.rows.get(node.key)
            if ref is not None and ref.valid():
                it = self.store.get_iter(ref.get_path())
                old_parent = self.store.iter_parent(it)
                same_parent = (old_parent is None and parent is None) or (
                    old_parent is not None and parent is not None
                    and self.store.get_path(old_parent) == self.store.get_path(parent))
                if not same_parent:
                    # the node moved (Background to Apps, or to another instance): rebuild its row
                    self.store.remove(it)
                    ref = None
            if ref is not None and ref.valid():
                it = self.store.get_iter(ref.get_path())
                self.store.set(it, list(vals.keys()), list(vals.values()))
            else:
                it = self.store.append(parent, [vals[i] for i in range(len(vals))])
                self.rows[node.key] = Gtk.TreeRowReference.new(self.store, self.store.get_path(it))
                if self._loaded and node.kind in ("app", "process"):
                    self.first_seen[node.key] = GLib.get_monotonic_time() / 1e6
            self._sync(it, node.children, wanted)

    def _view_path(self, key):
        ref = self.rows.get(key)
        if ref is None or not ref.valid():
            return None
        fpath = self.filter.convert_child_path_to_path(ref.get_path())
        if fpath is None:
            return None
        return self.sorted.convert_child_path_to_path(fpath)

    def _apply_expansion(self):
        for key in list(self.expanded):
            path = self._view_path(key)
            if path is not None and not self.view.row_expanded(path):
                self.view.expand_row(path, False)

    def _collapse_all(self):
        self.view.collapse_all()
        self.expanded = {("section", 0), ("section", 1), ("section", 2)}
        self._apply_expansion()

    # ------------------------------------------------------------------ sorting and filtering
    def _compare(self, model, a, b, col):
        sa, sb = model[a][C_SECTION], model[b][C_SECTION]
        if sa and sb:
            _, order = self.sorted.get_sort_column_id()
            d = model[a][C_ORDER] - model[b][C_ORDER]
            return d if order == Gtk.SortType.ASCENDING else -d  # sections keep Windows' order either way
        va, vb = model[a][col], model[b][col]
        if va == vb and col != C_SORTNAME:
            va, vb = model[b][C_SORTNAME], model[a][C_SORTNAME]
        return (va > vb) - (va < vb)

    def on_sort_changed(self, model):
        col, order = model.get_sort_column_id()
        if col is not None and col >= 0:
            self.settings["sort_column"] = col
            self.settings["sort_desc"] = order == Gtk.SortType.DESCENDING
            save_settings(self.settings)

    def _visible(self, model, it, data):
        if self.visible_keys is None:
            return True
        return model[it][C_KEY] in self.visible_keys

    def _update_visible(self):
        q = self.search.get_text().strip().lower()
        if not q:
            self.visible_keys = None
            return
        keys = set()

        numeric = q.isdigit()

        def matches(n):
            if numeric:
                # numbers match PIDs only; long argument strings are full of digits
                return any(str(p.pid).startswith(q) for p in n.procs) if n.kind == "process" or n.count == 1 \
                    else False
            if q in n.name.lower() or q in n.window_title.lower():
                return True
            if n.detail.startswith(("Service: ", "App: ", "Flatpak: ")) and q in n.detail.lower():
                return True
            if n.kind == "process" or n.count == 1:
                p = n.procs[0]
                head = [os.path.basename(a) for a in p.cmdline[:2]] + [os.path.basename(p.exe)]
                return any(q in h.lower() for h in head)
            return False

        def walk(n, inherited):
            hit = inherited or (n.kind != "section" and matches(n))
            child = False
            for c in n.children:
                child = walk(c, hit) or child
            if hit or child:
                keys.add(n.key)
            return hit or child
        for n in self.nodes:
            walk(n, False)
        self.visible_keys = keys

    def on_search_key(self, entry, event):
        """Down or Enter in the search box jumps to the first result, as in Task Manager."""
        if event.keyval not in (Gdk.KEY_Down, Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            return False
        it = self.sorted.get_iter_first()
        while it is not None and self.sorted[it][C_SECTION]:
            child = self.sorted.iter_children(it)
            if child is not None:
                it = child
                break
            it = self.sorted.iter_next(it)
        if it is None:
            return True
        path = self.sorted.get_path(it)
        self.view.expand_to_path(path)
        self.view.set_cursor(path, None, False)
        self.view.grab_focus()
        return True

    def on_search(self, entry):
        selected = self._selected_key()
        self._update_visible()
        self.filter.refilter()
        if self.visible_keys is None:
            self._apply_expansion()
        else:
            self.view.expand_all()
        self._select_key(selected)

    # ------------------------------------------------------------------ cells and tooltips
    def _name_cell(self, col, cell, model, it, data):
        cell.set_property("markup", model[it][C_NAME])
        born = self.first_seen.get(model[it][C_KEY])
        age = GLib.get_monotonic_time() / 1e6 - born if born else 99
        if age < NEW_ROW_SECONDS:
            # new rows glow green, then fade, like System Informer's "new objects"
            cell.set_property("cell-background-rgba", Gdk.RGBA(0.18, 0.76, 0.49, 0.35 * (1 - age / NEW_ROW_SECONDS)))
            cell.set_property("cell-background-set", True)
        else:
            if born:
                self.first_seen.pop(model[it][C_KEY], None)
            cell.set_property("cell-background-set", False)

    def _metric_cell(self, col, cell, model, it, kind):
        node = model[it][C_NODE]
        if node is None or node.kind == "section":
            cell.set_property("text", "")
            cell.set_property("cell-background-set", False)
            return
        if kind == "cpu":
            text, t = fmt.percent(node.cpu), min(1.0, node.cpu / 40)
        elif kind == "mem":
            text, t = fmt.size(node.mem), min(1.0, node.mem / (self.mem_total * 0.15))
            if not node.exact:
                text = "~" + text
        else:
            text, t = fmt.rate(node.disk), (min(1.0, node.disk / (30 << 20)) if node.disk > 0 else 0)
        cell.set_property("text", text)
        # Task Manager style heat: pale amber for a little, deep orange for a lot
        rgba = Gdk.RGBA(1.0, 0.76 - 0.36 * t, 0.0, 0.07 + 0.45 * t)
        cell.set_property("cell-background-rgba", rgba)
        cell.set_property("cell-background-set", bool(text))

    def on_tooltip(self, view, x, y, keyboard, tooltip):
        ok, x, y, model, path, it = view.get_tooltip_context(x, y, keyboard)
        if not ok:
            return False
        node = model[it][C_NODE]
        if node is None or node.kind == "section":
            return False
        esc = GLib.markup_escape_text
        lines = [f"<b>{esc(node.name)}</b>"]
        if node.pseudo:
            lines.append(esc(node.detail))
            lines.append(f"Memory: {fmt.size(node.mem)}")
            tooltip.set_markup("\n".join(lines))
            view.set_tooltip_row(tooltip, path)
            return True
        if node.window_title:
            lines.append(esc(node.window_title))
        if node.kind == "process" or node.count == 1:
            p = node.procs[0]
            try:
                import pwd
                user = pwd.getpwuid(p.uid).pw_name
            except (KeyError, ImportError):
                user = str(p.uid)
            lines.append(f"PID {p.pid}, user {esc(user)}")
            cmd = " ".join(p.cmdline) or p.name
            lines.append(f"<small>{esc(cmd[:400])}</small>")
            if p.exe:
                lines.append(f"<small>{esc(apps.short_path(p.exe))}</small>")
        else:
            lines.append(f"{node.count} processes")
        if node.detail and node.kind != "process" and node.count != 1:
            lines.append(esc(node.detail))
        lines.append("")
        lines.append(f"Memory (PSS): <b>{fmt.size(node.mem)}</b>")
        lines.append(f"Private: {fmt.size(node.uss)}   Resident (RSS): {fmt.size(node.rss)}   "
                     f"Swapped: {fmt.size(node.swap)}")
        lines.append(f"CPU: {fmt.percent(node.cpu)}   Disk: {fmt.rate(node.disk) or 'not readable'}")
        if not node.exact:
            lines.append("<small>~ Estimated from RSS: another user owns this process, so its shared "
                         "memory could not be split.</small>")
        tooltip.set_markup("\n".join(lines))
        view.set_tooltip_row(tooltip, path)
        return True

    # ------------------------------------------------------------------ selection and input
    def _selected_node(self):
        model, it = self.view.get_selection().get_selected()
        return model[it][C_NODE] if it else None

    def _selected_key(self):
        node = self._selected_node()
        return node.key if node else None

    def _select_key(self, key):
        if key is None:
            return
        path = self._view_path(key)
        if path is not None:
            self.view.expand_to_path(path)  # rows inside a collapsed group cannot be selected
            self.view.get_selection().select_path(path)

    def on_selection(self, selection):
        node = self._selected_node()
        ok = node is not None and node.kind != "section" and not node.pseudo
        self.end_button.set_sensitive(ok)
        if ok:
            self.end_button.set_label("End process" if node.kind == "process" else "End task")

    def on_activated(self, view, path, column):
        if view.row_expanded(path):
            view.collapse_row(path)
        else:
            view.expand_row(path, False)

    def on_tree_key(self, view, event):
        """Right expands, Left collapses or jumps to the parent row, as in Task Manager."""
        if event.state & Gtk.accelerator_get_default_mod_mask():
            return False
        path, _ = view.get_cursor()
        if path is None:
            return False
        if event.keyval in (Gdk.KEY_Right, Gdk.KEY_KP_Right):
            if not view.row_expanded(path):
                view.expand_row(path, False)
            return True
        if event.keyval in (Gdk.KEY_Left, Gdk.KEY_KP_Left):
            if view.row_expanded(path):
                view.collapse_row(path)
            elif path.get_depth() > 1:
                path.up()
                view.set_cursor(path, None, False)
            return True
        return False

    def on_key(self, widget, event):
        if self.search.has_focus():
            return False
        mods = event.state & Gtk.accelerator_get_default_mod_mask()
        if event.keyval == Gdk.KEY_Delete and not mods:
            self.end_selected()
            return True
        if event.keyval == Gdk.KEY_f and mods == Gdk.ModifierType.CONTROL_MASK:
            self.search.grab_focus()
            return True
        if not mods and self.search.handle_event(event):
            self.search.grab_focus_without_selecting()
            return True
        return False

    def on_button(self, view, event):
        if event.type != Gdk.EventType.BUTTON_PRESS or event.button != 3:
            return False
        hit = view.get_path_at_pos(int(event.x), int(event.y))
        if not hit:
            return True
        view.get_selection().select_path(hit[0])
        node = self._selected_node()
        if node is None or node.kind == "section":
            return True
        menu = Gtk.Menu()

        def item(label, cb, sensitive=True):
            mi = Gtk.MenuItem(label=label)
            mi.set_sensitive(sensitive)
            mi.connect("activate", lambda *_: cb())
            menu.append(mi)
        real = not node.pseudo
        item("End process" if node.kind == "process" else "End task", self.end_selected, real)
        menu.append(Gtk.SeparatorMenuItem())
        exe = next((p.exe for p in node.procs if p.exe), "")
        item("Open file location", lambda: self.open_location(exe), bool(exe))
        cmd = " ".join(node.procs[0].cmdline) if node.procs else ""
        item("Copy command line", lambda: self.copy(cmd), bool(cmd) and (node.kind == "process" or node.count == 1))
        item("Copy PID" if node.count == 1 else "Copy PIDs",
             lambda: self.copy(" ".join(str(p.pid) for p in node.procs)), real)
        if node.children:
            menu.append(Gtk.SeparatorMenuItem())
            path = hit[0]
            if view.row_expanded(path):
                item("Collapse", lambda: view.collapse_row(path))
            else:
                item("Expand", lambda: view.expand_row(path, False))
        menu.show_all()
        menu.attach_to_widget(view, None)
        menu.popup_at_pointer(event)
        return True

    def copy(self, text):
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)

    def open_location(self, exe):
        folder = os.path.dirname(exe)
        if folder and os.path.isdir(folder):
            try:
                Gtk.show_uri_on_window(self, Gio.File.new_for_path(folder).get_uri(), Gdk.CURRENT_TIME)
            except GLib.Error as e:
                self.message("Could not open the folder", str(e))

    # ------------------------------------------------------------------ ending tasks
    def message(self, title, text, kind=Gtk.MessageType.INFO):
        dlg = Gtk.MessageDialog(transient_for=self, modal=True, message_type=kind,
                                buttons=Gtk.ButtonsType.CLOSE, text=title)
        dlg.format_secondary_text(text)
        dlg.run()
        dlg.destroy()

    def end_selected(self):
        node = self._selected_node()
        if node is None or node.kind == "section" or node.pseudo or not node.procs:
            return
        targets = [(p.pid, p.start, p.name, p.uid) for p in node.procs]
        critical = sorted({n for _, _, n, _ in targets if n in CRITICAL} |
                          ({"systemd"} if any(pid == 1 for pid, *_ in targets) else set()))
        mine = os.getpid() in {pid for pid, *_ in targets}
        others = [t for t in targets if t[3] != self.my_uid]
        what = node.name if node.kind != "process" else f"{node.name} (PID {node.pid})"
        lines = []
        if len(targets) > 1:
            lines.append(f"This closes {len(targets)} processes. Unsaved work in them will be lost.")
        else:
            lines.append("Unsaved work in it will be lost.")
        if critical:
            lines.append(f"Warning: {', '.join(critical)} is part of the system or desktop. Ending it can "
                         "freeze the screen or log you out.")
        if mine:
            lines.append(f"This includes {APP_NAME} itself.")
        if others and len(others) == len(targets):
            lines.append("These processes belong to another user, so ending them needs administrator rights.")
        dlg = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.WARNING,
                                buttons=Gtk.ButtonsType.NONE, text=f"End {what}?")
        dlg.format_secondary_text("\n\n".join(lines))
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        need_admin = bool(others) and len(others) == len(targets)
        ok_label = "End as administrator" if need_admin else ("End anyway" if critical else "End task")
        dlg.add_button(ok_label, Gtk.ResponseType.OK)
        dlg.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class("destructive-action")
        dlg.set_default_response(Gtk.ResponseType.CANCEL if critical else Gtk.ResponseType.OK)
        answer = dlg.run()
        dlg.destroy()
        if answer != Gtk.ResponseType.OK:
            return
        if need_admin:
            self.end_as_admin(targets)
            return
        pairs = [(pid, start) for pid, start, _, _ in targets]
        sent, gone, denied = procfs.signal_procs(pairs, signal.SIGTERM)
        GLib.timeout_add(3000, self._force_kill, pairs)
        GLib.timeout_add(400, lambda: (self.refresh(), False)[1])
        if denied:
            self.message("Some processes could not be ended",
                         f"{len(denied)} of {len(targets)} processes belong to another user. "
                         "Select them in System processes to end them as administrator.")

    def _force_kill(self, pairs):
        """Task Manager's End task does not wait forever: anything still running after 3 s gets SIGKILL."""
        procfs.signal_procs(pairs, signal.SIGKILL)
        self.refresh()
        return False

    def end_as_admin(self, targets):
        live = [str(pid) for pid, start, *_ in targets if procfs.start_time(pid) == start]
        if not live:
            return
        try:
            proc = Gio.Subprocess.new(["pkexec", "kill", "-TERM"] + live, Gio.SubprocessFlags.STDERR_PIPE)
        except GLib.Error as e:
            self.message("Could not ask for administrator rights", str(e), Gtk.MessageType.ERROR)
            return
        proc.wait_async(None, lambda *_: self.refresh())

    # ------------------------------------------------------------------ menu actions
    def on_speed(self, action, value):
        action.set_state(value)
        self.settings["interval"] = value.get_string()
        save_settings(self.settings)
        self._set_timer()
        self.refresh()

    def on_grouped(self, action, _):
        v = not action.get_state().get_boolean()
        action.set_state(GLib.Variant("b", v))
        self.settings["grouped"] = v
        save_settings(self.settings)
        self.store.clear()
        self.rows.clear()
        self.refresh()

    def on_top(self, action, _):
        v = not action.get_state().get_boolean()
        action.set_state(GLib.Variant("b", v))
        self.settings["on_top"] = v
        self.set_keep_above(v)
        save_settings(self.settings)

    def on_about(self, *_):
        dlg = Gtk.AboutDialog(transient_for=self, modal=True, program_name=APP_NAME, version=__version__,
                              comments="See which apps use your memory, grouped the way Windows Task Manager "
                                       "groups them.",
                              website=WEBSITE, license_type=Gtk.License.MIT_X11, authors=["Puneet Singh"],
                              logo_icon_name=APP_ID)
        dlg.run()
        dlg.destroy()

    def on_state(self, widget, event):
        self.settings["maximized"] = bool(event.new_window_state & Gdk.WindowState.MAXIMIZED)

    def on_close(self, *_):
        self._closing = True
        if not self.settings["maximized"]:
            w, h = self.get_size()
            self.settings["width"], self.settings["height"] = w, h
        save_settings(self.settings)
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = None
        return False


class App(Gtk.Application):
    def __init__(self):
        # RAM_MONITOR_NON_UNIQUE=1 lets a second copy run beside an open window (used by the tests)
        flags = Gio.ApplicationFlags.NON_UNIQUE if os.environ.get("RAM_MONITOR_NON_UNIQUE") \
            else Gio.ApplicationFlags.FLAGS_NONE
        super().__init__(application_id=APP_ID, flags=flags)
        self.window = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.window.close() if self.window else self.quit())
        self.add_action(quit_action)

    def do_activate(self):
        if self.window is None:
            self.window = MainWindow(self)
        self.window.present()


def main():
    GLib.set_prgname("ram-monitor")
    GLib.set_application_name(APP_NAME)
    theme = Gtk.IconTheme.get_default()
    Gtk.Window.set_default_icon_name(APP_ID if theme and theme.has_icon(APP_ID) else "utilities-system-monitor")
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    return App().run([])
