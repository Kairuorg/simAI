"""UUIDv7 generation (RFC 9562). Python 3.13 has no uuid.uuid7()."""

import os
import time
import uuid

_RAND_B_MASK = (1 << 62) - 1


def uuid7() -> uuid.UUID:
    """Return a time-ordered UUIDv7.

    48-bit Unix-millisecond timestamp, 4-bit version (7), 12 random bits,
    2-bit variant (0b10), 62 random bits. Ordering is guaranteed across
    milliseconds, not within the same millisecond.
    """
    unix_ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = (unix_ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= ((rand >> 62) & 0xFFF) << 64
    value |= 0b10 << 62
    value |= rand & _RAND_B_MASK
    return uuid.UUID(int=value)
