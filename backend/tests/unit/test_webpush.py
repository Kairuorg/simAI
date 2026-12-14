"""Web Push encryption and VAPID: RFC 8291 Appendix A vector and round trips."""

import json
import time

import pytest

from simai.notify import webpush
from simai.notify.push import host_allowed
from tests.support.push_stub import FakePush, decrypt, verify_vapid

# RFC 8291, section 5 and Appendix A.
PLAINTEXT = b"When I grow up, I want to be a watermelon"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"  # gitleaks:allow - RFC 8291 Appendix A test vector
UA_PRIVATE = "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"
UA_PUBLIC = (
    "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
)
AS_PRIVATE = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
AS_PUBLIC = (
    "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8"
)
SALT = "DGv6ra1nlYgDCS1FRnbzlw"
EXPECTED = (
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
    "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
    "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
)


def test_rfc8291_vector() -> None:
    sender = webpush.private_key_from_raw(AS_PRIVATE)
    assert webpush.public_key_of(sender) == AS_PUBLIC
    body = webpush.encrypt(
        PLAINTEXT, UA_PUBLIC, AUTH, sender_key=sender, salt=webpush.b64url_decode(SALT)
    )
    assert webpush.b64url_encode(body) == EXPECTED
    assert len(body) == 144  # the RFC example shows Content-Length 145 before padding
    ua = webpush.private_key_from_raw(UA_PRIVATE)
    assert decrypt(body, ua, webpush.b64url_decode(AUTH)) == PLAINTEXT


def test_random_round_trip_and_fresh_salt() -> None:
    push = FakePush()
    sub = push.new_subscription()
    token = sub["endpoint"].rsplit("/", 1)[1]
    a = webpush.encrypt(b'{"x":1}', sub["keys"]["p256dh"], sub["keys"]["auth"])
    b = webpush.encrypt(b'{"x":1}', sub["keys"]["p256dh"], sub["keys"]["auth"])
    assert a[:16] != b[:16]  # new salt and sender key every message
    assert decrypt(a, push.subs[token].private, push.subs[token].auth) == b'{"x":1}'


@pytest.mark.parametrize(
    ("p256dh", "auth"),
    [
        ("not-base64!!", AUTH),
        (webpush.b64url_encode(b"\x04" + b"\x00" * 64), AUTH),  # not on the curve
        (webpush.b64url_encode(b"\x02" + b"\x01" * 32), AUTH),  # compressed
        (UA_PUBLIC, webpush.b64url_encode(b"short")),
    ],
)
def test_rejects_bad_subscription_keys(p256dh: str, auth: str) -> None:
    with pytest.raises(webpush.WebPushError):
        webpush.encrypt(b"x", p256dh, auth)


def test_rejects_oversized_payload() -> None:
    with pytest.raises(webpush.WebPushError):
        webpush.encrypt(b"x" * (webpush.MAX_PAYLOAD + 1), UA_PUBLIC, AUTH)


def test_vapid_header_verifies() -> None:
    keys = webpush.generate_vapid()
    key = webpush.private_key_from_raw(keys.private_raw)
    endpoint = "https://fcm.googleapis.com/fcm/send/abc"
    header = webpush.vapid_authorization(endpoint, key, "https://simai.example")
    claims = verify_vapid(header, endpoint)
    assert claims["aud"] == "https://fcm.googleapis.com"
    assert claims["k"] == keys.public
    assert 0 < claims["exp"] - time.time() <= 24 * 3600
    # A different key cannot pass as ours.
    other = webpush.private_key_from_raw(webpush.generate_vapid().private_raw)
    forged = webpush.vapid_authorization(endpoint, other, "https://simai.example")
    forged = forged.split(", k=")[0] + f", k={keys.public}"
    with pytest.raises(ValueError, match="signature"):
        verify_vapid(forged, endpoint)


def test_payload_json_is_small() -> None:
    payload = json.dumps({"id": "x" * 36, "title": "t" * 200, "link": "/" + "l" * 199}).encode()
    assert len(payload) < webpush.MAX_PAYLOAD


def test_host_allow_list() -> None:
    hosts = ("fcm.googleapis.com", "*.push.apple.com")
    assert host_allowed("fcm.googleapis.com", hosts)
    assert host_allowed("web.push.apple.com", hosts)
    assert host_allowed("WEB.PUSH.APPLE.COM.", hosts)
    assert not host_allowed("push.apple.com", hosts)  # wildcard needs a subdomain
    assert not host_allowed("web.push.apple.com.evil.example", hosts)
    assert not host_allowed("evilpush.apple.com", hosts)
    assert not host_allowed("fcm.googleapis.com.evil.example", hosts)
