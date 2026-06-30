"""Per-code LangGraph state machine.

Stages: resolve_metadata -> fetch_box -> summarize -> publish
Each stage updates the shared CodeState; failures short-circuit to the end with
a status and reason. quotaExceeded surfaces as status RESCHEDULED so the
scheduler can retry the code after the daily reset.
"""
from __future__ import annotations
import logging
import os
from typing import Optional, TypedDict
from langgraph.graph import StateGraph, END

from . import turso, config
from .agents import box_agent, summarize_agent, publish_agent

logger = logging.getLogger("ess.workflow")


class CodeState(TypedDict, total=False):
    media_code: str
    box_token: str
    stage: str
    status: str            # PENDING | RUNNING | SUCCESS | MISSING | FAILED | RESCHEDULED
    reason: str
    meta: object           # ResolvedMeta
    video_path: str
    summary: object        # Summary
    youtube_url: str
    on_step: object        # callable(stage, state, detail) or None


def _emit(state: CodeState, stage: str, step_state: str, detail: str = "") -> None:
    cb = state.get("on_step")
    if cb:
        try:
            cb(stage, step_state, detail)
        except Exception:  # never let progress reporting break the run
            pass


def n_resolve(state: CodeState) -> CodeState:
    state["stage"] = "resolve_metadata"
    _emit(state, "resolve_metadata", "running")
    meta = turso.resolve(state["media_code"])
    state["meta"] = meta
    if not meta.has_file_id:
        state["status"] = "MISSING"
        state["reason"] = "No file id in storage_index for this code."
        _emit(state, "resolve_metadata", "failed", "No file id found in storage_index.")
    else:
        _emit(state, "resolve_metadata", "ok",
              f"file id {meta.file_id}; synopsis {len(meta.synopsis)} chars.")
    return state


def n_fetch(state: CodeState) -> CodeState:
    state["stage"] = "fetch_box"
    _emit(state, "fetch_box", "running")
    meta = state["meta"]
    try:
        path = box_agent.fetch(state["box_token"], meta.media_code, meta.file_id)
        state["video_path"] = path
        size = os.path.getsize(path) if os.path.exists(path) else 0
        _emit(state, "fetch_box", "ok", f"Downloaded {size // (1024*1024)} MB.")
    except box_agent.BoxError as e:
        state["status"] = "MISSING"
        state["reason"] = str(e)
        _emit(state, "fetch_box", "failed", str(e))
    return state


def n_summarize(state: CodeState) -> CodeState:
    state["stage"] = "summarize"
    _emit(state, "summarize", "running")
    try:
        summary = summarize_agent.summarize(state["meta"])
        state["summary"] = summary
        _emit(state, "summarize", "ok",
              f"{summary.content_kind}: \u201c{summary.title}\u201d, "
              f"{len(summary.tags)} tags.")
    except Exception as e:
        state["status"] = "FAILED"
        state["reason"] = f"Summarize failed: {e}"
        _emit(state, "summarize", "failed", str(e))
    return state


def n_publish(state: CodeState) -> CodeState:
    state["stage"] = "publish"
    code = state["media_code"]
    _emit(state, "publish", "running")
    try:
        result = publish_agent.publish(
            state["video_path"], None, state["summary"]
        )
        state["youtube_url"] = result.url
        state["status"] = "SUCCESS"
        logger.info("[%s] published %s", code, result.url)
        _emit(state, "publish", "ok", result.url)
        _cleanup(state)
    except publish_agent.QuotaExceeded:
        state["status"] = "RESCHEDULED"
        state["reason"] = "YouTube daily quota exceeded; will retry after reset."
        logger.warning("[%s] quota exceeded", code)
        _emit(state, "publish", "failed", "Quota exceeded; rescheduled.")
    except Exception as e:
        state["status"] = "FAILED"
        state["reason"] = f"Publish failed: {e}"
        logger.error("[%s] publish failed: %s", code, e)
        _emit(state, "publish", "failed", str(e))
    return state


def _cleanup(state: CodeState) -> None:
    p = state.get("video_path")
    if p and os.path.exists(p):
        try:
            os.remove(p)
        except OSError:
            pass


def _gate(state: CodeState) -> str:
    """Stop early if a node set a terminal status."""
    return "stop" if state.get("status") in {"MISSING", "FAILED"} else "go"


def build_graph():
    g = StateGraph(CodeState)
    g.add_node("resolve_metadata", n_resolve)
    g.add_node("fetch_box", n_fetch)
    g.add_node("summarize", n_summarize)
    g.add_node("publish", n_publish)

    g.set_entry_point("resolve_metadata")
    g.add_conditional_edges("resolve_metadata", _gate, {"go": "fetch_box", "stop": END})
    g.add_conditional_edges("fetch_box", _gate, {"go": "summarize", "stop": END})
    g.add_conditional_edges("summarize", _gate, {"go": "publish", "stop": END})
    g.add_edge("publish", END)
    return g.compile()


GRAPH = build_graph()


def run_one(media_code: str, box_token: str, on_step=None) -> CodeState:
    state: CodeState = {
        "media_code": media_code,
        "box_token": box_token,
        "status": "RUNNING",
        "stage": "queued",
        "reason": "",
        "on_step": on_step,
    }
    return GRAPH.invoke(state)
