"""Private desktop OAuth setup and a read-only Gmail connectivity probe.

No method lists or reads messages, creates drafts, changes labels, or sends mail.
An OAuth client JSON identifies the app; only a separate authenticated user token
can authorize its Gmail requests. A connected Codex Gmail plugin is independent.

References:
https://developers.google.com/workspace/gmail/api/quickstart/python
https://developers.google.com/workspace/gmail/api/reference/rest/v1/users/getProfile
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from urllib.parse import urlparse

READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SCOPES = (READONLY_SCOPE,)
PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
TOKEN_URI = "https://oauth2.googleapis.com/token"
AUTH_URIS = {"https://accounts.google.com/o/oauth2/auth", "https://accounts.google.com/o/oauth2/v2/auth"}


class OAuthSetupError(ValueError):
    """Only fixed error codes leave this module; never include provider payloads."""


def _read_json(path: Path) -> dict:
    if not path.is_file():
        raise OAuthSetupError("FILE_NOT_FOUND")
    try:
        if path.stat().st_size > 65536:
            raise OAuthSetupError("FILE_TOO_LARGE")
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise OAuthSetupError("INVALID_JSON") from None
    if not isinstance(value, dict):
        raise OAuthSetupError("INVALID_JSON_OBJECT")
    return value


def _client_configuration(path: Path) -> dict:
    document = _read_json(path)
    client = document.get("installed")
    if not isinstance(client, dict) or "web" in document:
        raise OAuthSetupError("DESKTOP_CLIENT_REQUIRED")
    for field in ("client_id", "client_secret", "auth_uri", "token_uri"):
        if not isinstance(client.get(field), str) or not client[field].strip():
            raise OAuthSetupError("INCOMPLETE_DESKTOP_CLIENT")
    if not client["client_id"].endswith(".apps.googleusercontent.com"):
        raise OAuthSetupError("INVALID_CLIENT_ID")
    if client["auth_uri"] not in AUTH_URIS or client["token_uri"] != TOKEN_URI:
        raise OAuthSetupError("UNEXPECTED_OAUTH_ENDPOINT")
    redirects = client.get("redirect_uris")
    if not isinstance(redirects, list) or not redirects:
        raise OAuthSetupError("LOOPBACK_REDIRECT_REQUIRED")
    for uri in redirects:
        if not isinstance(uri, str):
            raise OAuthSetupError("LOOPBACK_REDIRECT_REQUIRED")
        try:
            parsed = urlparse(uri)
        except ValueError:
            raise OAuthSetupError("LOOPBACK_REDIRECT_REQUIRED") from None
        if (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise OAuthSetupError("LOOPBACK_REDIRECT_REQUIRED")
    return {"installed": client}


def _scope_set(value) -> set[str]:
    if isinstance(value, str):
        return set(value.split())
    if isinstance(value, (list, tuple)) and all(isinstance(scope, str) for scope in value):
        return set(value)
    return set()


def _sdk():
    # Inspection works without the optional OAuth dependency and never imports
    # a browser flow. These are the official Google authentication SDKs.
    try:
        from google.auth.transport.requests import AuthorizedSession, Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        raise OAuthSetupError("OAUTH_SDK_UNAVAILABLE") from None
    return SimpleNamespace(Credentials=Credentials, Request=Request,
                           AuthorizedSession=AuthorizedSession, InstalledAppFlow=InstalledAppFlow)


class GmailReadOnly:
    def __init__(self, client_file, private_dir=".local/private/gmail", token_file=None):
        self.client_file = Path(client_file)
        self.private_dir = Path(private_dir).resolve()
        self.token_file = Path(token_file).resolve() if token_file else self.private_dir / "token.json"
        if not self.token_file.resolve().is_relative_to(self.private_dir):
            raise OAuthSetupError("TOKEN_MUST_STAY_IN_PRIVATE_DIRECTORY")
        if self.token_file.resolve() == self.client_file.resolve():
            raise OAuthSetupError("TOKEN_AND_CLIENT_FILES_MUST_DIFFER")

    def _token_document(self, client):
        token = _read_json(self.token_file)
        if _scope_set(token.get("scopes")) != set(SCOPES):
            raise OAuthSetupError("EXACT_READONLY_SCOPE_REQUIRED")
        if token.get("client_id") != client["installed"]["client_id"]:
            raise OAuthSetupError("TOKEN_CLIENT_MISMATCH")
        if token.get("token_uri") != TOKEN_URI:
            raise OAuthSetupError("UNEXPECTED_TOKEN_ENDPOINT")
        if not isinstance(token.get("client_secret"), str) or not token["client_secret"]:
            raise OAuthSetupError("INCOMPLETE_AUTHENTICATED_TOKEN")
        if token["client_secret"] != client["installed"]["client_secret"]:
            raise OAuthSetupError("TOKEN_CLIENT_MISMATCH")
        if not token.get("token") and not token.get("refresh_token"):
            raise OAuthSetupError("INCOMPLETE_AUTHENTICATED_TOKEN")
        return token

    @staticmethod
    def _capabilities(profile_verified=False):
        return {"profile_metadata": "VERIFIED" if profile_verified else "NOT_VERIFIED",
                "message_read": "NOT_TESTED", "message_search": "NOT_TESTED",
                "send": "NOT_IMPLEMENTED", "draft_write": "NOT_IMPLEMENTED",
                "mailbox_changes": "NOT_IMPLEMENTED"}

    def inspect(self) -> dict:
        """Local files only: does not refresh, open a browser, or access Gmail."""
        result = {"oauth_client_file_present": self.client_file.is_file(), "oauth_client_configured": False,
                  "authenticated_token_present": self.token_file.is_file(), "authenticated_token_configured": False,
                  "connected": False, "connection_checked": False, "scopes": [],
                  "capabilities": self._capabilities(),
                  "codex_gmail_plugin": "SEPARATE_CONNECTION_NOT_CHECKED",
                  "error_code": None}
        try:
            client = _client_configuration(self.client_file)
            result["oauth_client_configured"] = True
            if not self.token_file.is_file():
                result["error_code"] = "USER_AUTHORIZATION_REQUIRED"
                return result
            self._token_document(client)
            result["authenticated_token_configured"] = True
            result["scopes"] = list(SCOPES)
        except OAuthSetupError as exc:
            result["error_code"] = str(exc)
        return result

    def _save_token(self, credentials):
        scopes = _scope_set(getattr(credentials, "granted_scopes", None) or credentials.scopes)
        if scopes != set(SCOPES):
            raise OAuthSetupError("EXACT_READONLY_SCOPE_REQUIRED")
        if not self.token_file.resolve().is_relative_to(self.private_dir):
            raise OAuthSetupError("TOKEN_MUST_STAY_IN_PRIVATE_DIRECTORY")
        self.private_dir.mkdir(parents=True, exist_ok=True)
        # Atomic, permission-restricted file creation. On Windows, the private
        # directory must also retain the user's restricted ACL; chmod is not an ACL.
        descriptor, temporary = tempfile.mkstemp(prefix=".oauth-", suffix=".tmp", dir=self.private_dir)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(credentials.to_json())
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.token_file)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def authorize(self, *, interactive=False, open_browser=True) -> dict:
        """Explicit user-invoked desktop login only; never called by inspect/probe."""
        if interactive is not True:
            raise OAuthSetupError("EXPLICIT_INTERACTIVE_AUTHORIZATION_REQUIRED")
        client = _client_configuration(self.client_file)
        sdk = _sdk()
        try:
            flow = sdk.InstalledAppFlow.from_client_config(client, scopes=list(SCOPES),
                                                         autogenerate_code_verifier=True)
            credentials = flow.run_local_server(
                host="127.0.0.1", port=0, open_browser=open_browser, timeout_seconds=180,
                authorization_prompt_message=("Complete Gmail read-only sign-in in the browser opened by this command."
                    if open_browser else "Open this Google authorization URL to complete read-only sign-in: {url}"),
                success_message="Authorization received. You may close this tab and return to CareerFlow.",
                prompt="consent", include_granted_scopes="false")
            self._save_token(credentials)
        except OAuthSetupError:
            raise
        except Exception:
            # Provider errors can contain client IDs, codes, URLs or account data.
            raise OAuthSetupError("INTERACTIVE_AUTHORIZATION_FAILED") from None
        return self.inspect()

    def probe(self) -> dict:
        """Refresh an existing token if needed and perform only users.getProfile.

        The profile response is never parsed, logged or persisted. Requesting a
        single opaque history marker avoids retrieving email/count fields. Only
        HTTP success is used to establish connectivity. No messages are read.
        """
        result = self.inspect()
        if not result["authenticated_token_configured"]:
            return result
        session = None
        try:
            client = _client_configuration(self.client_file)
            token = self._token_document(client)
            sdk = _sdk()
            credentials = sdk.Credentials.from_authorized_user_info(token, scopes=list(SCOPES))
            if not credentials.valid:
                if not credentials.refresh_token:
                    result["error_code"] = "USER_AUTHORIZATION_REQUIRED"
                    return result
                request = sdk.Request()
                def bounded_request(*args, **kwargs):
                    kwargs.setdefault("timeout", 15)
                    return request(*args, **kwargs)
                credentials.refresh(bounded_request)
                self._save_token(credentials)
            granted = _scope_set(getattr(credentials, "granted_scopes", None) or credentials.scopes)
            if granted != set(SCOPES):
                raise OAuthSetupError("EXACT_READONLY_SCOPE_REQUIRED")
            session = sdk.AuthorizedSession(credentials, max_refresh_attempts=0)
            result["connection_checked"] = True
            response = session.get(PROFILE_URL, params={"fields": "historyId"}, timeout=15, allow_redirects=False)
            if response.status_code == 200:
                result["connected"] = True
                result["error_code"] = None
                result["capabilities"] = self._capabilities(profile_verified=True)
            else:
                result["error_code"] = {401: "AUTHENTICATION_REJECTED", 403: "GMAIL_ACCESS_DENIED"}.get(
                    response.status_code, "PROFILE_CHECK_FAILED")
        except OAuthSetupError as exc:
            result["error_code"] = str(exc)
        except Exception:
            result["error_code"] = "AUTHENTICATION_OR_PROFILE_CHECK_FAILED"
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:
                    pass
        return result
