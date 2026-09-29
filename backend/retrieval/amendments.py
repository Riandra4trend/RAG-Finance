"""Amendment-aware evidence: the amended wording of articles in (or cited by) the evidence.

Laws are amended by restating articles inside a later regulation. UU HPP (UU 7/2021),
for instance, restates Pasal 17 of UU PPh inside its host article "Pasal 3" with the 22%
corporate rate, while UU 36/2008 still reads 28%. When the selected evidence holds such
an article, or cites it by name ("tarif Pasal 17 ayat (1) huruf a Undang-Undang Pajak
Penghasilan"), the restating chunks of the latest amending regulation found are added and
both sides are linked, so the prompt says which wording is older.

    selected evidence ─► targets: (regulation, article) of each chunk, and articles its
                         text cites together with a named regulation
                      ─► one SQL query (search.amendment_lineage_chunks): the article's
                         body chunks in the target and in later regulations linked to it
                         (or to what it amends) by amends / amended_by / revokes, or by a
                         chunker host label "(mengubah X)"
                      ─► restatement check per amending document and host article: the
                         chunk is embedded in a host article ("Pasal 3 › Pasal 17"); a host
                         label "(mengubah X)" must name the target's lineage; a regulation
                         linked only as "revokes" needs such a label (a replacing regulation
                         numbers its own articles); a lower-ranked regulation (PMK) never
                         amends a higher one (PP, UU); a regulation out of force in every
                         source is skipped; most of the older wording's vocabulary recurs in
                         a stretch of the restatement about as long as the older article
                         (a labelled restatement, whose identity the label confirms, may
                         rewrite more)
                      ─► latest amending regulation wins; one source copy (as the context
                         dedupe does); the chunk(s) covering the older chunks, in rank order:
                         at most CHUNKS_PER_ARTICLE per article and
                         CONTEXT_MAX_AMENDMENT_CHUNKS in all
                      ─► inserted before the older wording, on top of the retrieved
                         selection; the lowest-ranked evidence is displaced only to stay
                         within CONTEXT_MAX_TOKENS

The sources may not index (or link) every amendment, so the notes speak of the latest
amendment found, never of the wording in force. Everything is deterministic (ties are
broken by regulation key, source and chunk order) and every decision is recorded in the
retrieval trace (``trace["amendments"]``).
"""

import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from backend.config.settings import Settings
from backend.ingestion.legal_metadata import RegulationRef, find_regulation_refs
from backend.retrieval.context import Selection
from backend.retrieval.glossary import STOPWORDS
from backend.retrieval.search import LineageChunk
from backend.retrieval.types import Candidate, Evidence

MAX_TARGETS = 12  # (regulation, article) pairs looked up per question
MAX_CITED_TARGETS = 2  # of which articles the evidence only cites
CHUNKS_PER_ARTICLE = 2  # amending chunks per article (one ayat and its continuation)
# Share of the older wording's vocabulary that must recur in the restating text. Measured
# on the indexed tax laws (KUP, PPh, PPN, Cukai and their amendments, 276 articles):
# restatements of the same law score median 0.80 (80% reach 0.6; the rest were rewritten
# wholesale), the same article number of another law at most 0.52 (median 0.2).
MIN_RESTATEMENT_OVERLAP = 0.6
# A restatement whose host label "(mengubah X)" names the target's law is that article by
# metadata; the vocabulary only has to show it is not a misparse. Every labelled group of
# the core tax laws scoring 0.3-0.6 is the same article rewritten (e.g. UU HPP deleting
# PPN exemptions from UU PPN Pasal 4A: 0.58; UU 28/2007 rewriting KUP Pasal 2: 0.32).
LABELLED_MIN_OVERLAP = 0.3
# A later regulation of the lineage whose candidate restatement scores this much, though
# not enough to accept it, may have rewritten the article after the accepted one (PMK
# 47/2024 restating PMK 70/2017 Pasal 33 scores 0.54 while PMK 19/2018 passes): the
# accepted one is then not presented as the latest amendment. The same article number of
# another law scores below this in the core tax laws once restatements are chained.
DOUBT_OVERLAP = 0.4
MIN_REFERENCE_WORDS = 12  # too little older text to judge a restatement
MIN_EXTRA_COVERAGE = 0.1  # a second chunk must add this share of the older chunk's wording
REMOVED_REASON = "amendment_displaced"

