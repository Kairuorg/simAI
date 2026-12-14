"""Language-aware text folding shared by search (memory) and rule conditions."""

import unicodedata

# Turkish letters to ASCII, after lower-casing ("İ" is handled before lower()).
_FOLD = str.maketrans(
    {"ı": "i", "ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c", "â": "a", "î": "i", "û": "u"}
)


def fold(text: str) -> str:
    """Lower-case and map Turkish letters to ASCII so "Sütsüz", "sutsuz", "SÜTSÜZ" match.

    Python's lower() turns "İ" into "i" + a combining dot; map it to plain "i" first.
    Remaining combining marks are removed.
    """
    lowered = text.replace("İ", "i").replace("I", "i").lower().translate(_FOLD)
    decomposed = unicodedata.normalize("NFKD", lowered)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))
