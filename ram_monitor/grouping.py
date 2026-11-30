"""Turn a flat process list into the Apps / Background / System tree."""
import os
import re
from dataclasses import dataclass, field

from . import apps

APPS, BACKGROUND, SYSTEM = 0, 1, 2
SECTION_NAMES = ("Apps", "Background processes", "System processes")
_GENERIC_RE = re.compile(r"^/usr/lib(64)?/[^/]*-linux-gnu(/|$)|/libexec(/|$)|^/(usr/)?lib/systemd(/|$)")


@dataclass
class Node:
    key: tuple
    kind: str  # "section", "app", "instance", "process"
    name: str
    icon: str = ""
    procs: list = field(default_factory=list)
    children: list = field(default_factory=list)
    section: int = BACKGROUND
    detail: str = ""  # one line for the tooltip: unit, profile or path
    window_title: str = ""
    pseudo: bool = False  # not a real process (kernel row); cannot be ended
    pid: int = 0  # set on process rows
    mem: int = 0
    uss: int = 0
    rss: int = 0
    swap: int = 0
    cpu: float = 0.0
    disk: float = -1.0
    count: int = 0
    exact: bool = True

    def finish(self):
        """Fill the totals from procs (process and app rows) or children (sections)."""
        if self.pseudo:
            return self
        src = self.procs
        self.count = len(src)
        self.mem = sum(p.pss for p in src)
        self.uss = sum(p.uss for p in src)
        self.rss = sum(p.rss for p in src)
        self.swap = sum(p.swap for p in src)
        self.cpu = sum(p.cpu for p in src)
        known = [p.disk for p in src if p.disk >= 0]
        self.disk = sum(known) if known else -1.0
        self.exact = all(p.exact for p in src)
        return self


def _is_generic_dir(d):
    return d in apps.GENERIC_DIRS or bool(_GENERIC_RE.search(d))


class Identities:
    """Process -> (group key, name, icon, detail, source) for one snapshot."""

    def __init__(self, procs, desktop):
        self.desktop = desktop
        self.by_pid = {p.pid: p for p in procs}
        self.ident = {}
        for p in procs:
            key, name, icon = apps.base_identity(p, desktop)
            self.ident[p.pid] = [key, name, icon, "", "exe"]
        self._join_app_folders(procs)
        self._apply_cgroups(procs)

    def _join_app_folders(self, procs):
        """Helpers shipped next to the main binary (chrome_crashpad_handler beside chrome) join it."""
        by_dir = {}
        for p in procs:
            if p.exe:
                d = os.path.dirname(p.exe)
                if not _is_generic_dir(d):
                    by_dir.setdefault(d, []).append(p)
        for members in by_dir.values():
            keys = {self.ident[p.pid][0] for p in members}
            if len(keys) < 2:
                continue
            counts = {}
            for p in members:
                k = self.ident[p.pid][0]
                counts[k] = counts.get(k, 0) + 1
            pids = {p.pid for p in members}
            # the main binary has the most processes; on a tie, the one that started the others
            primary = max(keys, key=lambda k: (counts[k], sum(1 for p in members if self.ident[p.pid][0] == k
                                                              and p.ppid not in pids)))
            template = next(self.ident[p.pid] for p in members if self.ident[p.pid][0] == primary)
            for p in members:
                self.ident[p.pid] = list(template)

    def _apply_cgroups(self, procs):
        units = {}
        for p in procs:
            if p.unit:
                units.setdefault(p.unit, []).append(p)
        for unit, members in units.items():
            kind, value, leader = apps.parse_unit(unit)
            if kind == "flatpak":
                entry = self.desktop.lookup_id(value)
                name = entry.name if entry else value.rsplit(".", 1)[-1]
                icon = (entry.icon if entry else "") or value
                for p in members:
                    self.ident[p.pid] = ["flatpak:" + value, name, icon, "Flatpak: " + value, "flatpak"]
            elif kind == "app":
                entry = next((e for e in (self.desktop.lookup_id(c) for c in value) if e), None)
                if not entry:
                    continue
                member_pids = {p.pid for p in members}
                lead = leader if leader in member_pids else min(member_pids)
                lead_key = self.ident[lead][0]
                for ident in self.ident.values():
                    if ident[0] == lead_key:
                        ident[1] = entry.name
                        ident[2] = entry.icon or ident[2]
                        ident[4] = "desktop"
                        ident[3] = ident[3] or ("App: " + entry.id)
            elif kind == "service":
                stem = unit[:-8] if unit.endswith(".service") else unit
                desc = apps.service_description(unit)
                name = desc if desc and len(desc) <= 60 else stem
                for p in members:
                    self.ident[p.pid] = ["unit:" + unit, name, "", "Service: " + unit, "service"]

    def key(self, p):
        return self.ident[p.pid][0]


def _roots(procs, same_group):
    """Map root pid -> member list, a root being the topmost ancestor inside the group."""
    by_pid = {p.pid: p for p in procs}
    roots = {}
    for p in procs:
        r = p
        seen = set()
        while r.ppid in by_pid and r.ppid not in seen and same_group(by_pid[r.ppid]):
            seen.add(r.pid)
            r = by_pid[r.ppid]
        roots.setdefault(r.pid, []).append(p)
    return roots, by_pid


