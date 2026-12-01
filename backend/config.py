"""Runtime configuration for LifeAnchor backend and optional integrations."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_dotenv(env_path: Path | None = None) -> None:
    """Load key=value pairs from .env into os.environ without overriding existing vars."""
    path = env_path or (ROOT / ".env")
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and not os.environ.get(key):
            os.environ[key] = val


def _read_token_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables and local OAuth token store."""

    # Database: PostgreSQL (RDS) via DATABASE_URL/PGHOST, or SQLite fallback when unset
    database_url: str | None

    # Gmail MCP configuration: "fixture" (default) or "live"
    gmail_mode: str
    gmail_client_id: str | None
    gmail_client_secret: str | None
    gmail_refresh_token: str | None
    gmail_access_token: str | None
    gmail_redirect_uri: str
    gmail_token_file: Path
    gmail_connected_email: str | None
    google_calendar_configured: bool

    # Optional ElevenLabs voice summary integration
    elevenlabs_api_key: str | None
    elevenlabs_voice_id: str
    elevenlabs_model_id: str

    # Optional n8n scheduled follow-up workflow integration
    n8n_webhook_url: str | None
    n8n_api_key: str | None
    n8n_webhook_secret: str | None

    @property
    def gmail_oauth_client_configured(self) -> bool:
        """Return True when Google OAuth client ID and secret are configured."""
        return bool(self.gmail_client_id and self.gmail_client_secret)

    @property
    def gmail_live_configured(self) -> bool:
        """Return True when live Gmail OAuth credentials are present."""
        has_token = bool(self.gmail_access_token)
        has_oauth_refresh = bool(
            self.gmail_client_id and self.gmail_client_secret and self.gmail_refresh_token
        )
        return has_token or has_oauth_refresh

    @property
    def elevenlabs_enabled(self) -> bool:
        """Return True when ElevenLabs is configured and attached."""
        return bool(self.elevenlabs_api_key)

    @property
    def n8n_enabled(self) -> bool:
        """Return True when an n8n webhook URL is configured and attached."""
        return bool(self.n8n_webhook_url)


def get_settings() -> Settings:
    """Load current settings from .env, process environment, and local OAuth token store."""
    load_dotenv()

    token_file = Path(os.environ.get("GMAIL_TOKEN_FILE", str(ROOT / "data" / "gmail_oauth_token.json")))
    token_data = _read_token_file(token_file)

    refresh_token = os.environ.get("GMAIL_REFRESH_TOKEN") or token_data.get("refresh_token") or None
    connected_email = token_data.get("email") or None
    token_scope = str(token_data.get("scope") or "")

    raw_mode = os.environ.get("GMAIL_MODE", "").strip().lower()
    live_ready = bool(
        os.environ.get("GMAIL_ACCESS_TOKEN")
        or (refresh_token and os.environ.get("GMAIL_CLIENT_ID") and os.environ.get("GMAIL_CLIENT_SECRET"))
    )
    if raw_mode == "live" or live_ready:
        mode = "live"
    else:
        mode = "unconfigured"

    db_url = os.environ.get("DATABASE_URL") or None
    if not db_url and os.environ.get("PGHOST"):
        db_url = (
            f"postgresql://{os.environ.get('PGUSER', 'lifeanchor')}"
            f"@{os.environ['PGHOST']}:{os.environ.get('PGPORT', '5432')}"
            f"/{os.environ.get('PGDATABASE', 'lifeanchor')}"
        )

    cal_configured = bool(
        os.environ.get("GOOGLE_CALENDAR_ACCESS_TOKEN")
        or os.environ.get("GOOGLE_CALENDAR_ICS_URL")
        or (live_ready and "calendar.readonly" in token_scope)
    )

    return Settings(
        database_url=db_url,
        gmail_mode=mode,
        gmail_client_id=os.environ.get("GMAIL_CLIENT_ID") or None,
        gmail_client_secret=os.environ.get("GMAIL_CLIENT_SECRET") or None,
        gmail_refresh_token=refresh_token,
        gmail_access_token=os.environ.get("GMAIL_ACCESS_TOKEN") or None,
        gmail_redirect_uri=os.environ.get(
            "GMAIL_REDIRECT_URI", "http://127.0.0.1:8000/api/auth/gmail/callback"
        ),
        gmail_token_file=token_file,
        gmail_connected_email=connected_email,
        google_calendar_configured=cal_configured,
        elevenlabs_api_key=os.environ.get("ELEVENLABS_API_KEY") or None,
        elevenlabs_voice_id=os.environ.get("ELEVENLABS_VOICE_ID", "21m00Tcm4TlvDq8ikWAM"),
        elevenlabs_model_id=os.environ.get("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2"),
        n8n_webhook_url=os.environ.get("N8N_WEBHOOK_URL") or None,
        n8n_api_key=os.environ.get("N8N_API_KEY") or None,
        n8n_webhook_secret=os.environ.get("N8N_WEBHOOK_SECRET") or None,
    )
