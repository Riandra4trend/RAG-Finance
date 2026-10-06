"""Word normalisation, stems, vocabulary matching and word statistics.

Users write "pajaknya", "PPN-nya", "disewa" or "Rp100 juta"; the index (Postgres
``indonesian``, a Snowball stemmer) stores "pajak", "ppn", "sewa" and "100". This module
brings a question closer to that form:

- ``normalize_text`` lowercases, strips clitics and separates "Rp" from amounts;
- ``stem`` is the Postgres lexeme of a word (the same Snowball algorithm, via the pure
  Python ``snowballstemmer``; clitic stripping when it is not installed);
- ``TextIndex`` / ``compile_term`` match glossary vocabulary against a question, and
- ``df_ratio`` says how common a word is in a domain's chunks (``LEXEME_STATS_PATH``, built
  by ``backend/scripts/build_lexeme_stats.py``; a measured built-in list when the file is
  missing).

It is used for matching and for choosing full-text concepts only: the question itself is
never rewritten. ``ConceptSpec`` is the contract between query understanding (which
concepts a question needs), full-text search (which of them to require) and the gate.
"""

import functools
import json
import logging
import re
import threading
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

try:
    import snowballstemmer
except ImportError:  # pragma: no cover - declared in requirements.txt; clitic stripping is the fallback
    snowballstemmer = None

logger = logging.getLogger(__name__)

# Particles first, then possessives, as the Snowball Indonesian stemmer does ("bukunyalah" -> "buku").
_PARTICLES = ("kah", "lah", "pun")
_POSSESSIVES = ("nya", "ku", "mu")
# Shorter remainders are usually whole words ("punya", "hanya", "buku", "umum").
MIN_STEM_CHARS = 4

_RP_AMOUNT = re.compile(r"\brp\.?\s*(?=\d)")
_HYPHEN_CLITIC = re.compile(r"(?<=[a-z0-9])-(?:nya|lah|kah|pun|ku|mu)(?![a-z0-9])")
_WORD = re.compile(r"(?<![a-z0-9])[a-z]+(?![a-z0-9])")


def strip_clitics(word: str) -> str:
    """A lowercase word without its clitics: "pajaknya" -> "pajak", "apakah" stays (3 letters
    would remain). The particle (-kah/-lah/-pun) goes first, then the possessive
    (-nya/-ku/-mu), each only when at least ``MIN_STEM_CHARS`` letters remain."""
    for clitics in (_PARTICLES, _POSSESSIVES):
        for clitic in clitics:
            if word.endswith(clitic) and len(word) - len(clitic) >= MIN_STEM_CHARS:
                word = word[: -len(clitic)]
                break
    return word


def normalize_text(text: str) -> str:
    """Lowercased text for matching: single spaces, "Rp100.000.000" -> "rp 100.000.000" (the
    amount stays one number), "PPN-nya" -> "ppn" and clitics stripped from every word
    ("pajaknya" -> "pajak"). Punctuation is kept, so clauses can still be split."""
    lowered = " ".join(text.lower().split())
    lowered = _RP_AMOUNT.sub("rp ", lowered)
    lowered = _HYPHEN_CLITIC.sub("", lowered)
    return _WORD.sub(lambda match: strip_clitics(match.group()), lowered)


# -- stems -------------------------------------------------------------------------------------

_local = threading.local()  # Snowball stemmer objects keep state between calls: one per thread


def _stemmer():  # noqa: ANN202
    stemmer = getattr(_local, "stemmer", None)
    if stemmer is None:
        stemmer = _local.stemmer = snowballstemmer.stemmer("indonesian")
    return stemmer


@functools.lru_cache(maxsize=65536)
def stem(word: str) -> str:
    """The Postgres ``indonesian`` lexeme of a lowercase word: "perusahaan" -> "usaha",
    "pajaknya" -> "pajak", "berikat" -> "ikat". Numbers and words with digits ("pph21") are
    not stemmed (Postgres maps them to the ``simple`` dictionary)."""
    if not word.isalpha():
        return word
    if snowballstemmer is None:
        return strip_clitics(word)
    return _stemmer().stemWord(word)


def is_base(word: str) -> bool:
    """A word that is its own stem ("sewa", "pajak", "bayar"), unlike a derived one
    ("persewaan", "pendapatan", "pembiayaan")."""
    return word.isalpha() and stem(word) == word


# -- vocabulary matching ------------------------------------------------------------------------

# Words and numbers of normalised text; a number keeps its separators ("100.000.000", "2,5")
# and letters and digits are split ("pph21" -> "pph", "21") so "PPh21" matches "pph 21".
_MATCH_TOKEN = re.compile(r"[a-z]+|\d+(?:[.,]\d+)*")
# A glossary term with this separator is matched when every component occurs in one clause
# ("sewa + ruko": "Ruko saya disewa sebuah PT"); a term without it is a phrase.
CO_OCCURRENCE = " + "

