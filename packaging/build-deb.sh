#!/bin/sh
# Build dist/ram-monitor_<version>_all.deb for Debian, Ubuntu, Linux Mint and friends.
# Needs only dpkg-deb and gzip. Usage: sh packaging/build-deb.sh
set -e

HERE=$(cd "$(dirname "$0")/.." && pwd)
APP_ID=io.github.puneetindersingh.RamMonitor
VERSION=$(cd "$HERE" && python3 -c "import ram_monitor; print(ram_monitor.__version__)")
STAGE=$(mktemp -d)
ROOT="$STAGE/ram-monitor_${VERSION}_all"
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$ROOT/DEBIAN" "$ROOT/usr/bin" "$ROOT/usr/share/ram-monitor" "$ROOT/usr/share/applications" \
         "$ROOT/usr/share/icons/hicolor/scalable/apps" "$ROOT/usr/share/doc/ram-monitor" "$ROOT/usr/share/man/man1"

cp -r "$HERE/ram_monitor" "$ROOT/usr/share/ram-monitor/"
find "$ROOT/usr/share/ram-monitor" -name __pycache__ -type d -prune -exec rm -rf {} +
cp "$HERE/bin/ram-monitor" "$ROOT/usr/bin/ram-monitor"
cp "$HERE/data/$APP_ID.desktop" "$ROOT/usr/share/applications/"
cp "$HERE/data/$APP_ID.svg" "$ROOT/usr/share/icons/hicolor/scalable/apps/"

cat > "$ROOT/usr/share/doc/ram-monitor/copyright" <<EOF
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: ram-monitor
Source: https://github.com/puneetindersingh/ram-monitor

Files: *
Copyright: 2026 Puneet Singh
License: MIT
$(sed -n '5,$p' "$HERE/LICENSE" | sed 's/^$/./; s/^/ /')
EOF

DATE=$(date -R)
printf 'ram-monitor (%s) stable; urgency=medium\n\n  * Release %s. See CHANGELOG.md in the source for details.\n\n -- Puneet Singh <puneetindersingh@gmail.com>  %s\n' \
    "$VERSION" "$VERSION" "$DATE" | gzip -9n > "$ROOT/usr/share/doc/ram-monitor/changelog.gz"

gzip -9n > "$ROOT/usr/share/man/man1/ram-monitor.1.gz" <<EOF
.TH RAM-MONITOR 1 "" "ram-monitor $VERSION" "User Commands"
.SH NAME
ram-monitor \- see which apps use your memory, grouped like Windows Task Manager
.SH SYNOPSIS
.B ram-monitor
[\fB\-\-list\fR | \fB\-\-json\fR] [\fB\-\-flat\fR] [\fB\-\-top\fR \fIN\fR] [\fB\-\-version\fR]
.SH DESCRIPTION
Without options, opens the RAM Monitor window: one row per app with its memory (PSS), CPU and disk use,
split into Apps, Background processes and System processes.
.SH OPTIONS
.TP
.B \-\-list
Print the grouped list in the terminal and exit.
.TP
.B \-\-json
Print the grouped list as JSON and exit.
.TP
.B \-\-flat
With \-\-list or \-\-json: one row per process instead of per app.
.TP
.BI \-\-top " N"
With \-\-list: rows per section (default 15).
.TP
.B \-\-version
Print the version and exit.
.SH SEE ALSO
https://github.com/puneetindersingh/ram-monitor
EOF

# plain permissions, whatever filesystem the source lives on
find "$ROOT" -type d -exec chmod 755 {} +
find "$ROOT" -type f -exec chmod 644 {} +
chmod 755 "$ROOT/usr/bin/ram-monitor"

SIZE=$(du -sk --exclude=DEBIAN "$ROOT" | cut -f1)
cat > "$ROOT/DEBIAN/control" <<EOF
Package: ram-monitor
Version: $VERSION
Architecture: all
Maintainer: Puneet Singh <puneetindersingh@gmail.com>
Installed-Size: $SIZE
Depends: python3 (>= 3.8), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0
Recommends: gir1.2-wnck-3.0
Section: utils
Priority: optional
Homepage: https://github.com/puneetindersingh/ram-monitor
Description: memory per app, grouped like Windows Task Manager
 RAM Monitor shows which apps use your memory. Each app is one row with
 an honest total (PSS, shared memory split fairly), and expands to its
 processes, such as browser tabs, extensions and the GPU process.
 .
 It also shows where physical memory went (programs, cache, kernel,
 compressed swap), memory pressure, CPU and disk use, and has search and
 End task. A terminal view is available with --list and --json.
EOF
chmod 644 "$ROOT/DEBIAN/control"
(cd "$ROOT" && find usr -type f -exec md5sum {} + | sort -k 2 > DEBIAN/md5sums)
chmod 644 "$ROOT/DEBIAN/md5sums"

# byte-compile on install and remove the cache on removal, as Debian's python packages do,
# so dpkg never leaves untracked __pycache__ folders behind
cat > "$ROOT/DEBIAN/postinst" <<'EOS'
#!/bin/sh
set -e
if [ "$1" = "configure" ] && command -v python3 >/dev/null; then
    python3 -m compileall -q /usr/share/ram-monitor >/dev/null 2>&1 || true
fi
EOS
cat > "$ROOT/DEBIAN/prerm" <<'EOS'
#!/bin/sh
set -e
find /usr/share/ram-monitor -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
EOS
chmod 755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/prerm"

mkdir -p "$HERE/dist"
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$HERE/dist/ram-monitor_${VERSION}_all.deb" >/dev/null
echo "$HERE/dist/ram-monitor_${VERSION}_all.deb"
