# Development

How it works inside is in [DESIGN.md](DESIGN.md).

## Install from source

```sh
pipx install -e .        # or: python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
```

With pipx, install the service file too (the `.deb` includes it):

```sh
mkdir -p ~/.config/systemd/user
cp packaging/systemd/gdrivesync.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gdrivesync
```

## Build the `.deb`

```sh
sudo apt install python3-pip                 # the build downloads the Python libraries
./packaging/build-deb.sh                     # → dist/gdrivesync_<version>_all.deb
sudo apt install ./dist/gdrivesync_*_all.deb
```

## Tests

```sh
pytest                      # or: python3 -m pytest (with Ubuntu's python3-pytest etc.)
pytest --transfers 4        # the same, with every engine transferring in parallel
pytest -m slow -s           # 100k-file benchmark
```

## CI and releases

GitHub Actions (`.github/workflows/ci.yml`) runs all three on every push, builds the
`.deb`, and runs the suite against the installed package on Ubuntu 24.04 and 26.04. When
that passes on the default branch, the `.deb` is published as a release
with the minor version bumped: `v0.2.0`, `v0.3.0`, … To jump to another version, such as
1.0.0, set `__version__` in `src/gdrivesync/__init__.py` and `version` in `pyproject.toml`.

Once a day, `.github/workflows/security.yml` checks the libraries bundled in the latest
release for known vulnerabilities. If a rebuild fixes any, it's tested and released the same
way; if it doesn't, or the tests fail, an issue is opened.
