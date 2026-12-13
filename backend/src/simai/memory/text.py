"""Text helpers for memory: validation and search folding."""

import re
import unicodedata

MAX_CONTENT_CHARS = 1000
MAX_PATTERN_CHARS = 200

# Turkish letters to ASCII, after lower-casing ("İ" is handled before lower()).
_FOLD = str.maketrans(
    {"ı": "i", "ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c", "â": "a", "î": "i", "û": "u"}
)
_SPACE = re.compile(r"\s+")


class InvalidMemoryError(ValueError):
    pass


def clean(text: str, *, limit: int = MAX_CONTENT_CHARS) -> str:
    """NFC, single spaces, no control characters; raises if empty or too long."""
    value = _SPACE.sub(" ", unicodedata.normalize("NFC", text)).strip()
    if not value or len(value) > limit:
        raise InvalidMemoryError(f"Text must be 1-{limit} characters")
    if any(unicodedata.category(ch) in {"Cc", "Cf", "Co", "Cs"} for ch in value):
        raise InvalidMemoryError("Text contains control or format characters")
    return value


def fold(text: str) -> str:
    """Lower-case and map Turkish letters to ASCII so "Sütsüz", "sutsuz", "SÜTSÜZ" match.

    Python's lower() turns "İ" into "i" + a combining dot; map it to plain "i" first.
    Remaining combining marks are removed.
    """
    lowered = text.replace("İ", "i").replace("I", "i").lower().translate(_FOLD)
    decomposed = unicodedata.normalize("NFKD", lowered)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


# Function words dropped from search queries (folded forms). With OR-matching they
# would otherwise match almost every memory. Kept short on purpose.
STOPWORDS = frozenset(
    [
        "acaba",
        "ama",
        "ancak",
        "bana",
        "bazi",
        "belki",
        "ben",
        "beni",
        "benim",
        "bile",
        "bir",
        "biraz",
        "birsey",
        "biz",
        "bize",
        "bizim",
        "bu",
        "buna",
        "bunu",
        "bunun",
        "cok",
        "da",
        "daha",
        "de",
        "defa",
        "diye",
        "en",
        "gibi",
        "hangi",
        "hem",
        "hep",
        "her",
        "hic",
        "icin",
        "ile",
        "ise",
        "kadar",
        "kendi",
        "ki",
        "kim",
        "mi",
        "mu",
        "nasil",
        "ne",
        "neden",
        "nedir",
        "nerede",
        "neyi",
        "niye",
        "o",
        "olan",
        "olarak",
        "on",
        "ona",
        "onu",
        "onun",
        "sana",
        "sen",
        "seni",
        "senin",
        "siz",
        "size",
        "sizin",
        "su",
        "sunu",
        "var",
        "ve",
        "veya",
        "ya",
        "yani",
        "yok",
        "zaten",
        "misin",
        "musun",
        "miyim",
        "muyum",
        "mudur",
        "midir",
        "hakkinda",
        "a",
        "about",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "or",
        "so",
        "that",
        "the",
        "this",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
        "you",
        "your",
    ]
)
_WORD = re.compile(r"[\w']+", re.UNICODE)


def query_text(query: str) -> tuple[str, str]:
    """Return (raw, folded) query text with stopwords and very short words removed."""
    kept = [w for w in _WORD.findall(query) if len(w) >= 2 and fold(w).strip("'") not in STOPWORDS]
    raw = " ".join(kept)
    return raw, fold(raw)