# A compiled term: its components, each a tuple of word keys ("~" + stem or "=" + word).
CompiledTerm = tuple[tuple[str, ...], ...]


def match_tokens(text: str) -> list[str]:
    """The words and numbers of ``text`` as ``TextIndex`` sees them (normalised)."""
    return _MATCH_TOKEN.findall(normalize_text(text))


@functools.lru_cache(maxsize=32768)
def compile_term(term: str, exact: frozenset[str] = frozenset()) -> CompiledTerm:
    """A glossary term as word keys. A base word matches any word with its stem ("sewa":
    "disewa", "persewaan"; "pajak": "perpajakan"); a derived word only itself with clitics
    ("pendapatan" is not "dapat", "pembayaran" is not "bayar"), and so does a base word listed
    in ``exact`` (e.g. "kredit", whose derivation "dikreditkan" means input tax crediting)."""
    components = []
    for component in term.split(CO_OCCURRENCE):
        keys = tuple(
            f"~{word}" if is_base(word) and word not in exact else f"={word}"
            for word in match_tokens(component)
        )
        if keys:
            components.append(keys)
    return tuple(components)


def term_words(term: CompiledTerm) -> set[str]:
    """The stems of a compiled term's words (to know which question words it accounts for)."""
    return {stem(key[1:]) if key[0] == "=" else key[1:] for component in term for key in component}


class TextIndex:
    """The words of a text, clause by clause, for glossary matching (``find``)."""

    __slots__ = ("_clause", "_keys", "_positions", "clauses")

    def __init__(self, clauses: Sequence[str] | str) -> None:
        self.clauses = [clauses] if isinstance(clauses, str) else list(clauses)
        self._keys: list[tuple[str, str]] = []
        self._clause: list[int] = []
        self._positions: dict[str, list[int]] = {}
        for number, clause in enumerate(self.clauses):
            for token in match_tokens(clause):
                keys = (f"={token}", f"~{stem(token)}")
                for key in keys:
                    self._positions.setdefault(key, []).append(len(self._keys))
                self._keys.append(keys)
                self._clause.append(number)

    def find(self, term: CompiledTerm) -> set[int]:
        """The clauses (numbers) where the term occurs: its phrase, or every component of a
        co-occurrence term within one clause."""
        found: set[int] | None = None
        for component in term:
            clauses = self._phrase_clauses(component)
            found = clauses if found is None else found & clauses
            if not found:
                return set()
        return found or set()

    def contains(self, term: CompiledTerm) -> bool:
        return bool(self.find(term))

    def _phrase_clauses(self, keys: tuple[str, ...]) -> set[int]:
        clauses: set[int] = set()
        size = len(self._keys)
        for start in self._positions.get(keys[0], ()):
            clause = self._clause[start]
            if clause in clauses or start + len(keys) > size:
                continue
            if all(
                self._clause[start + offset] == clause and key in self._keys[start + offset]
                for offset, key in enumerate(keys[1:], start=1)
            ):
                clauses.add(clause)
        return clauses


# -- word statistics -------------------------------------------------------------------------------

# Measured with ts_stat in the tax domain (111,872 chunks, 2026-09): the words too common to
# require, used while LEXEME_STATS_PATH has not been built. Keys are lexemes (stems).
HIGH_DF_WORDS: dict[str, dict[str, float]] = {
    "tax": {
        "pajak": 0.878, "tentu": 0.48, "usaha": 0.38, "barang": 0.26, "lain": 0.24, "bayar": 0.23,
        "kena": 0.23, "jual": 0.18, "jasa": 0.153,
    },
}


@dataclass(frozen=True)
class LexemeStats:
    """Chunks per domain and, per lexeme, how many of them contain it (``ts_stat`` ndoc).
    Lexemes in fewer than ``min_ndoc`` chunks are not stored: they count as rare (0)."""

    chunks: dict[str, int]
    lexemes: dict[str, dict[str, int]]
    min_ndoc: int = 1

    def ratio(self, domain: str, lexeme: str) -> float | None:
        """Share of the domain's chunks that contain the lexeme; None for a domain not counted."""
        total = self.chunks.get(domain)
        if not total:
            return None
        return self.lexemes.get(domain, {}).get(lexeme, 0) / total

    @classmethod
    def from_json(cls, data: dict) -> "LexemeStats":
        domains = data.get("domains") or {}
        return cls(
            chunks={name: int(entry.get("chunks") or 0) for name, entry in domains.items()},
            lexemes={name: {str(k): int(v) for k, v in (entry.get("lexemes") or {}).items()}
                     for name, entry in domains.items()},
            min_ndoc=int(data.get("min_ndoc") or 1),
        )


