#!/bin/sh
# Build dist/gdrivesync_<version>_all.deb with plain dpkg-deb.
# Install with: sudo apt install ./dist/gdrivesync_<version>_all.deb
#
# The Python libraries from pyproject.toml (Google's API client, watchdog, …)
# are bundled in /usr/lib/gdrivesync/vendor rather than taken from Ubuntu,
# whose copies are too old on 24.04 (python3-googleapi 1.7, watchdog 3). Only
# pure-Python wheels are bundled, so the package stays Architecture: all.
# Rebuild to pick up security fixes in them; BUNDLED.txt lists the versions.
#
# Needs pip to download the wheels (sudo apt install python3-pip), or set PIP
# to another one, e.g. PIP=".venv/bin/pip".
#
# Set VERSION to override the version from the source (CI uses next-version.sh).
#
# Desktop integration stays per user, as with pipx: gdrivesync install-desktop
set -eu

repo=$(cd "$(dirname "$0")/.." && pwd)
version=${VERSION:-$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$repo/src/gdrivesync/__init__.py")}
[ -n "$version" ] || { echo "can't find __version__" >&2; exit 1; }
out="$repo/dist"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
pkg="$stage/gdrivesync"

pip=${PIP:-python3 -m pip}
$pip --version >/dev/null 2>&1 || {
    echo "needs pip to bundle the Python libraries: sudo apt install python3-pip" \
         "(or set PIP=/path/to/pip)" >&2
    exit 1
}

# --- the Python package and its libraries -------------------------------------
# Kept out of dist-packages so the bundled libraries never shadow Ubuntu's for
# other programs; only /usr/bin/gdrivesync puts them on sys.path.
lib="$pkg/usr/lib/gdrivesync"
mkdir -p "$lib"
cp -r "$repo/src/gdrivesync" "$lib/"
sed -i "s/^__version__ = .*/__version__ = \"$version\"/" "$lib/gdrivesync/__init__.py"

# Read the requirements from pyproject.toml so there is one list to maintain.
reqs=$(python3 - "$repo/pyproject.toml" <<'EOF'
import re, sys
text = open(sys.argv[1]).read()
block = re.search(r"^dependencies = \[(.*?)^\]", text, re.S | re.M).group(1)
print("\n".join(re.findall(r'"([^"]+)"', block)))
EOF
)
# Pure-Python wheels for the oldest Python we support, from PyPI. watchdog only
# publishes Linux-tagged wheels, but its Linux code is plain Python (inotify via
# ctypes) — hence the manylinux tag; abi "none" still rules out compiled code.
# shellcheck disable=SC2086
echo "$reqs" | xargs $pip install --quiet --disable-pip-version-check \
    --no-compile --target "$lib/vendor" --only-binary=:all: \
    --platform any --platform manylinux2014_x86_64 \
    --implementation py --abi none --python-version 3.10
rm -rf "$lib/vendor/bin"
find "$lib" -name __pycache__ -type d -prune -exec rm -rf {} +
find "$lib" -name '*.py[co]' -delete
# Use Ubuntu's root certificates (kept up to date by ca-certificates) instead of
# the snapshot certifi ships, as Ubuntu's own python3-certifi does.
ln -sf /etc/ssl/certs/ca-certificates.crt "$lib/vendor/certifi/cacert.pem"
# Anything compiled would make Architecture: all a lie.
if find "$lib/vendor" -name '*.so' | grep -q .; then
    echo "a bundled library isn't pure Python:" >&2
    find "$lib/vendor" -name '*.so' >&2
    exit 1
fi

# --- command -----------------------------------------------------------------
mkdir -p "$pkg/usr/bin"
cat > "$pkg/usr/bin/gdrivesync" <<'EOF'
#!/usr/bin/python3 -s
import sys

# The app and its bundled libraries come first, ahead of Ubuntu's older copies.
sys.path[:0] = ["/usr/lib/gdrivesync", "/usr/lib/gdrivesync/vendor"]

from gdrivesync.cli import main  # noqa: E402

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
mkdir -p "$doc/docs"      # same layout as the repo, so the README's links work
cp "$repo/README.md" "$doc/"
cp -r "$repo"/docs/*.md "$repo/docs/screenshots" "$doc/docs/"
# Which libraries (and versions) are inside; their licences are in each
# /usr/lib/gdrivesync/vendor/*.dist-info.
{
    echo "Python libraries bundled in /usr/lib/gdrivesync/vendor (licences in"
    echo "each *.dist-info directory there):"
    echo
    for meta in "$lib"/vendor/*.dist-info/METADATA; do
        name=$(sed -n 's/^Name: //p' "$meta" | head -1)
        ver=$(sed -n 's/^Version: //p' "$meta" | head -1)
        lic=$(sed -n 's/^License-Expression: //p; s/^License: //p' "$meta" | head -1 | cut -c1-40)
        printf '%-28s %-12s %s\n' "$name" "$ver" "$lic"
    done
} > "$doc/BUNDLED.txt"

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
Depends: python3 (>= 3.10), ca-certificates, python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1
Recommends: python3-nautilus | cosmic-files, gir1.2-gtk-3.0, gir1.2-ayatanaappindicator3-0.1
Description: Dropbox-style Google Drive sync for Ubuntu and Pop!_OS
 Two-way sync of one or more folder pairs with Google Drive as a systemd user
 service, with Files (Nautilus) status emblems and context menu, COSMIC Files
 right-click actions, a top-bar status icon and a settings window. Uses your own Google OAuth client.
 .
 After installing: gdrivesync login, gdrivesync pair add …, then
 systemctl --user enable --now gdrivesync and gdrivesync install-desktop.
EOF

# Byte-compile for the installed python3 (without it Python still runs, just
# compiles in memory on each start).
cat > "$pkg/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
    python3 -m compileall -q /usr/lib/gdrivesync >/dev/null 2>&1 || true
fi
EOF
cat > "$pkg/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
find /usr/lib/gdrivesync -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
EOF

chmod 755 "$pkg/DEBIAN/postinst" "$pkg/DEBIAN/prerm"

# Plain permissions whatever the umask, so the package installs cleanly.
find "$pkg/usr" -type d -exec chmod 755 {} +
find "$pkg/usr" -type f ! -path "$pkg/usr/bin/*" -exec chmod 644 {} +

mkdir -p "$out"
deb="$out/gdrivesync_${version}_all.deb"
dpkg-deb --root-owner-group -Zxz --build "$pkg" "$deb" >/dev/null
echo "$deb"