_ARTICLE = re.compile(r"^Pasal \d+[A-Z]?$")
_WORD = re.compile(r"[a-z]+")
# Frequent in every legal text, so they say nothing about which article it is.
_LEGAL_WORDS = frozenset(
    "pasal ayat huruf angka ketentuan sebagaimana dimaksud tersebut berlaku undang peraturan nomor tahun "
    "diatur lebih lanjut dengan".split()
)
_PARAGRAPH = re.compile(r"\((\d+)([a-z]?)\)")
_CITED = re.compile(
    r"\bPasal\s+(?P<article>\d+[A-Z]?)\b"
    r"(?:\s*(?:,|dan|atau)?\s*ayat\s*\((?P<paragraph>\d+[a-z]?)\))*"
    r"(?:\s+huruf\s+[a-z]\b)?(?:\s+angka\s+\d+\b)?"
    # a lookahead, so the next citation in the same sentence is still found
    r"\s+(?=(?P<statute>(?:Undang[-\s]+Undang|UU|Peraturan\s+Pemerintah|PP|Perppu|Peraturan\s+Menteri|PMK)\b.{0,100}))",
    re.IGNORECASE,
)
_FIRST_PARAGRAPH = re.compile(r"ayat\s*\((\d+[a-z]?)\)", re.IGNORECASE)
_AYAT_MARK = re.compile(r"(?<![A-Za-z] )(?<![A-Za-z])\((\d{1,3}[a-z]?)\)")
# A chunk that is only the lead-in of the next amendment ("Ketentuan Pasal 18 diubah
# sehingga berbunyi sebagai berikut:"), left behind by the chunker.
_INSTRUCTION_ONLY = re.compile(r"\b(?:diubah|disisipkan|ditambah|dihapus)\b.*sebagai\s+berikut\s*:?\s*$", re.I | re.S)
_AMENDED_LABEL = re.compile(r"\(mengubah\s+(?P<law>[^)]+)\)")
_RELATION_STRENGTH = {"amends": 3, "partially_revokes": 2, "revokes": 1}
# Hierarchy of regulations (UU 12/2011 Pasal 7): a regulation is amended by one of its own
# rank (a PMK does not amend a PP or a UU, nor a UU a PMK). Ministerial and agency
# regulations rank below these.
_TYPE_RANK = {"UU": 0, "PERPU": 0, "PP": 1, "PERPRES": 2}
_OTHER_RANK = 3


@dataclass
class Target:
    """An article of a regulation that the evidence holds or cites."""

    regulation_key: str
    article: str
    trigger: str  # "evidence": a selected chunk holds the article; "cited": a chunk cites it
    paragraph: str | None = None  # the ayat concerned, e.g. "1" or "2a"
    holding: list[Candidate] = field(default_factory=list)
    citing: list[Candidate] = field(default_factory=list)

    @property
    def host_law(self) -> str | None:
        """The law the held article belongs to when the evidence is an embedded restatement
        ("Pasal 111 (mengubah UU 7 Tahun 1983) › Pasal 4" → "UU:7:1983")."""
        laws = sorted({_amended_key(candidate.parent_context) for candidate in self.holding} - {None})
        return laws[0] if len(laws) == 1 else None


@dataclass
class Amendment:
    """The amended wording of a target article in a later regulation."""

    target: Target
    amending_key: str
    relation: str
    overlap: float
    chunks: list[Candidate]  # the amended wording now in the evidence (added or already there)
    added: list[Candidate]
    superseded: list[uuid.UUID]  # evidence chunks with the older wording of the article
    considered: list[dict[str, Any]] = field(default_factory=list)  # restatement candidates, for the trace
    # an older chunk points to the amended wording only when that wording covers it (its
    # vocabulary recurs at this share): the added chunks may hold another ayat
    threshold: float = MIN_RESTATEMENT_OVERLAP
    asked: bool = False  # the question names the target regulation itself
    as_of: int | None = None  # historical question: amendments up to this year only


# -- targets --------------------------------------------------------------------------------


