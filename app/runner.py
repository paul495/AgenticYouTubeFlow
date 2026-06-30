"""Run manager: concurrency control, live status registry, quota reschedule.

A "run" processes a batch of codes with a thread pool (MAX_CONCURRENCY). Codes
that hit YouTube quota are marked RESCHEDULED and retried by a background timer
after the next daily reset (midnight US/Pacific).
"""
from __future__ import annotations
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from . import config
from .workflow import run_one

PACIFIC = ZoneInfo("America/Los_Angeles")


@dataclass
class StepEvent:
    stage: str
    state: str       # running | ok | skipped | failed
    detail: str = ""
    at: str = ""


@dataclass
class CodeStatus:
    media_code: str
    status: str = "PENDING"
    stage: str = "queued"
    reason: str = ""
    youtube_url: str = ""
    steps: list = field(default_factory=list)   # list[StepEvent]


@dataclass
class Run:
    run_id: str
    codes: list[str]
    box_token: str
    statuses: dict[str, CodeStatus] = field(default_factory=dict)
    started_at: str = ""
    done: bool = False

    def public(self) -> dict:
        items = []
        for c in self.codes:
            st = self.statuses[c]
            items.append({
                "media_code": st.media_code,
                "status": st.status,
                "stage": st.stage,
                "reason": st.reason,
                "youtube_url": st.youtube_url,
                "steps": [asdict(s) for s in st.steps],
            })
        return {
            "run_id": self.run_id,
            "started_at": self.started_at,
            "done": self.done,
            "items": items,
        }


_RUNS: dict[str, Run] = {}
_LOCK = threading.Lock()


def _next_quota_reset() -> datetime:
    now = datetime.now(PACIFIC)
    tomorrow = (now + timedelta(days=1)).replace(
        hour=0, minute=5, second=0, microsecond=0
    )
    return tomorrow


def _process(run: Run, code: str) -> None:
    st = run.statuses[code]
    st.status = "RUNNING"
    st.steps = []

    def on_step(stage: str, state: str, detail: str = "") -> None:
        # Collapse consecutive updates to the same stage (running -> ok/failed).
        if st.steps and st.steps[-1].stage == stage:
            st.steps[-1].state = state
            if detail:
                st.steps[-1].detail = detail
        else:
            st.steps.append(
                StepEvent(
                    stage=stage,
                    state=state,
                    detail=detail,
                    at=datetime.now(timezone.utc).strftime("%H:%M:%S"),
                )
            )

    try:
        result = run_one(code, run.box_token, on_step=on_step)
        st.status = result.get("status", "FAILED")
        st.stage = result.get("stage", st.stage)
        st.reason = result.get("reason", "")
        st.youtube_url = result.get("youtube_url", "")
    except Exception as e:  # noqa: BLE001
        st.status = "FAILED"
        st.reason = f"Unhandled: {e}"


def _run_batch(run: Run, codes: list[str]) -> None:
    with ThreadPoolExecutor(max_workers=config.MAX_CONCURRENCY) as pool:
        futures = [pool.submit(_process, run, c) for c in codes]
        for f in futures:
            f.result()
    _maybe_schedule_retry(run)


def _maybe_schedule_retry(run: Run) -> None:
    rescheduled = [c for c in run.codes if run.statuses[c].status == "RESCHEDULED"]
    if not rescheduled:
        run.done = True
        return
    reset = _next_quota_reset()
    delay = max(60, (reset - datetime.now(PACIFIC)).total_seconds())
    for c in rescheduled:
        run.statuses[c].reason = (
            f"Quota hit; retry scheduled for {reset.isoformat()} (Pacific)."
        )
    timer = threading.Timer(delay, _run_batch, args=(run, rescheduled))
    timer.daemon = True
    timer.start()


def start_run(codes: list[str], box_token: str) -> str:
    run_id = uuid.uuid4().hex[:12]
    run = Run(
        run_id=run_id,
        codes=codes,
        box_token=box_token,
        started_at=datetime.now(timezone.utc).isoformat(),
    )
    for c in codes:
        run.statuses[c] = CodeStatus(media_code=c)
    with _LOCK:
        _RUNS[run_id] = run

    t = threading.Thread(target=_run_batch, args=(run, codes), daemon=True)
    t.start()
    return run_id


def get_run(run_id: str) -> Optional[Run]:
    return _RUNS.get(run_id)


def retry_rescheduled(run_id: str, box_token: str,
                      include_failed: bool = False) -> tuple[Optional[Run], list[str]]:
    """Re-run the codes in this run that are RESCHEDULED (and optionally FAILED).

    Uses a fresh Box token, since the original may have expired. Returns the run
    and the list of codes being retried (empty if none qualify).
    """
    run = _RUNS.get(run_id)
    if not run:
        return None, []

    targets = {"RESCHEDULED"}
    if include_failed:
        targets.add("FAILED")

    codes = [c for c in run.codes if run.statuses[c].status in targets]
    if not codes:
        return run, []

    run.box_token = box_token
    run.done = False
    for c in codes:
        st = run.statuses[c]
        st.status = "PENDING"
        st.stage = "queued"
        st.reason = ""
        st.youtube_url = ""

    t = threading.Thread(target=_run_batch, args=(run, codes), daemon=True)
    t.start()
    return run, codes
