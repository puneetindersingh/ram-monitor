#!/bin/sh
# Install RAM Monitor for the current user:   ./install.sh
# Install for everyone:                        sudo PREFIX=/usr/local ./install.sh
# Remove it again:                             ./install.sh --uninstall   (same PREFIX as the install)
set -e

PREFIX=${PREFIX:-$HOME/.local}
APP_ID=io.github.puneetindersingh.RamMonitor
HERE=$(cd "$(dirname "$0")" && pwd)
SHARE="$PREFIX/share"

if [ "$1" = "--uninstall" ]; then
    rm -rf "$SHARE/ram-monitor"
    rm -f "$PREFIX/bin/ram-monitor" "$SHARE/applications/$APP_ID.desktop" \
          "$SHARE/icons/hicolor/scalable/apps/$APP_ID.svg"
    echo "RAM Monitor removed from $PREFIX"
    exit 0
fi

if ! python3 -c "import gi; gi.require_version('Gtk', '3.0'); from gi.repository import Gtk; gi.require_foreign('cairo')" 2>/dev/null; then
    echo "RAM Monitor needs Python 3 with GTK 3 and cairo bindings (PyGObject). Install them first:"
    echo "  Debian, Ubuntu, Mint:  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-wnck-3.0"
    echo "  Fedora:                sudo dnf install python3-gobject python3-cairo gtk3 libwnck3"
    echo "  Arch:                  sudo pacman -S python-gobject python-cairo gtk3 libwnck3"
    exit 1
fi
if ! python3 -c "import gi; gi.require_version('Wnck', '3.0')" 2>/dev/null; then
    echo "Note: libwnck 3 is not installed. Everything works, but on X11 the Apps section is decided"
    echo "from app launch scopes instead of open windows. Package: gir1.2-wnck-3.0 / libwnck3."
fi

mkdir -p "$PREFIX/bin" "$SHARE/ram-monitor" "$SHARE/applications" "$SHARE/icons/hicolor/scalable/apps"
rm -rf "$SHARE/ram-monitor/ram_monitor"
cp -r "$HERE/ram_monitor" "$SHARE/ram-monitor/ram_monitor"
find "$SHARE/ram-monitor" -name __pycache__ -type d -prune -exec rm -rf {} +
cp "$HERE/bin/ram-monitor" "$PREFIX/bin/ram-monitor"
chmod 755 "$PREFIX/bin/ram-monitor"
sed "s|^Exec=.*|Exec=$PREFIX/bin/ram-monitor|" "$HERE/data/$APP_ID.desktop" > "$SHARE/applications/$APP_ID.desktop"
cp "$HERE/data/$APP_ID.svg" "$SHARE/icons/hicolor/scalable/apps/$APP_ID.svg"
# plain permissions even when the source sits on a filesystem without them (exFAT, NTFS)
find "$SHARE/ram-monitor" -type d -exec chmod 755 {} +
find "$SHARE/ram-monitor" -type f -exec chmod 644 {} +
chmod 644 "$SHARE/applications/$APP_ID.desktop" "$SHARE/icons/hicolor/scalable/apps/$APP_ID.svg"
# refresh caches only where they already exist; creating new ones in a user folder can go stale later
if [ -f "$SHARE/applications/mimeinfo.cache" ] && command -v update-desktop-database >/dev/null; then
    update-desktop-database -q "$SHARE/applications" || true
fi
if [ -f "$SHARE/icons/hicolor/icon-theme.cache" ] && command -v gtk-update-icon-cache >/dev/null; then
    gtk-update-icon-cache -q -t "$SHARE/icons/hicolor" || true
fi

echo "RAM Monitor installed to $PREFIX"
echo "Open it from the app menu, or run: ram-monitor   (terminal view: ram-monitor --list)"
