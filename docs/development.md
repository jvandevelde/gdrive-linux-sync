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

Nothing is published if only docs, tests, workflows or the like changed since the last
release; those changes go along with the next one. `packaging/needs-release.sh` decides, and
lists what doesn't count.

Once a day, `.github/workflows/security.yml` checks the libraries bundled in the latest
release for known vulnerabilities. If a rebuild fixes any, it's tested and released the same
way; if it doesn't, or the tests fail, an issue is opened.

## The apt repository

After each release, `.github/workflows/apt-repo.yml` builds a signed apt repository from the
last three releases and publishes it on GitHub Pages, at <https://jvandevelde.github.io/gdrive-linux-sync/>.
Until the setup below is done, that step is skipped with a warning.

`packaging/build-apt-repo.sh` does the building. On every push, CI runs
`packaging/test-apt-repo.sh`, which uses such a repository (with a throwaway key) with the
real apt on each Ubuntu version.

### One-time setup

1. In the repository's **Settings → Pages**, set **Source** to **GitHub Actions**.
2. On your own computer, create a signing key. It has no passphrase, because the workflow
   has to use it unattended:
   ```sh
   gpg --batch --passphrase '' --quick-generate-key 'gdrivesync apt repository' rsa4096 sign never
   gpg --armor --export-secret-keys 'gdrivesync apt repository' > gdrivesync-apt-key.asc
   ```
3. In **Settings → Secrets and variables → Actions**, add a repository secret called
   `APT_SIGNING_KEY` with the whole contents of `gdrivesync-apt-key.asc`.
4. Keep that file somewhere safe and private, such as a password manager, then delete it from
   the folder. GitHub never shows a secret again.
5. Publish: **Actions → apt repository → Run workflow**, or wait for the next release.

### Replacing the signing key

Everyone who added the repository trusts the old key, so `apt update` fails for them until
they download the new `gdrivesync.gpg` (the first command in
[Installation](installation.md#2-install-the-package)). Only replace the key if it's lost or
leaked: repeat steps 2–5.
