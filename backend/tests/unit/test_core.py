import json
import logging
import time
import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from simai.core.config import ConfigError, Environment, Settings, check_bind_safety
from simai.core.ids import uuid7
from simai.core.logging import REDACTED, JsonFormatter, redact_text

DB = "postgresql+asyncpg://u:p@localhost/db"


def _settings(**overrides: Any) -> Settings:
    return Settings.model_validate({"database_url": DB, **overrides})


class TestUuid7:
    def test_version_and_variant(self) -> None:
        value = uuid7()
        assert value.version == 7
        assert value.variant == uuid.RFC_4122

    def test_unique(self) -> None:
        assert len({uuid7() for _ in range(10_000)}) == 10_000

    def test_time_ordered_across_milliseconds(self) -> None:
        first = uuid7()
        time.sleep(0.002)
        assert uuid7() > first


class TestRedaction:
    @pytest.mark.parametrize(
        "secret",
        [
            "sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAA",
            "sk-proj-abcdefghijklmnopqrstuvwx",
            "AIzaSyA1234567890abcdefghijklmnopqrstu",
            "ya29.a0AfH6SMBxyz-abc_DEF",
            "1//0gAbCdEfGhIjKlMnOpQrStUvWxYz",
            "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        ],
    )
    def test_known_token_formats_are_redacted(self, secret: str) -> None:
        out = redact_text(f"calling with {secret} now")
        assert secret not in out
        assert REDACTED in out

    def test_bearer_header(self) -> None:
        assert "abc.def" not in redact_text("Authorization: Bearer abc.def")

    def test_key_value_pairs(self) -> None:
        out = redact_text('password=hunter2hunter2 api_key: "xyz123" ok')
        assert "hunter2hunter2" not in out
        assert "xyz123" not in out
        assert "ok" in out

    def test_database_url_password(self) -> None:
        out = redact_text("postgresql+asyncpg://simai:s3cretpw@postgres:5432/simai")
        assert "s3cretpw" not in out
        assert "postgres:5432/simai" in out

    def test_formatter_redacts_message_and_sensitive_extras(self) -> None:
        record = logging.LogRecord(
            "t", logging.INFO, __file__, 1, "key %s", ("sk-" + "a" * 30,), None
        )
        record.api_key = "plain-value"
        record.user_id = "u-1"
        payload = json.loads(JsonFormatter().format(record))
        assert "a" * 30 not in payload["msg"]
        assert payload["api_key"] == REDACTED
        assert payload["user_id"] == "u-1"


class TestSettings:
    def test_dev_defaults(self) -> None:
        s = _settings()
        assert s.public_origin == "http://localhost:5173"
        assert s.cookie_secure is False

    def test_prod_requires_https(self) -> None:
        with pytest.raises(ValidationError):
            _settings(
                env=Environment.PROD,
                public_url="http://x.example",
                master_key_file="/k",
            )

    def test_prod_requires_master_key(self) -> None:
        with pytest.raises(ValidationError):
            _settings(env=Environment.PROD, public_url="https://x.example")

    def test_database_url_is_not_in_repr(self) -> None:
        s = _settings()
        assert "u:p" not in repr(s)


class TestBindGuard:
    def test_loopback_allowed(self) -> None:
        check_bind_safety(_settings(bind_host="127.0.0.1"))

    def test_public_bind_refused_in_dev(self) -> None:
        with pytest.raises(ConfigError):
            check_bind_safety(_settings(bind_host="0.0.0.0"))  # noqa: S104

    def test_explicit_ack_allows_container_bind(self) -> None:
        check_bind_safety(
            _settings(bind_host="0.0.0.0", allow_insecure_bind=True)  # noqa: S104
        )

    def test_prod_bind_allowed(self) -> None:
        check_bind_safety(
            _settings(
                env=Environment.PROD,
                public_url="https://x.example",
                master_key_file="/k",
                bind_host="0.0.0.0",  # noqa: S104
            )
        )
