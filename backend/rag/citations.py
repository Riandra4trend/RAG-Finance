"""Citation validation and citation payloads.

After generation the answer is checked against the evidence it was given:

* citation markers that do not exist in the evidence are removed;
* regulation numbers and article numbers mentioned in the answer but absent from every
  evidence chunk (text, metadata or succession links) are flagged as unverified - a
  direct guard against fabricated legal references;
* an answer without any citation, while evidence was provided, is flagged - unless it is
  the explicit "no legal basis found" sentence (a refusal, reported as ``is_refusal``).

General-knowledge answers (``GENERAL_KNOWLEDGE_FALLBACK``) have no evidence and go through
``validate_general_answer`` instead.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from backend.ingestion import status as st
from backend.ingestion.legal_metadata import find_article_refs, find_regulation_refs
from backend.retrieval.types import Candidate, Evidence

_MARKER = re.compile(r"\[(\d{1,3}(?:\s*[,;–-]\s*\d{1,3})*)\]")
_SPACED_MARKER = re.compile(r"[ \t]*" + _MARKER.pattern)
# Core of prompts.NO_EVIDENCE_ANSWER; also matches a refusal the model cut short.
_REFUSAL = re.compile(r"belum\s+menemukan\s+dasar\s+hukum\s+yang\s+cukup", re.IGNORECASE)
MISSING_CITATION_WARNING = "Jawaban tidak menyertakan rujukan ke sumber; verifikasi dengan dokumen asli."


@dataclass
class CitationCheck:
    answer: str
    cited_numbers: list[int] = field(default_factory=list)
    invalid_numbers: list[int] = field(default_factory=list)
    unverified_references: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # The answer only says the evidence does not answer the question (no valid citation).
    is_refusal: bool = False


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

    cleaned = _MARKER.sub(replace, answer)
    cleaned = re.sub(r"[ \t]+([.,;:])", r"\1", cleaned)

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
    for ref in find_regulation_refs(cleaned):
        if ref.key not in known_keys:
            unverified.append(ref.label)
    for ref in find_article_refs(cleaned):
        if ref.article.upper() not in known_articles:
            label = f"Pasal {ref.article}"
            if label not in unverified:
                unverified.append(label)

    is_refusal = not cited and bool(_REFUSAL.search(cleaned))
    warnings: list[str] = []
    if invalid:
        warnings.append(
            f"{len(invalid)} rujukan tidak valid dihapus dari jawaban (nomor {', '.join(map(str, invalid))})."
        )
    if unverified:
        warnings.append("Rujukan berikut tidak ditemukan dalam sumber yang diambil: " + ", ".join(unverified[:8]) + ".")
    if evidence and not cited and not is_no_answer and not is_refusal:
        warnings.append(MISSING_CITATION_WARNING)
    return CitationCheck(cleaned, cited, invalid, unverified, warnings, is_refusal=is_refusal)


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
    references = list(dict.fromkeys(ref.label for ref in find_regulation_refs(cleaned)))
    return CitationCheck(cleaned, [], list(dict.fromkeys(removed)), references, [])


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