def collect_targets(selected: list[Candidate]) -> list[Target]:
    """(regulation, article) pairs: the articles the evidence holds (rank order), then up
    to MAX_CITED_TARGETS articles its text cites together with a named regulation."""
    targets: dict[tuple[str, str], Target] = {}
    cited = 0
    for candidate in selected:
        if (
            candidate.regulation_key
            and candidate.article
            and _ARTICLE.match(candidate.article)
            and candidate.chunk_type in {"body", "elucidation"}
        ):
            key = (candidate.regulation_key, candidate.article)
            target = targets.get(key)
            if target is None:
                target = targets[key] = Target(candidate.regulation_key, candidate.article, "evidence")
            elif target.trigger == "cited":
                target.trigger = "evidence"
            if target.paragraph is None:
                target.paragraph = _paragraph_start(candidate.paragraph)
            target.holding.append(candidate)
        if candidate.chunk_type in {"preamble", "closing", "abstract"}:
            continue  # "Mengingat: Pasal 5 ayat (1) UUD 1945 ..." is no reference to apply
        for regulation_key, article, paragraph in cited_articles(candidate.text):
            if regulation_key == candidate.regulation_key:
                continue
            key = (regulation_key, article)
            if key not in targets:
                if cited >= MAX_CITED_TARGETS:
                    continue
                cited += 1
                targets[key] = Target(regulation_key, article, "cited", paragraph=paragraph)
            if all(existing.chunk_id != candidate.chunk_id for existing in targets[key].citing):
                targets[key].citing.append(candidate)
    ordered = sorted(targets.values(), key=lambda target: target.trigger != "evidence")  # stable: rank order
    return ordered[:MAX_TARGETS]


def cited_articles(text: str) -> list[tuple[str, str, str | None]]:
    """Articles cited together with the regulation that holds them, e.g. "tarif Pasal 17
    ayat (1) huruf a Undang-Undang Pajak Penghasilan" → ("UU:7:1983", "Pasal 17", "1").
    References inside the same regulation ("... dalam Pasal 5") are not targets."""
    found: list[tuple[str, str, str | None]] = []
    for match in _CITED.finditer(" ".join(text.split())):
        refs = find_regulation_refs(match.group("statute"))
        if not refs or refs[0].start != 0:
            continue
        paragraph = _FIRST_PARAGRAPH.search(match.group(0))
        item = (refs[0].key, f"Pasal {match.group('article').upper()}", paragraph.group(1) if paragraph else None)
        if item[:2] not in {existing[:2] for existing in found}:
            found.append(item)
    return found


def lookup_keys(targets: list[Target]) -> list[tuple[str, str, int, str]]:
    """(key, article, year, host law key or "") for search.amendment_lineage_chunks."""
    return [
        (target.regulation_key, target.article, _key_year(target.regulation_key) or 0, target.host_law or "")
        for target in targets
    ]


# -- planning -------------------------------------------------------------------------------


def plan_amendments(
    targets: list[Target],
    rows: list[LineageChunk],
    selected: list[Candidate],
    *,
    max_chunks: int,
    reference_year: int | None = None,
    asked: frozenset[str] | set[str] = frozenset(),
    skipped: list[dict[str, Any]] | None = None,
) -> list[Amendment]:
    """Decide, per target, which later restatement (if any) joins the evidence.

    ``reference_year`` (historical questions) ignores amendments made after that year:
    the older wording is then the one that applied. ``asked`` are the regulations the
    question names by number: their older wording is what the user asks about.
    ``skipped`` collects the targets left without a note because a later regulation may
    have rewritten the article (for the trace).
    """
    by_target: dict[tuple[str, str], list[LineageChunk]] = {}
    for row in rows:
        by_target.setdefault((row.target_key, row.candidate.article or ""), []).append(row)
    in_evidence = {candidate.chunk_id for candidate in selected}
    amendments: list[Amendment] = []
    budget = max(0, max_chunks)
    for target in targets:  # older wording in the evidence first (rank order), then cited articles
        lineage = by_target.get((target.regulation_key, target.article), [])
        if not lineage:
            continue
        amendment = _plan_one(target, lineage, selected, in_evidence, budget, reference_year, skipped)
        if amendment is None:
            continue
        amendment.asked = target.regulation_key in asked
        amendment.as_of = reference_year
        budget -= len(amendment.added)
        in_evidence.update(candidate.chunk_id for candidate in amendment.added)
        amendments.append(amendment)
    return amendments


@dataclass
class Reference:
    """The older wording of the target article in one document and host."""

    vocabulary: set[str]
    chunk_ids: list[uuid.UUID]
    document_id: uuid.UUID
    size: int  # chunks compared


@dataclass
class Restatement:
    """The chunks of one amending document that restate the target article under one host."""

    overlap: float
    chunks: list[Candidate]
    host: str
    relations: set[str]
    labelled: bool = False  # the host label "(mengubah X)" names the target's law

    @property
    def regulation_key(self) -> str:
        return self.chunks[0].regulation_key or ""

    @property
    def enacted(self) -> date:
        return _enacted(self.chunks[0]) or date.min

    @property
    def threshold(self) -> float:
        return LABELLED_MIN_OVERLAP if self.labelled else MIN_RESTATEMENT_OVERLAP

    @property
    def accepted(self) -> bool:
        return self.overlap >= self.threshold


