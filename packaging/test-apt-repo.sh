#!/bin/bash
# Serve a repository made by build-apt-repo.sh (with a throwaway key) and use it with
# the real apt: install, upgrade, and refuse a tampered index. Installs packages as
# root, so use a throwaway container (CI does this):
#   docker run --rm -v "$PWD:/repo:ro" ubuntu:24.04 \
#       /repo/packaging/test-apt-repo.sh /repo/dist/gdrivesync_<version>_all.deb
set -euo pipefail

deb=$(realpath "$1")
here=$(cd "$(dirname "$0")" && pwd)
url=http://127.0.0.1:8123
export DEBIAN_FRONTEND=noninteractive
fail() { echo "FAILED: $*" >&2; exit 1; }

apt-get update -qq
apt-get install -y -qq --no-install-recommends apt-utils gnupg python3 wget >/dev/null
work=$(mktemp -d)
chmod 755 "$work"  # apt downloads as its own user
cd "$work"
mkdir debs www

export GNUPGHOME=$work/gnupg
mkdir -m 700 "$GNUPGHOME"
gpg --batch --quiet --passphrase '' --quick-generate-key 'test key' rsa3072 sign never
APT_SIGNING_KEY=$(gpg --batch --armor --export-secret-keys 'test key')
export APT_SIGNING_KEY

publish() { rm -rf www/* site; "$here/build-apt-repo.sh" debs site "$url"; cp -r site/* www/; }
installed() { dpkg-query -W -f '${Version}' gdrivesync; }

# An older version of the same package, to upgrade from.
dpkg-deb -R "$deb" old
sed -i 's/^Version: .*/Version: 0.0.1/' old/DEBIAN/control
dpkg-deb --root-owner-group -Zgzip -b old debs/gdrivesync_0.0.1_all.deb >/dev/null
publish
python3 -m http.server 8123 --bind 127.0.0.1 --directory www >http.log 2>&1 &
trap 'kill %1' EXIT
for _ in $(seq 50); do wget -q -O /dev/null "$url/" && break; sleep 0.1; done

# As in docs/installation.md.
wget -q -O /etc/apt/keyrings/gdrivesync.gpg "$url/gdrivesync.gpg"
wget -q -O /etc/apt/sources.list.d/gdrivesync.sources "$url/gdrivesync.sources"
update() { apt-get update -qq -o APT::Update::Error-Mode=any 2>&1; }
out=$(update) && [ -z "$out" ] || fail "apt update: $out"
grep -q 'by-hash.* 200 ' http.log || fail "index not fetched by hash: $(cat http.log)"
apt-get install -y -qq --no-install-recommends gdrivesync >/dev/null
[ "$(installed)" = 0.0.1 ] || fail "installed $(installed)"

cp "$deb" debs/
publish
out=$(update) || fail "apt update: $out"
apt-get install -y -qq --no-install-recommends --only-upgrade gdrivesync >/dev/null
[ "$(installed)" = "$(dpkg-deb -f "$deb" Version)" ] || fail "upgraded to $(installed)"
apt-get install -y -qq --allow-downgrades gdrivesync=0.0.1 >/dev/null
[ "$(installed)" = 0.0.1 ] || fail "downgraded to $(installed)"

sed -i 's/^Origin: .*/Origin: evil/' www/InRelease
if out=$(update); then fail "accepted a tampered index"; fi
grep -qiE 'signature|BADSIG' <<<"$out" || fail "refused for another reason: $out"
echo "OK: installs, upgrades and downgrades with apt; a tampered index is refused"
