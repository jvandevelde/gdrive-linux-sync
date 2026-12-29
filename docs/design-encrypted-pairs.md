# Encrypted pairs — Design

**Status: proposed, not implemented.**

An encrypted pair syncs both ways like any other pair, but Drive only ever holds
ciphertext. Files on this computer stay ordinary, readable files.

```sh
gdrivesync pair add ~/Private /Private --encrypted
```

## Decisions

| Question | Decision | Why |
|---|---|---|
| Format | rclone `crypt` (standard names, encrypted folder names) | One encrypted file per file, which the engine needs. Files can be recovered with rclone, without gdrivesync |
| restic | Not used | A snapshot repository has no per-file remote object to compare, rename or conflict on |
| Where it plugs in | A `CryptClient` around `DriveClient`, one per encrypted pair | The engine keeps seeing plain names and sizes |
| Detecting changes | Re-encrypt the local file with the *remote file's* nonce and compare MD5s | Exact, no download, and no fingerprint of the plaintext on Drive |
| Password storage | Derived keys in a 0600 file next to `token.json` | The service starts without a prompt. The plaintext is on the same disk anyway |
| Converting an existing pair | Not in v1 | Old plaintext would remain in Drive's trash and version history |

## What it protects

Protected from Google, or anyone who gets into the Google account: file contents, file
names and folder names.

Not protected:

- **This computer.** Local files are plaintext; use disk encryption for that.
- **Metadata.** Drive still shows the number of files, the folder structure, sizes, times,
  and which items have the same name.
- **Tampering by Google itself.** Each 64 KiB chunk is authenticated, so contents can't be
  forged. But the format doesn't tie contents to a name or version: whoever controls the
  storage could swap two files, serve an old version, or cut a file at a chunk boundary.
- **Weak passwords.** The format fixes scrypt at N=16384, which is modest today. `pair add`
  offers a generated password and refuses short ones.

There is no reset: **without the password the Drive copy is unreadable.** Previews, search
and the Drive phone app don't work for these files.

## Format

As documented in rclone's [crypt page](https://rclone.org/crypt/):

- Contents: `RCLONE\0\0`, a 24-byte random nonce, then 64 KiB chunks in NaCl SecretBox
  format, incrementing the nonce for each chunk.
- Names: PKCS#7 padding, AES-256-EME, lower-case base32hex. The same name always encrypts
  the same way, so `find_children(parent, name)` still works as an exact query.
- rclone leaves a `-vYYYY-MM-DD-HHMMSS-NNN` suffix on *file* names in plain text. We have to
  do the same for such names.
- Plain size follows from the encrypted size, so the disk-space check stays accurate.

### Key file on Drive

rclone expects the user to remember the salt as a second password. We store it, since a salt
isn't secret, in `gdrivesync-crypt.json` at the top of the Drive folder:

```json
{"version": 1, "format": "rclone-crypt", "salt": "<random>", "check": "<known text, encrypted>"}
```

- `check` lets a second computer reject a wrong password before it touches anything.
- The pair ignores this file by name. The full check puts it back if it's missing, from
  the local copy.
- `gdrivesync pair recovery NAME` prints the salt and the matching rclone configuration.
  The user should keep that with the password: losing the salt also loses the data.

## Comparing local and remote

This is the main difficulty. The engine and `pull` ask "is this local file the same as that
Drive file?" by comparing `md5_file(path)` with `md5Checksum`. For an encrypted file Drive's
MD5 covers the ciphertext, and encrypting the same file twice gives different ciphertext.

The nonce is the only random input, and it sits in the first 32 bytes of the Drive file:

```
matches(f, path):
    if plain_size(f) != size(path): return False
    nonce = cached nonce for f.md5Checksum, else read the first 32 bytes from Drive
    return md5(encrypt(path, nonce)) == f.md5Checksum
```

- `items.md5` stays Drive's MD5, so every remote-against-base comparison is unchanged.
- Nonces are cached in a new table `nonces(md5 PRIMARY KEY, nonce)`, filled on upload and
  download. It can be lost safely. If a nonce is missing and Drive's file has already
  changed, treat the local file as edited: the worst case is a conflicted copy.
- `encrypt(path, nonce)` with an existing nonce is **only ever hashed, never uploaded**.
  Uploading different contents under a used nonce would break the encryption. The upload
  code generates its own nonce and doesn't accept one.

Places that compare contents and must call `client.matches()`:

| File | Functions |
|---|---|
| `engine.py` | `_remote_new`, `_remote_changed`, `_detect_moves`, `_local_new_file`, `_local_modified` |
| `pull.py` | `_plan_file`, `_reconcile_existing` |

On a plain `DriveClient`, `matches()` is today's MD5 comparison. The simulated uploads in dry
runs encrypt with a throwaway nonce and add it to an in-memory cache, so the same code works.

## Transfers

