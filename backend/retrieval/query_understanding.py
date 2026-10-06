"""Deterministic query understanding.

Classifies intent and temporal mode, extracts entities (regulation numbers, articles,
institutions, document and tax types), finds the glossary topics of a question clause by
clause and builds the keyword/embedding queries. It is rule based on purpose: fast, free and
predictable. Vocabulary matching is stem aware (``lexicon``): "pajaknya", "disewa" and
"perpajakan" count as "pajak", "sewa" and "pajak", as they do in the full-text index. The
query planner (``backend.retrieval.planner``) builds on this analysis; an optional LLM step
refines its plan.
"""

import functools
import re
from dataclasses import asdict, dataclass, field
from datetime import date

from backend.ingestion.legal_metadata import ArticleRef, RegulationRef, find_article_refs, find_regulation_refs
from backend.retrieval import glossary, lexicon
from backend.retrieval.lexicon import (
    CompiledTerm,
    ConceptSpec,
    LexemeStats,
    TextIndex,
    normalize_text,
    stem,
    strip_clitics,
    term_words,
)

INTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("comparison", re.compile(
        r"\b(bandingkan|perbandingan|perbedaan|beda(nya)?|berbeda|membedakan|dibandingkan|versus|vs\.?|compare|"
        r"difference)\b", re.I)),
    ("calculation", re.compile(
        r"\b(berapa|hitung(an)?|menghitung|dihitung|perhitungan|ngitung(nya)?|besaran|besarnya|"
        r"kena (pajak|pph|ppn) berapa|how much|calculate)\b", re.I)),
    ("definition", re.compile(r"\b(apa yang dimaksud|yang dimaksud dengan|definisi|pengertian|arti(nya)? dari|apa itu|what is|meaning of)\b", re.I)),
    ("procedure", re.compile(r"\b(bagaimana cara|tata cara|prosedur|langkah|mekanisme|proses|how to|procedure)\b", re.I)),
    ("risk", re.compile(r"\b(sanksi|risiko|konsekuensi|denda|pelanggaran|akibat|tidak (dipenuhi|dilaksanakan|menyampaikan)|penalty|consequence)\b", re.I)),
    # "Is this taxed, and by which tax?" - a transaction that may carry several taxes.
    ("applicability", re.compile(
        r"\b(ada pajak|pajak apa|kena (pajak|pph|ppn|ppnbm|bea|cukai)|dikena(kan|i) (pajak|pph|ppn)|dipajaki|"
        r"dipotong|memotong|motong|potong (pajak|pph)|dipungut|memungut|mungut|pungut (pajak|pph|ppn)|"
        r"(harus|wajib|perlu) (bayar|membayar|setor|menyetor) (pajak|pph|ppn)|taxable|is it taxed)\b", re.I)),
    ("compliance", re.compile(r"\b(wajib|kewajiban|harus dipenuhi|persyaratan|syarat|memenuhi|kepatuhan|compliance|obligation|requirement)\b", re.I)),
    ("regulation_lookup", re.compile(r"\b(dasar hukum(nya)?|regulasi|peraturan apa|landasan hukum|legal basis|which regulation)\b", re.I)),
    ("summarization", re.compile(r"\b(ringkas(an|kan)?|rangkum(an)?|secara sederhana|sederhana(nya)?|intisari|summar(y|ize)|simpl(e|ify))\b", re.I)),
    ("current_regulation", re.compile(r"\b(berlaku saat ini|yang berlaku|masih berlaku|sekarang|saat ini|terbaru|terkini|current(ly)?|latest|in force)\b", re.I)),
    # Not the colloquial "motong dulu" / "sebelum transfer" / "belum pernah" / "berapa lama"
    # (first, before, never, how long): only words about an earlier version of the rules.
    ("historical", re.compile(
        r"\b(sebelumnya|dulunya|historis|sejarah|pernah berlaku|pernah diatur|dicabut|sebelum diubah|"
        r"sebelum (perubahan|direvisi|revisi)|(aturan|ketentuan|peraturan|regulasi|tarif|uu|pmk|pp) (yang )?"
        r"(lama|dulu|dahulu)|(dulu|dahulu) (berlaku|diatur)|zaman dulu|historical|previous(ly)?)\b", re.I)),
)
_LATEST_PATTERN = re.compile(r"\b(terbaru|terkini|paling baru|latest|newest|recent)\b", re.I)
# An amount of money: "Rp15.000.000", "200 juta", "15jt", "2,5 miliar" (not "PPh 21", "2024").
_MONEY_AMOUNT = re.compile(
    r"\brp\.?\s*\d|\b\d+(?:[.,]\d+)*\s*(?:rb|ribu|k|jt|juta|m|miliar|milyar|triliun)\b", re.I
)
_YEAR_PATTERN = re.compile(r"\b(?:tahun|pada|per|in|sejak|sebelum)\s+(19[5-9]\d|20[0-4]\d)\b", re.I)
_FOLLOWUP_PATTERN = re.compile(
    r"\b(tersebut|itu|ini|nya|tadi|di atas|hal tersebut|ketentuan tersebut|aturan tersebut|"
    r"lanjut(kan)?|selain itu|bagaimana dengan|kalau|jika demikian|that|this|it)\b",
    re.I,
)
_TOKEN = re.compile(r"[a-z0-9]+(?:[-/][a-z0-9]+)*")
# A question without any domain word stays in the default domain; a tie between words of both
# domains is usually a tax question about a financial product (as retrieval.service.rank_domains).
_DEFAULT_DOMAIN = "finance"
_TIED_DOMAIN = "tax"


