"""`gdrivesync login` on a bad network: a clear message, never a hang or a traceback."""

import json

import pytest
import requests

from gdrivesync import auth, cli, config
from gdrivesync.drive import AuthExpired, DriveClient, NetworkError


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CLIENT_SECRET_FILE", tmp_path / "client_secret.json")
    monkeypatch.setattr(config, "TOKEN_FILE", tmp_path / "token.json")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    config.CLIENT_SECRET_FILE.write_text(json.dumps({"installed": {
        "client_id": "id", "client_secret": "secret",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"],
    }}))
    return tmp_path


def test_token_exchange_has_a_timeout(dirs, monkeypatch):
    seen = {}

    def fetch_token(self, url, **kw):
        seen.update(kw)
        raise requests.ConnectTimeout("simulated")

    monkeypatch.setattr("requests_oauthlib.OAuth2Session.fetch_token", fetch_token)
    flow = auth._Flow.from_client_secrets_file(str(config.CLIENT_SECRET_FILE), auth.SCOPES)
    with pytest.raises(requests.ConnectTimeout):
        flow.fetch_token(code="c")
    assert seen["timeout"] == auth.TOKEN_TIMEOUT_S


def test_unreachable_token_exchange_is_a_clear_error(dirs, monkeypatch, capsys):
    def run(self, **_kw):
        raise requests.ConnectionError("network unreachable (simulated)")

    monkeypatch.setattr(auth._Flow, "run_local_server", run)
    assert cli.main(["login"]) == 1
    err = capsys.readouterr().err
    assert "couldn't reach Google" in err and "Traceback" not in err
    assert not config.TOKEN_FILE.exists()


def test_saved_sign_in_survives_a_failed_account_check(dirs, monkeypatch, capsys):
    monkeypatch.setattr(auth, "login", lambda: object())
    monkeypatch.setattr(DriveClient, "__init__", lambda self, creds: None)

    def about(self):
        raise NetworkError("can't reach Google Drive: TimeoutError: timed out")

    monkeypatch.setattr(DriveClient, "about", about)
    assert cli.main(["login"]) == 0
    assert capsys.readouterr().out.startswith("Logged in.")


@pytest.mark.parametrize("exc, hint", [
    (NetworkError("can't reach Google Drive: simulated"), False),
    (AuthExpired("Google sign-in is no longer valid: simulated"), True),
])
def test_other_commands_report_network_and_sign_in_errors(monkeypatch, capsys, exc, hint):
    def whoami(_args):
        raise exc

    monkeypatch.setattr(cli, "cmd_whoami", whoami)
    assert cli.main(["whoami"]) == 1
    err = capsys.readouterr().err
    assert err.startswith(f"error: {exc}") and ("gdrivesync login" in err) == hint
