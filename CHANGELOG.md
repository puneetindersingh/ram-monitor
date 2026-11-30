# Changelog

## 1.0.0 (2026-11-30)

First release.

- One row per app, grouped by desktop launch scope, Flatpak sandbox, systemd service, shared install folder and interpreter script.
- Apps, Background processes and System processes sections, decided by taskbar windows (X11) or launch scopes (Wayland).
- Memory as PSS, with private, resident and swapped memory in the tooltip.
- Physical memory breakdown bar, memory pressure (PSI), memory history graph.
- Browser and Electron process roles, separate browser instances and profiles.
- Search, End task with PID reuse protection, Open file location, Copy command line, Copy PID.
- Update speed, grouped or flat view, always on top; settings saved between runs.
- Terminal view: `--list`, `--json`, `--flat`.