@dataclass
class QueryAnalysis:
    original: str
    domain: str
    intent: str
    intents: list[str]
    temporal_mode: str
    reference_year: int | None
    wants_latest: bool
    regulation_refs: list[RegulationRef]
    article_refs: list[ArticleRef]
    institutions: list[str]
    document_types: list[str]
    tax_types: list[str]
    topics: list[str]
    keywords: list[str]
    expansions: list[str]
    is_followup: bool
    suggested_domain: str | None = None
    # Concepts searched for though the question does not name them, never required by the
    # sufficiency gate: what a calculation needs (glossary.CALCULATION_TOPICS) and what comes
    # with a topic in the regulations (glossary.RELATED_TOPICS).
    implied_topics: list[str] = field(default_factory=list)
    retrieval_query: str = ""
    rewritten: bool = False
    # domain_scores (domain words per domain), has_amount (a sum of money is named), clauses
    # (split_clauses) and topic_clauses (topic -> numbers of the clauses naming it).
    extra: dict = field(default_factory=dict)

    @property
    def regulation_keys(self) -> list[str]:
        return [ref.key for ref in self.regulation_refs]

    def to_dict(self) -> dict:
        data = asdict(self)
        data["regulation_refs"] = [{"key": ref.key, "label": ref.label} for ref in self.regulation_refs]
        data["article_refs"] = [ref.label for ref in self.article_refs]
        return data


