# Media Publishing Pipeline — Agentic Storage → YouTube

An end-to-end agentic workflow that takes a list of media codes, pulls the
matching videos from cloud storage, derives publishing metadata with an LLM, and
publishes each video to YouTube as unlisted — driven either from a web console
or triggered automatically from a low-code front end backed by a database.

Built with FastAPI, LangGraph, and an LLM agent, deployed on Render.

---

## What it does

Given a batch of media codes matching a fixed pattern (`E-0XXXXX`), the pipeline
runs each code through a four-stage state machine:

1. **Resolve metadata** — look the code up across three database tables in
   priority order and merge the fields (file ID, synopsis, title hint, content
   type, theme, category, language).
2. **Fetch from storage** — resolve the file ID and download the `.mp4` to a
   staging directory, with a filename-search fallback.
3. **Summarize** — an LLM agent writes the YouTube title, description, and tags
   from the synopsis, choosing a story-style title or the verbatim title hint
   based on the content type.
4. **Publish** — resumable upload to YouTube as unlisted, with metadata applied.

Per-code status (success + link, missing, failed, or rescheduled) is streamed
back to the UI as a live per-stage timeline. Codes that hit the YouTube daily
quota are marked `RESCHEDULED` and retried after the quota reset.

## Architecture

```
Front ends
  ├─ Web console (static HTML)              paste codes + storage token, click Run
  └─ Low-code trigger                        Power Apps button → Power Automate flow
        (Power Apps + Power Automate +        reads Dataverse, aggregates codes,
         Dataverse)                           POSTs one batch to the API
        │  HTTP POST { codes[], box_token }
        ▼
FastAPI backend  (Render)
  └─ Run manager        concurrency-limited thread pool, in-memory status registry
        └─ LangGraph state machine, per code:
             resolve_metadata → fetch_box → summarize → publish
                                   │
                                   ▼
             Database (libSQL)   Storage API   LLM   YouTube Data API
```

The per-code workflow is a compiled LangGraph graph; failures short-circuit to
the end with a status and reason, and a progress callback emits per-stage events
that the front end polls and renders.

## Tech stack

- **Backend:** Python, FastAPI, Uvicorn, Pydantic
- **Orchestration:** LangGraph (per-code state machine)
- **LLM:** Anthropic Claude for metadata summarization
- **Data:** Turso / libSQL (three-table priority-merge lookup)
- **Storage:** Box SDK (download), Google API client (YouTube resumable upload + OAuth)
- **Front ends:** static HTML console; low-code trigger (Power Apps + Power Automate + Dataverse)
- **Deploy:** Render (free web service), env-var-injected secrets

## Project layout

```
app/
  config.py            env loading, code regex, table names
  turso.py             three-table priority-order field resolution
  workflow.py          LangGraph state machine (4 stages) + progress events
  runner.py            concurrency, live status registry, quota reschedule, retry
  main.py              FastAPI: /run, /status, /retry, /healthz, /verify-token
  youtube_auth.py      one-time OAuth → token.json (env-var fallback for cloud)
  agents/
    box_agent.py        file ID lookup + download (filename-search fallback)
    summarize_agent.py  LLM → title / description / tags
    publish_agent.py    YouTube resumable upload, unlisted, quota detection
static/
  index.html           web console with live per-stage progress timeline
render.yaml            Render blueprint
requirements.txt
```

## API

| Endpoint            | Method | Purpose                                                 |
|---------------------|--------|---------------------------------------------------------|
| `/run`              | POST   | Start a run. Body: `{ codes[], box_token, dry_run? }`   |
| `/status/{run_id}`  | GET    | Live run status with per-stage step timeline            |
| `/retry/{run_id}`   | POST   | Re-run codes left `RESCHEDULED` by a quota hit          |
| `/verify-token`     | POST   | Validate a storage token before a run                   |
| `/healthz`          | GET    | Health check / warm-up ping                             |

`dry_run: true` validates the token and codes and returns what *would* run,
without downloading or publishing — used to test an automation trigger safely.

## Running locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # fill in the values below
python -m app.youtube_auth    # one-time browser OAuth → token.json

uvicorn app.main:app --reload --port 8000
# open http://localhost:8000
```

Environment variables:

```
TURSO_DATABASE_URL
TURSO_AUTH_TOKEN
ANTHROPIC_API_KEY
# YouTube OAuth: credentials.json + token.json on disk, or injected as
# YOUTUBE_CLIENT_SECRETS_JSON / YOUTUBE_TOKEN_JSON on ephemeral hosts.
MAX_CONCURRENCY=3
```

The storage access token is never stored — it is supplied per run (pasted in the
console, or passed from the trigger) and verified before processing begins.

## Database schema (generic)

The lookup expects three tables, each keyed by `media_code`, queried in priority
order `publish_records → storage_index → source_catalog`. The first non-empty
value per field wins; the file ID is taken only from `storage_index`. Relevant
columns: `media_code`, `file_id`, `synopsis`, `title`, `content_type`, `theme`,
`category`, `language`. Adapt the names in `app/config.py` and `app/turso.py` to
your own schema.

## Low-code trigger (Power Automate + Dataverse)

Besides the web console, the pipeline can be triggered from a low-code front end
so non-developers can launch a batch from a button. The reference integration
uses Microsoft Power Apps, Power Automate, and Dataverse:

1. **Power Apps button** passes a batch selector (e.g. a schedule month) and a
   storage access token into a Power Automate flow via `Run(...)`.
2. **Power Automate flow**:
   - Reads the matching rows from **Dataverse** (`List rows`, filtered by the
     selector).
   - Iterates the rows, extracting and de-duplicating the media codes into a
     single array (a per-row collect → `union` aggregation).
   - Warms the backend with a `GET /healthz` (the free Render instance sleeps
     when idle), then issues **one** `POST /run` with the full code array and the
     storage token.
3. The backend validates and processes the batch exactly as it would from the
   console, returning a `run_id`.

The request body matches the console's:

```json
{ "codes": ["E-012345", "E-067890"], "box_token": "<token>", "dry_run": false }
```

Set `dry_run: true` to validate the wiring end to end (token + codes are checked,
nothing is downloaded or published) before going live. Aggregating to a single
`/run` call — rather than calling per row inside the loop — is what keeps it to
one pipeline run per batch.

## Deploying on Render

The repo includes a `render.yaml` blueprint. Because Render's filesystem is
ephemeral, the YouTube OAuth client and token are injected as environment
variables (`YOUTUBE_CLIENT_SECRETS_JSON`, `YOUTUBE_TOKEN_JSON`) rather than
committed files. The free tier sleeps after idle, so an automation trigger
should warm the service with a `/healthz` ping before posting a run.

## Engineering notes

A few decisions worth calling out:

- **Three-table priority merge.** Metadata is resolved by walking the tables in
  priority order and taking the first non-empty value per field, with the file
  ID sourced only from the authoritative table. Missing IDs are reported, not
  guessed.
- **Secrets never committed or persisted.** Storage tokens are per-run and
  in-memory only; YouTube credentials are injected as env vars on the cloud host.
- **Graceful, observable failures.** Each stage emits a typed step event; the UI
  renders a live timeline, and the backend logs the specific reason for any
  rejection or failure rather than failing silently.
- **Quota-aware.** YouTube's daily upload quota is handled explicitly —
  over-quota codes are marked `RESCHEDULED` and retryable rather than lost.

## License

MIT