def _leaf(p, group_key, ids, multi, window_titles):
    role = apps.process_role(p) if multi else None
    if role is None and multi and apps.is_multiprocess_main(p):
        role = "Main process"
    label = role or apps.short_command(p)
    own_key, own_name = ids.ident[p.pid][0], ids.ident[p.pid][1]
    if own_key != group_key[0] and role:
        label = f"{own_name}: {role}"
    title = window_titles.get(p.pid, "") if window_titles else ""
    n = Node(key=group_key + (p.pid, p.start), kind="process", name=label, procs=[p], pid=p.pid,
             detail=apps.short_path(p.exe) if p.exe else "", window_title=title)
    return n.finish()


def _instance_label(root, multi):
    if multi:
        bits = []
        if apps.is_headless(root):
            bits.append("headless")
        prof = apps.browser_profile(root)
        bits.append(prof or "default profile")
        return "Instance: " + ", ".join(bits)
    return "Instance: " + apps.short_command(root, 70)


def build_tree(procs, desktop, my_uid, window_pids=None, window_classes=None, window_titles=None,
               grouped=True, meminfo=None):
    """Return a list of top-level Nodes.

    grouped=True: section nodes (Apps, Background, System) holding app nodes.
    grouped=False: one process node per process, no sections.
    window_pids None means "window info unknown" (Wayland, no Wnck, CLI); desktop
    app scopes and Flatpaks then count as Apps.
    """
    ids = Identities(procs, desktop)
    if not grouped:
        out = []
        for p in procs:
            key, name = ids.ident[p.pid][0], ids.ident[p.pid][1]
            role = apps.process_role(p)
            n = Node(key=("p", p.pid, p.start), kind="process", name=f"{name}: {role}" if role else name,
                     icon=ids.ident[p.pid][2], procs=[p], pid=p.pid,
                     detail=apps.short_command(p, 200), window_title=(window_titles or {}).get(p.pid, ""))
            out.append(n.finish())
        return out

    groups = {}
    for p in procs:
        groups.setdefault(ids.key(p), []).append(p)

    classes = {c.lower() for c in (window_classes or ())}
    sections = {s: Node(key=("section", s), kind="section", name=SECTION_NAMES[s], section=s) for s in range(3)}
    for key, members in groups.items():
        first = ids.ident[members[0].pid]
        name, icon, detail, source = first[1], first[2], first[3], first[4]
        node = Node(key=(key,), kind="app", name=name, icon=icon, procs=members, detail=detail)
        multi = any(apps.process_role(p) is not None for p in members)

        def same(q, k=key):
            return ids.key(q) == k
        roots, by_pid = _roots(members, same)
        if multi and len(roots) > 1:
            real = [r for r in roots if apps.is_multiprocess_main(by_pid[r])]
            if real:
                main = max(real, key=lambda r: len(roots[r]))
                for r in [r for r in roots if r not in real]:
                    roots[main].extend(roots.pop(r))
        big_roots = [r for r, lst in roots.items() if len(lst) > 1]
        if len(roots) > 1 and len(big_roots) >= 2:
            for r, lst in roots.items():
                inst = Node(key=node.key + ("i", r, by_pid[r].start), kind="instance",
                            name=_instance_label(by_pid[r], multi), procs=lst,
                            window_title=(window_titles or {}).get(r, ""))
                inst.children = [_leaf(p, node.key, ids, multi, window_titles) for p in lst]
                node.children.append(inst.finish())
        elif len(members) > 1:
            node.children = [_leaf(p, node.key, ids, multi, window_titles) for p in members]
        node.finish()
        if len(members) == 1:
            node.pid = members[0].pid
            if not node.detail:
                node.detail = apps.short_command(members[0], 200)

        # section
        pids = {p.pid for p in members}
        if all(p.uid != my_uid for p in members):
            node.section = SYSTEM
        elif window_pids is not None:
            has_window = bool(pids & window_pids)
            if not has_window and source in ("flatpak", "desktop") and classes:
                tail = key.split(":", 1)[-1].lower()
                has_window = tail in classes or tail.rsplit(".", 1)[-1] in classes or name.lower() in classes
            node.section = APPS if has_window else BACKGROUND
        else:
            node.section = APPS if source in ("flatpak", "desktop") else BACKGROUND
        sections[node.section].children.append(node)

    if meminfo:
        kernel = sum(meminfo.get(k, 0) for k in ("SUnreclaim", "KernelStack", "PageTables", "SecPageTables"))
        if kernel:
            k = Node(key=("kernel",), kind="app", name="Linux kernel", pseudo=True, section=SYSTEM,
                     detail="Unreclaimable slab, kernel stacks and page tables (from /proc/meminfo)")
            k.mem = k.rss = kernel
            k.cpu, k.disk, k.count = 0.0, -1.0, 0
            sections[SYSTEM].children.append(k)

    out = []
    for s in range(3):
        sec = sections[s]
        if not sec.children:
            continue
        sec.procs = [p for c in sec.children for p in c.procs]
        sec.finish()
        sec.count = len(sec.children)
        sec.mem = sum(c.mem for c in sec.children)
        out.append(sec)
    return out


def sort_tree(nodes, attr="mem"):
    """Biggest first at every level, except sections, which keep Apps, Background, System order."""
    if not all(n.kind == "section" for n in nodes):
        nodes.sort(key=lambda n: getattr(n, attr), reverse=True)
    for n in nodes:
        sort_tree(n.children, attr)
    return nodes


def all_pids(node):
    return [(p.pid, p.start) for p in node.procs]