def analyze_query(
    question: str,
    *,
    domain: str | None = None,
    has_history: bool = False,
    today: date | None = None,
    append_topics: bool = True,
) -> QueryAnalysis:
    """Analyse a question in a knowledge domain; ``domain=None`` takes the domain its words
    point to (``auto_domain``). ``append_topics`` adds the glossary topics to the embedded text
    (``build_retrieval_query``; RETRIEVAL_EMBED_TOPIC_SUFFIX)."""
    text = " ".join(question.split())
    lowered = f" {text.lower()} "
    normalized = normalize_text(text)
    today = today or date.today()
    clauses = split_clauses(text)
    index = TextIndex(clauses)
    scores = _domain_scores(index)
    auto = domain is None
    domain = auto_domain(scores) if domain is None else domain

    intents = [name for name, pattern in INTENT_PATTERNS if pattern.search(text) or pattern.search(normalized)]
    reference_year = None
    year_match = _YEAR_PATTERN.search(text)
    if year_match:
        reference_year = int(year_match.group(1))
    if "historical" in intents or (reference_year is not None and reference_year < today.year):
        temporal_mode = "historical"
    else:
        temporal_mode = "current"
    primary = _primary_intent(intents)

    regulation_refs = find_regulation_refs(text)
    article_refs = find_article_refs(text)
    institutions = [name for name, needles in glossary.INSTITUTIONS.items() if any(needle in lowered for needle in needles)]
    document_types = [
        name for name, needles in glossary.DOCUMENT_TYPE_WORDS.items() if any(needle in lowered for needle in needles)
    ]
    for ref in regulation_refs:
        if ref.doc_type not in document_types:
            document_types.append(ref.doc_type)

    topic_clauses = _find_topics(index, domain)
    topics = list(topic_clauses)
    tax_types = [name for name, terms in _tax_type_terms() if any(index.contains(term) for term in terms)]
    for topic in topics:
        for tax_type in glossary.TOPIC_TAX_TYPES.get(topic, ()):
            if tax_type not in tax_types:
                tax_types.append(tax_type)
    expansions: list[str] = []
    for topic in topics:
        for term, compiled in _topic_terms(domain)[topic][0]:
            if glossary.searchable(term) and term not in expansions and not index.contains(compiled):
                expansions.append(term)

    # Searched for, but not required of the evidence (the sufficiency gate uses ``topics``):
    # what a calculation needs, only for an amount to calculate ("gaji 200 juta"), not any
    # "berapa" question on the topic ("Berapa PTKP karyawan lajang?"); and the concepts that
    # come with a topic in the regulations (a Kawasan Berikat sale is "tidak dipungut").
    has_amount = bool(_MONEY_AMOUNT.search(text))
    implied_topics: list[str] = []
    needed = [
        *(glossary.CALCULATION_TOPICS.get(domain, {}).get(topic, ()) for topic in topics
          if "calculation" in intents and has_amount),
        *(glossary.RELATED_TOPICS.get(domain, {}).get(topic, ()) for topic in topics),
    ]
    for canonical in [name for names in needed for name in names]:
        if canonical not in topics and canonical not in implied_topics:
            implied_topics.append(canonical)

    keywords = [
        token
        for token in _TOKEN.findall(text.lower())
        if token not in glossary.STOPWORDS and (len(token) > 2 or token.isdigit())
    ]

    is_followup = has_history and (
        bool(_FOLLOWUP_PATTERN.search(text)) and len(keywords) <= 6 or len(keywords) <= 2
    )

    suggested_domain = None
    for other, other_hits in scores.items():
        if other != domain and other_hits >= 1 and other_hits > scores.get(domain, 0):
            suggested_domain = other

    extra: dict = {
        "domain_scores": scores,
        "has_amount": has_amount,
        "clauses": clauses,
        "topic_clauses": {topic: sorted(numbers) for topic, numbers in topic_clauses.items()},
    }
    if auto:
        extra["auto_domain"] = True
    analysis = QueryAnalysis(
        original=question,
        domain=domain,
        intent=primary,
        intents=intents or ["explanation"],
        temporal_mode=temporal_mode,
        reference_year=reference_year,
        wants_latest=bool(_LATEST_PATTERN.search(text)),
        regulation_refs=regulation_refs,
        article_refs=article_refs,
        institutions=institutions,
        document_types=document_types,
        tax_types=tax_types,
        topics=topics,
        keywords=list(dict.fromkeys(keywords)),
        expansions=expansions[:12],
        is_followup=is_followup,
        suggested_domain=suggested_domain,
        implied_topics=implied_topics,
        extra=extra,
    )
    analysis.retrieval_query = build_retrieval_query(analysis, text, append_topics=append_topics)
    return analysis


