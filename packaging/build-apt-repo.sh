#!/bin/bash
# Build a signed apt repository (static files, for GitHub Pages) from .debs:
#
#   APT_SIGNING_KEY=<armored private key> build-apt-repo.sh DEBS_DIR SITE_DIR BASE_URL
#
# Everything sits next to one index (a "flat" repository), as there's one package
# for all releases and architectures. Needs apt-utils and gnupg.
set -euo pipefail

debs=$(realpath "$1") site=$2 url=${3%/}
: "${APT_SIGNING_KEY:?is not set}"

# A keyring of its own, so the user's isn't touched.
GNUPGHOME=$(mktemp -d)
export GNUPGHOME
trap 'gpgconf --kill gpg-agent 2>/dev/null || true; rm -rf "$GNUPGHOME"' EXIT
gpg --batch --quiet --import <<<"$APT_SIGNING_KEY"
key=$(gpg --batch --list-secret-keys --with-colons | awk -F: '$1 == "fpr" { print $10; exit }')
[ -n "$key" ] || { echo "APT_SIGNING_KEY holds no private key" >&2; exit 1; }

mkdir -p "$site"
site=$(realpath "$site")
[ -z "$(ls -A "$site")" ] || { echo "$site isn't empty" >&2; exit 1; }
mkdir "$site/pool"
cp "$debs"/*.deb "$site/pool/"
cd "$site"

apt-ftparchive packages pool > Packages
gzip -9nk Packages
# Pages caches each file for some minutes. Fetching the index by its hash keeps apt
# from combining a new Release with an old Packages. apt asks for the strongest hash.
mkdir -p by-hash/SHA256 by-hash/SHA512
for f in Packages Packages.gz; do
    cp "$f" "by-hash/SHA256/$(sha256sum "$f" | cut -d' ' -f1)"
    cp "$f" "by-hash/SHA512/$(sha512sum "$f" | cut -d' ' -f1)"
done
release=$(mktemp)
apt-ftparchive \
    -o APT::FTPArchive::Release::Origin=gdrivesync \
    -o APT::FTPArchive::Release::Label=gdrivesync \
    -o APT::FTPArchive::Release::Suite=stable \
    -o APT::FTPArchive::Release::Acquire-By-Hash=yes \
    release . > "$release"
install -m 644 "$release" Release
rm "$release"
gpg --batch --yes --local-user "$key" --clearsign --output InRelease Release
gpg --batch --yes --local-user "$key" --armor --detach-sign --output Release.gpg Release

# What users download to add the repository.
gpg --batch --export "$key" > gdrivesync.gpg
cat > gdrivesync.sources <<EOF
Types: deb
URIs: $url/
Suites: ./
Signed-By: /etc/apt/keyrings/gdrivesync.gpg
EOF
cat > index.html <<EOF
<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>gdrivesync apt repository</title>
<body style="font-family: sans-serif; max-width: 50em; margin: 2em auto; padding: 0 1em">
<h1>gdrivesync apt repository</h1>
<p>For Ubuntu or Pop!_OS 24.04 or later. To add it, install gdrivesync and get its updates with apt:</p>
<pre style="overflow-x: auto">sudo wget -O /etc/apt/keyrings/gdrivesync.gpg $url/gdrivesync.gpg
sudo wget -O /etc/apt/sources.list.d/gdrivesync.sources $url/gdrivesync.sources
sudo apt update
sudo apt install gdrivesync</pre>
<p>Signing key fingerprint: <code>$key</code></p>
<p><a href="https://github.com/jvandevelde/gdrive-linux-sync">Project and documentation</a></p>
</html>
EOF
echo "Repository with $(ls pool | wc -l) version(s), signed by $key, in $site"
