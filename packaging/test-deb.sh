#!/bin/sh
# Install a built .deb, run the test suite against the installed copy, remove it.
# Installs packages as root, so use a throwaway container (CI does this):
#   docker run --rm -v "$PWD:/repo:ro" ubuntu:24.04 \
#       /repo/packaging/test-deb.sh /repo/dist/gdrivesync_<version>_all.deb
set -eu

deb=$1
repo=$(cd "$(dirname "$0")/.." && pwd)
export DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1

apt-get update -qq
# The package first, on its own, so a missing dependency isn't hidden by the
# test tools' dependencies.
apt-get install -y -qq --no-install-recommends "$deb" >/dev/null
version=$(dpkg-deb -f "$deb" Version)
gdrivesync --version | grep -F "$version"

apt-get install -y -qq --no-install-recommends python3-pytest xvfb xauth dbus \
    libglib2.0-bin gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 >/dev/null
log=$(mktemp)
cd "$repo"
status=0
/usr/bin/python3 -s -m pytest -rs -p no:cacheprovider \
    -o pythonpath="/usr/lib/gdrivesync /usr/lib/gdrivesync/vendor" >"$log" 2>&1 || status=$?
cat "$log"
[ "$status" = 0 ] || exit "$status"
if grep -q '^SKIPPED' "$log"; then echo "tests were skipped" >&2; exit 1; fi

apt-get remove -y -qq gdrivesync >/dev/null
[ ! -e /usr/lib/gdrivesync ] || { echo "files left in /usr/lib/gdrivesync" >&2; exit 1; }
echo "OK: $(basename "$deb") installs, passes the tests and removes cleanly"
