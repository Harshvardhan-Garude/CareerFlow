"""Local Gmail setup, separate from the connected Codex Gmail plugin.

inspect: local structure only; no network or browser.
authorize: explicitly opens Google's consent flow for gmail.readonly only.
probe: refreshes an existing token and verifies profile connectivity only.

Requires google-auth and google-auth-oauthlib for authorize/probe. Keep the
private directory ignored by Git and restricted to your user account.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from careerflow.gmail_readonly import GmailReadOnly, OAuthSetupError


def main(argv=None):
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env", override=False)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("inspect", "authorize", "probe"), nargs="?", default="inspect")
    parser.add_argument("--client-file", default=os.getenv("GMAIL_CLIENT_SECRET_PATH", os.getenv("CAREERFLOW_GMAIL_CLIENT_FILE", str(ROOT / ".local/private/gmail/client_secret.json"))))
    parser.add_argument("--private-dir", default=os.getenv("CAREERFLOW_GMAIL_PRIVATE_DIR", str(ROOT / ".local/private/gmail")))
    parser.add_argument("--token-file", default=os.getenv("GMAIL_TOKEN_PATH"))
    parser.add_argument("--no-browser", action="store_true", help="For authorize only: print Google's temporary authorization URL and wait on loopback")
    args = parser.parse_args(argv)
    def resolve(value):
        path = Path(value)
        return path if path.is_absolute() else ROOT / path
    previous_log_disable = logging.root.manager.disable
    try:
        private = resolve(args.private_dir).resolve()
        if private.is_relative_to(ROOT) and not any(private.is_relative_to(parent) for parent in
                                                  (ROOT / ".local/private", ROOT / "private")):
            raise OAuthSetupError("PRIVATE_DIRECTORY_MUST_BE_IGNORED")
        connector = GmailReadOnly(resolve(args.client_file), private_dir=private,
                                  token_file=resolve(args.token_file) if args.token_file else None)
        # OAuth SDK debug logging can include callback URLs or token responses.
        # This dedicated setup CLI emits only its explicit URL/status output.
        if args.action in {"authorize", "probe"}:
            logging.disable(logging.CRITICAL)
        if args.action == "authorize":
            result = connector.authorize(interactive=True, open_browser=not args.no_browser)
        elif args.action == "probe":
            result = connector.probe()
        else:
            result = connector.inspect()
    except OAuthSetupError as exc:
        result = {"connected": False, "scopes": [], "error_code": str(exc)}
    except Exception:
        result = {"connected": False, "scopes": [], "error_code": "LOCAL_SETUP_FAILED"}
    finally:
        logging.disable(previous_log_disable)
    print(json.dumps(result, indent=2))
    return 0 if not result.get("error_code") else 2


if __name__ == "__main__":
    raise SystemExit(main())