def restatements(
    target: Target, lineage: list[LineageChunk], *, reference_year: int | None = None
) -> tuple[list[Restatement], list[Reference]]:
    """Every later restatement of the target article, scored against the older wording
    (accepted or not), and the older-wording references it was compared with."""
    originals = _unique([row.candidate for row in lineage if row.role == "original"])
    references = _references(target, originals)
    if not references:
        return [], []
    since = max(
        (day for day in (_enacted(candidate) for candidate in [*target.holding, *originals]) if day),
        default=_year_start(_key_year(target.regulation_key)),
    )
    rank = _rank(target.regulation_key)
    family = {key for key in lineage[0].family if _rank(key) == rank} | {target.regulation_key}
    host_laws = {_amended_key(candidate.parent_context) for candidate in target.holding} - {None}
    allowed_laws = host_laws or family
    # Sources disagree on status (one marks an amended law "Dicabut"): a regulation is out
    # of force only when every indexed copy says so.
    in_force = {
        row.candidate.regulation_key for row in lineage if row.role == "amending" and not row.candidate.is_historical
    }

    groups: dict[tuple[uuid.UUID, str], Restatement] = {}
    for row in lineage:
        candidate = row.candidate
        if row.role != "amending" or not candidate.parent_context or not candidate.regulation_key:
            continue  # an article not embedded in a host article is the regulation's own
        enacted = _enacted(candidate)
        if enacted is None or (since and enacted <= since):
            continue
        if reference_year and candidate.year and candidate.year > reference_year:
            continue
        if _rank(candidate.regulation_key) != rank:
            continue  # a PMK does not amend a PP or a UU (a noisy relation may say so)
        if candidate.regulation_key not in in_force:
            continue
        law = _amended_key(candidate.parent_context)
        if law and law not in allowed_laws:
            continue  # restates the same article number of another law
        if (row.relation or "amends") != "amends" and not law:
            continue  # a replacing regulation numbers its own articles; its "Pasal 12" is not ours
        # The path up to the host ("BAB III Pajak Penghasilan › Pasal 3"): one omnibus
        # restates several laws, and a misparsed host may span chapters.
        host = (candidate.hierarchy or "").rsplit("›", 1)[0].strip()
        group = groups.setdefault(
            (candidate.document_id, host), Restatement(0.0, [], host, set(), labelled=law is not None)
        )
        if all(existing.chunk_id != candidate.chunk_id for existing in group.chunks):
            group.chunks.append(candidate)
        group.relations.add(row.relation or "amends")

    result = sorted(groups.values(), key=lambda group: _group_order(group.chunks))
    for group in result:
        group.chunks.sort(key=lambda candidate: candidate.chunk_index)
    # In date order, a restatement is compared with the older wording and with the accepted
    # restatements before it: UU HPP rewrote UU PPh Pasal 17 as restated by UU 36/2008 (0.9
    # alike), not the 1983 text (0.58), and must not lose to UU 36/2008 for that.
    earlier: list[tuple[date, Reference]] = []
    for group in sorted(result, key=lambda group: (group.enacted, _group_order(group.chunks))):
        chain = [*references, *(reference for day, reference in earlier if day < group.enacted)]
        group.overlap = max(_window_overlap(reference, group.chunks) for reference in chain)
        if group.accepted:
            vocabulary = _vocabulary(" ".join(candidate.text for candidate in group.chunks))
            earlier.append((group.enacted, Reference(vocabulary, [], group.chunks[0].document_id, len(group.chunks))))
    return result, references