**Upload.** Encrypt into `.gdrivesync-tmp/` first, then upload that file.

- A resumed upload must continue with identical bytes, so the encrypted file stays next to
  its upload session. If the plaintext's size or time changed, both are dropped.
- This needs temporary disk space equal to the files in flight (up to `max_transfers`).
- The MIME type is always `application/octet-stream`. Today `_upload()` guesses it from the
  file name, which would reveal the file type.

**Download.** `fetch_part()` downloads and resumes ciphertext and checks Drive's MD5 as it
does now. A new step then decrypts it to a second temporary file, which `place_part()` moves
into place. A chunk that fails authentication is an error for that file, and the local copy
isn't touched.

## Names that don't decrypt

Something uploaded through drive.google.com, or a Google Doc created in the folder, isn't
encrypted with our key.

- **Never synced before:** skipped, never changed or deleted, and shown as a problem:
  "not encrypted with this folder's password".
- **Synced before, then renamed on the web:** also a problem, and explicitly *not* a deletion.
  The local file stays.

Decrypted names go through `to_local()` like all others, since names aren't authenticated.

The change feed is fetched once and shared by all pairs (`Daemon.poll_remote`), so raw entries
reach every engine. `apply_changes()` therefore decodes *copies* of them, and
`CryptClient.changes_since()` must return them raw so they aren't decoded twice. Undecodable
entries only count as problems if their parent is in this pair.

## Together with a full My Drive mirror

`validate_new_pair()` refuses nested pairs, even if the folder is excluded. With the quick
start's setup (`~/Google Drive` ⇄ `/`), **no encrypted pair could be added at all**. So:

- Allow a pair inside another one if its Drive folder, or a folder above it, is in the outer
  pair's `excluded_folder_ids`. This is useful for ordinary pairs too.
- `pair add --encrypted` adds that exclusion itself, by folder id, in the same settings save.
  Otherwise the outer pair would download the ciphertext.
- `include` refuses that folder while the inner pair exists.
- `pair remove` keeps the exclusion and the local keys, and says so.

## Adding a pair

| Drive folder | What happens |
|---|---|
| Missing or empty | Choose or generate a password, enter it twice, write the key file, show recovery details |
| Has our key file | Ask for the password, verify it against `check`, then download as usual |
| Two key files (added on two computers at once) | Refuse and explain |
| Anything else | Refuse: encrypted pairs start empty |

`--password-file FILE` covers scripts. A password is never accepted as an argument, where it
would end up in shell history. If the local keys are missing, only this pair stops, with a
message to run `gdrivesync pair unlock NAME`.

To encrypt existing files, move them into the new folder. The old plaintext stays in Drive's
trash until it's emptied; `pair add` says so.

## Desktop

- The Folders page gets an *Encrypted* section with a lock icon and an "Add encrypted
  folder" dialog.
- *Open in Google Drive* is hidden for encrypted items: it would show unreadable data.
- The operation log and journal keep using plain names. They never leave the computer.

## Dependencies

PyNaCl (contents) and `cryptography` (AES for names); scrypt is in Python. Both are compiled,
and `build-deb.sh` rejects compiled wheels, so the `.deb` takes them from Ubuntu as
`Recommends: python3-nacl, python3-cryptography`. For pip they're an extra,
`gdrivesync[crypt]`. They're imported only for encrypted pairs.

## What was checked

A throwaway prototype of the format, run on Ubuntu 24.04 against its rclone 1.60.1, with both
current PyPI and Ubuntu's own versions of the two libraries:

- Files and names written by rclone decrypt correctly, and rclone reads ours: empty files,
  sizes around chunk boundaries, non-ASCII and 140-character names.
- Re-encrypting with the header's nonce reproduced rclone's ciphertext MD5 every time.
- Encrypting and hashing ran at about 400 MiB/s, against 600 MiB/s for MD5 alone, on one
  core of a cloud machine. Names: about 20,000 per second.

Not checked: the 32-byte ranged read against the real Drive API, the `-v…` name suffix, and
anything inside the engine.

## Implementation steps

Each one can be merged by itself.

1. **`crypt.py`**: contents, names, sizes, keys. Tested with fixed vectors made by rclone,
   and against rclone itself in CI.
2. **`matches()`** on the client, replacing the direct comparisons above. No change in
   behaviour, so the existing tests cover it.
3. **Nested pairs** when the inner folder is excluded.
4. **`CryptClient`**, the `nonces` table, encrypted temporary files, undecryptable names.
   Run the existing engine, pull, resume and recovery tests a second time through
   `CryptClient(FakeDrive)`, and assert that the fake Drive never receives a plain name,
   MIME type or content.
5. **CLI**: `pair add --encrypted`, `pair unlock`, `pair recovery`, `ls`; docs, `.deb`.
6. **Settings window and Files integration.**

After step 5 it's usable from the command line. Try it on a scratch folder before trusting it
with the only copy of anything.
