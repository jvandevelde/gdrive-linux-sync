#!/bin/sh
# Print "true" if anything that matters to users of the package changed since the
# newest release, else "false". Comparing with the release, not the previous push,
# means a change whose release failed still counts the next time.
#
# These don't count; anything not listed does. (The docs are in the package too, but
# aren't worth an update by themselves: they go along with the next release.)
set -eu

cd "$(dirname "$0")/.."
tag=$(git ls-remote --tags --refs origin 'v*' | sed -n 's|.*refs/tags/\(v[0-9][0-9.]*\)$|\1|p' |
    sort -V | tail -1)
[ -n "$tag" ] || { echo true; exit; }
git fetch -q --depth 1 origin "refs/tags/$tag:refs/tags/$tag"
changed=$(git diff --name-only --no-renames "$tag" HEAD -- . \
    ':!docs' ':!tests' ':!*.md' ':!.github' ':!.gitignore' \
    ':!packaging/needs-release.sh' ':!packaging/next-version.sh' ':!packaging/security-check.py' \
    ':!packaging/test-*.sh' ':!packaging/build-apt-repo.sh' ':!packaging/tray-icons.py')
if [ -n "$changed" ]; then
    printf 'Changed since %s:\n%s\n' "$tag" "$changed" >&2
    echo true
else
    echo "Nothing to release since $tag" >&2
    echo false
fi