def _plan_one(
    target: Target,
    lineage: list[LineageChunk],
    selected: list[Candidate],
    in_evidence: set[uuid.UUID],
    budget: int,
    reference_year: int | None,
    skipped: list[dict[str, Any]] | None = None,
) -> Amendment | None:
    groups, references = restatements(target, lineage, reference_year=reference_year)
    considered = [
        {
            "regulation_key": group.regulation_key,
            "document": group.chunks[0].document_number or group.chunks[0].title,
            "source": group.chunks[0].source_key,
            "host": group.host,
            "overlap": round(group.overlap, 3),
            "labelled": group.labelled,
            "accepted": group.accepted,
        }
        for group in groups
    ]
    accepted = [group for group in groups if group.accepted]
    if not accepted:
        return None
    relations: dict[str, set[str]] = {}
    for group in groups:
        relations.setdefault(group.regulation_key, set()).update(group.relations)

    # The latest amending regulation wins; among its copies (sources), the one already in
    # the evidence, else one in force, else the closest to the older wording (cleanest text).
    amending_key = max(accepted, key=lambda group: (group.enacted, group.regulation_key)).regulation_key
    options = [group for group in accepted if group.regulation_key == amending_key]
    latest = max(group.enacted for group in options)
    doubts = [
        group for group in groups
        if group.regulation_key != amending_key and group.enacted > latest and group.overlap >= DOUBT_OVERLAP
    ]
    if doubts:  # a later regulation may have rewritten the article: name no amendment as the latest
        if skipped is not None:
            skipped.append({
                "regulation_key": target.regulation_key, "article": target.article, "trigger": target.trigger,
                "accepted_key": amending_key, "later_key": doubts[-1].regulation_key,
                "later_overlap": round(max(group.overlap for group in doubts), 3), "considered": considered[:8],
            })
        return None
    options.sort(key=lambda group: (
        not any(candidate.chunk_id in in_evidence for candidate in group.chunks),
        group.chunks[0].is_historical,
        -round(group.overlap, 3),
        -group.chunks[0].authority,
        group.chunks[0].source_key,
        str(group.chunks[0].document_id),
    ))
    chosen = options[0]
    group = chosen.chunks
    present = [candidate for candidate in group if candidate.chunk_id in in_evidence]
    room = min(budget, max(0, CHUNKS_PER_ARTICLE - len(present)))
    older = [candidate.text for candidate in target.holding if candidate.chunk_type == "body"]
    wanted = (
        closest_chunks(group, older, CHUNKS_PER_ARTICLE, threshold=chosen.threshold) if older else []
    ) or covering_chunks(group, target.paragraph, CHUNKS_PER_ARTICLE)
    added = [candidate for candidate in wanted if candidate.chunk_id not in in_evidence][:room]
    chunks = sorted([*present, *added], key=lambda candidate: candidate.chunk_index)
    if not chunks:
        return None

    # The older wording in the evidence: the target's copies that the restatement matches
    # (with their elucidation), and verified restatements by earlier amending regulations.
    selected_ids = {candidate.chunk_id for candidate in selected}
    superseded: list[uuid.UUID] = []
    matched_documents: set[uuid.UUID] = set()
    for reference in references:  # amended by the chosen restatement or one it builds on
        if any(_window_overlap(reference, other.chunks) >= other.threshold for other in accepted):
            matched_documents.add(reference.document_id)
            superseded.extend(chunk_id for chunk_id in reference.chunk_ids if chunk_id in selected_ids)
    superseded.extend(
        candidate.chunk_id for candidate in target.holding
        if candidate.chunk_type == "elucidation" and candidate.document_id in matched_documents
    )
    for earlier in accepted:
        if earlier.regulation_key != amending_key and earlier.enacted < chosen.enacted:
            superseded.extend(candidate.chunk_id for candidate in earlier.chunks if candidate.chunk_id in selected_ids)
    superseded = list(dict.fromkeys(superseded))
    relation = max(relations.get(amending_key, {"amends"}), key=lambda name: _RELATION_STRENGTH.get(name, 0))
    return Amendment(
        target=target,
        amending_key=amending_key,
        relation=relation,
        overlap=chosen.overlap,
        chunks=chunks,
        added=added,
        superseded=superseded,
        considered=considered,
        threshold=chosen.threshold,
    )


def closest_chunks(
    group: list[Candidate], older: list[str], limit: int, *, threshold: float = MIN_RESTATEMENT_OVERLAP
) -> list[Candidate]:
    """The restating chunks that cover the older chunks' wording, the highest-ranked older
    chunk first: greedily the best match (a chunk with one of its ayat first), then a chunk
    adding at least MIN_EXTRA_COVERAGE of that wording (the older chunk may span two chunks
    of the new text, e.g. the rate table and the corporate rate), then the next older chunk
    that the picked chunks do not cover yet (see ``covers``)."""
    remaining = _substantive(group)
    picked: list[Candidate] = []
    words: set[str] = set()
    for text in older:
        wording, marks = _vocabulary(text), _ayat_marks(text)
        if not wording or covers(text, picked, threshold=threshold):
            continue
        while remaining and len(picked) < limit:
            gains = [
                (bool(marks & _ayat_marks(candidate.text)), len((_vocabulary(candidate.text) & wording) - words),
                 candidate)
                for candidate in remaining
            ]
            _shares, gain, best = max(gains, key=lambda item: (item[0], item[1], -item[2].chunk_index))
            if gain == 0 or (picked and gain < MIN_EXTRA_COVERAGE * len(wording)):
                break
            picked.append(best)
            words |= _vocabulary(best.text)
            remaining = [candidate for candidate in remaining if candidate.chunk_id != best.chunk_id]
        if len(picked) >= limit:
            break
    return sorted(picked, key=lambda candidate: candidate.chunk_index)


