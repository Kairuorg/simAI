"""Application settings loaded from SIMAI_* environment variables."""

from decimal import Decimal
from enum import StrEnum
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from simai.core.classification import DataClass


class Environment(StrEnum):
    DEV = "dev"
    TEST = "test"
    PROD = "prod"


class ConfigError(RuntimeError):
    """Raised when the configuration is unsafe or incomplete."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SIMAI_", extra="ignore")

    env: Environment = Environment.DEV
    database_url: SecretStr
    # Connection pool per process (API and worker each have one); the worker adds 3
    # per concurrent job on top. PostgreSQL's max_connections (100) must exceed the
    # sum over all processes.
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=10, ge=0, le=50)
    db_pool_timeout_seconds: float = Field(default=30.0, gt=0)
    master_key_file: Path | None = None
    # The URL users open in the browser. Its origin is the only allowed Origin.
    public_url: str = "http://localhost:5173"
    bind_host: str = "127.0.0.1"
    bind_port: int = 8000
    # Must be set explicitly to bind a non-loopback address outside prod
    # (e.g. inside a dev container whose port is published on 127.0.0.1 only).
    allow_insecure_bind: bool = False
    # Peers whose X-Forwarded-For is believed (uvicorn forwarded_allow_ips): the reverse
    # proxy. Without it, every client behind Caddy shares Caddy's address, so one
    # stranger's failed logins would lock the owner out. Comma-separated IPs/CIDRs or "*".
    trusted_proxies: str = "127.0.0.1"
    session_idle_ttl_hours: int = 24 * 7
    session_absolute_ttl_hours: int = 24 * 30
    # Sensitive account changes (second factors, password) need a sign-in or step-up
    # this recent.
    reauth_window_minutes: int = 10
    # Retention (PRIVACY.md). Audit entries younger than 30 days are never deleted (the
    # database trigger enforces that floor whatever this says).
    audit_retention_days: int = Field(default=180, ge=30)
    run_content_retention_days: int = Field(default=30, ge=1)
    run_retention_days: int = Field(default=400, ge=30)  # about 13 months
    session_retention_days: int = Field(default=30, ge=1)
    retention_interval_seconds: float = Field(default=86_400.0, gt=0)
    setup_token_ttl_minutes: int = 60
    log_level: str = "INFO"

    # --- Model providers (Phase 2). Keys come from the environment, never from code. ---
    # The conventional ANTHROPIC_API_KEY is accepted as well as SIMAI_ANTHROPIC_API_KEY.
    anthropic_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("SIMAI_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"),
    )
    anthropic_base_url: str | None = None
    # Highest data class this provider may receive (configuring a cloud key is consent
    # for personal data; confidential/restricted stay local unless raised explicitly).
    anthropic_max_data_class: DataClass = DataClass.PERSONAL
    # OpenAI-compatible endpoint, e.g. Ollama: http://host.docker.internal:11434/v1
    openai_compat_base_url: str | None = None
    openai_compat_api_key: SecretStr | None = None
    openai_compat_max_data_class: DataClass = DataClass.PERSONAL
    default_chat_model: str = "anthropic:claude-opus-5-5"
    # Comma-separated model ids tried in order when the selected model fails.
    chat_fallback_models: str = ""
    model_connect_timeout_seconds: float = 10.0
    # Maximum silence between streamed chunks before the call is treated as timed out.
    model_read_timeout_seconds: float = 120.0

    # --- Run budgets (hard limits enforced in code by the harness). ---
    run_max_iterations: int = Field(default=8, ge=1, le=50)
    run_max_cost_usd: Decimal = Field(default=Decimal("0.50"), ge=0)
    daily_cost_limit_usd: Decimal = Field(default=Decimal("2.00"), ge=0)
    run_wall_clock_seconds: int = Field(default=600, ge=10)
    approval_ttl_minutes: int = Field(default=30, ge=1, le=7 * 24 * 60)
    # Emergency stop: when true, every tool call is denied by the policy engine.
    emergency_stop: bool = False

    # --- Memory (Phase 3). Embeddings default to a local model (ADR-0010). ---
    # "<provider>:<model>"; empty disables embeddings (retrieval falls back to full text).
    embedding_model: str = "openai_compat:bge-m3"
    embedding_dims: int = Field(default=1024, ge=8, le=4096)
    # Embedding a search query happens while the user waits: keep it short.
    embedding_timeout_seconds: float = Field(default=5.0, gt=0)
    memory_context_items: int = Field(default=6, ge=0, le=30)
    memory_context_chars: int = Field(default=4000, ge=0, le=50_000)
    # Background work (ADR-0014). The worker process runs jobs and the scheduler;
    # ``embedded_worker`` runs them inside the API process instead (tests, tiny setups).
    embedded_worker: bool = False
    # Each concurrent job may hold 3 database connections (see core/db.py). With the
    # default pools, 20 jobs need 75 connections in the worker plus 15 in the API,
    # under PostgreSQL's default max_connections of 100.
    worker_concurrency: int = Field(default=4, ge=1, le=20)
    job_lease_seconds: float = Field(default=60.0, ge=1.0)
    worker_poll_seconds: float = Field(default=2.0, gt=0)
    scheduler_tick_seconds: float = Field(default=5.0, gt=0)
    maintenance_interval_seconds: float = Field(default=30.0, gt=0)
    # Proactive engine limits (ADR-0014).
    proactive_max_runs_per_day: int = Field(default=20, ge=0, le=1000)
    # A schedule missed by more than this (e.g. downtime) is skipped, not replayed.
    schedule_catchup_seconds: float = Field(default=3600.0, ge=0)

    # --- Integrations (Phase 5). The operator's own Google OAuth client (web type). ---
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    # Endpoints are configurable only so tests can use a local fake; prod requires https.
    google_auth_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    google_token_url: str = "https://oauth2.googleapis.com/token"  # noqa: S105 - a URL
    google_revoke_url: str = "https://oauth2.googleapis.com/revoke"
    google_userinfo_url: str = "https://openidconnect.googleapis.com/v1/userinfo"
    google_calendar_url: str = "https://www.googleapis.com/calendar/v3"
    google_gmail_url: str = "https://gmail.googleapis.com/gmail/v1"

    # --- Web Push (Phase 6.3) ---
    # Push services a browser subscription may point to. "*.x" matches subdomains of x.
    # Anything else is refused, so SimAI never posts to an arbitrary URL (SSRF).
    webpush_endpoint_hosts: str = (
        "fcm.googleapis.com,updates.push.services.mozilla.com,*.push.services.mozilla.com,"
        "*.push.apple.com,*.notify.windows.com"
    )
    # Plain-http push endpoints: tests and E2E only; refused in prod.
    webpush_allow_http: bool = False
    # VAPID "sub" claim (a mailto: or https: contact URL). Default: the public origin.
    webpush_subject: str | None = None
    webpush_ttl_seconds: int = Field(default=24 * 3600, ge=60, le=4 * 7 * 24 * 3600)
    # --- Outbound requests to owner-chosen URLs: RSS, MCP (Phase 6.4, core/netguard.py) ---
    # Hosts exempt from the "globally routable address" check (e.g. an intranet feed).
    outbound_allow_hosts: str = ""
    # Plain-http feed/MCP URLs: tests and E2E only; refused in prod.
    outbound_allow_http: bool = False
    feeds_max_per_owner: int = Field(default=50, ge=0, le=500)
    # How often a connected account's grant is verified by a refresh.
    integration_health_hours: float = Field(default=6.0, gt=0)

    @property
    def fallback_model_ids(self) -> list[str]:
        return [m.strip() for m in self.chat_fallback_models.split(",") if m.strip()]

    @model_validator(mode="after")
    def _validate(self) -> "Settings":
        parts = urlsplit(self.public_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError("SIMAI_PUBLIC_URL must be an absolute http(s) URL")
        if self.env is Environment.PROD:
            if parts.scheme != "https":
                raise ValueError("SIMAI_PUBLIC_URL must use https in prod")
            if self.master_key_file is None:
                raise ValueError("SIMAI_MASTER_KEY_FILE is required in prod")
            google = (
                self.google_auth_url,
                self.google_token_url,
                self.google_revoke_url,
                self.google_userinfo_url,
                self.google_calendar_url,
                self.google_gmail_url,
            )
            if any(not url.startswith("https://") for url in google):
                raise ValueError("Google endpoints must use https in prod")
            if self.webpush_allow_http:
                raise ValueError("SIMAI_WEBPUSH_ALLOW_HTTP is not allowed in prod")
            if self.outbound_allow_http:
                raise ValueError("SIMAI_OUTBOUND_ALLOW_HTTP is not allowed in prod")
        return self

    @property
    def public_origin(self) -> str:
        parts = urlsplit(self.public_url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def webpush_hosts(self) -> list[str]:
        return [h.strip().lower() for h in self.webpush_endpoint_hosts.split(",") if h.strip()]

    @property
    def outbound_hosts(self) -> frozenset[str]:
        return frozenset(
            h.strip().rstrip(".").lower() for h in self.outbound_allow_hosts.split(",") if h.strip()
        )

    @property
    def webpush_contact(self) -> str:
        return self.webpush_subject or self.public_origin

    @property
    def cookie_secure(self) -> bool:
        return self.public_url.startswith("https://")


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def check_bind_safety(settings: Settings) -> None:
    """Refuse to listen on a non-loopback interface unless it is safe to do so.

    Authentication cannot be disabled in SimAI; this guard additionally ensures
    that a network-reachable instance runs behind HTTPS (prod) or that the
    operator explicitly acknowledged a local-only container setup.
    """
    if is_loopback(settings.bind_host):
        return
    if settings.env is Environment.PROD:
        return  # prod settings validation already enforces https + master key
    if settings.allow_insecure_bind:
        return
    raise ConfigError(
        f"Refusing to bind {settings.bind_host} in {settings.env} mode without HTTPS. "
        "Use 127.0.0.1, run in prod mode behind HTTPS, or set "
        "SIMAI_ALLOW_INSECURE_BIND=true only inside a container whose port is "
        "published on 127.0.0.1."
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # pyright: ignore[reportCallIssue]  # values come from env
