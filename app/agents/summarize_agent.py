"""Summarize agent — an LLM derives the title, description, and tags.

Title rule:
  - if the item is a narrative STORY  -> write a title from the synopsis
  - otherwise (e.g. a music track)    -> use the title hint verbatim
The model is told both and decides using content_type + synopsis.
"""
from __future__ import annotations
import json
from dataclasses import dataclass
from anthropic import Anthropic

from .. import config
from ..turso import ResolvedMeta


@dataclass
class Summary:
    content_kind: str       # "story" | "music" | "other"
    title: str
    description: str
    tags: list[str]


SYSTEM = """You write YouTube metadata for a media catalog's items.
You are given structured fields for one item. Produce a JSON object only.

Title rules:
- If the item is a narrative STORY (testimony, dramatized account, documentary
  story), write a compelling title (<= 90 chars) FROM THE SYNOPSIS.
- If it is a music track, talk, clip, or anything not a story, use the
  provided title hint VERBATIM as the title (cleaned of trailing codes only).
- Set content_kind to one of: "story", "music", "other".

Description: 2-4 sentence YouTube description grounded ONLY in the given fields.
Do not invent facts (names, places, dates) that are not present.

Tags: 8-15 short lowercase tags relevant to theme, category, language, and topic.

Return ONLY this JSON, no prose, no markdown fences:
{"content_kind": "...", "title": "...", "description": "...", "tags": ["...", ...]}"""


def _build_user(meta: ResolvedMeta) -> str:
    return json.dumps(
        {
            "media_code": meta.media_code,
            "title_hint": meta.title_hint,
            "content_type": meta.content_type,
            "synopsis": meta.synopsis,
            "theme": meta.theme,
            "category": meta.category,
            "language": meta.language,
        },
        ensure_ascii=False,
    )


def summarize(meta: ResolvedMeta) -> Summary:
    client = Anthropic(api_key=config.ANTHROPIC_API_KEY)
    msg = client.messages.create(
        model=config.SUMMARIZE_MODEL,
        max_tokens=1024,
        system=SYSTEM,
        messages=[{"role": "user", "content": _build_user(meta)}],
    )
    text = "".join(b.text for b in msg.content if b.type == "text").strip()
    text = text.replace("```json", "").replace("```", "").strip()
    data = json.loads(text)

    title = (data.get("title") or meta.title_hint or meta.media_code).strip()
    return Summary(
        content_kind=data.get("content_kind", "other"),
        title=title[:100],
        description=(data.get("description") or "").strip(),
        tags=[str(t).strip() for t in data.get("tags", []) if str(t).strip()][:15],
    )
