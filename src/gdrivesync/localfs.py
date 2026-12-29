"""Local filesystem helpers: ignore rules, scanning, trashing."""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import stat
import subprocess
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from gdrivesync import config


class IgnoreRules:
    """gitignore-ish: a pattern without '/' matches any path component;
    a pattern with '/' matches the path relative to the sync root (or a prefix of it)."""

    def __init__(self, patterns: Iterable[str]):
        self.component: list[str] = []
        self.anchored: list[str] = []
        for raw in patterns:
            p = raw.strip()
            if not p or p.startswith("#"):
                continue
            p = p.strip("/") if "/" in p.rstrip("/") else p.rstrip("/")
            (self.anchored if "/" in p else self.component).append(p)
        # One compiled regex per kind (the scan checks every entry).
        self._component = _compile(self.component)
        self._anchored = _compile(self.anchored)

    @classmethod
    def load(cls) -> "IgnoreRules":
        patterns = list(config.BUILTIN_IGNORES)
        if config.IGNORE_FILE.exists():
            patterns += config.IGNORE_FILE.read_text().splitlines()
        return cls(patterns)

    def ignored(self, rel: str) -> bool:
        parts = rel.split("/")
        if any(self._component(part) for part in parts):
            return True
        return any(self._anchored("/".join(parts[:i])) for i in range(1, len(parts) + 1))

    def ignored_entry(self, rel: str, name: str) -> bool:
        """Like ignored(rel), for a scan that has already checked rel's parent
        folder: only the last component and the full path can newly match."""
        return bool(self._component(name) or self._anchored(rel))


def _compile(patterns: list[str]):
    if not patterns:
        return lambda _s: None
    return re.compile("|".join(fnmatch.translate(p) for p in patterns)).match


def scan(
    root: Path,
    rules: IgnoreRules,
    dirs: Iterable[str] | None = None,
    descend: Callable[[str], bool] | None = None,
    unreadable: dict[str, OSError] | None = None,
) -> dict[str, os.stat_result]:
    """Every non-ignored regular file and directory under root, keyed by relative
    path. Symlinks and special files are skipped.

    With ``dirs`` (relative folders, "" = root), only the entries directly inside
    those folders, going deeper only into subfolders for which ``descend(rel)``
    is true (e.g. new folders, whose contents are all new).

    What can't be read is left out, and added to ``unreadable`` with the reason:
    being absent from the result doesn't mean it's gone."""
    out: dict[str, os.stat_result] = {}

    def skip(rel: str, e: OSError) -> None:
        if unreadable is not None:
            unreadable[rel] = e

    def walk(path: str, prefix: str) -> None:
        try:
            entries = list(os.scandir(path))
        except (FileNotFoundError, NotADirectoryError):
            return
        except OSError as e:
            skip(prefix.rstrip("/"), e)
            return
        for e in entries:
            rel = prefix + e.name
            if rules.ignored_entry(rel, e.name):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError as e:
                skip(rel, e)
                continue
            if stat.S_ISDIR(st.st_mode):
                out[rel] = st
                if dirs is None or (descend is not None and descend(rel)):
                    walk(e.path, rel + "/")
            elif stat.S_ISREG(st.st_mode):
                out[rel] = st

    if dirs is None:
        walk(str(root), "")
    else:
        for d in dirs:
            walk(os.path.join(root, d) if d else str(root), d + "/" if d else "")
    return out


def is_gone(path: str | os.PathLike) -> bool:
    """Is there certainly nothing at path? False if that can't be determined
    (e.g. no permission to look inside its folder)."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    return False


def folder_identity(root: Path) -> str:
    """Tells a sync folder apart from another one at the same path, such as the
    empty mount point left behind when its disk isn't mounted. (Not the device
    number: that can change on every boot.)"""
    return f"{os.stat(root).st_ino}:{int(os.path.ismount(root))}"


def is_dir_stat(st: os.stat_result) -> bool:
    return stat.S_ISDIR(st.st_mode)


def trash_local(path: Path) -> None:
    """Move to the desktop trash (recoverable). Falls back to a private trash dir."""
    try:
        subprocess.run(["gio", "trash", str(path)], check=True, capture_output=True)
        return
    except (FileNotFoundError, subprocess.CalledProcessError):
        pass
    dest = config.DATA_DIR / "trash" / time.strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / path.name
    n = 2
    while target.exists():
        target = dest / f"{path.name}.{n}"
        n += 1
    shutil.move(str(path), target)
