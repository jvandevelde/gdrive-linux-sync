"""Editing COSMIC Files' settings without disturbing the user's own entries."""

import shlex
from pathlib import Path

import pytest

from gdrivesync import cosmic

USER_ACTIONS = r'''[
    // my own
    (
        name: "Compress, [fast] )",
        confirm: true,
        selection: Files,
        steps: ["tar -caf \"out, 1.tgz\" %F", r#"echo "]" %f"#],
    ),
    /* off, for now ] */
    (name: "gdrivesync notes", steps: ["gedit /home/me/gdrivesync/file-action"])
]'''


@pytest.fixture(autouse=True)
def dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "sys"))
    return tmp_path


def write(key, text):
    path = cosmic.config_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_split_list_keeps_entries_as_written():
    first, second = cosmic.split_list(USER_ACTIONS)
    assert first.startswith("// my own") and first in USER_ACTIONS
    assert second.startswith("/* off, for now ] */") and second in USER_ACTIONS
    assert cosmic.split_list("[]") == cosmic.split_list(" [ \n ] ") == []
    assert cosmic.split_list("[Home, Path(\"/a,b\"),]") == ["Home", 'Path("/a,b")']


@pytest.mark.parametrize("bad", ["", "None", "[", "[)", '["a', "[a] b", "[,]", "/* x",
                                 "#![enable(implicit_some)]\n[]", "[(]"])
def test_split_list_refuses_anything_else(bad):
    with pytest.raises(cosmic.RonError):
        cosmic.split_list(bad)


@pytest.mark.parametrize("text", [USER_ACTIONS, "[Home, // last\n]", "[Home // last\n]"])
def test_rewriting_is_stable(text):
    once = cosmic._join(cosmic.split_list(text))
    assert cosmic._join(cosmic.split_list(once)) == once
    assert len(cosmic.split_list(once)) == len(cosmic.split_list(text))


def test_user_actions_survive():
    path = write("context_actions", USER_ACTIONS)
    mine = cosmic.split_list(USER_ACTIONS)
    cosmic.install_actions("/old/gdrivesync")
    cosmic.install_actions("/usr/bin/gdrivesync")  # updates ours in place of adding more
    entries = cosmic.split_list(path.read_text())
    assert entries[:2] == mine and len(entries) == 5
    assert "/old/" not in path.read_text()
    assert cosmic.actions_installed()
    assert cosmic.remove_actions() and not cosmic.actions_installed()
    assert cosmic.split_list(path.read_text()) == mine
    assert not cosmic.remove_actions()


def test_awkward_program_paths():
    cli = '/home/a "b" 100%/gdrivesync'
    cosmic.install_actions(cli)
    entry = cosmic.split_list(cosmic.config_path("context_actions").read_text())[0]
    step = cosmic._strings(entry)[-1]
    assert shlex.split(step) == [cli, "file-action", "open", "%F"]
    assert cosmic.remove_actions()


def test_favorites_start_from_the_defaults():
    folder = Path('/home/me/Google "Drive" é')
    assert cosmic.add_favorites([folder]) == [folder]
    assert cosmic.add_favorites([folder]) == []
    entries = cosmic.split_list(cosmic.config_path("favorites").read_text())
    assert entries[:-1] == cosmic.DEFAULT_FAVORITES
    assert cosmic._favorite_path(entries[-1]) == str(folder)
    assert cosmic.remove_favorites([folder])
    assert cosmic.split_list(cosmic.config_path("favorites").read_text()) == \
        cosmic.DEFAULT_FAVORITES


def test_favorites_renamed_in_cosmic_are_recognised():
    path = write("favorites", '[Home, Named(path: "/d", name: "My Drive"), '
                              'Network(uri: "smb://x", name: "/d", path: "/n"), Path("/other")]')
    assert cosmic.add_favorites([Path("/d")]) == []
    assert cosmic.remove_favorites([Path("/d")])
    text = path.read_text()
    assert "Named" not in text and "smb://x" in text and "/other" in text


def test_distribution_defaults_are_kept(dirs):
    default = dirs / "sys" / cosmic.CONFIG_SUBDIR / "favorites"
    default.parent.mkdir(parents=True)
    default.write_text('[Home, Path("/srv")]')
    cosmic.add_favorites([Path("/d")])
    assert cosmic.split_list(cosmic.config_path("favorites").read_text()) == \
        ["Home", 'Path("/srv")', 'Path("/d")']


def test_symlinked_settings_stay_symlinked(dirs):
    real = dirs / "dotfiles"
    real.write_text("[Home]")
    link = cosmic.config_path("favorites")
    link.parent.mkdir(parents=True)
    link.symlink_to(real)
    cosmic.add_favorites([Path("/d")])
    assert link.is_symlink() and "/d" in real.read_text()
