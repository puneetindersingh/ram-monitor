"""Terminal output: ram-monitor --list / --json."""
import json
import os
import time

from . import apps, fmt, grouping, procfs


def snapshot(grouped=True, wait=1.0):
    sampler = procfs.Sampler()
    sampler.sample()
    time.sleep(wait)  # CPU and disk are rates, so take two samples
    procs = sampler.sample()
    meminfo = procfs.read_meminfo()
    tree = grouping.build_tree(procs, apps.DesktopIndex(), os.getuid(), grouped=grouped, meminfo=meminfo)
    return grouping.sort_tree(tree), meminfo, procs


def node_dict(n, depth=0, max_depth=3):
    d = {"name": n.name, "kind": n.kind, "processes": n.count, "memory_pss": n.mem, "memory_private": n.uss,
         "memory_rss": n.rss, "swap": n.swap, "cpu_percent": round(n.cpu, 2),
         "disk_bytes_per_s": None if n.disk < 0 else round(n.disk), "exact": n.exact}
    if n.pid:
        d["pid"] = n.pid
    if n.detail:
        d["detail"] = n.detail
    if n.children and depth < max_depth:
        d["children"] = [node_dict(c, depth + 1, max_depth) for c in n.children]
    return d


def summary(meminfo):
    total = meminfo.get("MemTotal", 0)
    avail = meminfo.get("MemAvailable", 0)
    return {"total": total, "in_use": total - avail, "available": avail,
            "cache": meminfo.get("Cached", 0) + meminfo.get("Buffers", 0) + meminfo.get("SReclaimable", 0),
            "swap_total": meminfo.get("SwapTotal", 0),
            "swap_used": meminfo.get("SwapTotal", 0) - meminfo.get("SwapFree", 0)}


def run(as_json=False, top=15, flat=False, out=print):
    tree, meminfo, procs = snapshot(grouped=not flat)
    s = summary(meminfo)
    if as_json:
        out(json.dumps({"memory": s, "items": [node_dict(n) for n in tree]}, indent=2))
        return 0
    pct = 100 * s["in_use"] / s["total"] if s["total"] else 0
    out(f"Memory in use: {fmt.size(s['in_use'])} of {fmt.size(s['total'])} ({pct:.0f}%), "
        f"available {fmt.size(s['available'])}, swap {fmt.size(s['swap_used'])} of {fmt.size(s['swap_total'])}")
    out(f"{len(procs)} processes. Memory is PSS: shared pages are split between the processes sharing them.")
    width = 46
    rows = tree if flat else [c for sec in tree for c in [sec] + sec.children[:top]]
    out("")
    out(f"{'NAME':{width}} {'PROCS':>5} {'MEMORY':>10} {'CPU':>6}")
    for n in rows[:top] if flat else rows:
        if n.kind == "section":
            out(f"\n{n.name} ({n.count})")
            continue
        name = n.name if len(n.name) <= width else n.name[:width - 1] + "…"
        procs_txt = str(n.count) if not n.pseudo else ""
        flag = "" if n.exact else " ~"
        out(f"{name:{width}} {procs_txt:>5} {fmt.size(n.mem):>10} {fmt.percent(n.cpu):>6}{flag}")
    if any(not n.exact for sec in tree for n in ([sec] + sec.children)):
        out("\n~ estimated from RSS (process owned by another user, shared memory not split)")
    return 0
