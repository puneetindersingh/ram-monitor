# RAM Monitor for Linux

**A Windows-style Task Manager for Linux that shows RAM usage per app.** Chrome, Firefox, VS Code and every other app get one row with one honest memory total, and you can expand the row to see the processes inside. Tested on Linux Mint 22 and Ubuntu 24.04; it needs only Python and GTK 3, so Debian, Fedora and Arch should work too.

![RAM Monitor for Linux showing memory per app, with Google Chrome expanded into tabs, extensions and GPU process](docs/screenshot.png)

Coming from Windows, the first thing you miss on Linux is Task Manager. Linux Mint's System Monitor and tools like htop list every process on its own line, so Chrome with a few tabs open turns into thirty `chrome` rows. Add those rows up and the total is wrong too, because each row counts the memory Chrome's processes share all over again. RAM Monitor groups processes by app the way Windows does and adds them up correctly.

## Features

- **RAM usage per application.** One row per app with the total for all its processes: Chrome, Firefox, Electron apps, Flatpak apps, systemd services. Expand a row to see each process, labelled by job: tab, extension, GPU, network service, crash reporter.
- **Real memory figures.** Memory is shown as PSS (proportional set size). Memory shared between processes is split between them instead of counted in full for each, so app totals add up.
- **Apps, Background processes and System processes,** the same three sections as Windows Task Manager. An app is anything with a window on the taskbar.
- **Find out what is using your RAM.** A bar splits physical memory into programs, shared memory, kernel, compressed swap (zram), cache and free memory, so "RAM is full" and "RAM is full of cache" look different.
- **Memory pressure.** Shows how often programs had to wait for memory in the last 10 seconds. At 0% your system is fine even if the "in use" figure looks high.
- **End task,** with a check that the process is still the one you selected, and a warning before you end a part of the desktop.
- CPU and disk columns with Task Manager style shading, column totals, a memory history graph, search, and separate rows for each browser profile or headless browser.
- **Terminal view** for servers and scripts: `ram-monitor --list` or `ram-monitor --json`.

It reads `/proc` directly and needs nothing beyond Python and GTK 3.

## Install

### Linux Mint, Ubuntu, Debian: .deb package