# The statistics file is looked at again (its modification time) at most this often, so a file
# built or rebuilt while the backend runs is used within this time, without a restart.
STATS_RECHECK_SECONDS = 60.0
# path -> (last checked, modification time or None when missing, statistics)
_loaded_stats: dict[str, tuple[float, float | None, "LexemeStats | None"]] = {}
_stats_lock = threading.Lock()


def load_lexeme_stats(path: str) -> LexemeStats | None:
    """The statistics file; None while it is missing or unreadable. It is parsed again only when
    its modification time changes, checked at most every STATS_RECHECK_SECONDS."""
    now = time.monotonic()
    cached = _loaded_stats.get(path)
    if cached is not None and now - cached[0] < STATS_RECHECK_SECONDS:
        return cached[2]
    with _stats_lock:
        try:
            modified: float | None = Path(path).stat().st_mtime
        except OSError:
            modified = None
        cached = _loaded_stats.get(path)
        if cached is not None and cached[1] == modified:
            stats = cached[2]
        elif modified is None:
            logger.info("lexeme_stats_missing", extra={"path": path})
            stats = None
        else:
            stats = _read_stats(path)
        _loaded_stats[path] = (now, modified, stats)
        return stats


def _read_stats(path: str) -> LexemeStats | None:
    try:
        return LexemeStats.from_json(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        logger.warning("lexeme_stats_unreadable", extra={"path": path, "error": str(exc)[:200]})
        return None


def lexeme_stats() -> LexemeStats | None:
    """The statistics at LEXEME_STATS_PATH (``Settings.lexeme_stats_file``)."""
    from backend.config.settings import get_settings

    return load_lexeme_stats(get_settings().lexeme_stats_file)


def high_df_ratio() -> float:
    """KEYWORD_HIGH_DF_RATIO: concepts more common than this only rank, never filter."""
    from backend.config.settings import get_settings

    return get_settings().keyword_high_df_ratio


# The default of ``stats`` arguments: the statistics at LEXEME_STATS_PATH (None: the built-in list only).
FROM_SETTINGS: LexemeStats | None = LexemeStats(chunks={}, lexemes={})


def df_ratio(domain: str, word: str, *, stats: LexemeStats | None = FROM_SETTINGS) -> float | None:
    """How common a word is in the domain's chunks (0..1), matched by lexeme ("perusahaan" is
    "usaha"); None when unknown (no statistics for the domain and not in HIGH_DF_WORDS)."""
    if stats is FROM_SETTINGS:
        stats = lexeme_stats()
    lexeme = stem(word.lower())
    ratio = stats.ratio(domain, lexeme) if stats is not None else None
    return HIGH_DF_WORDS.get(domain, {}).get(lexeme) if ratio is None else ratio


def phrase_df(domain: str, phrase: str, *, stats: LexemeStats | None = FROM_SETTINGS) -> float | None:
    """Estimated share of chunks containing a phrase: the product of its words' ratios (the
    words are assumed independent), None when a word is unknown."""
    ratio = 1.0
    words = [word for word in re.split(r"[\s/-]+", phrase.lower()) if word]
    for word in words:
        value = df_ratio(domain, word, stats=stats)
        if value is None:
            return None
        ratio *= value
    return ratio if words else None


def concept_df(domain: str, alternatives: Iterable[str], *, stats: LexemeStats | None = FROM_SETTINGS) -> float | None:
    """Estimated share of chunks matching any alternative: the most common one (a lower bound
    of the union), None when any alternative is unknown."""
    values = [phrase_df(domain, alternative, stats=stats) for alternative in alternatives]
    if not values or any(value is None for value in values):
        return None
    return max(values)  # type: ignore[type-var]


# -- concepts --------------------------------------------------------------------------------------

ConceptKind = Literal["topic", "implied", "word", "number"]


@dataclass(frozen=True)
class ConceptSpec:
    """One concept of a question for full-text search: any of its alternatives satisfies it.

    ``kind``: "topic" (a glossary canonical the evidence must cover), "implied" (searched for,
    never required by the sufficiency gate), "word" (a content word of the question) or
    "number" (a cited article or regulation number).
    """

    # Equivalent phrases, most specific first: ("pajak penghasilan pasal 23", "pph 23").
    alternatives: tuple[str, ...]
    kind: ConceptKind
    # Share of the domain's chunks that contain it (LEXEME_STATS_PATH); None = unknown.
    df: float | None = None
    # Too common to require (df above KEYWORD_HIGH_DF_RATIO): it ranks, but never filters.
    optional: bool = False

    def terms(self) -> list[list[str]]:
        """The alternatives as token lists, the concept format of ``search.build_concept_queries``."""
        return [alternative.split() for alternative in self.alternatives if alternative.split()]

    @classmethod
    def from_terms(cls, terms: list[list[str]], kind: ConceptKind) -> "ConceptSpec":
        """From the token-list format of ``query_understanding.keyword_concepts``."""
        return cls(alternatives=tuple(" ".join(words) for words in terms if words), kind=kind)
