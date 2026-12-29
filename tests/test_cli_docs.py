"""docs/cli.md must list exactly the commands and options that cli.py defines."""

import argparse
import re
from pathlib import Path

from gdrivesync.cli import build_parser

DOC = Path(__file__).resolve().parent.parent / "docs" / "cli.md"


def _commands(parser, prefix=""):
    """{command: its argparse actions}, with subcommands as "pair add"."""
    actions = [a for a in parser._actions if not isinstance(a, argparse._HelpAction)]
    subs = [a for a in actions if isinstance(a, argparse._SubParsersAction)]
    if not subs:
        return {prefix.strip(): actions}
    out = {}
    for sub in subs:
        for name, p in sub.choices.items():
            out.update(_commands(p, f"{prefix}{name} "))
    return out


def _documented():
    """{command: [(first cell, whole row), …]} from the tables in each ### section."""
    out = {}
    for section in re.split(r"^### ", DOC.read_text(encoding="utf-8"), flags=re.M)[1:]:
        section = re.split(r"^## ", section, flags=re.M)[0]
        name = re.match(r"`(.+?)`", section).group(1)
        rows = re.findall(r"^\| `.*$", section, flags=re.M)
        out[name] = [(re.split(r"(?<!\\)\|", row)[1], row) for row in rows]
    return out


def _words(text):
    return set(re.findall(r"[\w-]+", text))


def test_every_command_is_documented():
    assert set(_documented()) == set(_commands(build_parser()))


def test_every_option_is_documented():
    docs = _documented()
    for cmd, actions in _commands(build_parser()).items():
        expected = set()
        for a in actions:
            if a.option_strings:
                expected.update(a.option_strings)
                row = next((r for cell, r in docs[cmd]
                            if set(a.option_strings) <= _words(cell)), None)
                assert row, f"{cmd}: {a.option_strings} has no row in docs/cli.md"
                missing = set(a.choices or []) - _words(row)
                assert not missing, f"{cmd} {a.option_strings}: undocumented values {missing}"
            else:  # positional: a row for each choice, or for its name in capitals
                expected.update(a.choices or [a.dest.upper()])
        # Placeholders like NAME in `--name NAME` aren't arguments of their own.
        listed = set()
        for cell, _ in docs[cmd]:
            words = _words(cell)
            listed |= {w for w in words if w.startswith("-")} or words
        assert listed == expected, f"{cmd}: docs/cli.md differs: {listed ^ expected}"
