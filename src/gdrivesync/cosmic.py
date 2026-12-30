"""COSMIC Files integration: right-click actions and sidebar favourites.

COSMIC Files has no extensions (so no emblems), but it reads its settings live
from one RON file per key in ~/.config/cosmic/com.system76.CosmicFiles/v1/:

* ``context_actions`` — commands added to the right-click menu;
* ``favorites`` — the sidebar.

Both are lists that may hold the user's own entries, so they are edited as text:
only our entries are added or removed, and everything else stays as it was.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import tempfile
from pathlib import Path

CONFIG_SUBDIR = "cosmic/com.system76.CosmicFiles/v1"
ACTIONS, FAVORITES = "context_actions", "favorites"
# What COSMIC Files shows until the `favorites` file exists (its Config::default).
DEFAULT_FAVORITES = ["Home", "Documents", "Downloads", "Music", "Pictures", "Videos"]
# (menu label, `gdrivesync file-action` name, which selections it's offered for)
MENU = [
    ("Open in Google Drive", "open", "Any"),
    ("Copy Google Drive Link", "copy-link", "Any"),
    ("Remove Local Copy (Keep on Drive)…", "remove-local", "Folders"),
]


class RonError(ValueError):
    """The file isn't a plain RON list, so it's left alone."""


# Comments, strings and raw strings: the places where brackets and commas don't count.
_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"', re.S)
_RAW = re.compile(r'r(#*)"(.*?)"\1', re.S)
_ESCAPE = re.compile(r"\\(?:u\{([0-9a-fA-F]{1,6})\}|x([0-9a-fA-F]{2})|(.))", re.S)
_PAIRS = {")": "(", "]": "[", "}": "{"}


def _scan(text: str):
    """Yield (kind, start, end, string value) for each token that matters."""
    i = 0
    while i < len(text):
        c = text[i]
        word_before = i > 0 and (text[i - 1].isalnum() or text[i - 1] == "_")
        if text.startswith(("//", "/*"), i):
            m, kind = _COMMENT.match(text, i), "comment"
        elif c == '"':
            m, kind = _STRING.match(text, i), "string"
        elif c == "r" and not word_before and re.match(r'r#*"', text[i:]):
            m, kind = _RAW.match(text, i), "raw"
        else:
            yield ("space" if c.isspace() else "char"), i, i + 1, None
            i += 1
            continue
        if m is None:
            raise RonError(f"unfinished {kind}")
        value = {"comment": None, "string": m[1] if kind == "string" else None,
                 "raw": m[2] if kind == "raw" else None}[kind]
        if kind == "string":
            value = _ESCAPE.sub(_unescape, value)
        yield ("comment" if kind == "comment" else "string"), i, m.end(), value
        i = m.end()


def _unescape(m: re.Match) -> str:
    if m[1] or m[2]:
        return chr(int(m[1] or m[2], 16))
    return {"n": "\n", "t": "\t", "r": "\r", "0": "\0"}.get(m[3], m[3])


def split_list(text: str) -> list[str]:
    """The entries of a RON list, each exactly as written (with its comments)."""
    stack: list[str] = []
    entries, start, content, closed = [], 0, False, False
    for kind, a, b, _value in _scan(text):
        if kind in ("space", "comment"):
            continue
        c = text[a:b] if kind == "char" else ""
        if closed or (not stack and c != "["):
            raise RonError("not a list")
        if c and c in "([{":
            if stack:
                content = True
            else:
                start = b
            stack.append(c)
        elif c in _PAIRS:
            if stack.pop() != _PAIRS[c]:
                raise RonError("brackets don't match")
            if not stack:
                tail = text[start:a].strip()
                if content:
                    entries.append(tail)
                elif tail and entries:  # a comment after the last comma
                    entries[-1] = f"{tail}\n{entries[-1]}"
                elif tail:
                    raise RonError("only comments")
                closed = True
        elif c == "," and len(stack) == 1:
            if not content:
                raise RonError("stray comma")
            entries.append(text[start:a].strip())
            start, content = b, False
        else:
            content = True
    if not closed:
        raise RonError("unfinished list")
    return entries


def _strings(entry: str) -> list[str]:
    return [v for kind, _a, _b, v in _scan(entry) if kind == "string"]


def _code(entry: str) -> str:
    """The entry without comments, strings or spaces: `Path()`, `Home`, …"""
    return "".join(entry[a:b] for kind, a, b, _v in _scan(entry) if kind == "char")


def _quote(s: str) -> str:
    out = json.dumps(s, ensure_ascii=False)
    return re.sub(r"\\u([0-9a-f]{4})", r"\\u{\1}", out).replace("\\b", "\\u{8}").replace(
        "\\f", "\\u{c}")


def _join(entries: list[str]) -> str:
    # The comma goes on a line of its own after an entry ending in a // comment.
    def line(e):
        last = [k for k, *_ in _scan(e) if k != "space"][-1:]
        return f"    {e}\n    ," if last == ["comment"] else f"    {e},"
    return "[\n" + "".join(line(e) + "\n" for e in entries) + "]"


# ---------------------------------------------------------------- files


def installed() -> bool:
    return shutil.which("cosmic-files") is not None


def config_path(key: str) -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / CONFIG_SUBDIR / key


def _system_default(key: str) -> Path | None:
    """The distribution's default, which counts until the user has a file."""
    dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    found = (Path(d) / CONFIG_SUBDIR / key for d in dirs if d)
    return next((p for p in found if p.is_file()), None)


