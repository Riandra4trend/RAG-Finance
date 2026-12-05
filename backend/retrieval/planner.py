"""Query plans: what to search for each part of a question.

A plan splits a question into parts ("jual ke kawasan berikat?" + "cangkang sawit berbeda?")
and gives each part its own searches (texts to embed, full-text concepts), the glossary
topics its evidence must cover (the sufficiency gate judges every part), and the
regulations that probably apply. Planned regulations are soft: their chunks are marked
``Candidate.planned_match`` (never ``identifier_match``, which passes the gate on its own)
and a planned regulation that is not indexed is never reported as missing.

    heuristic_plan  deterministic and free: clauses with a topic of their own become parts, an
                    "is this taxed?" question also gets a part per tax that may apply
                    (glossary.APPLICABLE_TAXES); searches in statutory wording
                    (glossary.TOPIC_SEARCH) and regulations from glossary.TOPIC_REGULATIONS.
    plan_with_llm   one cheap LLM call (``PlannerComplete``, injected by the chat pipeline) that
                    also rewrites a follow-up and names clarifying questions; merged with the
                    heuristic plan, which it falls back to on any error or timeout.
    plan_query      QUERY_PLANNER_MODE: off (no plan), heuristic, auto (the LLM only when the
                    glossary does not map every part to regulations) or always.
"""

import asyncio
import copy
import hashlib
import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from typing import Any, Literal

from backend.domains import DOMAINS
from backend.ingestion.legal_metadata import find_article_refs, find_regulation_refs
from backend.models.llm import ChatMessage
from backend.retrieval import glossary
from backend.retrieval.lexicon import ConceptSpec, normalize_text
from backend.retrieval.query_understanding import (
    QueryAnalysis,
    clause_topics,
    keyword_concept_specs,
    split_clauses,
    topics_in,
)

logger = logging.getLogger(__name__)

PlannerMode = Literal["off", "heuristic", "auto", "always"]
PlanSource = Literal["heuristic", "llm"]
# "question": a part of what the user asked; "applicable": a tax the transaction may also
# carry (glossary.APPLICABLE_TAXES), which the user did not name.
PartKind = Literal["question", "applicable"]
# Sends the planner prompt to a (cheap) chat model and returns the raw completion text; the
# caller applies QUERY_PLANNER_MODEL and QUERY_PLANNER_TIMEOUT_SECONDS.
PlannerComplete = Callable[[list[ChatMessage]], Awaitable[str]]

# Defaults of QUERY_PLANNER_MAX_PARTS / QUERY_PLANNER_MAX_QUERIES_PER_PART.
DEFAULT_MAX_PARTS = 3
DEFAULT_MAX_QUERIES = 2
MAX_PART_REGULATIONS = 5  # planned regulations per part (glossary and LLM together)
MAX_LLM_REGULATIONS = 3  # regulations the LLM may name per part
MAX_CLARIFY = 3
MAX_TEXT_CHARS = 300  # longest string taken from an LLM plan
HISTORY_TURNS = 4  # recent messages shown to the planner


@dataclass
class PlanPart:
    # "p1", "p2", ...: the keys of Candidate.parts and RetrievalResult.part_coverage.
    id: str
    # The part in the user's words (or the planner's standalone rewording).
    question: str
    # Texts embedded for vector search, statutory wording first.
    search: list[str] = field(default_factory=list)
    # Glossary canonicals the evidence for this part must cover.
    topics: list[str] = field(default_factory=list)
    # Full-text concepts, topics first.
    concepts: list[ConceptSpec] = field(default_factory=list)
    # Regulations that probably apply: (regulation key "UU:36:2008", article "Pasal 23" or None).
    regulations: list[tuple[str, str | None]] = field(default_factory=list)
    kind: PartKind = "question"


