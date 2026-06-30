"""One-time OAuth flow to mint token.json from credentials.json.

Run once:  python -m app.youtube_auth
After that the server uses the cached, refreshable token non-interactively.
"""
from __future__ import annotations
import os
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from . import config

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube"]


def get_credentials() -> Credentials:
    # On ephemeral hosts (e.g. Render free), both the OAuth token AND the client
    # secrets can be injected as env vars instead of files. Mint the token
    # locally once, then paste:
    #   token.json contents       -> YOUTUBE_TOKEN_JSON
    #   credentials.json contents  -> YOUTUBE_CLIENT_SECRETS_JSON
    # If the files already exist on disk they take precedence.
    if not os.path.exists(config.YOUTUBE_TOKEN_FILE):
        token_json = os.environ.get("YOUTUBE_TOKEN_JSON", "").strip()
        if token_json:
            with open(config.YOUTUBE_TOKEN_FILE, "w") as fh:
                fh.write(token_json)

    if not os.path.exists(config.YOUTUBE_CLIENT_SECRETS):
        secrets_json = os.environ.get("YOUTUBE_CLIENT_SECRETS_JSON", "").strip()
        if secrets_json:
            with open(config.YOUTUBE_CLIENT_SECRETS, "w") as fh:
                fh.write(secrets_json)

    creds = None
    if os.path.exists(config.YOUTUBE_TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(
            config.YOUTUBE_TOKEN_FILE, SCOPES
        )
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        _save(creds)
        return creds

    if not os.path.exists(config.YOUTUBE_CLIENT_SECRETS):
        raise RuntimeError(
            f"{config.YOUTUBE_CLIENT_SECRETS} not found. "
            "Download the OAuth client from Google Cloud Console."
        )
    flow = InstalledAppFlow.from_client_secrets_file(
        config.YOUTUBE_CLIENT_SECRETS, SCOPES
    )
    # console flow works on headless servers; falls back to local server if a
    # browser is available.
    try:
        creds = flow.run_local_server(port=0)
    except Exception:
        creds = flow.run_console()
    _save(creds)
    return creds


def _save(creds: Credentials) -> None:
    with open(config.YOUTUBE_TOKEN_FILE, "w") as fh:
        fh.write(creds.to_json())


if __name__ == "__main__":
    get_credentials()
    print(f"Saved {config.YOUTUBE_TOKEN_FILE}. YouTube auth is ready.")