def covers(older_text: str, current: list[Candidate], *, threshold: float = MIN_RESTATEMENT_OVERLAP) -> bool:
    """Whether the amended chunks restate this older chunk. When it holds numbered ayat,
    they must hold one of them (generic words alone, "tarif", "penghasilan kena pajak",
    would let UU PPh Pasal 17 ayat (4) "cover" the ayat (1) rate table), and the shared
    ayat locates the wording, which only needs LABELLED_MIN_OVERLAP of its vocabulary
    (a 1983 ayat rewritten by later laws); otherwise its vocabulary must recur at
    ``threshold``."""
    if not current:
        return False
    marks = _ayat_marks(older_text)
    if marks:
        if not marks & set().union(*(_ayat_marks(candidate.text) for candidate in current)):
            return False
        threshold = min(threshold, LABELLED_MIN_OVERLAP)
    vocabulary = set().union(*(_vocabulary(candidate.text) for candidate in current))
    return _containment(_vocabulary(older_text), vocabulary) >= threshold


def covering_chunks(group: list[Candidate], paragraph: str | None, limit: int) -> list[Candidate]:
    """The chunk holding the ayat concerned (the article's start when unknown) and the
    continuation chunks after it, up to ``limit``."""
    chunks = _substantive(group)
    if not chunks or limit <= 0:
        return []
    start = 0
    wanted = _paragraph_order(paragraph)
    if wanted is not None:
        for index, candidate in enumerate(chunks):
            begins = _paragraph_order(_paragraph_start(candidate.paragraph))
            if begins is not None and begins <= wanted:
                start = index
            elif begins is not None and begins > wanted:
                break
    picked = [chunks[start]]
    for candidate in chunks[start + 1:]:
        if len(picked) >= limit or candidate.paragraph or candidate.chunk_index != picked[-1].chunk_index + 1:
            break
        picked.append(candidate)
    return picked


# -- applying ---------------------------------------------------------------------------------


def apply_amendments(selection: Selection, amendments: list[Amendment], *, settings: Settings) -> list[Candidate]:
    """Insert the added chunks before the older wording (or the chunk citing it).

    The added chunks come on top of the retrieved selection (CONTEXT_MAX_CHUNKS limits
    retrieval; at most CONTEXT_MAX_AMENDMENT_CHUNKS are added), so the retrieved evidence
    is kept. CONTEXT_MAX_TOKENS is the hard limit: above it the lowest-ranked evidence not
    linked to an amendment is displaced, and when only linked evidence is left, the last
    added chunks are dropped instead. Returns the displaced candidates (also listed first
    in ``selection.removed``).
    """
    order = list(selection.selected)
    protected: set[uuid.UUID] = set()
    for amendment in amendments:
        protected.update(amendment.superseded)
        protected.update(candidate.chunk_id for candidate in amendment.target.citing)
        protected.update(candidate.chunk_id for candidate in amendment.chunks)
    for amendment in amendments:
        if not amendment.added:
            continue
        anchors = set(amendment.superseded) | {candidate.chunk_id for candidate in amendment.target.citing}
        position = next((index for index, item in enumerate(order) if item.chunk_id in anchors), len(order))
        order[position:position] = amendment.added

    displaced: list[Candidate] = []
    tokens = sum(candidate.token_count for candidate in order)
    while order and tokens > settings.context_max_tokens:
        victim = next((item for item in reversed(order) if item.chunk_id not in protected), None)
        if victim is not None:
            displaced.append(victim)
        else:
            owner = next((amendment for amendment in reversed(amendments) if amendment.added), None)
            if owner is None:
                break
            victim = owner.added.pop()
            owner.chunks = [candidate for candidate in owner.chunks if candidate.chunk_id != victim.chunk_id]
        order = [item for item in order if item.chunk_id != victim.chunk_id]
        tokens -= victim.token_count
    amendments[:] = [amendment for amendment in amendments if amendment.chunks]
    selection.removed[:0] = [{"chunk_id": str(item.chunk_id), "reason": REMOVED_REASON} for item in displaced]
    selection.selected = order
    selection.tokens = tokens
    return displaced