def domain_scores(text: str) -> dict[str, int]:
    """Domain words (glossary.DOMAIN_HINTS) found in the text, per domain. Inflected and
    derived forms of a base word count ("pajaknya", "PPN-nya", "perpajakan", "asuransinya"),
    as the full-text index stems them."""
    return _domain_scores(TextIndex(split_clauses(text)))


def auto_domain(scores: dict[str, int]) -> str:
    """The domain a question's words point to: the one with the most domain words; a tie
    between words of several domains goes to tax, a question without any to finance."""
    best = max(scores.values(), default=0)
    if best == 0:
        return _DEFAULT_DOMAIN
    leaders = [name for name, hits in scores.items() if hits == best]
    return leaders[0] if len(leaders) == 1 else (_TIED_DOMAIN if _TIED_DOMAIN in leaders else leaders[0])


def topics_in(text: str, domain: str) -> list[str]:
    """The glossary topics of a text in a domain (e.g. a part an LLM planner wrote)."""
    return list(_find_topics(TextIndex(split_clauses(text)), domain))


def clause_topics(analysis: QueryAnalysis, clauses: list[str]) -> list[list[str]]:
    """Per clause, the analysis' topics it names (in the analysis' order)."""
    index = TextIndex(clauses)
    terms = _topic_terms(analysis.domain)
    found: list[list[str]] = [[] for _ in clauses]
    for topic in analysis.topics:
        strong, weak = terms.get(topic, ((), ()))
        numbers: set[int] = set()
        for _, compiled in (*strong, *weak):
            numbers |= index.find(compiled)
        for number in sorted(numbers):
            found[number].append(topic)
    return found


# -- clauses ------------------------------------------------------------------------------------

# A sentence end followed by more text (a "." only after a space-separated word, never inside
# "Rp100.000.000"), and connectors that start a new sub-question.
_CLAUSE_END = re.compile(r"(?<=[?!;.])\s+(?=\S)")
_CONNECTOR = re.compile(r"\b(?:misal(?:nya)? juga|selain itu|lalu|kemudian|bagaimana dengan)\b", re.I)


def split_clauses(text: str) -> list[str]:
    """A question's clauses: split after "?", "!", ";" and ". " and before connectors ("misal
    juga", "selain itu", "lalu", "kemudian", "bagaimana dengan"). A clause with fewer than two
    content words ("Dendanya berapa?") joins its neighbour rather than being dropped."""
    pieces: list[str] = []
    for sentence in _CLAUSE_END.split(" ".join(text.split())):
        start = 0
        for match in _CONNECTOR.finditer(sentence):
            if match.start() > start and sentence[start:match.start()].strip():
                pieces.append(sentence[start:match.start()].strip())
                start = match.start()
        if sentence[start:].strip():
            pieces.append(sentence[start:].strip())
    clauses: list[str] = []
    pending = ""
    for piece in pieces:
        if _content_words(piece) < 2:
            if clauses:
                clauses[-1] = f"{clauses[-1]} {piece}"
            else:
                pending = f"{pending} {piece}".strip()
            continue
        clauses.append(f"{pending} {piece}".strip())
        pending = ""
    if pending:  # only short pieces
        clauses.append(pending)
    return clauses


def _content_words(text: str) -> int:
    return sum(
        1 for token in _TOKEN.findall(text.lower())
        if token not in glossary.STOPWORDS and strip_clitics(token) not in glossary.STOPWORDS
        and (len(token) > 2 or token.isdigit())
    )


# -- vocabulary ---------------------------------------------------------------------------------


def _compile(term: str) -> CompiledTerm:
    return lexicon.compile_term(term, glossary.EXACT_WORDS)


