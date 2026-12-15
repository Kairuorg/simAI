from simai.mfa import totp

# RFC 6238 appendix B (SHA-1 seed); the 8-digit values' last 6 digits.
RFC_SECRET = b"12345678901234567890"
VECTORS = {59: "287082", 1111111109: "081804", 1234567890: "005924", 2000000000: "279037"}


def test_rfc_6238_vectors() -> None:
    for t, code in VECTORS.items():
        assert totp.code_at(RFC_SECRET, t // 30) == code


def test_window_accepts_one_step_of_drift_only() -> None:
    now = 1234567890.0
    step = int(now // 30)
    for drift in (-1, 0, 1):
        code = totp.code_at(RFC_SECRET, step + drift)
        assert totp.matching_step(RFC_SECRET, code, now, None) == step + drift
    for drift in (-3, 2):
        assert (
            totp.matching_step(RFC_SECRET, totp.code_at(RFC_SECRET, step + drift), now, None)
            is None
        )


def test_a_code_is_never_accepted_twice_or_out_of_order() -> None:
    now = 1234567890.0
    step = int(now // 30)
    code = totp.code_at(RFC_SECRET, step)
    assert totp.matching_step(RFC_SECRET, code, now, last_step=step) is None
    earlier = totp.code_at(RFC_SECRET, step - 1)
    assert totp.matching_step(RFC_SECRET, earlier, now, last_step=step) is None


def test_malformed_codes_are_rejected() -> None:
    for bad in ("", "12345", "1234567", "abcdef", "12 34 5x"):
        assert totp.matching_step(RFC_SECRET, bad, 1234567890.0, None) is None
    code = totp.code_at(RFC_SECRET, 1234567890 // 30)
    assert totp.matching_step(RFC_SECRET, f" {code[:3]} {code[3:]} ", 1234567890.0, None)


def test_uri_and_qr() -> None:
    uri = totp.otpauth_uri(RFC_SECRET, "owner@example.com")
    assert uri.startswith("otpauth://totp/SimAI%3Aowner%40example.com?")
    assert f"secret={totp.to_base32(RFC_SECRET)}" in uri and "issuer=SimAI" in uri
    assert totp.qr_data_uri(uri).startswith("data:image/svg+xml")
