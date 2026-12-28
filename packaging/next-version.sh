#!/bin/sh
# Print the version for the next release: the newest v* tag on origin with its
# minor version bumped (v0.2.0 → 0.3.0), or __version__ from the source if that
# is higher, e.g. after setting it to 1.0.0 by hand.
set -eu

repo=$(cd "$(dirname "$0")/.." && pwd)
source=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$repo/src/gdrivesync/__init__.py")
[ -n "$source" ] || { echo "can't find __version__" >&2; exit 1; }
tags=$(git -C "$repo" ls-remote --tags --refs origin 'v*')
bumped=$(echo "$tags" | sed -n 's|.*refs/tags/v\([0-9][0-9.]*\)$|\1|p' | sort -V | tail -1 |
    awk -F. 'NF >= 2 { print $1 "." $2 + 1 ".0" }')
printf '%s\n' "$source" "$bumped" | sort -V | tail -1
