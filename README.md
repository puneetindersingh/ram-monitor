# RAM Monitor

See which apps are using your memory on Linux, grouped the way Windows Task Manager groups them.

![RAM Monitor with Google Chrome expanded into its processes](docs/screenshot.png)

Most Linux task managers list every process on its own line. Open Chrome with a few tabs and you get thirty `chrome` rows, and if you add them up the total is wrong, because each row counts the memory Chrome's processes share with each other again and again. RAM Monitor puts each app on one row with an honest total, and you can expand the row to see what is inside.

## What it does

- **One row per app.** Chrome, Firefox, VS Code, Flatpak apps and systemd services each show as one line with the total for all their processes. Expand a row to see the processes, labelled by job: tab, extension, GPU, network service, crash reporter.
- **Honest memory figures.** The Memory column is PSS (proportional set size): memory shared between processes is split between them instead of being counted in full for each one, so app totals add up.
- **Apps, Background processes, System processes**, like Windows. An app is anything with a window on the taskbar. System processes belong to other users (root, services).
- **Where your RAM went.** A bar splits physical memory into programs, shared memory, kernel, compressed swap (zram), cache and free. If memory looks full but most of it is cache, you can see that at a glance.
- **Memory pressure.** Shows how often programs had to wait for memory in the last 10 seconds. 0% means you are fine, even when the "in use" number looks high.
- CPU and disk columns with Task Manager style shading, totals in the column headers, a memory history graph, search, and End task.
- Separate browser profiles and headless browsers (from scrapers or test tools) show as separate instances under the browser.
- A terminal view: `ram-monitor --list`, or `--json` for scripts.

It reads `/proc` directly and has no dependencies beyond Python and GTK 3, which most desktop distributions already ship.

## Install

You need Python 3.8 or newer with the GTK 3 and cairo bindings (PyGObject). Linux Mint ships them already, since its own tools use them. Elsewhere:

| Distribution | Command |
| --- | --- |
| Debian, Ubuntu, Mint | `sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-wnck-3.0` |
| Fedora | `sudo dnf install python3-gobject python3-cairo gtk3 libwnck3` |
| Arch | `sudo pacman -S python-gobject python-cairo gtk3 libwnck3` |

Then:

```sh
git clone https://github.com/puneetindersingh/ram-monitor.git
cd ram-monitor
./install.sh
```

This installs for your user only, into `~/.local`, and adds RAM Monitor to the app menu. For all users: `sudo PREFIX=/usr/local ./install.sh`. To remove it: `./install.sh --uninstall` (with the same `PREFIX`).

To try it without installing, run `python3 -m ram_monitor` from the folder.

## Using it

| Key | Action |
| --- | --- |
| Type anything | Search by name, PID or command |
| Down or Enter in the search box | Jump to the first result |
| Right, Left | Expand or collapse the selected row |
| Delete | End the selected app or process |
| F5 or Ctrl+R | Refresh now |
| Ctrl+Q | Quit |

Right-click a row for End task, Open file location, Copy command line and Copy PID. The menu sets the update speed (1, 2 or 5 seconds, or paused), switches between grouped and one-row-per-process views, and keeps the window on top.

**End task** asks first, then sends the processes a normal request to close (SIGTERM). Anything still running three seconds later is stopped (SIGKILL), which is what Windows does. Before every signal it checks that the PID still belongs to the same process, so a row that is a few seconds old cannot hit a different program that reused the number. Ending a desktop component such as `cinnamon`, `Xorg` or `pipewire` gets an extra warning. Processes owned by another user need your password (through `pkexec`).

### Terminal

```text
$ ram-monitor --list --top 3
Memory in use: 13.09 GB of 30.51 GB (43%), available 17.42 GB, swap 0 MB of 15.26 GB
211 processes. Memory is PSS: shared pages are split between the processes sharing them.

NAME                                           PROCS     MEMORY    CPU
Apps (2)
Google Chrome                                     25    3.03 GB     0%
Emote                                              5   109.7 MB     0%
...
```

`ram-monitor --json` prints the same tree as JSON, and `--flat` gives one row per process.

## How it decides what belongs together

1. **Desktop launch scopes.** Current desktops such as GNOME, KDE Plasma and Cinnamon start each app in its own systemd scope, such as `app-com.google.Chrome-1234.scope`. RAM Monitor matches the scope to the app's `.desktop` file for its name and icon. Other programs that happen to run inside the scope, like a helper an app started, keep their own row.
2. **Flatpak sandboxes** (`app-flatpak-<id>-<n>.scope`) are always one app, whatever runs inside.
3. **systemd services** are one row per unit, named by the unit's `Description=`.
4. **Programs shipped together.** A helper installed in the same folder as the main binary joins it (Chrome's `chrome_crashpad_handler` beside `chrome`).
5. **Interpreters** are named by what they run: `python3 report.py`, `node my-server (index.js)`.
6. Otherwise, by executable.

## Reading the numbers

- **Memory (PSS)**: the process's private memory plus its fair share of anything shared. This is the number to compare.
- **Private**: memory only this process uses. Ending it frees at least this much. Shown in the tooltip.
- **Resident (RSS)**: everything mapped in RAM including shared libraries. Adding RSS across processes double counts, which is why other tools show inflated totals.
- The app totals do not add up to "in use". The difference is the kernel, drivers, GPU memory and shared memory that no single process owns. The bar at the top shows those parts.
- A `~` before a figure means it is estimated from RSS: the process belongs to another user, so its shared memory could not be split without root. Disk figures for those processes are blank for the same reason.

Exact PSS is costly to read (the kernel walks the page tables, about 0.3 s for a full pass on a busy desktop), so RAM Monitor re-reads it only for processes whose memory changed. A refresh then costs 12 to 20 ms of CPU with about 220 processes running.

## Limits

- **Wayland:** the window list is not available to other apps, so the Apps section falls back to desktop launch scopes and Flatpaks. Everything else works the same.
- Chrome does not tell other programs which tab a renderer process belongs to. For per-tab memory, use Chrome's own task manager (Shift+Esc).
- Per-process network use needs root or packet capture, so there is no network column.

## Development

```sh
python3 -m unittest discover -s tests -t .                      # core tests
RAM_MONITOR_GUI_TESTS=1 xvfb-run -a python3 -m unittest tests.test_gui   # window tests on a virtual display
ruff check .
```

The window tests open a real window, so run them on a virtual display (`xvfb-run`), not your desktop. The code is split so the parts that read `/proc` and group processes (`procfs.py`, `apps.py`, `grouping.py`) have no GTK in them and are tested with fake `/proc` trees.

![Dark theme](docs/screenshot-dark.png)

## Credits

The layout follows Windows Task Manager. The memory breakdown and pressure ideas come from Mission Center, htop and smem, and grouping by systemd scope from Resources. No code was copied from any of them.

## License

MIT. See [LICENSE](LICENSE).
