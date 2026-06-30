"""Turso access + priority-order field resolution across three catalog tables.

Priority: publish_records  >  storage_index  >  source_catalog
The storage file ID is sourced ONLY from storage_index.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional, Any
import libsql_client

from . import config


@dataclass
class ResolvedMeta:
    media_code: str
    file_id: Optional[str] = None
    synopsis: str = ""
    title_hint: str = ""
    content_type: str = ""
    theme: str = ""
    category: str = ""
    language: str = ""
    raw: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def has_file_id(self) -> bool:
        return bool(self.file_id and str(self.file_id).strip())


def _client() -> libsql_client.Client:
    if not config.TURSO_DATABASE_URL or not config.TURSO_AUTH_TOKEN:
        raise RuntimeError("TURSO_DATABASE_URL / TURSO_AUTH_TOKEN not set in env.")
    # libsql client wants https:// for the sync HTTP transport
    url = config.TURSO_DATABASE_URL.replace("libsql://", "https://")
    return libsql_client.create_client_sync(
        url=url, auth_token=config.TURSO_AUTH_TOKEN
    )


def _row_to_dict(rs) -> Optional[dict[str, Any]]:
    if not rs.rows:
        return None
    cols = rs.columns
    row = rs.rows[0]
    return {cols[i]: row[i] for i in range(len(cols))}


def _fetch_one(client, table: str, code: str) -> Optional[dict[str, Any]]:
    # media_code is the key in all three tables. Quote the table name defensively.
    q = f'SELECT * FROM "{table}" WHERE media_code = ? LIMIT 1'
    rs = client.execute(q, [code])
    return _row_to_dict(rs)


def _first(*vals: Any) -> str:
    for v in vals:
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def resolve(code: str) -> ResolvedMeta:
    """Look the code up in all three tables and merge by priority."""
    with _client() as client:
        pub = _fetch_one(client, config.TBL_YT, code) or {}
        idx = _fetch_one(client, config.TBL_BOX, code) or {}
        cat = _fetch_one(client, config.TBL_SF, code) or {}

    meta = ResolvedMeta(media_code=code, raw={"pub": pub, "idx": idx, "cat": cat})

    # File ID only from storage_index
    meta.file_id = _first(idx.get("file_id"), idx.get("File_ID"))

    # Synopsis: source catalog is authoritative, fall back to publish records
    meta.synopsis = _first(cat.get("synopsis"), pub.get("synopsis"))
    meta.title_hint = _first(
        pub.get("title"), idx.get("title"), cat.get("title")
    )
    meta.content_type = _first(
        pub.get("content_type"), idx.get("content_type"), cat.get("content_type")
    )
    meta.theme = _first(pub.get("theme"), idx.get("theme"), cat.get("theme"))
    meta.category = _first(
        pub.get("category"), idx.get("category"), cat.get("category")
    )
    meta.language = _first(
        pub.get("language"), idx.get("language"), cat.get("language")
    )
    return meta
