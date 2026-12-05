"""Citation validation and citation payloads.

After generation the answer is checked against the evidence it was given:

* citation markers that do not exist in the evidence are removed;
* regulation numbers and article numbers mentioned in the answer but absent from every
  evidence chunk (text, metadata or succession links) are flagged as unverified - a
  direct guard against fabricated legal references;
* an answer without any citation, while evidence was provided, is flagged - unless it is
  the explicit "no legal basis found" sentence (a refusal, reported as ``is_refusal``).

A cited answer may carry a labelled general-knowledge section ("### Pengetahuan umum
(belum diverifikasi)", answer mode "hybrid"), from its heading to the next heading of the
same or a higher level: the rest of the answer is checked against the evidence, the section
itself like a general-knowledge answer.

General-knowledge answers (``GENERAL_KNOWLEDGE_FALLBACK``) have no evidence and go through
``validate_general_answer`` instead.

``RelevanceFilter`` removes the model's leading ``<relevansi>`` line (ANSWER_RELEVANCE_TAG)
from a streamed answer and parses it.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from backend.ingestion import status as st
from backend.ingestion.legal_metadata import RegulationRef, find_article_refs, find_regulation_refs
from backend.retrieval.types import Candidate, Evidence

_MARKER = re.compile(r"\[(\d{1,3}(?:\s*[,;–-]\s*\d{1,3})*)\]")
_SPACED_MARKER = re.compile(r"[ \t]*" + _MARKER.pattern)
# Core of prompts.NO_EVIDENCE_ANSWER; also matches a refusal the model cut short.
_REFUSAL = re.compile(r"belum\s+menemukan\s+dasar\s+hukum\s+yang\s+cukup", re.IGNORECASE)
# The whole refusal sentence, removed when the same answer turns out to be a general one.
_REFUSAL_SENTENCE = re.compile(
    r"(?:saya\s+)?belum\s+menemukan\s+dasar\s+hukum\s+yang\s+cukup[^.\n]*\.?[ \t]*\n*", re.IGNORECASE
)
MISSING_CITATION_WARNING = "Jawaban tidak menyertakan rujukan ke sumber; verifikasi dengan dokumen asli."
# Headings of a cited answer: Markdown ("### Contoh perhitungan") or a line that is only a bold
# label ("**Pajak yang berlaku**" or "**...:**").
_MARKDOWN_HEADING = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.*?)[ \t#]*$")
_BOLD_LABEL = re.compile(r"^[ \t]*(?:\*\*|__)(.+?)(?:\*\*|__)[ \t]*:?[ \t]*$")
# The general-knowledge section is the heading that starts with its name: "Pengetahuan umum
# (belum diverifikasi)" (prompts.GENERAL_SECTION_HEADING) or the older optional "Catatan umum",
# also as a bare label line ("Pengetahuan umum (belum diverifikasi):"). A sentence that only
# mentions it ("lihat bagian Pengetahuan umum di bawah") is not a heading.
_GENERAL_NAME = re.compile(r"^[*_ \t]*(?:pengetahuan|catatan)[ \t]+umum\b", re.IGNORECASE)
_GENERAL_LABEL = re.compile(
    r"^[ \t]*(?:pengetahuan|catatan)[ \t]+umum[ \t]*(?:\(belum[ \t]+diverifikasi\))?[ \t]*:?[ \t]*$", re.IGNORECASE
)
# A bold label or bare label line is below every Markdown heading level.
_LABEL_LEVEL = 7


@dataclass
class CitationCheck:
    answer: str
    cited_numbers: list[int] = field(default_factory=list)
    invalid_numbers: list[int] = field(default_factory=list)
    unverified_references: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # The answer only says the evidence does not answer the question (no valid citation).
    is_refusal: bool = False
    # The part above the general-knowledge section says the evidence does not answer (cited or not).
    mentions_refusal: bool = False
    # The labelled general-knowledge section(s), heading included, as cleaned ("" when there is none).
    general_section: str = ""


def _heading(line: str) -> tuple[int, bool] | None:
    """(level, names the general-knowledge section) of a heading line; None for other lines."""
    markdown = _MARKDOWN_HEADING.match(line)
    if markdown:
        return len(markdown.group(1)), bool(_GENERAL_NAME.match(markdown.group(2)))
    bold = _BOLD_LABEL.match(line)
    if bold:
        return _LABEL_LEVEL, bool(_GENERAL_NAME.match(bold.group(1)))
    if _GENERAL_LABEL.match(line):
        return _LABEL_LEVEL, True
    return None


def answer_sections(answer: str) -> list[tuple[str, bool]]:
    """The answer as consecutive (text, is the general-knowledge section) pieces, in order. A
    general-knowledge section runs from its heading to the next heading of the same or a higher
    level, so evidence-based sections after it (the model may put it mid-answer) are still
    checked against the evidence."""
    pieces: list[tuple[str, bool]] = []
    current: list[str] = []
    general_level: int | None = None  # the level of the general section's heading while inside it
    for line in answer.splitlines(keepends=True):
        heading = _heading(line.rstrip("\r\n"))
        if heading is not None:
            level, names_general = heading
            ends = general_level is not None and level <= general_level
            if names_general and general_level is None or ends:
                if current:
                    pieces.append(("".join(current), general_level is not None))
                current = []
                general_level = level if names_general else None
        current.append(line)
    if current:
        pieces.append(("".join(current), general_level is not None))
    return pieces


def split_general_section(answer: str) -> tuple[str, str]:
    """(the evidence-based text, the labelled general-knowledge section(s)), each in answer order."""
    sections = answer_sections(answer)
    return (
        "".join(text for text, general in sections if not general),
        "".join(text for text, general in sections if general),
    )


def drop_refusal(answer: str) -> str:
    """The answer without the "belum menemukan dasar hukum" sentence (a general answer does not
    need it: the server's notice already says so)."""
    return _REFUSAL_SENTENCE.sub("", answer, count=1).strip()


def _expand(group: str) -> list[int]:
    numbers: list[int] = []
    for part in re.split(r"\s*[,;]\s*", group):
        if re.search(r"[–-]", part):
            start, end = (int(value) for value in re.split(r"\s*[–-]\s*", part)[:2])
            if 0 < end - start <= 20:
                numbers.extend(range(start, end + 1))
            else:
                numbers.extend([start, end])
        elif part.strip().isdigit():
            numbers.append(int(part))
    return numbers


def validate_answer(answer: str, evidence: list[Evidence], *, is_no_answer: bool = False) -> CitationCheck:
    """Check a cited answer. Its general-knowledge section (``answer_sections``) is not checked
    against the evidence: its ``[n]`` markers are dropped silently and the regulations it names
    that the evidence does not hold are listed as unverified references, without the "tidak
    ditemukan" warning. The answer keeps its order."""
    sections = answer_sections(answer)
    valid = {item.number for item in evidence}
    cited: list[int] = []
    invalid: list[int] = []

    def replace(match: re.Match[str]) -> str:
        numbers = _expand(match.group(1))
        kept = [number for number in numbers if number in valid]
        for number in numbers:
            if number not in valid and number not in invalid:
                invalid.append(number)
        for number in kept:
            if number not in cited:
                cited.append(number)
        return "".join(f"[{number}]" for number in dict.fromkeys(kept))

    pieces: list[tuple[str, bool]] = []
    for text, general in sections:
        if general:
            pieces.append((validate_general_answer(text).answer, True))
        else:
            pieces.append((re.sub(r"[ \t]+([.,;:])", r"\1", _MARKER.sub(replace, text)), False))
    grounded = "".join(text for text, general in pieces if not general)

    known_keys: set[str] = set()
    known_articles: set[str] = set()
    corpus_parts: list[str] = []
    for item in evidence:
        candidate = item.candidate
        if candidate.regulation_key:
            known_keys.add(candidate.regulation_key)
        for text in (candidate.text, candidate.heading, candidate.document_number or "", candidate.title,
                     *(relation["reference"] for relation in item.relations)):
            corpus_parts.append(text)
        for article in (candidate.article, candidate.article_end):
            if article:
                known_articles.add(article.replace("Pasal ", "").upper())
    corpus = "\n".join(corpus_parts)
    known_keys.update(ref.key for ref in find_regulation_refs(corpus))
    known_articles.update(ref.article.upper() for ref in find_article_refs(corpus))

    unverified: list[str] = []
    for ref in find_regulation_refs(grounded):
        if ref.key not in known_keys:
            unverified.append(ref.label)
    for ref in find_article_refs(grounded):
        if ref.article.upper() not in known_articles:
            label = f"Pasal {ref.article}"
            if label not in unverified:
                unverified.append(label)

    mentions_refusal = bool(_REFUSAL.search(grounded))
    is_refusal = not cited and mentions_refusal
    warnings: list[str] = []
    if invalid:
        warnings.append(
            f"{len(invalid)} rujukan tidak valid dihapus dari jawaban (nomor {', '.join(map(str, invalid))})."
        )
    if unverified:
        warnings.append("Rujukan berikut tidak ditemukan dalam sumber yang diambil: " + ", ".join(unverified[:8]) + ".")
    general_section = "".join(text for text, general in pieces if general)
    if evidence and not cited and not is_no_answer and not is_refusal and not general_section.strip():
        warnings.append(MISSING_CITATION_WARNING)
    for label in _labels(general_section, exclude=known_keys):
        if label not in unverified:
            unverified.append(label)
    return CitationCheck(
        "".join(text for text, _ in pieces), cited, invalid, unverified, warnings,
        is_refusal=is_refusal, mentions_refusal=mentions_refusal, general_section=general_section,
    )


def validate_general_answer(answer: str) -> CitationCheck:
    """Check a general-knowledge answer (no evidence was given to the model).

    No ``[n]`` marker can be valid, so any the model wrote is removed silently (with the
    whitespace before it; nothing else in the text is touched). No warnings are produced:
    the whole answer is labelled as unverified. ``unverified_references`` lists the
    regulations the answer names, for display as "belum diverifikasi".
    """
    removed: list[int] = []

    def drop(match: re.Match[str]) -> str:
        removed.extend(_expand(match.group(1)))
        return ""

    cleaned = _SPACED_MARKER.sub(drop, answer)
    return CitationCheck(cleaned, [], list(dict.fromkeys(removed)), _labels(cleaned), [])


def _labels(text: str, *, exclude: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """Labels of the regulations the text names, without those whose key is in ``exclude``."""
    refs: list[RegulationRef] = [ref for ref in find_regulation_refs(text) if ref.key not in exclude]
    return list(dict.fromkeys(ref.label for ref in refs))


# -- relevance line (ANSWER_RELEVANCE_TAG) -------------------------------------------------------

RELEVANCE_OPEN = "<relevansi>"
RELEVANCE_CLOSE = "</relevansi>"
# At most this many characters are held back while the start of the answer may still be the
# relevance line; a line that is still open after that is dropped up to its end.
RELEVANCE_MAX_HOLD = 300
# Decoration a model may put around the line: a code fence, backticks, bold markers.
_HEAD_DECORATION = re.compile(r"\s*(?:`{3}[a-z]*[ \t]*\n?)?[ \t]*[`*]{0,3}[ \t]*", re.IGNORECASE)
_HEAD_LINE = re.compile(
    r"\s*(?P<fence>`{3}[a-z]*[ \t]*\n)?[ \t]*(?P<deco>[`*]{0,3})[ \t]*<relevansi>(?P<body>.*?)</relevansi>"
    r"[ \t]*(?:(?P=deco))?(?(fence)\s*`{3})[ \t]*(?:\r?\n)*",
    re.IGNORECASE | re.DOTALL,
)
_EMPTY = {"", "-", "\u2013", "\u2014", "tidak ada", "none", "nihil"}


@dataclass
class Relevance:
    """The model's own account of its evidence: which numbers answer a part of the question,
    and which parts no evidence answers."""

    evidence: list[int] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)


def parse_relevance(body: str) -> Relevance:
    """Parse the inside of the relevance line: "bukti: 1,3 | celah: tarif PPN; cangkang sawit".
    Tolerant: missing labels, other separators, "-" / "tidak ada" for none."""
    text = " ".join(body.split())
    evidence_part, gaps_part = text, ""
    gap_match = re.search(r"\bcelah\b\s*[:=]?", text, re.IGNORECASE)
    if gap_match:
        evidence_part, gaps_part = text[: gap_match.start()], text[gap_match.end() :]
    evidence_part = re.sub(r"^.*?\bbukti\b\s*[:=]?", "", evidence_part, flags=re.IGNORECASE)
    numbers = list(dict.fromkeys(int(value) for value in re.findall(r"\d{1,3}", evidence_part)))
    gaps = [
        gap.strip(" .|,")
        for gap in re.split(r"[;|]", gaps_part)
        if gap.strip(" .|,").lower() not in _EMPTY
    ]
    return Relevance(evidence=numbers, gaps=gaps)


class RelevanceFilter:
    """Removes the relevance line from a streamed answer and parses it.

    ``feed`` takes each streamed chunk and returns the text that is safe to show; ``finish``
    returns the rest at the end of the stream. The start of the answer is held back only while
    it can still be the relevance line (at most ``RELEVANCE_MAX_HOLD`` characters); ``decided``
    turns true once the line was parsed (``relevance``) or the answer started without it. A
    relevance tag anywhere later in the answer is removed as well, so it never reaches the user.
    """

    def __init__(self, *, max_hold: int = RELEVANCE_MAX_HOLD) -> None:
        self.relevance: Relevance | None = None
        self.decided = False
        self._pending = ""
        self._max_hold = max_hold
        # Inside a relevance line that ran past max_hold without ending: dropped up to its newline.
        self._skipping_line = False
        # A tag was removed at the end of the text so far: the line break after it is still to come.
        self._after_tag = False

    def feed(self, text: str) -> str:
        self._pending += text
        return self._drain(final=False)

    def finish(self) -> str:
        text = self._drain(final=True)
        self.decided = True
        return text

    def _drain(self, *, final: bool) -> str:
        if not self.decided and not self._take_head(final=final):
            return ""
        out: list[str] = []
        while self._pending:
            if self._after_tag:
                self._pending = _without_newline(self._pending)
                self._after_tag = False
                continue
            if self._skipping_line:
                newline = self._pending.find("\n")
                self._pending = "" if newline == -1 else self._pending[newline + 1 :]
                self._skipping_line = newline == -1
                continue
            index = self._pending.find("<")
            if index == -1:
                out.append(self._pending)
                self._pending = ""
                break
            out.append(self._pending[:index])
            self._pending = self._pending[index:]
            step = self._at_angle(final=final)
            if step == "hold":
                break
            if step == "keep":
                out.append("<")
                self._pending = self._pending[1:]
        return "".join(out)

    def _take_head(self, *, final: bool) -> bool:
        """Parse a relevance line at the start of the answer; False while that is undecided.
        A line without its closing tag is left to ``_at_angle``, which ends it at its newline."""
        pending = self._pending
        lower = pending.lower()
        rest = lower[_HEAD_DECORATION.match(pending).end() :]  # type: ignore[union-attr]
        may_wait = not final and len(pending) < self._max_hold
        if not rest or (RELEVANCE_OPEN.startswith(rest) and not rest.startswith(RELEVANCE_OPEN)):
            if may_wait:
                return False  # only whitespace or decoration, or a part of the opening tag, so far
        elif rest.startswith(RELEVANCE_OPEN):
            close = lower.find(RELEVANCE_CLOSE)
            if close == -1:
                body = rest[len(RELEVANCE_OPEN) :]
                one_line = "\n" in body and not body.startswith(("\n", "\r"))
                if may_wait and not one_line:
                    return False  # the line is not complete yet
            else:
                tail = pending[close + len(RELEVANCE_CLOSE) :]
                if may_wait and not tail.strip(" \t\r\n`*"):
                    return False  # the decoration after the line may not be complete yet
                match = _HEAD_LINE.match(pending)
                if match is not None:
                    self.relevance = parse_relevance(match.group("body"))
                    self._pending = pending[match.end() :]
        self.decided = True
        return True

    def _at_angle(self, *, final: bool) -> str:
        """At a "<": "strip" (a relevance tag there was removed), "keep" (an ordinary "<", e.g.
        "x < y") or "hold" (it may still become a tag)."""
        lower = self._pending.lower()
        if lower.startswith(RELEVANCE_CLOSE):  # a stray closing tag (its line stays)
            self._pending = self._pending[len(RELEVANCE_CLOSE) :]
            return "strip"
        if lower.startswith(RELEVANCE_OPEN):
            start = len(RELEVANCE_OPEN)
            close = lower.find(RELEVANCE_CLOSE, start)
            # A one-line tag may lack its closing tag: its line ends it. A tag that opens its own
            # line spans several lines and ends only at the closing tag.
            multiline = lower[start : start + 1] in ("\n", "\r")
            newline = -1 if multiline else lower.find("\n", start)
            ends = [position for position in (close, newline) if position != -1]
            if ends:
                end = min(ends)
                after = end + len(RELEVANCE_CLOSE) if end == close else end
            elif not final and len(self._pending) < self._max_hold:
                return "hold"
            else:  # never ended: drop what was held and, while streaming, the rest of its line
                end = after = len(self._pending)
                self._skipping_line = not final and not multiline
            if self.relevance is None:
                self.relevance = parse_relevance(self._pending[start:end])
            self._remove(after)
            self._after_tag = not self._skipping_line  # skipping the line removes its line break too
            return "strip"
        if RELEVANCE_OPEN.startswith(lower) or RELEVANCE_CLOSE.startswith(lower):
            if not final:
                return "hold"  # "<rel" at the end of the text so far: wait for the rest
            if len(lower) > 1:
                self._pending = ""  # an unfinished tag at the very end is dropped
                return "strip"
        return "keep"

    def _remove(self, length: int) -> None:
        """Drop a removed tag's text and the line break that ends its line."""
        self._pending = self._pending[length:]
        self._after_tag = True


def _without_newline(text: str) -> str:
    """The text after a removed tag, without the line break that ended the tag's line."""
    return text[2:] if text.startswith("\r\n") else text[1:] if text.startswith("\n") else text


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def open_url(candidate: Candidate) -> str | None:
    """Official URL to open for a citation.

    A ``#page=N`` fragment is only added to direct ``.pdf`` links, where browsers' PDF
    viewers honour it; otherwise the official document or page is opened as is.
    """
    base = candidate.file_url or candidate.document_url or candidate.url
    if base and candidate.page_start and re.search(r"\.pdf($|\?)", base, re.IGNORECASE):
        return f"{base}#page={candidate.page_start}"
    return base


def citation_payload(item: Evidence, *, cited: bool) -> dict[str, Any]:
    candidate = item.candidate
    return {
        "number": item.number,
        "chunk_id": str(candidate.chunk_id),
        "document_id": str(candidate.document_id),
        "title": candidate.title,
        "document_number": candidate.document_number,
        "document_type": candidate.document_type,
        "regulation_key": candidate.regulation_key,
        "issuer": candidate.issuer,
        "source": candidate.source_key,
        "source_name": candidate.source_name,
        "source_type": candidate.source_type,
        "status": candidate.status,
        "status_label": st.label(candidate.status),
        "status_basis": candidate.status_basis,
        "is_historical": candidate.is_historical,
        "effective_date": _iso(candidate.effective_date),
        "enactment_date": _iso(candidate.enactment_date),
        "location": candidate.location,
        "parent_context": candidate.parent_context,
        "hierarchy": candidate.hierarchy,
        "article": candidate.article,
        "paragraph": candidate.paragraph,
        "chunk_type": candidate.chunk_type,
        "page_start": candidate.page_start,
        "page_end": candidate.page_end,
        "url": candidate.url,
        "document_url": candidate.document_url,
        "file_url": candidate.file_url,
        "open_url": open_url(candidate),
        "excerpt": " ".join(candidate.text.split())[:420],
        "text": candidate.text[:6000],
        "relations": item.relations,
        "amendments": item.amendments,
        "score": round(candidate.score, 4),
        "cited": cited,
    }


def candidate_payload(candidate: Candidate) -> dict[str, Any]:
    """Payload for near-miss sources shown with a no-answer response."""
    return citation_payload(Evidence(number=0, candidate=candidate), cited=False)
