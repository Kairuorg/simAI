"""Application settings loaded from SIMAI_* environment variables."""

from enum import StrEnum
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    master_key_file: Path | None = None
    # The URL users open in the browser. Its origin is the only allowed Origin.
    public_url: str = "http://localhost:5173"
    bind_host: str = "127.0.0.1"
    bind_port: int = 8000
    # Must be set explicitly to bind a non-loopback address outside prod
    # (e.g. inside a dev container whose port is published on 127.0.0.1 only).
    allow_insecure_bind: bool = False
    session_idle_ttl_hours: int = 24 * 7
    session_absolute_ttl_hours: int = 24 * 30
    setup_token_ttl_minutes: int = 60
    log_level: str = "INFO"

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
        return self

    @property
    def public_origin(self) -> str:
        parts = urlsplit(self.public_url)
        return f"{parts.scheme}://{parts.netloc}"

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
