#!/usr/bin/env python3
"""Would a rebuild fix known vulnerabilities in the libraries bundled in a .deb?

    security-check.py RELEASED.deb REBUILT.deb

Audits both with pip-audit (install it for the Python that runs this) and prints
key=value lines, in $GITHUB_OUTPUT format, for .github/workflows/security.yml:

    publish    "true" if the rebuild fixes something, so it's worth releasing
    notes      what it fixes, for the release notes
    remaining  what is still vulnerable after a rebuild; empty if nothing is
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

Vulns = dict[tuple[str, str], str]  # (library, vulnerability id) -> description line


def audit(deb: str) -> tuple[dict[str, str], Vulns]:
    """The bundled libraries' versions, and their known vulnerabilities."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["dpkg-deb", "-x", deb, tmp], check=True, stdout=subprocess.DEVNULL)
        vendor = Path(tmp, "usr/lib/gdrivesync/vendor")
        bundled = len(list(vendor.glob("*.dist-info")))
        run = subprocess.run(
            [sys.executable, "-m", "pip_audit", "--path", str(vendor), "--format", "json",
             "--progress-spinner", "off"],
            capture_output=True, text=True,
        )
    # Exit status 1 means "found some" as well as "went wrong"; only the former has a report.
    try:
        deps = json.loads(run.stdout)["dependencies"]
    except (ValueError, KeyError):
        sys.exit(f"pip-audit failed on {deb}:\n{run.stderr}")
    skipped = [d["name"] for d in deps if "skip_reason" in d]
    if skipped or not bundled or len(deps) != bundled:  # never mistake "not checked" for "safe"
        sys.exit(f"{deb}: {bundled} libraries bundled, {len(deps)} audited, skipped: {skipped}")
    vulns: Vulns = {}
    for d in deps:
        for v in d["vulns"]:
            cve = next((a for a in v["aliases"] if a.startswith("CVE-")), v["id"])
            fixed_in = ", ".join(v["fix_versions"]) or "no version yet"
            vulns[d["name"], v["id"]] = f"{d['name']} {d['version']}: {cve} (fixed in {fixed_in})"
    return {d["name"]: d["version"] for d in deps}, vulns


def main() -> None:
    released, rebuilt = sys.argv[1:]
    _, before = audit(released)
    versions, after = audit(rebuilt)
    fixed = [
        f"- {line}, now {versions.get(key[0], 'removed')}"
        for key, line in sorted(before.items()) if key not in after
    ]
    remaining = [f"- {line}" for _, line in sorted(after.items())]
    print(f"publish={'true' if fixed else 'false'}")
    notes = ["## Security fixes in bundled libraries", *fixed] if fixed else []
    for name, lines in (("notes", notes), ("remaining", remaining)):
        print("\n".join([f"{name}<<END_OF_{name}", *lines, f"END_OF_{name}"]))


if __name__ == "__main__":
    main()