Download `ram-monitor_<version>_all.deb` from the [latest release](https://github.com/puneetindersingh/ram-monitor/releases/latest) and double-click it, or from a terminal:

```sh
wget https://github.com/puneetindersingh/ram-monitor/releases/download/v1.0.1/ram-monitor_1.0.1_all.deb
sudo apt install ./ram-monitor_1.0.1_all.deb
```

apt installs the GTK packages it needs. RAM Monitor then appears in the app menu.

### Any distribution: from source

Install Python 3.8+ with GTK 3 and cairo bindings:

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

This installs for your user into `~/.local` and adds a menu entry. For all users: `sudo PREFIX=/usr/local ./install.sh`. To remove: `./install.sh --uninstall`. To try it without installing: `python3 -m ram_monitor`.

## Open it with Ctrl+Shift+Esc, like on Windows

Linux Mint does not bind Ctrl+Shift+Esc out of the box, so add it once:

- **Linux Mint (Cinnamon):** System Settings, Keyboard, Shortcuts, Custom Shortcuts, Add custom shortcut. Command `ram-monitor`, then set the keys to Ctrl+Shift+Esc.
- **Ubuntu (GNOME):** Settings, Keyboard, View and Customize Shortcuts, Custom Shortcuts, then the same command and keys.

If RAM Monitor is already open, the shortcut brings its window to the front.

## Keyboard and mouse

| Key | Action |
| --- | --- |
| Type anything | Search by name, PID or command |
| Down or Enter in the search box | Jump to the first result |
| Right, Left | Expand or collapse the selected row |
| Delete | End the selected app or process |
| F5 or Ctrl+R | Refresh now |
| Ctrl+Q | Quit |

Right-click a row for End task, Open file location, Copy command line and Copy PID. The menu sets the update speed (1, 2 or 5 seconds, or paused), switches to one row per process, and keeps the window on top.

**End task** first asks the app to close (SIGTERM), and anything still running three seconds later is stopped (SIGKILL), as on Windows. Before each signal it checks the PID still belongs to the same process, so an old row cannot hit a different program that reused the number. Processes owned by another user ask for your password through `pkexec`.

## Terminal view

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

`--json` prints the same tree as JSON, and `--flat` gives one row per process.

## Questions

### Is there a Task Manager like Windows for Linux Mint?

Linux Mint ships System Monitor, which lists processes one by one. RAM Monitor is the closer match to Windows Task Manager: apps grouped into one row each, Apps and Background processes sections, End task, and Ctrl+Shift+Esc if you set the shortcut above.

### How do I see RAM usage per application on Linux?

Open RAM Monitor and sort by Memory (the default). Each row is one app with every one of its processes added up. From a terminal, `ram-monitor --list` prints the same list. Tools like `ps`, `top` and htop show per-process RSS, which counts shared libraries and shared memory in every process, so their numbers do not add up per app.

### Why does Chrome use so much memory on Linux?

Chrome runs each site, extension and helper in its own process. Some of that memory is real use, and some is memory those processes share. Tools that add up RSS count the shared part once per process and overstate Chrome. RAM Monitor uses PSS, so the Chrome row is a fair total, and expanding it shows which tabs and extensions use the most. Chrome does not tell other programs which tab a process belongs to; for tab names, use Chrome's own task manager (Shift+Esc inside Chrome).

### Why is my RAM almost full when nothing is open?

Linux keeps recently used files in memory as cache, and gives it back as soon as a program needs it. Look at "Available" in RAM Monitor, at the green Cache part of the memory bar, and at Pressure. If pressure is 0%, the memory is doing its job.

### How is this different from htop or GNOME System Monitor?

Both list every process separately, so an app like Chrome is spread over dozens of rows, and htop's memory columns are per-process resident memory (RSS). RAM Monitor groups processes into apps, shows PSS so totals are fair, explains where the rest of RAM went (cache, kernel, zram), and puts End task one key away. htop is still the better tool over SSH; `ram-monitor --list` covers the quick "what is using my memory" question there.

## How it groups processes

1. **Desktop launch scopes.** GNOME, KDE Plasma and Cinnamon start each app in its own systemd scope, such as `app-com.google.Chrome-1234.scope`. RAM Monitor matches the scope to the app's `.desktop` file for its name and icon. Other programs that run inside the scope, like a helper an app started, keep their own row.
2. **Flatpak sandboxes** (`app-flatpak-<id>-<n>.scope`) are always one app.
3. **systemd services** are one row per unit, named by the unit's `Description=`.
4. **Programs installed together.** A helper in the same folder as the main binary joins it, such as Chrome's `chrome_crashpad_handler` next to `chrome`.
5. **Scripts** are named by what they run: `python3 report.py`, `node my-server (index.js)`.
6. Everything else by executable name.

## Reading the numbers

- **Memory (PSS):** private memory plus a fair share of anything shared. Compare apps by this number.
- **Private:** memory only this process uses; ending it frees at least this much. Shown in the tooltip.
- **Resident (RSS):** everything mapped into RAM including shared libraries. Adding RSS across processes double counts.
- App totals do not add up to "in use". The rest is the kernel, drivers, GPU memory and shared memory no single process owns, and the memory bar shows those parts.
- A `~` before a figure means it is estimated from RSS: the process belongs to another user, so its shared memory cannot be split without root. Disk figures for those processes are blank for the same reason.

Reading exact PSS makes the kernel walk the page tables, about 0.3 s for every process on a busy desktop. RAM Monitor re-reads it only for processes whose memory changed, so a refresh costs 12 to 20 ms of CPU with about 220 processes running.

## Limits

- **Wayland:** apps cannot see other apps' windows, so the Apps section is decided from desktop launch scopes and Flatpaks. Everything else works the same.
- No per-tab names for browsers (see the Chrome question above).
- No network column: per-process network use needs root or packet capture.

## Development

```sh
python3 -m unittest discover -s tests -t .                                   # core tests
RAM_MONITOR_GUI_TESTS=1 xvfb-run -a python3 -m unittest tests.test_gui       # window tests, virtual display
ruff check .
sh packaging/build-deb.sh                                                    # builds dist/ram-monitor_<version>_all.deb
```

Run the window tests on a virtual display (`xvfb-run`), not your desktop. The parts that read `/proc` and group processes (`procfs.py`, `apps.py`, `grouping.py`) contain no GTK and are tested against fake `/proc` trees.

![RAM Monitor for Linux in a dark theme](docs/screenshot-dark.png)

## Credits

The layout follows Windows Task Manager. The memory breakdown and pressure ideas come from Mission Center, htop and smem, and grouping by systemd scope from Resources. No code was copied from any of them.

## License

MIT. See [LICENSE](LICENSE).
