"""Box fetch agent.

The file ID comes from storage_index.file_id. If that is absent we do a
filename search as a fallback (filename contains the media code, .mp4). If neither
yields a file, the caller reports a MISSING status to the uploader.
"""
from __future__ import annotations
import os
from typing import Optional
from boxsdk import Client, OAuth2
from tenacity import retry, stop_after_attempt, wait_exponential

from .. import config


class BoxError(Exception):
    pass


def make_client(access_token: str) -> Client:
    """Build a Box client from a user-supplied developer/app token."""
    auth = OAuth2(client_id=None, client_secret=None, access_token=access_token)
    return Client(auth)


def verify_token(access_token: str) -> bool:
    """Cheap call to confirm the pasted token is valid before the run starts."""
    try:
        client = make_client(access_token)
        client.user().get()
        return True
    except Exception:
        return False


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=20))
def _download_by_id(client: Client, file_id: str, dest_path: str) -> str:
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    with open(dest_path, "wb") as fh:
        client.file(file_id).download_to(fh)
    return dest_path


def _search_file_id(client: Client, code: str) -> Optional[str]:
    """Fallback: search Box for an .mp4 whose name contains the media code."""
    results = client.search().query(
        query=code, file_extensions=["mp4"], type="file", limit=10
    )
    for item in results:
        if code.lower() in item.name.lower() and item.name.lower().endswith(".mp4"):
            return item.id
    return None


def fetch(access_token: str, code: str, file_id: Optional[str]) -> str:
    """Download the .mp4 for `code`. Returns local path or raises BoxError."""
    client = make_client(access_token)
    dest = os.path.join(config.STAGING_DIR, f"{code}.mp4")

    file_id = file_id.strip() if file_id and file_id.strip() else None
    if not file_id:
        file_id = _search_file_id(client, code)
    if not file_id:
        raise BoxError(f"No file found for {code} (no file id and search empty).")

    try:
        return _download_by_id(client, file_id, dest)
    except Exception as e:
        raise BoxError(f"Box download failed for {code} (id={file_id}): {e}") from e