def annotate_evidence(evidence: list[Evidence], amendments: list[Amendment]) -> None:
    """Link the numbered evidence both ways (rendered by prompts.format_evidence). An older
    chunk points to the amended wording only when that wording covers its own text (the
    added chunks may restate another ayat, and an elucidation is never restated by them)."""
    numbers = {item.candidate.chunk_id: item.number for item in evidence}
    items = {item.candidate.chunk_id: item for item in evidence}
    for amendment in amendments:
        current = sorted({numbers[c.chunk_id] for c in amendment.chunks if c.chunk_id in numbers})
        if not current:
            continue
        current_ids = {candidate.chunk_id for candidate in amendment.chunks}
        older_ids = [chunk_id for chunk_id in amendment.superseded if chunk_id in items and chunk_id not in current_ids]
        covered = {
            chunk_id for chunk_id in older_ids
            if items[chunk_id].candidate.chunk_type == "body"
            and covers(items[chunk_id].candidate.text, amendment.chunks, threshold=amendment.threshold)
        }
        older = sorted(numbers[chunk_id] for chunk_id in covered)
        article = amendment.target.article
        by = regulation_label(amendment.amending_key)
        # the law the article belongs to: an embedded restatement's host label, e.g. Pasal 4
        # of UU 7/1983 (UU PPh) as restated by UU 11/2020, is not "Pasal 4 UU 11 Tahun 2020"
        of = regulation_label(amendment.target.host_law or amendment.target.regulation_key)
        for chunk_id in older_ids:
            _note(items[chunk_id], role="superseded", article=article, regulation=of, amended_by=by,
                  numbers=current if chunk_id in covered else [], as_of=amendment.as_of,
                  asked=regulation_label(amendment.target.regulation_key) if amendment.asked else None)
        for chunk_id in current_ids:
            if chunk_id in items:
                _note(items[chunk_id], role="amending", article=article, regulation=of, amended_by=by, numbers=older,
                      as_of=amendment.as_of)
        for candidate in amendment.target.citing:
            if candidate.chunk_id in items and candidate.chunk_id not in current_ids:
                _note(items[candidate.chunk_id], role="cited", article=article, regulation=of, amended_by=by,
                      numbers=current, as_of=amendment.as_of)


def trace_entries(amendments: list[Amendment]) -> list[dict[str, Any]]:
    """What was pulled in and why, for the retrieval trace (Admin → Debug / Logs)."""
    entries = []
    for amendment in amendments:
        added_ids = {candidate.chunk_id for candidate in amendment.added}
        entries.append(
            {
                "regulation_key": amendment.target.regulation_key,
                "article": amendment.target.article,
                "trigger": amendment.target.trigger,
                "amending_key": amendment.amending_key,
                "relation": amendment.relation,
                "overlap": round(amendment.overlap, 3),
                "asked": amendment.asked,
                "as_of": amendment.as_of,
                "chunks": [
                    {
                        "chunk_id": str(candidate.chunk_id),
                        "document": candidate.document_number or candidate.title,
                        "source": candidate.source_key,
                        "location": " › ".join(
                            part for part in (candidate.parent_context, candidate.location) if part
                        ),
                        "tokens": candidate.token_count,
                        "added": candidate.chunk_id in added_ids,
                    }
                    for candidate in amendment.chunks
                ],
                "superseded": [str(chunk_id) for chunk_id in amendment.superseded],
                "citing": [str(candidate.chunk_id) for candidate in amendment.target.citing],
                "considered": amendment.considered[:8],
            }
        )
    return entries


def regulation_label(key: str) -> str:
    """'UU:36:2008' → 'UU 36 Tahun 2008'."""
    parts = key.split(":")
    if len(parts) != 3:
        return key
    doc_type, number, year = parts
    return RegulationRef(doc_type, number, int(year) if year.isdigit() else None).label


# -- helpers ----------------------------------------------------------------------------------


def _note(
    item: Evidence, *, role: str, article: str, regulation: str, amended_by: str, numbers: list[int],
    asked: str | None = None, as_of: int | None = None,
) -> None:
    """One note per role, article and amending regulation (an article held by the evidence
    and cited by it resolves to the same amended wording)."""
    for existing in item.amendments:
        if (existing["role"], existing["article"], existing["amended_by"]) == (role, article, amended_by):
            existing["numbers"] = sorted({*existing["numbers"], *numbers})
            if asked:
                existing["asked"] = asked
            return
    note: dict[str, Any] = {
        "role": role, "article": article, "regulation": regulation, "amended_by": amended_by, "numbers": numbers,
    }
    if asked:
        note["asked"] = asked  # the older regulation the question names, e.g. "UU 36 Tahun 2008"
    if as_of:
        note["as_of"] = as_of  # a historical question's year: the latest amendment up to it
    item.amendments.append(note)


