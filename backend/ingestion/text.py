"""Text utilities shared by parsing, chunking, retrieval and prompting."""

import hashlib
import math
import re
import unicodedata

# pdfium marks a hyphen at a line wrap with U+FFFE ("Undang￾Undang").
_WRAP_HYPHEN = re.compile(r"(?<=\w)￾(?=\w)")
_INVISIBLE = re.compile(r"[­​‌‍⁠﻿￾�]")
_HORIZONTAL_WS = re.compile(r"[ \t\f\v  -   　]+")


def clean_text(value: str) -> str:
    """Normalize unicode artefacts from PDF/HTML extraction without losing structure."""
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = _WRAP_HYPHEN.sub("-", value)
    value = _INVISIBLE.sub("", value)
    value = unicodedata.normalize("NFKC", value)
    value = value.replace("‘", "'").replace("’", "'")
    value = value.replace("“", '"').replace("”", '"')
    value = _HORIZONTAL_WS.sub(" ", value)
    value = re.sub(r" *\n *", "\n", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def collapse_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def estimate_tokens(text: str) -> int:
    """Deterministic token estimate (~3.8 characters per token for Indonesian text).

    A deterministic heuristic keeps chunk boundaries - and therefore content hashes and
    reusable embeddings - identical across machines, which exact tokenizers that may or
    may not be installed would not guarantee.
    """
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 3.8))


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    max_chars = int(max_tokens * 3.8)
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    boundary = max(cut.rfind(". "), cut.rfind("\n"))
    if boundary > max_chars * 0.6:
        cut = cut[: boundary + 1]
    return cut.rstrip() + " …"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_excerpt(text: str, max_chars: int = 320) -> str:
    normalized = collapse_whitespace(text)
    if len(normalized) <= max_chars:
        return normalized
    return normalized[: max_chars - 1].rstrip() + "…"


INDONESIAN_MONTHS = {
    "januari": 1,
    "februari": 2,
    "pebruari": 2,
    "maret": 3,
    "april": 4,
    "mei": 5,
    "juni": 6,
    "juli": 7,
    "agustus": 8,
    "september": 9,
    "oktober": 10,
    "nopember": 11,
    "november": 11,
    "desember": 12,
    # English month names appear on some bilingual pages.
    "january": 1,
    "february": 2,
    "march": 3,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "october": 10,
    "december": 12,
}
