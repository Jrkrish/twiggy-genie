"""Settings. Everything that differs between laptop and live server comes from env vars."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "raw" / "twiggy_genie_v1"


def _database_url() -> str:
    url = os.getenv("DATABASE_URL", f"sqlite:///{ROOT / 'twiggy.db'}")
    # Hosts hand out postgres:// URLs; SQLAlchemy needs the driver named.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _database_url()


def _public_url() -> str:
    """This service's address. /mcp answers 421 to any other hostname, so fall back to what the host tells us."""
    fly_app = os.getenv("FLY_APP_NAME")
    url = (
        os.getenv("PUBLIC_URL")
        or os.getenv("RENDER_EXTERNAL_URL")
        or (f"https://{fly_app}.fly.dev" if fly_app else None)
        or "http://127.0.0.1:8000"
    )
    return url.rstrip("/")


PUBLIC_URL = _public_url()

# Order rules
HIGH_VALUE_LIMIT = 2000  # rupees; above this the user is asked a second time
CONFIRMATION_TTL_SECONDS = 10 * 60
MAX_QUANTITY = 50

# Delivery time model: straight-line km * ROAD_FACTOR at AVG_SPEED_KMPH
ROAD_FACTOR = 1.3
AVG_SPEED_KMPH = 30

# Order simulator: seconds after placing at which each status begins
SIM_STAGES = [
    ("PLACED", 0),
    ("ACCEPTED", 20),
    ("PREPARING", 60),
    ("OUT_FOR_DELIVERY", 240),
    ("DELIVERED", 420),
]

TOKEN_TTL_DAYS = 60

# Default delivery point per city, used when a user has not given a location.
# The eval profile only has a city, and ETA needs a distance.
CITY_CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
CITY_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi", "madras": "Chennai"}


def normalize_city(raw: str) -> str | None:
    key = raw.strip().lower()
    if key in CITY_ALIASES:
        return CITY_ALIASES[key]
    return next((c for c in CITY_CENTRES if c.lower() == key), None)

# Genie's AI. Any provider with an OpenAI-style /chat/completions endpoint works; only these change.
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")
# First choice, then backups for when it is over its limit. The free tier allows 500 requests a day for the Lite
# models but only 20 for the larger ones, and Genie needs two to four per message.
LLM_MODELS = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite,gemini-3.1-flash-lite").split(",")
LLM_API_KEY = os.getenv("LLM_API_KEY") or os.getenv("GEMINI_API_KEY") or ""
MAX_AGENT_STEPS = 8  # AI calls per user message, so a confused model cannot loop forever

# Genie reaches the MCP server over HTTP like any other client, just without leaving this machine.
LOCAL_MCP_URL = f"http://127.0.0.1:{os.getenv('PORT', '8000')}/mcp"