@dataclass
class QueryPlan:
    # The domain the plan was made for (an LLM plan: the model's view, a routing vote).
    domain: str | None
    # The question to answer, with a follow-up's context filled in.
    standalone_question: str
    parts: list[PlanPart]
    # Questions to ask the user back when the answer depends on facts they did not give.
    clarify: list[str] = field(default_factory=list)
    source: PlanSource = "heuristic"
    # Why an LLM plan was not used (timeout, invalid JSON, quota, ...); None = as planned.
    fallback_reason: str | None = None

    @property
    def part_ids(self) -> list[str]:
        return [part.id for part in self.parts]

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly form for traces and retrieval logs."""
        data = asdict(self)
        for part in data["parts"]:
            part["concepts"] = [
                {**concept, "alternatives": list(concept["alternatives"])} for concept in part["concepts"]
            ]
            part["regulations"] = [list(ref) for ref in part["regulations"]]
        return data


def part_id(index: int) -> str:
    """The id of the ``index``-th part (0-based): "p1", "p2", ..."""
    return f"p{index + 1}"


# -- heuristic plan -------------------------------------------------------------------------------

# A clause that asks something (else it is context for the clause after it).
_QUESTION = re.compile(
    r"\?|\b(apa|apakah|berapa|bagaimana|gimana|gmn|kapan|siapa|mengapa|kenapa|dimana|mana|bolehkah|perlukah|"
    r"haruskah|bisakah|adakah|what|how|which|when|why|is|are|does|do|can)\b",
    re.I,
)


def heuristic_plan(
    analysis: QueryAnalysis,
    *,
    question: str | None = None,
    max_parts: int = DEFAULT_MAX_PARTS,
    max_queries: int = DEFAULT_MAX_QUERIES,
) -> QueryPlan:
    """The deterministic plan of an analysed question.

    Clauses (``split_clauses``) are grouped into parts: a statement joins the question after it
    ("Gaji saya 15 juta. Kenapa potongannya beda?"), and a question starts a part of its own
    only when it names a specific topic no earlier part has (Q2: Kawasan Berikat, then Barang
    Hasil Pertanian Tertentu) or a clause before it names a regulation by number ("Apa isi
    Pasal 23 UU 36 Tahun 2008? Lalu ..."). For an "is this taxed?" question the other taxes the
    transaction may carry are parts too (glossary.APPLICABLE_TAXES), up to ``max_parts``.
    ``question`` is the text searched when it differs from ``analysis.original`` (the
    standalone rewrite of a follow-up question).

    A follow-up's rewrite (``analysis.rewritten``) is one part: its words mix the new question
    with the context of the earlier one ("Kapan disetor? (konteks: ... bayar jasa ke vendor
    ...)"), which must not become parts of their own; the LLM planner splits a follow-up when
    it needs to.
    """
    text = " ".join((question or analysis.original).split())
    if analysis.rewritten:
        part = _question_part(analysis, 0, [text], list(analysis.topics), max_queries)
        return QueryPlan(domain=analysis.domain, standalone_question=text, parts=[part])
    clauses = split_clauses(text) or [text]
    per_clause = clause_topics(analysis, clauses)
    unplaced = [topic for topic in analysis.topics if not any(topic in topics for topics in per_clause)]
    per_clause[0] = list(dict.fromkeys([*per_clause[0], *unplaced]))
    groups = _group_clauses(clauses, per_clause, max_parts=max_parts)
    parts = [_question_part(analysis, index, texts, topics, max_queries) for index, (texts, topics) in enumerate(groups)]
    if "applicability" in analysis.intents:
        applicable = glossary.APPLICABLE_TAXES.get(analysis.domain, {})
        planned = {topic for part in parts for topic in part.topics}
        for topic in [topic for part in parts for topic in part.topics]:
            for tax in applicable.get(topic, ()):
                if len(parts) < max_parts and tax not in planned:
                    parts.append(_applicable_part(analysis, len(parts), tax))
                    planned.add(tax)
    return QueryPlan(domain=analysis.domain, standalone_question=text, parts=parts)


def _group_clauses(
    clauses: list[str], per_clause: list[list[str]], *, max_parts: int
) -> list[tuple[list[str], list[str]]]:
    """(clause texts, topics) per part."""
    groups: list[tuple[list[str], list[str]]] = []
    context: list[tuple[str, list[str]]] = []  # statements waiting for their question
    for number, (clause, topics) in enumerate(zip(clauses, per_clause, strict=True)):
        if number < len(clauses) - 1 and not _QUESTION.search(clause):
            context.append((clause, topics))
            continue
        texts = [*(item for item, _ in context), clause]
        found = list(dict.fromkeys([*(topic for _, items in context for topic in items), *topics]))
        context = []
        seen = {topic for _, items in groups for topic in items}
        new = [topic for topic in found if topic not in seen and topic not in glossary.GENERIC_TOPICS]
        # A part without any topic is taken as the lead-in of the next one, unless it names a
        # regulation: that part is answered from the regulation, the next one from its own evidence.
        lead_in = bool(groups) and not groups[-1][1] and not names_regulation(" ".join(groups[-1][0]))
        if groups and (not new or lead_in or len(groups) >= max_parts):
            groups[-1][0].extend(texts)
            groups[-1][1].extend(topic for topic in found if topic not in groups[-1][1])
        else:
            groups.append((texts, found))
    return groups


def names_regulation(text: str) -> bool:
    """Whether the text names a regulation by its number ("UU 36 Tahun 2008", "PMK 141/PMK.03/2015");
    a law's nickname ("UU PPh", "UU HPP") does not count: it names no particular text."""
    return bool(find_regulation_refs(text, include_aliases=False))


def parts_naming(plan: QueryPlan, keys: Sequence[str]) -> dict[str, set[str]]:
    """Per regulation key the question names: the plan parts whose question names it (by number or
    nickname). A key that no part names (an LLM part reworded without it) belongs to every part."""
    named: dict[str, set[str]] = {}
    for part in plan.parts:
        for ref in find_regulation_refs(part.question):
            named.setdefault(ref.key, set()).add(part.id)
    every = set(plan.part_ids)
    return {key: named.get(key) or set(every) for key in keys}


def _anchors(topics: Sequence[str]) -> list[str]:
    """The specific topics of a part (its search and regulations start from them)."""
    return [topic for topic in topics if topic not in glossary.GENERIC_TOPICS]


def _question_part(
    analysis: QueryAnalysis, index: int, texts: list[str], topics: list[str], max_queries: int
) -> PlanPart:
    text = " ".join(texts)
    # The specific topics lead (a broad one such as "wajib pajak badan" only when there is no other).
    ordered = _anchors(topics) or list(topics)
    templates = [glossary.TOPIC_SEARCH[topic] for topic in ordered if topic in glossary.TOPIC_SEARCH]
    search = list(dict.fromkeys([*templates[: max(max_queries - 1, 0)], text]))[:max_queries]
    # A regulation the part names takes the identifier path; planned ones would only dilute it. The
    # other parts of the question (and a nickname such as "UU PPh") keep their planned regulations.
    regulations = [] if names_regulation(text) else _topic_regulations(ordered)
    return PlanPart(
        id=part_id(index), question=text, search=search, topics=list(topics),
        concepts=_part_concepts(analysis, topics, text), regulations=regulations,
    )


def _applicable_part(analysis: QueryAnalysis, index: int, topic: str) -> PlanPart:
    question = glossary.TOPIC_QUESTIONS.get(topic, topic)
    return PlanPart(
        id=part_id(index), question=question, search=[glossary.TOPIC_SEARCH.get(topic, question)], topics=[topic],
        concepts=_part_concepts(analysis, [topic], topic), regulations=_topic_regulations([topic]),
        kind="applicable",
    )


def _part_concepts(analysis: QueryAnalysis, topics: list[str], text: str) -> list[ConceptSpec]:
    """The part's full-text concepts: its topics, what comes with them, then its words."""
    implied = [
        name for topic in topics for name in glossary.RELATED_TOPICS.get(analysis.domain, {}).get(topic, ())
        if name not in topics
    ]
    if "calculation" in analysis.intents and analysis.extra.get("has_amount"):
        implied += [
            name for topic in topics for name in glossary.CALCULATION_TOPICS.get(analysis.domain, {}).get(topic, ())
            if name not in topics
        ]
    sub = replace(analysis, topics=list(topics), implied_topics=list(dict.fromkeys(implied)))
    return keyword_concept_specs(sub, text, implied=True)


def _topic_regulations(topics: Sequence[str]) -> list[tuple[str, str | None]]:
    regulations: list[tuple[str, str | None]] = []
    for topic in topics:
        for ref in glossary.TOPIC_REGULATIONS.get(topic, ()):
            if ref not in regulations:
                regulations.append(ref)
    return regulations[:MAX_PART_REGULATIONS]


# -- when to ask an LLM ------------------------------------------------------------------------------


def should_call_llm(mode: PlannerMode, analysis: QueryAnalysis, heuristic: QueryPlan) -> bool:
    """Whether the LLM planner is worth a call. auto always asks it for a follow-up (its
    standalone rewrite replaces the separate rewrite call, ``analysis.rewritten``) and otherwise
    skips it when the question names its regulation and article, or when the glossary maps every
    part of the question to regulations."""
    if mode == "always":
        return True
    if mode != "auto":
        return False
    if analysis.rewritten:
        return True
    if analysis.regulation_refs and analysis.article_refs:
        return False
    asked = [part for part in heuristic.parts if part.kind == "question"]
    return not (asked and all(part.regulations for part in asked))


# -- LLM plan ----------------------------------------------------------------------------------------

PLANNER_PROMPT = """You plan the searches of a question to an assistant for Indonesian regulations \
(tax: UU, PP, PMK, PER-DJP; finance: OJK and Bank Indonesia rules). You do not answer the question.

Reply with one JSON object and nothing else:
{{"domain": "tax" | "finance" | null,
  "standalone_question": "...",
  "parts": [{{"question": "...", "search": ["..."], "taxes": ["..."], "regulations": ["..."]}}],
  "clarify": ["..."]}}

- standalone_question: the user's question rewritten to stand on its own (fill in what a follow-up refers \
to from the conversation), in the user's language.
- parts: 1 to {max_parts}. One part per separate thing the user asks. For a transaction ("bayar jasa ke \
vendor", "jual barang ke kawasan berikat") also add a part for each other tax that may apply (for a service \
fee: PPh Pasal 23, PPh Pasal 21 when the payee is an individual, PPN when the vendor is a PKP). Never split \
one question into its context and its question.
- search: at most {max_queries} short search phrases per part, worded as Indonesian regulations word them \
("pemotongan PPh Pasal 23 atas imbalan jasa lain", "PPN tidak dipungut atas pemasukan barang ke Kawasan \
Berikat"), not in the user's words.
- taxes: the taxes the part concerns ("PPh Pasal 23", "PPN", "Bea Meterai"); [] outside tax.
- regulations: at most 3 regulations that govern the part, as "UU 36 Tahun 2008 Pasal 23", \
"PMK 141/PMK.03/2015" or "PP 55 Tahun 2022". List a regulation only when you are sure of its type, number and \
year, and prefer the one in force today. Never invent numbers you are unsure of: leave the list empty instead.
- clarify: at most 3 short questions to ask the user back when the answer depends on facts they did not give \
("Apakah vendornya badan atau orang pribadi?", "Apakah vendor sudah PKP?"); [] when nothing is missing.
- domain: "tax" for taxes, customs and excise; "finance" for banking, OJK, Bank Indonesia, insurance, capital \
markets and payments; null when neither."""


class PlanFormatError(ValueError):
    """The LLM's reply is not a usable plan."""


async def plan_with_llm(
    question: str,
    history: Sequence[ChatMessage] | None,
    analysis: QueryAnalysis,
    complete: PlannerComplete,
    timeout: float,
    *,
    heuristic: QueryPlan | None = None,
    max_parts: int = DEFAULT_MAX_PARTS,
    max_queries: int = DEFAULT_MAX_QUERIES,
    cache: "PlanCache | None" = None,
    today: date | None = None,
) -> QueryPlan:
    """The LLM's plan of a question, merged with the heuristic one (its searches first, the
    regulations of both); the heuristic plan, with ``fallback_reason`` set, when the call
    fails, times out or returns no usable plan. Never raises (except cancellation).
    Successful plans are cached (``cache``) by question, recent history and domain."""
    heuristic = heuristic or heuristic_plan(analysis, question=question, max_parts=max_parts, max_queries=max_queries)
    key = plan_cache_key(question, history, analysis.domain, max_parts=max_parts, max_queries=max_queries)
    if cache is not None and (cached := cache.get(key)) is not None:
        return cached
    today = today or date.today()
    messages = planner_messages(
        question, history, analysis, heuristic, max_parts=max_parts, max_queries=max_queries, today=today
    )
    try:
        raw = await asyncio.wait_for(complete(messages), timeout=timeout)
        plan = parse_llm_plan(
            raw, question=question, analysis=analysis, heuristic=heuristic, max_parts=max_parts,
            max_queries=max_queries, today=today,
        )
    except TimeoutError:
        return _fallback(heuristic, "timeout")
    except PlanFormatError as exc:
        return _fallback(heuristic, f"invalid_plan: {exc}")
    except Exception as exc:  # quota, provider or network errors: the heuristic plan stands
        logger.warning("query_planner_failed", extra={"error_type": type(exc).__name__}, exc_info=True)
        return _fallback(heuristic, f"error: {type(exc).__name__}")
    if cache is not None:
        cache.put(key, plan)
    return plan


def planner_messages(
    question: str,
    history: Sequence[ChatMessage] | None,
    analysis: QueryAnalysis,
    heuristic: QueryPlan,
    *,
    max_parts: int = DEFAULT_MAX_PARTS,
    max_queries: int = DEFAULT_MAX_QUERIES,
    today: date | None = None,
) -> list[ChatMessage]:
    """[system prompt, user message]: the question, recent conversation and the glossary's
    reading of it (which the model may use or correct)."""
    lines = [f"Tanggal hari ini: {(today or date.today()).isoformat()}", f"Domain terdeteksi: {analysis.domain}"]
    recent = [message for message in history or () if message.role in ("user", "assistant")][-HISTORY_TURNS:]
    if recent:
        lines.append("Percakapan sebelumnya:")
        lines += [f"- {message.role}: {_clip(message.content)}" for message in recent]
    lines.append(f"Pertanyaan: {question}")
    hints = [
        f"- {part.question} | topik: {', '.join(part.topics) or '-'} | regulasi: "
        f"{', '.join(_ref_label(ref) for ref in part.regulations) or '-'}"
        for part in heuristic.parts
        if part.topics or part.regulations
    ]
    if hints:
        lines.append("Bacaan glosarium (boleh dipakai atau dikoreksi):")
        lines += hints
    system = PLANNER_PROMPT.format(max_parts=max_parts, max_queries=max_queries)
    return [ChatMessage(role="system", content=system), ChatMessage(role="user", content="\n".join(lines))]


def parse_llm_plan(
    raw: str,
    *,
    question: str,
    analysis: QueryAnalysis,
    heuristic: QueryPlan,
    max_parts: int = DEFAULT_MAX_PARTS,
    max_queries: int = DEFAULT_MAX_QUERIES,
    today: date | None = None,
) -> QueryPlan:
    """The plan in an LLM reply (JSON, possibly in a code fence), clamped to the limits and
    merged with the heuristic plan. Regulations are parsed like any citation
    (``find_regulation_refs`` / ``find_article_refs``); unparseable or future ones are dropped."""
    data = _json_object(raw)
    today = today or date.today()
    standalone = _text(data.get("standalone_question")) or question
    items = data.get("parts")
    if not isinstance(items, list):
        raise PlanFormatError("no parts")
    drafts: list[tuple[str, list[str], list[str], list[tuple[str, str | None]]]] = []
    for item in items[:max_parts]:
        if not isinstance(item, dict):
            continue
        drafts.append((
            _text(item.get("question")) or standalone,
            _texts(item.get("search"), max_queries),
            _texts(item.get("taxes"), 5),
            resolve_regulations(_texts(item.get("regulations"), MAX_LLM_REGULATIONS), today=today),
        ))
    if not drafts:
        raise PlanFormatError("no valid parts")
    domain = data.get("domain")
    # A follow-up's heuristic part is the deterministic rewrite (question and earlier context): the
    # model's reading replaces it rather than adding it as a part of its own.
    parts = _merge(
        drafts, heuristic, analysis, max_parts=max_parts, max_queries=max_queries, keep_unmatched=not analysis.rewritten
    )
    return QueryPlan(
        domain=domain if isinstance(domain, str) and domain in DOMAINS else heuristic.domain,
        standalone_question=standalone,
        parts=parts,
        clarify=_texts(data.get("clarify"), MAX_CLARIFY),
        source="llm",
    )


def resolve_regulations(labels: Sequence[str], *, today: date | None = None) -> list[tuple[str, str | None]]:
    """(regulation key, "Pasal N" or None) for regulation citations; a citation without a
    recognisable regulation, or dated after ``today``, is dropped."""
    year_now = (today or date.today()).year
    resolved: list[tuple[str, str | None]] = []
    for label in labels:
        refs = find_regulation_refs(label)
        if not refs or refs[0].year is None or not 1945 <= refs[0].year <= year_now:
            continue
        articles = find_article_refs(label)
        ref = (refs[0].key, f"Pasal {articles[0].article}" if articles else None)
        if ref not in resolved:
            resolved.append(ref)
    return resolved


def _merge(
    drafts: list[tuple[str, list[str], list[str], list[tuple[str, str | None]]]],
    heuristic: QueryPlan,
    analysis: QueryAnalysis,
    *,
    max_parts: int,
    max_queries: int,
    keep_unmatched: bool = True,
) -> list[PlanPart]:
    """LLM parts enriched with the heuristic parts on the same topics (their searches after the
    LLM's, the regulations of both); heuristic parts on topics the LLM left out are kept while
    there is room (``keep_unmatched``)."""
    used: set[str] = set()
    parts: list[PlanPart] = []
    for question, search, taxes, regulations in drafts:
        # The taxes and statutory searches say what a part is about; the question may repeat the
        # user's words ("vendor") that belong to another part.
        topics = topics_in(" ".join([*taxes, *search]), analysis.domain) or topics_in(question, analysis.domain)
        key = set(_anchors(topics) or topics)
        matched = [
            part for part in heuristic.parts
            if key & set(_anchors(part.topics) or part.topics) or len(drafts) == len(heuristic.parts) == 1
        ]
        used.update(part.id for part in matched)
        for part in matched:
            topics += [topic for topic in part.topics if topic not in topics]
            search += part.search
            regulations += part.regulations
        parts.append(PlanPart(
            id=part_id(len(parts)), question=question, search=list(dict.fromkeys(search))[:max_queries] or [question],
            topics=topics, concepts=_part_concepts(analysis, topics, question),
            regulations=list(dict.fromkeys(regulations))[:MAX_PART_REGULATIONS],
        ))
    for part in heuristic.parts if keep_unmatched else ():
        if part.id not in used and len(parts) < max_parts:
            parts.append(replace(part, id=part_id(len(parts))))
    return parts


def _fallback(heuristic: QueryPlan, reason: str) -> QueryPlan:
    logger.info("query_plan_fallback", extra={"reason": reason[:200]})
    return replace(heuristic, fallback_reason=reason[:200])


def _json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise PlanFormatError("no JSON object")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise PlanFormatError(f"invalid JSON ({exc.msg})") from exc
    if not isinstance(data, dict):
        raise PlanFormatError("not an object")
    return data


def _text(value: Any) -> str:
    return " ".join(value.split())[:MAX_TEXT_CHARS] if isinstance(value, str) else ""


def _texts(value: Any, limit: int) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(text for text in (_text(item) for item in value) if text))[:limit]


