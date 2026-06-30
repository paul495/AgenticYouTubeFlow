"""FastAPI backend: validate token + codes, kick off a run, stream status."""
from __future__ import annotations
import logging
import os
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, runner
from .agents import box_agent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

app = FastAPI(title="ESS → YouTube Pipeline")

# Frontend is hosted separately (Cloudflare Pages / Vercel), so allow it.
# Set ALLOWED_ORIGINS in env as a comma-separated list of your frontend URLs.
_origins = os.environ.get("ALLOWED_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in _origins if o.strip()],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

STATIC_DIR = os.path.join(os.path.dirname(__file__), "..", "static")


class RunRequest(BaseModel):
    codes: list[str]
    box_token: str
    dry_run: bool = False


class VerifyRequest(BaseModel):
    box_token: str


@app.post("/verify-token")
def verify_token(req: VerifyRequest):
    ok = box_agent.verify_token(req.box_token.strip())
    if not ok:
        raise HTTPException(status_code=400, detail="Box token is invalid or expired.")
    return {"ok": True}


@app.post("/run")
def start(req: RunRequest):
    logging.getLogger("ess.run").info(
        "POST /run received: %d code(s), dry_run=%s, first=%r",
        len(req.codes or []), req.dry_run,
        (req.codes[0] if req.codes else None),
    )
    if not req.box_token.strip():
        raise HTTPException(status_code=400, detail="Box token is required.")
    if not box_agent.verify_token(req.box_token.strip()):
        raise HTTPException(status_code=400, detail="Box token is invalid or expired.")

    seen, codes, invalid = set(), [], []
    for raw in req.codes:
        c = raw.strip().upper()
        if not c:
            continue
        if not config.valid_code(c):
            invalid.append(c)
        elif c not in seen:
            seen.add(c)
            codes.append(c)

    if invalid:
        logging.getLogger("ess.run").warning(
            "Rejected — invalid codes: %s", invalid[:10]
        )
        raise HTTPException(
            status_code=400,
            detail=f"Invalid codes (expected E-0XXXXX): {', '.join(invalid)}",
        )
    if not codes:
        logging.getLogger("ess.run").warning(
            "Rejected — no valid codes. Raw received: %r", req.codes[:10]
        )
        raise HTTPException(status_code=400, detail="No valid codes provided.")

    if req.dry_run:
        # Validate token + codes and report what WOULD run, without downloading
        # or publishing anything. Used to test the trigger plumbing end to end.
        return {
            "dry_run": True,
            "token_valid": True,
            "would_run": len(codes),
            "codes": codes,
        }

    run_id = runner.start_run(codes, req.box_token.strip())
    return {"run_id": run_id, "count": len(codes)}


@app.get("/status/{run_id}")
def status(run_id: str):
    run = runner.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found.")
    return run.public()


class RetryRequest(BaseModel):
    box_token: str
    include_failed: bool = False


@app.post("/retry/{run_id}")
def retry(run_id: str, req: RetryRequest):
    token = req.box_token.strip()
    if not token:
        raise HTTPException(status_code=400, detail="Box token is required.")
    if not box_agent.verify_token(token):
        raise HTTPException(status_code=400, detail="Box token is invalid or expired.")

    run, codes = runner.retry_rescheduled(run_id, token, req.include_failed)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found.")
    if not codes:
        raise HTTPException(
            status_code=400,
            detail="Nothing to retry — no rescheduled codes in this run.",
        )
    return {"run_id": run_id, "retrying": len(codes), "codes": codes}


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