def _references(target: Target, originals: list[Candidate]) -> list[Reference]:
    """The older wording to compare restatements with, per document and host: for an
    article whose body the evidence holds, its text there completed with the rest of the
    article in the same document and host; for a cited article (or one held only by its
    elucidation, which the amending law does not restate), each indexed copy of it."""
    groups: dict[tuple[uuid.UUID, str | None], list[Candidate]] = {}
    held = [candidate for candidate in target.holding if candidate.chunk_type == "body"]
    if held:
        for candidate in held:
            groups.setdefault((candidate.document_id, candidate.parent_context), []).append(candidate)
        for candidate in originals:
            home = groups.get((candidate.document_id, candidate.parent_context))
            if home is not None and all(existing.chunk_id != candidate.chunk_id for existing in home):
                home.append(candidate)
    else:
        for candidate in originals:
            groups.setdefault((candidate.document_id, candidate.parent_context), []).append(candidate)
    references = []
    for (document_id, _host), chunks in groups.items():
        vocabulary = _vocabulary(" ".join(candidate.text for candidate in chunks))
        if len(vocabulary) >= MIN_REFERENCE_WORDS:
            references.append(Reference(vocabulary, [candidate.chunk_id for candidate in chunks], document_id,
                                        len(chunks)))
    return references


def _window_overlap(reference: Reference, chunks: list[Candidate]) -> float:
    """Share of the older wording's vocabulary that recurs in a stretch of the restatement
    about as long as the older article (one chunk more): a huge, misparsed "host" holding
    many articles would otherwise contain almost any older text."""
    width = reference.size + 1
    vocabularies = [_vocabulary(candidate.text) for candidate in chunks]
    if len(vocabularies) <= width:
        return _containment(reference.vocabulary, set().union(*vocabularies))
    return max(
        _containment(reference.vocabulary, set().union(*vocabularies[start:start + width]))
        for start in range(len(vocabularies) - width + 1)
    )


def _ayat_marks(text: str) -> set[str]:
    """Numbered ayat opened in the text ("(1) Tarif ...", "(2a) ..."), not references to
    them ("sebagaimana dimaksud pada ayat (1)")."""
    return set(_AYAT_MARK.findall(text))


def _substantive(group: list[Candidate]) -> list[Candidate]:
    """The group's chunks in order, without leftover amendment lead-ins."""
    return [
        candidate for candidate in sorted(group, key=lambda item: item.chunk_index)
        if not (candidate.token_count < 120 and _INSTRUCTION_ONLY.search(candidate.text.strip()))
    ]


def _vocabulary(text: str) -> set[str]:
    return {
        word for word in _WORD.findall(text.lower())
        if len(word) >= 4 and word not in STOPWORDS and word not in _LEGAL_WORDS
    }


def _containment(reference: set[str], vocabulary: set[str]) -> float:
    return len(reference & vocabulary) / len(reference) if reference else 0.0


def _rank(key: str) -> int:
    return _TYPE_RANK.get(key.split(":", 1)[0], _OTHER_RANK)


def _amended_key(host: str | None) -> str | None:
    """'Pasal 2 (mengubah UU 6 Tahun 1983)' → 'UU:6:1983' (the chunker's host label)."""
    match = _AMENDED_LABEL.search(host or "")
    if not match:
        return None
    refs = find_regulation_refs(match.group("law"), include_aliases=False)
    return refs[0].key if refs else None


def _paragraph_start(paragraph: str | None) -> str | None:
    match = _PARAGRAPH.search(paragraph or "")
    return f"{match.group(1)}{match.group(2)}" if match else None


def _paragraph_order(paragraph: str | None) -> tuple[int, str] | None:
    match = re.fullmatch(r"(\d+)([a-z]?)", paragraph or "")
    return (int(match.group(1)), match.group(2)) if match else None


def _enacted(candidate: Candidate) -> date | None:
    return (
        candidate.enactment_date
        or candidate.promulgation_date
        or candidate.effective_date
        or _year_start(candidate.year)
    )


def _year_start(year: int | None) -> date | None:
    return date(year, 1, 1) if year else None


def _key_year(key: str) -> int | None:
    year = key.rsplit(":", 1)[-1]
    return int(year) if year.isdigit() else None


def _group_order(chunks: list[Candidate]) -> tuple:
    first = min(chunks, key=lambda candidate: candidate.chunk_index)
    return (first.regulation_key or "", first.source_key, str(first.document_id), first.chunk_index)


def _unique(candidates: list[Candidate]) -> list[Candidate]:
    seen: set[uuid.UUID] = set()
    result: list[Candidate] = []
    for candidate in candidates:
        if candidate.chunk_id not in seen:
            seen.add(candidate.chunk_id)
            result.append(candidate)
    return result