def _clip(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _ref_label(ref: tuple[str, str | None]) -> str:
    key, article = ref
    return f"{key} {article}" if article else key


# -- cache ---------------------------------------------------------------------------------------------


class PlanCache:
    """LLM plans of recent questions, per process: at most ``max_size`` (least recently used
    out first), each for ``ttl_seconds``. Callers get copies, so a plan can be changed freely."""

    def __init__(self, max_size: int = 512, ttl_seconds: float = 24 * 3600, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.max_size = max_size
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._items: OrderedDict[str, tuple[float, QueryPlan]] = OrderedDict()

    def get(self, key: str) -> QueryPlan | None:
        item = self._items.get(key)
        if item is None:
            return None
        stored, plan = item
        if self._clock() - stored > self.ttl_seconds:
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return copy.deepcopy(plan)

    def put(self, key: str, plan: QueryPlan) -> None:
        if self.max_size <= 0:
            return
        self._items[key] = (self._clock(), copy.deepcopy(plan))
        self._items.move_to_end(key)
        while len(self._items) > self.max_size:
            self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)


def plan_cache_key(
    question: str,
    history: Sequence[ChatMessage] | None,
    domain: str | None,
    *,
    max_parts: int = DEFAULT_MAX_PARTS,
    max_queries: int = DEFAULT_MAX_QUERIES,
) -> str:
    """The same question in the same recent conversation and domain gets the same plan."""
    recent = [message for message in history or () if message.role in ("user", "assistant")][-HISTORY_TURNS:]
    material = json.dumps(
        [normalize_text(question), [(m.role, " ".join(m.content.split())) for m in recent], domain, max_parts, max_queries],
        ensure_ascii=False,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


# -- entry point -----------------------------------------------------------------------------------------


async def plan_query(
    analysis: QueryAnalysis,
    *,
    mode: PlannerMode,
    question: str | None = None,
    history: Sequence[ChatMessage] | None = None,
    complete: PlannerComplete | None = None,
    timeout: float = 3.5,
    max_parts: int = DEFAULT_MAX_PARTS,
    max_queries: int = DEFAULT_MAX_QUERIES,
    cache: PlanCache | None = None,
    today: date | None = None,
) -> QueryPlan | None:
    """The plan of an analysed question in QUERY_PLANNER_MODE ``mode`` (None for "off"): the
    heuristic plan, refined by one LLM call when ``complete`` is given and ``should_call_llm``."""
    if mode == "off":
        return None
    heuristic = heuristic_plan(analysis, question=question, max_parts=max_parts, max_queries=max_queries)
    if complete is None or not should_call_llm(mode, analysis, heuristic):
        return heuristic
    return await plan_with_llm(
        question or analysis.original, history, analysis, complete, timeout, heuristic=heuristic,
        max_parts=max_parts, max_queries=max_queries, cache=cache, today=today,
    )
