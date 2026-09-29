"""Deterministic query understanding.

Classifies intent and temporal mode, extracts entities (regulation numbers, articles,
institutions, document and tax types) and builds the keyword/embedding queries. It is
rule based on purpose: fast, free and predictable. An optional LLM step (see
``backend.rag.service``) only rewrites context-dependent follow-up questions.
"""

import re
from dataclasses import asdict, dataclass, field
from datetime import date

from backend.ingestion.legal_metadata import ArticleRef, RegulationRef, find_article_refs, find_regulation_refs
from backend.retrieval import glossary

INTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("comparison", re.compile(r"\b(bandingkan|perbandingan|perbedaan|beda(nya)?|dibandingkan|versus|vs\.?|compare|difference)\b", re.I)),
    ("calculation", re.compile(r"\b(berapa|hitung(an)?|menghitung|perhitungan|besaran|besarnya|kena (pajak|pph|ppn) berapa|how much|calculate)\b", re.I)),
    ("definition", re.compile(r"\b(apa yang dimaksud|yang dimaksud dengan|definisi|pengertian|arti(nya)? dari|apa itu|what is|meaning of)\b", re.I)),
    ("procedure", re.compile(r"\b(bagaimana cara|tata cara|prosedur|langkah|mekanisme|proses|how to|procedure)\b", re.I)),
    ("risk", re.compile(r"\b(sanksi|risiko|konsekuensi|denda|pelanggaran|akibat|tidak (dipenuhi|dilaksanakan|menyampaikan)|penalty|consequence)\b", re.I)),
    ("compliance", re.compile(r"\b(wajib|kewajiban|harus dipenuhi|persyaratan|syarat|memenuhi|kepatuhan|compliance|obligation|requirement)\b", re.I)),
    ("regulation_lookup", re.compile(r"\b(dasar hukum(nya)?|regulasi|peraturan apa|landasan hukum|legal basis|which regulation)\b", re.I)),
    ("summarization", re.compile(r"\b(ringkas(an|kan)?|rangkum(an)?|secara sederhana|sederhana(nya)?|intisari|summar(y|ize)|simpl(e|ify))\b", re.I)),
    ("current_regulation", re.compile(r"\b(berlaku saat ini|yang berlaku|masih berlaku|sekarang|saat ini|terbaru|terkini|current(ly)?|latest|in force)\b", re.I)),
    ("historical", re.compile(r"\b(sebelum(nya)?|dahulu|dulu|lama|historis|sejarah|pernah|dicabut|sebelum diubah|historical|previous(ly)?)\b", re.I)),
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
    # Concepts a calculation needs though the question does not name them
    # (glossary.CALCULATION_TOPICS): searched for, never required by the sufficiency gate.
    implied_topics: list[str] = field(default_factory=list)
    retrieval_query: str = ""
    rewritten: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def regulation_keys(self) -> list[str]:
        return [ref.key for ref in self.regulation_refs]

    def to_dict(self) -> dict:
        data = asdict(self)
        data["regulation_refs"] = [{"key": ref.key, "label": ref.label} for ref in self.regulation_refs]
        data["article_refs"] = [ref.label for ref in self.article_refs]
        return data


