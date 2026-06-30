"""Publish agent — resumable upload to YouTube (unlisted) + thumbnail.

Raises QuotaExceeded so the orchestrator can reschedule the remaining codes.
"""
from __future__ import annotations
import logging
import time
from dataclasses import dataclass
from typing import Optional
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError

from ..youtube_auth import get_credentials
from .summarize_agent import Summary

logger = logging.getLogger("ess.publish")


class QuotaExceeded(Exception):
    pass


class PublishError(Exception):
    pass


@dataclass
class PublishResult:
    video_id: str
    url: str
    thumbnail_set: bool = False
    thumbnail_error: Optional[str] = None


def _service():
    return build("youtube", "v3", credentials=get_credentials(), cache_discovery=False)


def _is_quota_error(e: HttpError) -> bool:
    try:
        reasons = [d.get("reason", "") for d in e.error_details]  # type: ignore[attr-defined]
    except Exception:
        reasons = []
    blob = str(e)
    if "quotaExceeded" in blob or "uploadLimitExceeded" in blob:
        return True
    return any(r in ("quotaExceeded", "uploadLimitExceeded") for r in reasons)


def _resumable_upload(request):
    """Drive a resumable upload with bounded retries on transient errors."""
    response = None
    retries = 0
    while response is None:
        try:
            status, response = request.next_chunk()
        except HttpError as e:
            if e.resp.status in (500, 502, 503, 504) and retries < 5:
                retries += 1
                time.sleep(2 ** retries)
                continue
            raise
    return response


def publish(video_path: str, thumbnail_path: Optional[str],
            summary: Summary) -> PublishResult:
    yt = _service()
    body = {
        "snippet": {
            "title": summary.title,
            "description": summary.description,
            "tags": summary.tags,
            "categoryId": "29",  # Nonprofits & Activism
        },
        "status": {"privacyStatus": "unlisted", "selfDeclaredMadeForKids": False},
    }
    media = MediaFileUpload(video_path, chunksize=8 * 1024 * 1024, resumable=True)

    try:
        request = yt.videos().insert(
            part="snippet,status", body=body, media_body=media
        )
        response = _resumable_upload(request)
        video_id = response["id"]
        logger.info("uploaded video %s", video_id)

        thumb_set = False
        thumb_err = None
        if thumbnail_path:
            try:
                yt.thumbnails().set(
                    videoId=video_id, media_body=MediaFileUpload(thumbnail_path)
                ).execute()
                thumb_set = True
                logger.info("thumbnail set on %s", video_id)
            except HttpError as te:
                # Thumbnail set can fail (e.g. unverified channel) without
                # failing the upload — but record and log why.
                thumb_err = str(te)
                logger.warning("thumbnail set failed on %s: %s", video_id, te)

        return PublishResult(
            video_id=video_id,
            url=f"https://youtu.be/{video_id}",
            thumbnail_set=thumb_set,
            thumbnail_error=thumb_err,
        )
    except HttpError as e:
        if _is_quota_error(e):
            raise QuotaExceeded(str(e)) from e
        raise PublishError(str(e)) from e
