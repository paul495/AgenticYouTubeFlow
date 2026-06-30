"""Central configuration loaded from environment variables."""
import os
import re
from dotenv import load_dotenv

load_dotenv()

MEDIA_CODE_RE = re.compile(r"^E-0\d{5}$")

TURSO_DATABASE_URL = os.environ.get("TURSO_DATABASE_URL", "")
TURSO_AUTH_TOKEN = os.environ.get("TURSO_AUTH_TOKEN", "")

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

YOUTUBE_CLIENT_SECRETS = os.environ.get("YOUTUBE_CLIENT_SECRETS", "credentials.json")
YOUTUBE_TOKEN_FILE = os.environ.get("YOUTUBE_TOKEN_FILE", "token.json")

MAX_CONCURRENCY = int(os.environ.get("MAX_CONCURRENCY", "5"))

STAGING_DIR = os.environ.get("STAGING_DIR", "staging")
THUMBNAIL_DIR = os.environ.get("THUMBNAIL_DIR", "thumbnails")

# Table names (priority order high → low for field resolution)
TBL_YT = "publish_records"
TBL_BOX = "storage_index"
TBL_SF = "source_catalog"

SUMMARIZE_MODEL = "claude-sonnet-4-6"
GEMINI_IMAGE_MODEL = "gemini-2.5-flash-image"


def valid_code(code: str) -> bool:
    return bool(MEDIA_CODE_RE.match(code.strip()))