def analyze_query(question: str, *, domain: str, has_history: bool = False, today: date | None = None) -> QueryAnalysis:
    text = " ".join(question.split())
    lowered = f" {text.lower()} "
    today = today or date.today()

    intents = [name for name, pattern in INTENT_PATTERNS if pattern.search(text)]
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
    tax_types = [name for name, needles in glossary.TAX_TYPES.items() if any(_contains_term(lowered, needle) for needle in needles)]

    topics: list[str] = []
    expansions: list[str] = []
    synonyms = glossary.synonyms_for(domain)
    for canonical, variants in synonyms.items():
        terms = (canonical, *variants)
        if any(_contains_term(lowered, term) for term in terms):
            topics.append(canonical)
            for term in terms:
                if not _contains_term(lowered, term) and term not in expansions:
                    expansions.append(term)
    # Searched for, but not required of the evidence (the sufficiency gate uses ``topics``):
    # only for an amount to calculate ("gaji 200 juta"), not any "berapa" question on the
    # topic ("Berapa PTKP karyawan lajang?").
    implied_topics: list[str] = []
    if "calculation" in intents and _MONEY_AMOUNT.search(text):
        needs = glossary.CALCULATION_TOPICS.get(domain, {})
        for canonical in [needed for topic in topics for needed in needs.get(topic, ())]:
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
    for other, hints in glossary.DOMAIN_HINTS.items():
        if other == domain:
            continue
        other_hits = sum(1 for hint in hints if _contains_term(lowered, hint))
        own_hits = sum(1 for hint in glossary.DOMAIN_HINTS.get(domain, ()) if _contains_term(lowered, hint))
        if other_hits >= 1 and other_hits > own_hits:
            suggested_domain = other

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
    )
    analysis.retrieval_query = build_retrieval_query(analysis, text)
    return analysis


def build_retrieval_query(analysis: QueryAnalysis, question: str) -> str:
    """The text embedded for vector search: the question plus canonical legal terms."""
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


# Words present in most regulatory chunks: useless as *required* keyword terms.
COMMON_LEGAL_WORDS = frozenset(
    """bank umum ketentuan pasal ayat huruf angka peraturan otoritas jasa keuangan wajib kewajiban
    indonesia nomor tahun lembaga pihak dilakukan melakukan termasuk sesuai dapat terhadap""".split()
)


def keyword_concepts(
    analysis: QueryAnalysis, question: str | None = None, *, implied: bool = False
) -> list[list[list[str]]]:
    """Query concepts for full-text search.

    Each concept is a list of alternatives; each alternative is a token list (a phrase).
    E.g. "TI" -> [["teknologi", "informasi"], ["ti"], ["it"], ...]. Glossary phrases found in the
    question become one concept (with their variants); remaining content words become
    single-word concepts. Common legal words (and words generic to the domain) are kept only
    inside phrases. Amounts ("200", "20x") are dropped unless they are a cited article or
    regulation number (including tax articles written as "PPh 22" or "PPh 4(2)").
    ``implied`` adds the implied topics (search only, never the sufficiency gate).
    """
    text = (question or analysis.retrieval_query).lower()
    synonyms = glossary.synonyms_for(analysis.domain)
    generic = glossary.DOMAIN_GENERIC_WORDS.get(analysis.domain, frozenset())
    cited_numbers = _cited_numbers(analysis, text)
    concepts: list[list[list[str]]] = []
    covered: set[str] = set()
    for canonical in [*analysis.topics, *(analysis.implied_topics if implied else ())]:
        variants = (canonical, *synonyms.get(canonical, ()))
        alternatives: list[list[str]] = []
        for variant in variants:
            words = [word for part in _TOKEN.findall(variant.lower()) for word in re.split(r"[-/]", part) if word]
            if words and words not in alternatives:
                alternatives.append(words)
            if _contains_term(f" {text} ", variant):
                covered.update(words)
        if alternatives:
            concepts.append(alternatives)
    for token in _TOKEN.findall(text):
        for word in re.split(r"[-/]", token):
            if (
                not word
                or word in covered
                or word in glossary.STOPWORDS
                or word in COMMON_LEGAL_WORDS
                or word in generic
                or (len(word) <= 2 and not word.isdigit())
                or (_AMOUNT.match(word) and word not in cited_numbers)
            ):
                continue
            covered.add(word)
            concepts.append([[word]])
    return concepts[:10]


_AMOUNT = re.compile(r"^\d+(?:x|rb|jt|k|m)?$")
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
        "comparison", "calculation", "definition", "procedure", "risk", "compliance", "summarization",
        "regulation_lookup", "historical", "current_regulation",
    ]
    for name in priority:
        if name in intents:
            return name
    return "explanation"


def _contains_term(haystack: str, term: str) -> bool:
    term = term.strip().lower()
    if not term:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", haystack) is not None
