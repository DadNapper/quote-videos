"""Signing in to YouTube with Google's flow for desktop apps.

Docs: https://developers.google.com/identity/protocols/oauth2/native-app
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from ..errors import ConfigError, YouTubeError

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
# Upload, set thumbnails and read. Neither can delete or change what is already on the channel.
SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
)
SIGN_IN_SECONDS = 300


class GoogleSignIn:
    """The app's Google credentials, and the permission the channel's owner has given it."""

    def __init__(self, folder: Path, *, client: httpx.Client | None = None):
        self.client_file = folder / "youtube-client.json"
        self.token_file = folder / "youtube-token.json"
        self._http = client or httpx.Client(timeout=30)

    def _app(self) -> dict[str, str]:
        try:
            app = json.loads(self.client_file.read_text("utf-8"))["installed"]
            return {"client_id": app["client_id"], "client_secret": app["client_secret"]}
        except FileNotFoundError:
            raise ConfigError(
                f"{self.client_file} is missing. See 'Publish to YouTube' in README.md."
            ) from None
        except (ValueError, KeyError, TypeError):
            raise ConfigError(
                f"{self.client_file} is not the JSON file of a Google 'Desktop app' client."
            ) from None

    def sign_in(self, show: Callable[[str], None]) -> None:
        """Ask for permission in the browser and keep the result for later runs."""
        app = self._app()
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode()).digest()
        with _Listener(("127.0.0.1", 0), _Callback) as server:
            redirect = f"http://127.0.0.1:{server.server_port}"
            query = {
                "client_id": app["client_id"],
                "redirect_uri": redirect,
                "response_type": "code",
                "scope": " ".join(SCOPES),
                "state": state,
                "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
                "code_challenge_method": "S256",
                "access_type": "offline",
                "prompt": "consent",
            }
            show(f"{AUTH_URL}?{urlencode(query)}")
            code = server.wait_for_code(state)
        reply = self._token(
            {
                **app,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect,
                "grant_type": "authorization_code",
            }
        )
        if missing := set(SCOPES) - set(reply.get("scope", "").split()):
            names = ", ".join(sorted(scope.rsplit("/", 1)[1] for scope in missing))
            raise YouTubeError(f"Permission was not given for: {names}. Sign in again, tick all.")
        if not reply.get("refresh_token"):
            raise YouTubeError("Google did not return a lasting permission. Sign in again.")
        self._save(reply["refresh_token"])

    def access_token(self) -> str:
        """A token for the next hour."""
        app = self._app()
        try:
            refresh = json.loads(self.token_file.read_text("utf-8"))["refresh_token"]
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            raise ConfigError("Not signed in. Run `daily-notes youtube login` first.") from None
        return self._token({**app, "refresh_token": refresh, "grant_type": "refresh_token"})[
            "access_token"
        ]

    def _save(self, refresh_token: str) -> None:
        self.token_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        draft = self.token_file.with_suffix(".new")
        draft.unlink(missing_ok=True)
        with open(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            json.dump({"refresh_token": refresh_token}, file)
        os.replace(draft, self.token_file)

    def _token(self, form: dict[str, str]) -> dict:
        try:
            response = self._http.post(TOKEN_URL, data=form)
            reply = response.json()
        except httpx.HTTPError as error:
            raise YouTubeError(f"Could not reach Google: {type(error).__name__}.") from None
        except ValueError:
            raise YouTubeError("Google's sign-in service gave an unreadable reply.") from None
        if response.is_success and reply.get("access_token"):
            return reply
        if reply.get("error") == "invalid_grant":
            raise YouTubeError(
                "Google no longer accepts the saved sign-in. Run `daily-notes youtube login`."
            )
        detail = reply.get("error_description") or reply.get("error") or response.status_code
        raise YouTubeError(f"Google refused the sign-in: {detail}")


class _Listener(HTTPServer):
    timeout = 1

    def __init__(self, *args):
        super().__init__(*args)
        self.reply: dict[str, str] = {}

    def wait_for_code(self, state: str, seconds: float = SIGN_IN_SECONDS) -> str:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.handle_request()
            reply, self.reply = self.reply, {}
            # Anything else, such as a request for an icon or a forged reply, is ignored.
            if not secrets.compare_digest(reply.get("state", ""), state):
                continue
            if reply.get("code"):
                return reply["code"]
            raise YouTubeError(f"Google did not give permission: {reply.get('error', 'unknown')}.")
        raise YouTubeError("Nobody signed in within five minutes. Run the command again.")


class _Callback(BaseHTTPRequestHandler):
    timeout = 5  # a browser may open a spare connection and send nothing

    def do_GET(self) -> None:
        query = parse_qs(urlsplit(self.path).query)
        self.server.reply = {name: values[0] for name, values in query.items()}
        self.send_response(200 if "state" in query else 404)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"You can close this page and go back to the terminal.")

    def log_message(self, *args) -> None:
        """The address holds the sign-in code, so it is not logged."""
