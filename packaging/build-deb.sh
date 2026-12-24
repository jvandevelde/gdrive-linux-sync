#!/bin/sh
# Build dist/gdrivesync_<version>_all.deb with plain dpkg-deb (no build tools
# needed). The package uses Ubuntu's own Python libraries (python3-googleapi,
# …), so it installs with: sudo apt install ./dist/gdrivesync_<version>_all.deb
#
# Desktop integration stays per user, as with pipx: gdrivesync install-desktop
set -eu

repo=$(cd "$(dirname "$0")/.." && pwd)
version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$repo/src/gdrivesync/__init__.py")
[ -n "$version" ] || { echo "can't find __version__" >&2; exit 1; }
out="$repo/dist"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
pkg="$stage/gdrivesync"

# --- the Python package ------------------------------------------------------
site="$pkg/usr/lib/python3/dist-packages"
mkdir -p "$site"
cp -r "$repo/src/gdrivesync" "$site/"
find "$site" -name __pycache__ -type d -prune -exec rm -rf {} +
find "$site" -name '*.py[co]' -delete

# --- command -----------------------------------------------------------------
mkdir -p "$pkg/usr/bin"
cat > "$pkg/usr/bin/gdrivesync" <<'EOF'
#!/usr/bin/python3
import sys

from gdrivesync.cli import main

sys.exit(main())
EOF
chmod 755 "$pkg/usr/bin/gdrivesync"

# --- systemd user service (same unit, system-wide path for the command) ------
mkdir -p "$pkg/usr/lib/systemd/user"
sed -e 's|%h/.local/bin/gdrivesync|/usr/bin/gdrivesync|' \
    -e 's|^# User service. Install to ~/.config/systemd/user/ and run:|# User service (installed by the gdrivesync package). Enable it with:|' \
    "$repo/packaging/systemd/gdrivesync.service" > "$pkg/usr/lib/systemd/user/gdrivesync.service"

# --- docs --------------------------------------------------------------------
doc="$pkg/usr/share/doc/gdrivesync"
mkdir -p "$doc"
cp "$repo/README.md" "$repo/docs/DESIGN.md" "$doc/"

# --- metadata ----------------------------------------------------------------
mkdir -p "$pkg/DEBIAN"
size=$(du -sk "$pkg/usr" | cut -f1)
cat > "$pkg/DEBIAN/control" <<EOF
Package: gdrivesync
Version: $version
Architecture: all
Maintainer: Jules V <julesvandevelde@gmail.com>
Installed-Size: $size
Section: net
Priority: optional
Homepage: https://github.com/jvandevelde/gdrive-linux-sync
Depends: python3 (>= 3.10), python3-googleapi (>= 2.100), python3-google-auth-oauthlib,
 python3-google-auth, python3-httplib2, python3-watchdog (>= 4), python3-jeepney,
 python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1
Recommends: python3-nautilus, gir1.2-gtk-3.0, gir1.2-ayatanaappindicator3-0.1
Description: Dropbox-style Google Drive sync for Ubuntu
 Two-way sync of one or more folder pairs with Google Drive as a systemd user
 service, with Files (Nautilus) status emblems and context menu, a top-bar
 status icon and a settings window. Uses your own Google OAuth client.
 .
 After installing: gdrivesync login, gdrivesync pair add …, then
 systemctl --user enable --now gdrivesync and gdrivesync install-desktop.
EOF

cat > "$pkg/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = configure ] && command -v py3compile >/dev/null 2>&1; then
    py3compile -p gdrivesync /usr/lib/python3/dist-packages/gdrivesync || true
fi
EOF
cat > "$pkg/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
if command -v py3clean >/dev/null 2>&1; then
    py3clean -p gdrivesync /usr/lib/python3/dist-packages/gdrivesync || true
else
    find /usr/lib/python3/dist-packages/gdrivesync -name __pycache__ -type d \
        -prune -exec rm -rf {} + 2>/dev/null || true
fi
EOF
chmod 755 "$pkg/DEBIAN/postinst" "$pkg/DEBIAN/prerm"

# Plain permissions whatever the umask, so the package installs cleanly.
find "$pkg/usr" -type d -exec chmod 755 {} +
find "$pkg/usr" -type f ! -path "$pkg/usr/bin/*" -exec chmod 644 {} +

mkdir -p "$out"
deb="$out/gdrivesync_${version}_all.deb"
dpkg-deb --root-owner-group -Zxz --build "$pkg" "$deb" >/dev/null
echo "$deb"