@functools.lru_cache(maxsize=8)
def _topic_terms(domain: str) -> dict[str, tuple[tuple[tuple[str, CompiledTerm], ...], tuple[tuple[str, CompiledTerm], ...]]]:
    """Per canonical topic of the domain (glossary order): its compiled terms (the canonical and
    its variants) and its weak triggers (glossary.WEAK_TRIGGERS)."""
    weak = glossary.WEAK_TRIGGERS.get(domain, {})
    return {
        canonical: (
            tuple((term, _compile(term)) for term in (canonical, *variants)),
            tuple((term, _compile(term)) for term in weak.get(canonical, ())),
        )
        for canonical, variants in glossary.synonyms_for(domain).items()
    }


@functools.lru_cache(maxsize=1)
def _tax_type_terms() -> tuple[tuple[str, tuple[CompiledTerm, ...]], ...]:
    return tuple((name, tuple(_compile(needle) for needle in needles)) for name, needles in glossary.TAX_TYPES.items())


@functools.lru_cache(maxsize=1)
def _hint_terms() -> dict[str, tuple[CompiledTerm, ...]]:
    return {domain: tuple(_compile(hint) for hint in hints) for domain, hints in glossary.DOMAIN_HINTS.items()}


def _domain_scores(index: TextIndex) -> dict[str, int]:
    return {domain: sum(1 for term in terms if index.contains(term)) for domain, terms in _hint_terms().items()}


def _find_topics(index: TextIndex, domain: str) -> dict[str, set[int]]:
    """Topic -> the clauses naming it. A topic found only through a weak trigger ("PT",
    "perusahaan"; "bayar ... jasa") is dropped when a topic found through its own words explains
    the question better (glossary.WEAK_TRIGGER_BLOCKERS: a payment to others is withholding, not
    the company's income tax; a foreign digital service is PMSE, not PPh 23)."""
    found: dict[str, set[int]] = {}
    weak_only: list[str] = []
    for canonical, (strong, weak) in _topic_terms(domain).items():
        numbers: set[int] = set()
        for _, compiled in strong:
            numbers |= index.find(compiled)
        if not numbers and weak:
            for _, compiled in weak:
                numbers |= index.find(compiled)
            if numbers:
                weak_only.append(canonical)
        if numbers:
            found[canonical] = numbers
    # First against the topics named outright, then against the weak ones that stood.
    for others in ([topic for topic in found if topic not in weak_only], None):
        others = list(found) if others is None else others
        for canonical in [topic for topic in weak_only if topic in found]:
            blockers = glossary.WEAK_TRIGGER_BLOCKERS.get(canonical, glossary.WITHHOLDING_TOPICS)
            if any(topic in blockers for topic in others if topic != canonical):
                del found[canonical]
    return found


def build_retrieval_query(analysis: QueryAnalysis, question: str, *, append_topics: bool = True) -> str:
    """The text embedded for vector search: the question, plus its canonical legal terms when
    ``append_topics`` (plan parts embed statutory wording of their own instead)."""
    if not append_topics:
        return question
    extra = [
        topic for topic in [*analysis.topics, *analysis.implied_topics] if topic.lower() not in question.lower()
    ]
    return f"{question} ({'; '.join(extra)})" if extra else question


def keyword_terms(analysis: QueryAnalysis, question: str | None = None) -> list[list[str]]:
    """Terms for the full-text query: single words and multi-word phrases (as token lists)."""
    source = question or analysis.retrieval_query
    terms: list[list[str]] = []
    for token in _TOKEN.findall(source.lower()):
        for part in re.split(r"[-/]", token):
            if part and part not in glossary.STOPWORDS and (len(part) > 2 or part.isdigit()):
                terms.append([part])
    for phrase in [*analysis.topics, *analysis.expansions]:
        words = [word for word in _TOKEN.findall(phrase.lower()) if word not in glossary.STOPWORDS]
        if len(words) > 1:
            terms.append(words)
        elif words and len(words[0]) > 2:
            terms.append(words)
    unique: list[list[str]] = []
    for term in terms:
        if term not in unique:
            unique.append(term)
    return unique[:40]


