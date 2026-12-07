"""OAuth 2.0 authentication for the YouTube Data API.

The app needs write access to the user's playlists, which requires OAuth 2.0
with "Desktop app" credentials. The flow is:

1. Create an OAuth client (type: Desktop app) in Google Cloud Console and
   download the JSON as ``client_secret.json`` in the project root.
2. On first run, a browser window opens to authorize the app.
3. The resulting credentials (including a refresh token) are cached in
   ``token.json`` so subsequent runs do not prompt again.

Both ``client_secret.json`` and ``token.json`` are git-ignored.
"""

from __future__ import annotations

import json
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

# Scope that allows reading and modifying the user's playlists.
SCOPES = ["https://www.googleapis.com/auth/youtube"]


class AuthError(Exception):
    """Raised when authentication cannot be completed."""


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def client_secret_path() -> Path:
    return _project_root() / "client_secret.json"


def token_path() -> Path:
    return _project_root() / "token.json"


def load_cached_credentials() -> Credentials | None:
    """Return valid cached credentials, refreshing them if needed.

    Returns ``None`` when there is no usable cached token (so the caller can
    decide whether to launch the interactive flow).
    """
    path = token_path()
    if not path.exists():
        return None

    try:
        creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    except (ValueError, json.JSONDecodeError):
        return None

    if creds.valid:
        return creds

    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception:  # noqa: BLE001 - refresh can fail many ways
            return None
        _save_credentials(creds)
        return creds

    return None


def run_installed_app_flow(open_browser: bool = True) -> Credentials:
    """Run the interactive OAuth flow and cache the resulting credentials.

    Args:
        open_browser: When True, a local server + browser flow is used. When
            False, a console flow prints a URL to paste into a browser (useful
            on headless machines).

    Raises:
        AuthError: If ``client_secret.json`` is missing.
    """
    secret = client_secret_path()
    if not secret.exists():
        raise AuthError(
            f"Missing OAuth client secrets file: {secret}\n"
            "Create a 'Desktop app' OAuth client in Google Cloud Console, "
            "download it, and save it as 'client_secret.json' in the project root."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(secret), SCOPES)
    if open_browser:
        # port=0 lets the OS pick a free port for the loopback redirect.
        creds = flow.run_local_server(port=0)
    else:
        creds = flow.run_console()

    _save_credentials(creds)
    return creds


def get_credentials(interactive: bool = True, open_browser: bool = True) -> Credentials:
    """Return usable credentials, running the OAuth flow if necessary.

    Args:
        interactive: When False, only cached credentials are used and an error
            is raised if none are available (no browser prompt).
        open_browser: Passed through to the interactive flow.
    """
    creds = load_cached_credentials()
    if creds is not None:
        return creds

    if not interactive:
        raise AuthError(
            "No valid cached credentials. Run the authorization flow first."
        )

    return run_installed_app_flow(open_browser=open_browser)


def has_cached_credentials() -> bool:
    """Return True if a valid (or refreshable) token is already cached."""
    return load_cached_credentials() is not None


def clear_credentials() -> None:
    """Delete the cached token so the next run re-authorizes."""
    path = token_path()
    if path.exists():
        path.unlink()


def _save_credentials(creds: Credentials) -> None:
    token_path().write_text(creds.to_json(), encoding="utf-8")