def _load(key: str) -> list[str]:
    path = config_path(key)
    source = path if path.is_file() else _system_default(key)
    if source is None:
        return list(DEFAULT_FAVORITES) if key == FAVORITES else []
    return split_list(source.read_text(encoding="utf-8"))


def _save(key: str, entries: list[str]) -> None:
    path = config_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path = path.resolve()  # keep a symlink (dotfiles) a symlink
    # Replaced in one step: COSMIC Files reloads the file as soon as it changes.
    fd, tmp = tempfile.mkstemp(prefix=".gdrivesync-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(_join(entries))
        os.chmod(tmp, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


# ---------------------------------------------------------------- our entries


def _is_our_action(entry: str) -> bool:
    for s in _strings(entry):
        try:
            words = shlex.split(s)
        except ValueError:
            continue
        if len(words) > 1 and "gdrivesync" in words[0] and words[1] == "file-action":
            return True
    return False


def _favorite_path(entry: str) -> str | None:
    """The folder of a `Path("…")` or `Named(path: "…", name: "…")` favourite."""
    code, strings = _code(entry), _strings(entry)
    if code == "Path()" and strings:
        return strings[0]
    if code.startswith("Named("):
        m = re.search(r"\bpath\s*:\s*", entry)
        rest = _strings(entry[m.end():]) if m else []
        return rest[0] if rest else None
    return None


def _action_entry(cli: str, label: str, action: str, selection: str) -> str:
    # %F: one run for the whole selection. COSMIC expands % only in the arguments,
    # so one in the program's own path stays as it is.
    step = f"{shlex.quote(cli)} file-action {action} %F"
    return (f"(\n        name: {_quote(label)},\n        confirm: false,\n"
            f"        selection: {selection},\n        steps: [{_quote(step)}],\n    )")


def actions_installed() -> bool:
    path = config_path(ACTIONS)
    try:
        return path.is_file() and any(map(_is_our_action, _load(ACTIONS)))
    except (OSError, ValueError):
        return False


def install_actions(cli: str) -> None:
    """Add our right-click actions, or bring them up to date."""
    kept = [e for e in _load(ACTIONS) if not _is_our_action(e)]
    _save(ACTIONS, kept + [_action_entry(cli, *item) for item in MENU])


def remove_actions() -> bool:
    if not config_path(ACTIONS).is_file():
        return False
    entries = _load(ACTIONS)
    kept = [e for e in entries if not _is_our_action(e)]
    if kept == entries:
        return False
    if kept or _system_default(ACTIONS):
        _save(ACTIONS, kept)
    else:
        config_path(ACTIONS).unlink()
    return True


def add_favorites(folders: list[Path]) -> list[Path]:
    """Add folders to the sidebar; returns those that weren't there yet."""
    entries = _load(FAVORITES)
    known = {_favorite_path(e) for e in entries}
    added = [f for f in folders if str(f) not in known]
    if added:
        # Not `Named(…)`: older versions of COSMIC Files can't read it, and would
        # drop the whole list.
        _save(FAVORITES, entries + [f"Path({_quote(str(f))})" for f in added])
    return added


def remove_favorites(folders: list[Path]) -> bool:
    if not config_path(FAVORITES).is_file():
        return False
    ours = {str(f) for f in folders}
    entries = _load(FAVORITES)
    kept = [e for e in entries if _favorite_path(e) not in ours]
    if kept == entries:
        return False
    _save(FAVORITES, kept)
    return True