# -- full-text concepts ------------------------------------------------------------------------------

MAX_CONCEPTS = 10


def keyword_concepts(
    analysis: QueryAnalysis, question: str | None = None, *, implied: bool = False
) -> list[list[list[str]]]:
    """Query concepts for full-text search, in the plain format (compatibility wrapper of
    ``keyword_concept_specs``): topics first, then the question's words in their order.

    Each concept is a list of alternatives; each alternative is a token list (a phrase).
    E.g. "TI" -> [["teknologi", "informasi"], ["ti"], ["it"], ...].
    """
    return [spec.terms() for spec in _concept_specs(analysis, question, implied=implied)[:MAX_CONCEPTS]]


def keyword_concept_specs(
    analysis: QueryAnalysis,
    question: str | None = None,
    *,
    implied: bool = False,
    stats: LexemeStats | None = lexicon.FROM_SETTINGS,
    high_df_ratio: float | None = None,
) -> list[ConceptSpec]:
    """Query concepts for full-text search with their document frequency.

    Glossary topics found in the question become one concept each, with the variants that
    occur in regulations as alternatives ("pajak penghasilan pasal 23", "pph 23", "jasa lain";
    not "vendor"); the question's remaining content words become single-word concepts,
    deduplicated by lexeme ("perusahaan" and "usaha" are one). Words that triggered a topic,
    stop words, amounts ("Rp100 juta", "20x"), words generic to the domain ("pajak") and legal
    boilerplate are left out; cited article and regulation numbers stay (also as written in
    "PPh 22" or "PPh 4(2)"). ``implied`` adds the implied topics (searched, never gated).

    Order: topics, implied topics, then words from the rarest (``df`` from LEXEME_STATS_PATH,
    unknown counted as rare). A concept more common than ``high_df_ratio``
    (KEYWORD_HIGH_DF_RATIO) is ``optional``: it ranks, but is never required ("barang", or the
    topic "pajak pertambahan nilai" in the tax domain); a cited number never is.
    """
    threshold = lexicon.high_df_ratio() if high_df_ratio is None else high_df_ratio
    specs = []
    for spec in _concept_specs(analysis, question, implied=implied):
        df = lexicon.concept_df(analysis.domain, spec.alternatives, stats=stats)
        optional = spec.kind != "number" and df is not None and df > threshold
        specs.append(ConceptSpec(spec.alternatives, spec.kind, df=df, optional=optional))
    head = [spec for spec in specs if spec.kind in ("topic", "implied")]
    tail = sorted((spec for spec in specs if spec.kind not in ("topic", "implied")), key=lambda spec: spec.df or 0.0)
    return (head + tail)[:MAX_CONCEPTS]


