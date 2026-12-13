import re

import pytest

from simai.api.ratelimit import RateLimiter
from simai.auth import passwords, tokens


class TestPasswords:
    def test_hash_is_argon2id_and_verifies(self) -> None:
        h = passwords.hash_password("correct horse battery")
        assert h.startswith("$argon2id$")
        assert passwords.verify_password(h, "correct horse battery")
        assert not passwords.verify_password(h, "wrong horse battery")

    def test_missing_user_never_verifies(self) -> None:
        assert not passwords.verify_password(None, "simai-dummy-password-for-timing")

    def test_garbage_hash_does_not_raise(self) -> None:
        assert not passwords.verify_password("not-a-hash", "whatever-password")

    @pytest.mark.parametrize("pw", ["short", "x" * 257])
    def test_policy(self, pw: str) -> None:
        with pytest.raises(passwords.PasswordPolicyError):
            passwords.hash_password(pw)


class TestTokens:
    def test_setup_code_format(self) -> None:
        code = tokens.new_setup_code()
        assert re.fullmatch(r"([A-HJKMNP-Z2-9]{4}-){3}[A-HJKMNP-Z2-9]{4}", code)

    def test_setup_code_normalization(self) -> None:
        assert tokens.normalize_setup_code(" abcd-efgh ") == "ABCD-EFGH"

    def test_digest_is_stable_and_not_plaintext(self) -> None:
        t = tokens.new_token()
        assert tokens.digest(t) == tokens.digest(t)
        assert t not in tokens.digest(t)


class TestRateLimiter:
    def test_blocks_after_limit_and_reset(self) -> None:
        rl = RateLimiter(max_events=3, window_seconds=60)
        assert all(rl.hit("k") for _ in range(3))
        assert not rl.hit("k")
        assert rl.hit("other")
        rl.reset("k")
        assert rl.hit("k")
