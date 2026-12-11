"""Mocked OAuth/profile checks; never signs in, reads messages, or calls Google."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from careerflow import gmail_readonly as gmail


def client_document():
    return {"installed": {"client_id": "synthetic-client.apps.googleusercontent.com",
                          "client_secret": "synthetic-client-secret",
                          "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                          "token_uri": gmail.TOKEN_URI, "redirect_uris": ["http://localhost"]}}


def token_document():
    client = client_document()["installed"]
    return {"token": "synthetic-access-token", "refresh_token": "synthetic-refresh-token",
            "client_id": client["client_id"], "client_secret": client["client_secret"],
            "token_uri": gmail.TOKEN_URI, "scopes": list(gmail.SCOPES)}


@pytest.fixture
def connector(tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    client = private / "client_secret.json"
    client.write_text(json.dumps(client_document()), encoding="utf-8")
    return gmail.GmailReadOnly(client, private_dir=private)


def put_token(connector, token=None):
    connector.token_file.write_text(json.dumps(token or token_document()), encoding="utf-8")


def fake_sdk(monkeypatch, *, valid=True, status=200, refreshable=True, error=None, granted_scopes=None):
    calls = []
    document = token_document()

    class Credentials:
        def __init__(self):
            self.valid = valid
            self.refresh_token = "synthetic-refresh-token" if refreshable else None
            self.scopes = list(gmail.SCOPES)
            self.granted_scopes = granted_scopes

        def refresh(self, request):
            calls.append(("refresh",))
            self.valid = True
            document["token"] = "synthetic-refreshed-token"

        def to_json(self):
            return json.dumps(document)

    credentials = Credentials()

    class Loader:
        @staticmethod
        def from_authorized_user_info(info, scopes):
            calls.append(("load", scopes))
            assert info["client_id"] == document["client_id"]
            return credentials

    class Response:
        status_code = status

        def json(self):
            raise AssertionError("Profile payload must never be parsed")

        @property
        def text(self):
            raise AssertionError("Profile payload must never be logged")

    class Session:
        def __init__(self, creds, max_refresh_attempts):
            assert creds is credentials
            assert max_refresh_attempts == 0

        def get(self, url, **kwargs):
            calls.append(("get", url, kwargs))
            if error:
                raise RuntimeError(error)
            return Response()

        def close(self):
            calls.append(("close",))

    class Flow:
        @classmethod
        def from_client_config(cls, config, **kwargs):
            calls.append(("flow", kwargs))
            assert config == client_document()
            return cls()

        def run_local_server(self, **kwargs):
            calls.append(("authorize", kwargs))
            return credentials

    module = SimpleNamespace(Credentials=Loader, Request=lambda: object(), AuthorizedSession=Session, InstalledAppFlow=Flow)
    monkeypatch.setattr(gmail, "_sdk", lambda: module)
    return calls


def assert_no_private_values(value):
    rendered = json.dumps(value)
    for secret in ("synthetic-client-secret", "synthetic-access-token", "synthetic-refresh-token",
                   "synthetic-client.apps.googleusercontent.com", "private@example.invalid", "123456789"):
        assert secret not in rendered


def test_client_file_is_not_authenticated_connection(connector, monkeypatch):
    monkeypatch.setattr(gmail, "_sdk", lambda: pytest.fail("Inspection must not load OAuth SDK"))
    result = connector.inspect()
    assert result["oauth_client_configured"] is True
    assert result["authenticated_token_present"] is False
    assert result["connected"] is False
    assert result["error_code"] == "USER_AUTHORIZATION_REQUIRED"
    assert result["codex_gmail_plugin"] == "SEPARATE_CONNECTION_NOT_CHECKED"
    assert_no_private_values(result)


def test_missing_client_returns_safe_status(tmp_path):
    result = gmail.GmailReadOnly(tmp_path / "absent.json", private_dir=tmp_path).inspect()
    assert result["error_code"] == "FILE_NOT_FOUND"
    assert result["connected"] is False


@pytest.mark.parametrize("change,expected", [
    ({"token_uri": "https://attacker.invalid/token"}, "UNEXPECTED_OAUTH_ENDPOINT"),
    ({"auth_uri": "https://attacker.invalid/auth"}, "UNEXPECTED_OAUTH_ENDPOINT"),
    ({"redirect_uris": ["https://attacker.invalid/callback"]}, "LOOPBACK_REDIRECT_REQUIRED"),
    ({"client_secret": ""}, "INCOMPLETE_DESKTOP_CLIENT"),
    ({"client_id": "invalid-client"}, "INVALID_CLIENT_ID"),
])
def test_invalid_desktop_configuration_rejected(connector, change, expected):
    document = client_document()
    document["installed"].update(change)
    connector.client_file.write_text(json.dumps(document), encoding="utf-8")
    assert connector.inspect()["error_code"] == expected


def test_web_client_is_not_accepted_as_desktop(connector):
    connector.client_file.write_text(json.dumps({"web": client_document()["installed"]}), encoding="utf-8")
    assert connector.inspect()["error_code"] == "DESKTOP_CLIENT_REQUIRED"


def test_json_parse_errors_never_echo_file_contents(connector):
    connector.client_file.write_text('{"secret":"synthetic-client-secret"', encoding="utf-8")
    result = connector.inspect()
    assert result["error_code"] == "INVALID_JSON"
    assert_no_private_values(result)


def test_probe_without_token_does_not_open_browser_or_call_network(connector, monkeypatch):
    monkeypatch.setattr(gmail, "_sdk", lambda: pytest.fail("No token means no SDK/network call"))
    assert connector.probe()["error_code"] == "USER_AUTHORIZATION_REQUIRED"


def test_readonly_token_inspection_is_not_connection_verification(connector):
    put_token(connector)
    result = connector.inspect()
    assert result["authenticated_token_configured"] is True
    assert result["scopes"] == list(gmail.SCOPES)
    assert result["connected"] is False
    assert result["connection_checked"] is False
    assert_no_private_values(result)


@pytest.mark.parametrize("scopes", [[], ["https://www.googleapis.com/auth/gmail.send"],
                                    [gmail.READONLY_SCOPE, "https://www.googleapis.com/auth/gmail.modify"]])
def test_token_missing_or_broader_scopes_is_rejected(connector, scopes):
    token = token_document()
    token["scopes"] = scopes
    put_token(connector, token)
    result = connector.probe()
    assert result["error_code"] == "EXACT_READONLY_SCOPE_REQUIRED"
    assert result["connected"] is False


def test_token_bound_to_different_client_is_rejected(connector):
    token = token_document()
    token["client_id"] = "other.apps.googleusercontent.com"
    put_token(connector, token)
    assert connector.probe()["error_code"] == "TOKEN_CLIENT_MISMATCH"


def test_metadata_probe_never_parses_profile_or_reads_messages(connector, monkeypatch):
    put_token(connector)
    calls = fake_sdk(monkeypatch)
    result = connector.probe()
    assert result["connected"] is True
    assert result["capabilities"]["profile_metadata"] == "VERIFIED"
    assert result["capabilities"]["message_read"] == "NOT_TESTED"
    assert result["capabilities"]["send"] == "NOT_IMPLEMENTED"
    assert calls[1] == ("get", gmail.PROFILE_URL, {"params": {"fields": "historyId"}, "timeout": 15, "allow_redirects": False})
    assert not any(call[0] in {"refresh", "flow", "authorize"} for call in calls)
    assert_no_private_values(result)


def test_expired_token_refresh_is_persisted_privately(connector, monkeypatch):
    put_token(connector)
    calls = fake_sdk(monkeypatch, valid=False)
    result = connector.probe()
    assert result["connected"] is True
    assert ("refresh",) in calls
    assert json.loads(connector.token_file.read_text())["token"] == "synthetic-refreshed-token"
    assert not list(connector.private_dir.glob(".oauth-*.tmp"))
    assert_no_private_values(result)


def test_unrefreshable_token_does_not_start_interactive_auth(connector, monkeypatch):
    put_token(connector)
    calls = fake_sdk(monkeypatch, valid=False, refreshable=False)
    assert connector.probe()["error_code"] == "USER_AUTHORIZATION_REQUIRED"
    assert [call[0] for call in calls] == ["load"]


@pytest.mark.parametrize("status,code", [(401, "AUTHENTICATION_REJECTED"), (403, "GMAIL_ACCESS_DENIED"), (500, "PROFILE_CHECK_FAILED")])
def test_profile_failure_is_reported_without_provider_payload(connector, monkeypatch, status, code):
    put_token(connector)
    fake_sdk(monkeypatch, status=status)
    result = connector.probe()
    assert result["connected"] is False
    assert result["error_code"] == code
    assert_no_private_values(result)


def test_provider_exception_with_private_data_is_sanitized(connector, monkeypatch):
    put_token(connector)
    fake_sdk(monkeypatch, error="private@example.invalid synthetic-access-token 123456789")
    result = connector.probe()
    assert result["error_code"] == "AUTHENTICATION_OR_PROFILE_CHECK_FAILED"
    assert_no_private_values(result)


def test_authorize_requires_explicit_interactive_call(connector, monkeypatch):
    monkeypatch.setattr(gmail, "_sdk", lambda: pytest.fail("Must fail before loading OAuth"))
    with pytest.raises(gmail.OAuthSetupError, match="EXPLICIT_INTERACTIVE"):
        connector.authorize()


def test_authorize_requests_only_readonly_with_pkce_and_loopback(connector, monkeypatch):
    calls = fake_sdk(monkeypatch)
    result = connector.authorize(interactive=True, open_browser=False)
    flow = next(call for call in calls if call[0] == "flow")[1]
    auth = next(call for call in calls if call[0] == "authorize")[1]
    assert flow == {"scopes": list(gmail.SCOPES), "autogenerate_code_verifier": True}
    assert auth["host"] == "127.0.0.1" and auth["port"] == 0
    assert auth["include_granted_scopes"] == "false" and auth["open_browser"] is False
    assert auth["timeout_seconds"] == 180
    assert "{url}" in auth["authorization_prompt_message"]
    assert result["authenticated_token_configured"] is True
    assert result["connected"] is False, "Authorization alone is not a profile connectivity test"
    assert_no_private_values(result)


def test_authorize_rejects_broader_grant_before_writing_token(connector, monkeypatch):
    fake_sdk(monkeypatch, granted_scopes=[gmail.READONLY_SCOPE, "https://www.googleapis.com/auth/gmail.send"])
    with pytest.raises(gmail.OAuthSetupError, match="EXACT_READONLY"):
        connector.authorize(interactive=True)
    assert not connector.token_file.exists()


def test_token_path_cannot_escape_private_directory(connector, tmp_path):
    with pytest.raises(gmail.OAuthSetupError, match="TOKEN_MUST_STAY"):
        gmail.GmailReadOnly(connector.client_file, private_dir=connector.private_dir, token_file=tmp_path / "public.json")


def test_token_cannot_overwrite_downloaded_client_configuration(connector):
    with pytest.raises(gmail.OAuthSetupError, match="FILES_MUST_DIFFER"):
        gmail.GmailReadOnly(connector.client_file, private_dir=connector.private_dir, token_file=connector.client_file)


def test_cli_defaults_to_safe_inspection(connector, monkeypatch, capsys):
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.delenv("GMAIL_TOKEN_PATH", raising=False)
    script = Path(__file__).resolve().parents[1] / "scripts" / "setup_gmail.py"
    spec = importlib.util.spec_from_file_location("setup_gmail_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Model an isolated repository root. A custom pytest --basetemp may itself
    # live under the actual repo's .local/, outside its approved OAuth directory.
    monkeypatch.setattr(module, "ROOT", connector.private_dir.parent)
    monkeypatch.setattr(gmail, "_sdk", lambda: pytest.fail("CLI inspect must not load SDK"))
    status = module.main(["--client-file", str(connector.client_file), "--private-dir", str(connector.private_dir)])
    assert status == 2
    result = json.loads(capsys.readouterr().out)
    assert result["error_code"] == "USER_AUTHORIZATION_REQUIRED"
    assert_no_private_values(result)