def _concept_specs(analysis: QueryAnalysis, question: str | None, *, implied: bool) -> list[ConceptSpec]:
    """Concepts in question order (topics, implied topics, then words), without statistics."""
    text = (question or analysis.retrieval_query).lower()
    index = TextIndex(split_clauses(text))
    terms = _topic_terms(analysis.domain)
    generic = _generic_lexemes(analysis.domain)
    common = glossary.DOMAIN_COMMON_WORDS.get(analysis.domain, frozenset())
    slang = _trigger_words(analysis.domain)
    cited_numbers = _cited_numbers(analysis, text)
    specs: list[ConceptSpec] = []
    # Lexemes a topic accounts for: the words of its phrases found in the question. The words of
    # a pair ("bayar + jasa") stay concepts of their own, unless they are slang ("ruko").
    covered: set[str] = set()
    groups = (("topic", analysis.topics), ("implied", analysis.implied_topics if implied else ()))
    for kind, canonicals in groups:
        for canonical in canonicals:
            strong, weak = terms.get(canonical, (((canonical, _compile(canonical)),), ()))
            alternatives: list[str] = []
            for term, _ in strong:
                words = " ".join(word for part in _TOKEN.findall(term.lower()) for word in re.split(r"[-/]", part) if word)
                if glossary.searchable(term) and words and words not in alternatives:
                    alternatives.append(words)
            for term, compiled in (*strong, *weak):
                if lexicon.CO_OCCURRENCE not in term and index.contains(compiled):
                    covered |= term_words(compiled)
            if alternatives:
                specs.append(ConceptSpec(tuple(alternatives), kind))  # type: ignore[arg-type]
    for token in _TOKEN.findall(text):
        for word in re.split(r"[-/]", token):
            base = strip_clitics(word)
            lexeme = stem(word)
            if (
                not word
                or lexeme in covered
                or word in glossary.STOPWORDS
                or base in glossary.STOPWORDS
                or base in slang
                or base in common
                or lexeme in generic
                or (len(word) <= 2 and not word.isdigit())
                or (_AMOUNT.match(word) and word not in cited_numbers)
            ):
                continue
            covered.add(lexeme)
            specs.append(ConceptSpec((word,), "number" if word[0].isdigit() else "word"))
    return specs


@functools.lru_cache(maxsize=8)
def _generic_lexemes(domain: str) -> frozenset[str]:
    return frozenset(stem(word) for word in glossary.DOMAIN_GENERIC_WORDS.get(domain, ()))


@functools.lru_cache(maxsize=8)
def _trigger_words(domain: str) -> frozenset[str]:
    """Single words of the domain's vocabulary that never occur in regulations ("vendor",
    "ruko" in tax): never a full-text concept there. Elsewhere they are ordinary words."""
    vocabulary = {
        word
        for canonical, variants in glossary.synonyms_for(domain).items()
        for term in (canonical, *variants)
        for word in re.split(r"[\s+]+", term)
    }
    return frozenset(word for word in vocabulary if word in glossary.TRIGGER_ONLY)


# An amount written as one token: "200", "20x", "15jt", "100rb", "rp100", "rp2.500.000".
_AMOUNT = re.compile(r"^(?:rp)?\d+(?:[.,]\d+)*(?:x|rb|ribu|jt|juta|k|m|miliar|milyar|t|triliun)?$")
# Tax articles written colloquially (in lowercased text): "pph 22", "pph 4(2)", "pph 4 ayat 2", "pasal 25 ayat (1)".
_TAX_ARTICLE = re.compile(r"\b(?:pph|pasal)\s*(\d+)(?:\s*(?:ayat\s*\(?(\d+)\)?|\((\d+)\)))?")


def _cited_numbers(analysis: QueryAnalysis, text: str = "") -> set[str]:
    """Numbers that identify something the user cites (article, regulation number/year)."""
    numbers: set[str] = set()
    for article in analysis.article_refs:
        numbers.update(re.findall(r"\d+", f"{article.article} {article.paragraph or ''}"))
    for ref in analysis.regulation_refs:
        numbers.update(re.findall(r"\d+", f"{ref.number} {ref.year or ''}"))
    for match in _TAX_ARTICLE.finditer(text):
        numbers.update(number for number in match.groups() if number)
    return numbers


def _primary_intent(intents: list[str]) -> str:
    priority = [
        "comparison", "calculation", "definition", "procedure", "risk", "applicability", "compliance",
        "summarization", "regulation_lookup", "historical", "current_regulation",
    ]
    for name in priority:
        if name in intents:
            return name
    return "explanation"


def _contains_term(haystack: str, term: str, *, inflected: bool = False) -> bool:
    """Whole-word (or phrase) match; ``inflected`` also accepts -nya/-kan/-an on the last word."""
    term = term.strip().lower()
    if not term:
        return False
    suffix = "(?:nya|kan|an)?" if inflected else ""
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}{suffix}(?![a-z0-9])", haystack) is not None
