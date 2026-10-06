"""Search primitives without a database: the full-text tier cascade (build_concept_queries,
build_rank_query, keyword_search) and the HNSW scan settings of vector_search. A fake session
records every statement and answers the queries."""

import random
import re
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from typing import Any

import psycopg.errors
import pytest
from sqlalchemy.exc import OperationalError, ProgrammingError

from backend.retrieval import search, vector_index
from backend.retrieval.lexicon import ConceptSpec
from backend.retrieval.query_understanding import analyze_query, keyword_concepts
from backend.retrieval.types import Candidate, RetrievalFilters
from backend.retrieval.vector_index import VectorIndexSpec
from backend.tests.conftest import make_settings
from backend.tests.helpers import make_candidate

SETTINGS = make_settings(
    keyword_high_df_ratio=0.12, keyword_any_tier_max_df=0.03, keyword_statement_timeout_ms=800,
    retrieval_hnsw_ef_search=400, retrieval_vector_overfetch=4,
)
TAX = RetrievalFilters(domain="tax")
Q1 = "Kalau perusahaan saya bayar jasa ke vendor Rp100 juta, apakah ada pajaknya?"

# Concepts as query understanding would give them for Q1 and Q2 in the tax domain, with the
# document frequencies measured in the tax corpus.
PPH23 = ConceptSpec(("pajak penghasilan pasal 23", "pph 23", "imbalan jasa", "jasa lain"), "topic", df=0.004)
VENDOR = ConceptSpec(("vendor",), "word", df=0.0004)
JASA = ConceptSpec(("jasa",), "word", df=0.153, optional=True)
BAYAR = ConceptSpec(("bayar",), "word", df=0.23)  # too common, even though not flagged optional
PERUSAHAAN = ConceptSpec(("perusahaan",), "word", df=0.38, optional=True)
Q1_SPECS = [PPH23, BAYAR, JASA, VENDOR, PERUSAHAAN]

KAWASAN_BERIKAT = ConceptSpec(("kawasan berikat", "gudang berikat", "tempat penimbunan berikat"), "topic", df=0.004)
HASIL_PERTANIAN = ConceptSpec(("barang hasil pertanian tertentu", "cangkang", "sawit"), "topic", df=0.006)
PENYERAHAN = ConceptSpec(("penyerahan barang kena pajak", "penyerahan bkp"), "topic", df=0.02)
TIDAK_DIPUNGUT = ConceptSpec(("tidak dipungut",), "implied", df=0.015)
PPN = ConceptSpec(("pajak pertambahan nilai", "ppn"), "implied", df=0.11)
KOMODITAS = ConceptSpec(("komoditas",), "word", df=0.0024)
PERKEBUNAN = ConceptSpec(("perkebunan",), "word", df=0.04)  # the 7th required concept
JUAL = ConceptSpec(("jual",), "word", df=0.18, optional=True)
BARANG = ConceptSpec(("barang",), "word", df=0.26, optional=True)
TERTENTU = ConceptSpec(("tertentu",), "word", df=0.48, optional=True)
Q2_SPECS = [
    JUAL, BARANG, KAWASAN_BERIKAT, KOMODITAS, TERTENTU, HASIL_PERTANIAN, PERKEBUNAN, PENYERAHAN,
    TIDAK_DIPUNGUT, PPN,
]


def sql(spec: ConceptSpec) -> str:
    return "(" + " | ".join(" <-> ".join(alternative.split()) for alternative in spec.alternatives) + ")"


def tiers(concepts: list, settings: Any = SETTINGS) -> dict[str, str]:
    return dict(search.build_concept_queries(concepts, settings=settings))


# -- tier construction -----------------------------------------------------------------------------


def test_plain_concept_lists_keep_the_earlier_cascade() -> None:
    concepts = [[["kawasan", "berikat"], ["kb"]], [["jual"]], [["cangkang"]]]
    expected = [
        ("all", "(kawasan <-> berikat | kb) & (jual) & (cangkang)"),
        ("all_but_one", "((jual) & (cangkang)) | ((kawasan <-> berikat | kb) & (cangkang)) | "
                        "((kawasan <-> berikat | kb) & (jual))"),
        ("any", "(kawasan <-> berikat | kb) | (jual) | (cangkang)"),
    ]
    assert search.build_concept_queries(concepts, settings=SETTINGS) == expected
    # The same concepts as ConceptSpecs of unknown df search the same way.
    specs = [ConceptSpec.from_terms(concept, "word") for concept in concepts]
    assert search.build_concept_queries(specs, settings=SETTINGS) == expected
    assert search.build_concept_queries([[["pajak"]]], settings=SETTINGS) == [("all", "(pajak)")]
    assert search.build_concept_queries([], settings=SETTINGS) == []
    assert search.build_rank_query([]) is None


def test_q1_searches_jasa_but_not_the_amount() -> None:
    analysis = analyze_query(Q1, domain="tax")
    concepts = keyword_concepts(analysis, implied=True)
    queries = tiers(concepts)
    rank = search.build_rank_query(concepts)
    assert "(jasa)" in queries["all"] and rank is not None and "(jasa)" in rank
    for text in [*queries.values(), rank]:
        assert "rp100" not in text and not re.search(r"\b100\b", text)


def test_common_concepts_rank_but_never_filter() -> None:
    queries = tiers(Q1_SPECS)
    # The topic first, then the rarest word; pairs would repeat "all", so it is left out.
    assert list(queries) == ["all", "topics_and", "any"]
    assert queries["all"] == f"{sql(PPH23)} & {sql(VENDOR)}"
    assert queries["topics_and"] == sql(PPH23)
    assert queries["any"] == f"{sql(PPH23)} | {sql(VENDOR)}"
    for common in (JASA, BAYAR, PERUSAHAAN):  # optional, or df above KEYWORD_HIGH_DF_RATIO
        assert all(sql(common) not in query for query in queries.values())
    assert search.build_rank_query(Q1_SPECS) == " | ".join(sql(spec) for spec in Q1_SPECS)
    # Nothing required: nothing filters (the vector search still runs).
    assert search.build_concept_queries([JASA, BAYAR, PERUSAHAAN], settings=SETTINGS) == []
    # A lower ratio makes the topic too common as well.
    assert "topics_and" not in tiers(Q1_SPECS, make_settings(keyword_high_df_ratio=0.001))


def test_q2_tiers_put_topics_and_rare_concepts_first() -> None:
    queries = tiers(Q2_SPECS)
    assert list(queries) == ["all", "all_but_one", "pairs", "topics_and", "any"]
    core = [KAWASAN_BERIKAT, HASIL_PERTANIAN, PENYERAHAN, TIDAK_DIPUNGUT, PPN, KOMODITAS]
    assert queries["all"] == " & ".join(sql(spec) for spec in core)
    assert "cangkang | sawit" in queries["all"] and "barang <-> hasil <-> pertanian <-> tertentu" in queries["all"]
    assert queries["all_but_one"] == " | ".join(
        "(" + " & ".join(sql(spec) for spec in core if spec is not left) + ")" for left in core
    )
    # The 7th required concept is left out of the strict tiers and, being neither distinctive
    # nor of unknown df, out of "any" too.
    assert all(sql(PERKEBUNAN) not in query for query in queries.values())
    # Pairs: any two of the four rarest distinctive concepts (df <= KEYWORD_ANY_TIER_MAX_DF).
    rarest = [KOMODITAS, KAWASAN_BERIKAT, HASIL_PERTANIAN, TIDAK_DIPUNGUT]
    pairs = [f"({sql(a)} & {sql(b)})" for index, a in enumerate(rarest) for b in rarest[index + 1:]]
    assert queries["pairs"] == " | ".join(pairs)
    assert queries["topics_and"] == f"{sql(KAWASAN_BERIKAT)} & {sql(HASIL_PERTANIAN)} & {sql(PENYERAHAN)}"
    loose = [KAWASAN_BERIKAT, HASIL_PERTANIAN, PENYERAHAN, TIDAK_DIPUNGUT, KOMODITAS]
    assert queries["any"] == " | ".join(sql(spec) for spec in loose)
    rank = search.build_rank_query(Q2_SPECS) or ""
    for common in (JUAL, BARANG, TERTENTU, PERKEBUNAN, PPN):
        assert sql(common) in rank
        assert sql(common) not in queries["pairs"] and sql(common) not in queries["any"]


def test_unknown_df_is_required_and_may_match_alone() -> None:
    sawit = ConceptSpec(("sawit",), "word")
    queries = tiers([KOMODITAS, sawit, KAWASAN_BERIKAT])
    assert queries["all"] == f"{sql(KAWASAN_BERIKAT)} & {sql(KOMODITAS)} & (sawit)"  # unknown df last
    assert "(sawit)" not in queries["pairs"] and "(sawit)" in queries["any"]


def test_tiers_matching_the_same_chunks_are_left_out() -> None:
    three = [KOMODITAS, TIDAK_DIPUNGUT, ConceptSpec(("cangkang",), "word", df=0.0002)]
    assert list(tiers(three)) == ["all", "all_but_one", "any"]  # pairs of three = all but one
    assert list(tiers([KAWASAN_BERIKAT])) == ["all"]  # topics_and and any: the same single concept
    assert list(tiers([KOMODITAS, KOMODITAS])) == ["all"]  # a repeated concept counts once


def test_common_concepts_are_never_required_whatever_the_mix() -> None:
    generator = random.Random(7)
    kinds = ("topic", "implied", "word", "number")
    for _ in range(300):
        specs = [
            ConceptSpec(
                (f"w{index}",), generator.choice(kinds),
                df=generator.choice([None, generator.random() * 0.3]), optional=generator.random() < 0.15,
            )
            for index in range(generator.randint(1, 9))
        ]
        queries = tiers(specs)
        for spec in specs:
            term = f"({spec.alternatives[0]})"
            if spec.optional or (spec.df is not None and spec.df > 0.12):
                assert all(term not in query for query in queries.values())
            if spec.df is not None and spec.df > 0.03:
                assert term not in queries.get("any", "") and term not in queries.get("pairs", "")
        if "all" in queries:
            assert queries["all"].count("&") < search.MAX_REQUIRED_CONCEPTS


def test_only_letters_and_digits_reach_the_tsquery() -> None:
    hostile = [
        ConceptSpec(("pph 4(2)", "dan/atau"), "topic"),
        ConceptSpec(("x' | !y:* & (z", "é"), "word"),
        ConceptSpec(("'; DROP TABLE documents; --",), "word"),
    ]
    queries = tiers(hostile)
    for text in [*queries.values(), search.build_rank_query(hostile) or ""]:
        assert re.fullmatch(r"[a-z0-9 ()|&<>-]*", text), text
    assert queries["all"] == "(pph <-> 4 <-> 2 | dan <-> atau) & (x <-> y <-> z) & (drop <-> table <-> documents)"


# -- a fake session ----------------------------------------------------------------------------------


class FakeRow:
    def __init__(self, mapping: dict[str, Any]) -> None:
        self._mapping = mapping

    def __getattr__(self, name: str) -> Any:
        try:
            return self._mapping[name]
        except KeyError:
            raise AttributeError(name) from None


class FakeResult(list):
    def one(self) -> Any:
        return self[0]


class FakeSavepoint:
    def __init__(self, session: "FakeSession") -> None:
        self.session = session

    async def rollback(self) -> None:
        self.session.log.append(("ROLLBACK TO SAVEPOINT", {}))


@dataclass
class FakeSession:
    """Records statements; ``respond(sql, params)`` returns rows or raises."""

    respond: Callable[[str, dict[str, Any]], list[FakeRow]] = lambda text, params: []
    log: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> FakeResult:
        text = " ".join(str(statement).split())
        self.log.append((text, dict(params or {})))
        return FakeResult(self.respond(text, dict(params or {})))

    async def begin_nested(self) -> FakeSavepoint:
        self.log.append(("SAVEPOINT", {}))
        return FakeSavepoint(self)

    def statements(self) -> list[str]:
        return [text for text, _ in self.log]

    def queries(self, marker: str) -> list[dict[str, Any]]:
        return [params for text, params in self.log if marker in text]


def row(candidate: Candidate, **extra: Any) -> FakeRow:
    mapping = {spec.name: getattr(candidate, spec.name) for spec in fields(Candidate) if spec.init}
    return FakeRow(mapping | extra)


def keyword_rows(per_tsquery: dict[str, int], *, fail: dict[str, Exception] | None = None) -> Callable:
    """Answers each tier query with ``per_tsquery[tsq]`` new chunks (scores 0.9, 0.89, ...)."""

    def respond(text: str, params: dict[str, Any]) -> list[FakeRow]:
        if "ts_rank_cd" not in text:
            return []
        if fail and params["tsq"] in fail:
            raise fail[params["tsq"]]
        count = per_tsquery.get(params["tsq"], 0)
        return [row(make_candidate(domain="tax"), score=0.9 - index * 0.01) for index in range(count)]

    return respond


def statuses(log: list[dict[str, Any]]) -> list[tuple[str, str, int]]:
    return [(entry["tier"], entry["status"], entry["rows"]) for entry in log]


async def run_keyword_search(session: FakeSession, *, limit: int = 40, settings: Any = SETTINGS,
                             log: list | None = None) -> list[tuple[Candidate, float]]:
    return await search.keyword_search(
        session, fts_config="indonesian", concepts=Q2_SPECS, filters=TAX, limit=limit,  # type: ignore[arg-type]
        settings=settings, tier_log=log,
    )


# -- keyword_search ------------------------------------------------------------------------------------


async def test_each_tier_runs_in_a_savepoint_under_the_statement_timeout() -> None:
    queries = tiers(Q2_SPECS)
    session = FakeSession(keyword_rows({queries["all"]: 2, queries["all_but_one"]: 3}))
    log: list[dict[str, Any]] = []
    hits = await run_keyword_search(session, log=log)
    statements = session.statements()
    assert statements[:4] == [
        "SAVEPOINT",
        "SET LOCAL statement_timeout = 800",
        statements[2],
        "ROLLBACK TO SAVEPOINT",  # the query only reads: rolling back just undoes SET LOCAL
    ]
    assert "ts_rank_cd(dc.search_vector, rq, 32)" in statements[2] and "search_vector @@ q" in statements[2]
    assert statements.count("SAVEPOINT") == statements.count("ROLLBACK TO SAVEPOINT") == len(queries)
    assert statements.count("SET LOCAL statement_timeout = 800") == len(queries)
    selects = session.queries("ts_rank_cd")
    assert [params["tsq"] for params in selects] == list(queries.values())
    # Filtered by the tier, ranked by every concept (optional ones too); all bound as parameters.
    rank = search.build_rank_query(Q2_SPECS)
    assert all(params["rank_tsq"] == rank and params["domain"] == "tax" and params["limit"] == 40
               for params in selects)
    assert "tertentu" not in statements[2] and "kawasan" not in statements[2]
    # Tagged with the tier that found them; stricter tiers rank above looser ones.
    assert [candidate.keyword_tier for candidate, _ in hits] == ["all"] * 2 + ["all_but_one"] * 3
    scores = [score for _, score in hits]
    assert scores == sorted(scores, reverse=True) and min(scores[:2]) > max(scores[2:]) > 3
    # 5 rows found: fewer than ANY_TIER_MIN_ROWS, so "any" ran as well.
    assert statuses(log) == [
        ("all", "ok", 2), ("all_but_one", "ok", 3), ("pairs", "ok", 0), ("topics_and", "ok", 0), ("any", "ok", 0),
    ]
    assert all(entry["tsquery"] == queries[entry["tier"]] and entry["ms"] >= 0 for entry in log)


async def test_no_statement_timeout_means_no_savepoint() -> None:
    session = FakeSession(keyword_rows({}))
    await run_keyword_search(session, settings=make_settings(keyword_statement_timeout_ms=0))
    statements = session.statements()
    assert len(statements) == 5 and all("ts_rank_cd" in statement for statement in statements)


async def test_the_any_tier_is_skipped_once_ten_rows_were_found() -> None:
    queries = tiers(Q2_SPECS)
    session = FakeSession(keyword_rows({queries["all"]: 4, queries["pairs"]: 6, queries["any"]: 30}))
    log: list[dict[str, Any]] = []
    hits = await run_keyword_search(session, log=log)
    assert queries["any"] not in [params["tsq"] for params in session.queries("ts_rank_cd")]
    assert len(hits) == 10 and statuses(log)[-1] == ("any", "skipped", 0)
    # With 9 rows found, it runs and fills up to the limit.
    session = FakeSession(keyword_rows({queries["all"]: 4, queries["pairs"]: 5, queries["any"]: 30}))
    hits = await run_keyword_search(session, limit=20)
    assert len(hits) == 20 and [candidate.keyword_tier for candidate, _ in hits][-11:] == ["any"] * 11


async def test_the_cascade_stops_at_the_limit() -> None:
    queries = tiers(Q2_SPECS)
    session = FakeSession(keyword_rows({queries["all"]: 3, queries["all_but_one"]: 12}))
    log: list[dict[str, Any]] = []
    hits = await run_keyword_search(session, limit=12, log=log)
    assert len(hits) == 12 and [entry["tier"] for entry in log] == ["all", "all_but_one"]


async def test_a_timed_out_tier_keeps_the_rows_already_found() -> None:
    queries = tiers(Q2_SPECS)
    timeout = OperationalError(
        "SELECT ...", {}, psycopg.errors.QueryCanceled("canceling statement due to statement timeout")
    )
    session = FakeSession(
        keyword_rows({queries["all"]: 2, queries["pairs"]: 1}, fail={queries["all_but_one"]: timeout})
    )
    log: list[dict[str, Any]] = []
    hits = await run_keyword_search(session, log=log)
    assert [candidate.keyword_tier for candidate, _ in hits] == ["all", "all", "pairs"]
    # The failed statement's savepoint was rolled back, so the next tiers still ran; "any" did not.
    statements = session.statements()
    assert statements.count("SAVEPOINT") == statements.count("ROLLBACK TO SAVEPOINT") == 4
    assert statuses(log) == [
        ("all", "ok", 2), ("all_but_one", "timeout", 0), ("pairs", "ok", 1), ("topics_and", "ok", 0),
        ("any", "skipped", 0),
    ]
    # Any other database error is not a timeout: it is raised.
    broken = ProgrammingError("SELECT ...", {}, psycopg.errors.SyntaxError("syntax error in tsquery"))
    session = FakeSession(keyword_rows({}, fail={queries["all"]: broken}))
    with pytest.raises(ProgrammingError):
        await run_keyword_search(session)
    assert session.statements()[-1] == "ROLLBACK TO SAVEPOINT"


# -- vector search -----------------------------------------------------------------------------------------

SPEC = VectorIndexSpec(model_key="fastembed:test:384", dimension=384)


def vector_rows(*, iterative_scan: str | None = "off", fail: dict[str, Exception] | None = None) -> Callable:
    """Answers the pgvector probe and each k-NN query with ``limit`` rows (distance 0.1, 0.11, ...);
    the query of a vector in ``fail`` raises instead."""

    def respond(text: str, params: dict[str, Any]) -> list[FakeRow]:
        if "current_setting" in text:
            return [FakeRow({"loaded": True, "iterative_scan": iterative_scan})]
        if fail and params.get("qvec") in fail:
            raise fail[params["qvec"]]
        if "WITH knn" in text or "WITH scoped" in text:
            return [row(make_candidate(domain="tax"), distance=0.1 + index / 100) for index in range(params["limit"])]
        return []

    return respond


@pytest.fixture
def pgvector_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vector_index, "_iterative_scans", None)


@pytest.mark.usefixtures("pgvector_unknown")
async def test_vector_search_widens_the_scan_and_over_fetches() -> None:
    session = FakeSession(vector_rows())
    hits = await search.vector_search(
        session, spec=SPEC, query_vector="[0.1,0.2]", filters=TAX, limit=40, settings=SETTINGS,  # type: ignore[arg-type]
    )
    statements = session.statements()
    assert statements[0] == "SET LOCAL hnsw.ef_search = 400"
    assert "current_setting('hnsw.iterative_scan', true)" in statements[1]
    assert statements[2:4] == ["SET LOCAL hnsw.iterative_scan = relaxed_order", "SET LOCAL hnsw.max_scan_tuples = 50000"]
    (params,) = session.queries("WITH knn")
    assert params == {"qvec": "[0.1,0.2]", "fetch": 160, "limit": 40, "domain": "tax"}
    # The statement runs under RETRIEVAL_VECTOR_STATEMENT_TIMEOUT_MS in a savepoint (the HNSW settings stay).
    assert statements[4:6] == ["SAVEPOINT", "SET LOCAL statement_timeout = 1500"]
    knn = statements[6]
    assert "ORDER BY" in knn and "LIMIT :fetch )" in knn and knn.endswith("ORDER BY knn.distance LIMIT :limit")
    assert "[0.1,0.2]" not in knn  # the vector is bound, never written into the statement
    assert statements[7:] == ["ROLLBACK TO SAVEPOINT"]
    assert len(hits) == 40 and hits[0][1] == pytest.approx(0.9) and hits[1][1] == pytest.approx(0.89)


@pytest.mark.usefixtures("pgvector_unknown")
async def test_older_pgvector_gets_no_iterative_scan_settings() -> None:
    session = FakeSession(vector_rows(iterative_scan=None))  # pgvector < 0.8: the setting does not exist
    settings = make_settings(retrieval_hnsw_ef_search=100, retrieval_vector_overfetch=4)
    await search.vector_search(
        session, spec=SPEC, query_vector="[0]", filters=TAX, limit=40, settings=settings,  # type: ignore[arg-type]
    )
    statements = session.statements()
    # Without iterative scans the index returns at most ef_search rows: at least the over-fetch.
    assert statements[0] == "SET LOCAL hnsw.ef_search = 160"
    assert not any("iterative_scan =" in text or "max_scan_tuples" in text for text in statements)
    # The probe runs once per process.
    await search.vector_search(
        session, spec=SPEC, query_vector="[0]", filters=TAX, limit=40, settings=settings,  # type: ignore[arg-type]
    )
    assert sum("current_setting" in text for text in session.statements()) == 1


@pytest.mark.usefixtures("pgvector_unknown")
async def test_vector_search_many_runs_each_vector_in_turn() -> None:
    session = FakeSession(vector_rows())
    hits = await search.vector_search_many(
        session, spec=SPEC, vectors=["[1]", "[2]", "[3]"], filters=TAX, limit=[40, 24, 0],  # type: ignore[arg-type]
        settings=make_settings(retrieval_hnsw_ef_search=400, retrieval_vector_overfetch=300),
    )
    assert [len(item) for item in hits] == [40, 24, 0]
    assert [(params["qvec"], params["fetch"], params["limit"]) for params in session.queries("WITH knn")] == [
        ("[1]", 12000, 40), ("[2]", 7200, 24),
    ]
    statements = session.statements()
    assert statements.count("SET LOCAL hnsw.ef_search = 1000") == 1  # set once, clamped to pgvector's maximum
    shared = await search.vector_search_many(
        session, spec=SPEC, vectors=["[1]", "[2]"], filters=TAX, limit=5, settings=SETTINGS,  # type: ignore[arg-type]
    )
    assert [len(item) for item in shared] == [5, 5]
    with pytest.raises(ValueError, match="2 query vectors but 1 limits"):
        await search.vector_search_many(
            session, spec=SPEC, vectors=["[1]", "[2]"], filters=TAX, limit=[5], settings=SETTINGS,  # type: ignore[arg-type]
        )
    before = len(session.log)
    assert await search.vector_search_many(
        session, spec=SPEC, vectors=[], filters=TAX, limit=5, settings=SETTINGS,  # type: ignore[arg-type]
    ) == []
    assert len(session.log) == before


@pytest.mark.usefixtures("pgvector_unknown")
async def test_a_search_inside_documents_scans_them_exactly() -> None:
    session = FakeSession(vector_rows())
    documents = RetrievalFilters(domain="tax", document_ids=[make_candidate().document_id])
    hits = await search.vector_search(
        session, spec=SPEC, query_vector="[0.3]", filters=documents, limit=8,  # type: ignore[arg-type]
        settings=SETTINGS,
    )
    statements = session.statements()
    # No HNSW settings: the documents' chunks are materialised and ordered exactly, without over-fetch.
    assert not any("hnsw" in text or "current_setting" in text for text in statements)
    (params,) = session.queries("WITH scoped")
    assert params["fetch"] == params["limit"] == 8 and params["document_ids"] == documents.document_ids
    scan = next(text for text in statements if "WITH scoped" in text)
    assert "WITH scoped AS MATERIALIZED" in scan and "d.id = ANY(:document_ids)" in scan
    assert "(scoped.embedding)::vector(384) <=>" in scan and len(hits) == 8


@pytest.mark.usefixtures("pgvector_unknown")
async def test_a_vector_search_that_times_out_finds_nothing_and_the_others_still_run() -> None:
    timeout = OperationalError(
        "SELECT ...", {}, psycopg.errors.QueryCanceled("canceling statement due to statement timeout")
    )
    session = FakeSession(vector_rows(fail={"[2]": timeout}))
    hits = await search.vector_search_many(
        session, spec=SPEC, vectors=["[1]", "[2]", "[3]"], filters=TAX, limit=5, settings=SETTINGS,  # type: ignore[arg-type]
    )
    assert [len(item) for item in hits] == [5, 0, 5]
    statements = session.statements()
    assert statements.count("SAVEPOINT") == statements.count("ROLLBACK TO SAVEPOINT") == 3
    # Any other database error is raised; no time limit means no savepoint.
    broken = ProgrammingError("SELECT ...", {}, psycopg.errors.SyntaxError("syntax error"))
    with pytest.raises(ProgrammingError):
        await search.vector_search_many(
            FakeSession(vector_rows(fail={"[1]": broken})), spec=SPEC, vectors=["[1]"], filters=TAX,  # type: ignore[arg-type]
            limit=5, settings=SETTINGS,
        )
    session = FakeSession(vector_rows())
    await search.vector_search(
        session, spec=SPEC, query_vector="[1]", filters=TAX, limit=5,  # type: ignore[arg-type]
        settings=make_settings(retrieval_vector_statement_timeout_ms=0),
    )
    assert "SAVEPOINT" not in session.statements()


# -- the keyword budget of one retrieval -------------------------------------------------------------------


async def test_tiers_get_at_most_what_is_left_of_the_budget() -> None:
    queries = tiers(Q2_SPECS)
    session = FakeSession(keyword_rows({queries["all"]: 2}))
    budget = search.KeywordBudget.start(300)  # less than the 800 ms a tier may take
    await search.keyword_search(
        session, fts_config="indonesian", concepts=Q2_SPECS, filters=TAX, limit=40,  # type: ignore[arg-type]
        settings=SETTINGS, budget=budget,
    )
    limits = [int(text.rsplit("= ", 1)[1]) for text in session.statements() if text.startswith("SET LOCAL statement")]
    assert limits and all(limit <= 300 for limit in limits)
    # A spent budget starts no tier at all.
    session, log = FakeSession(keyword_rows({queries["all"]: 2})), []
    spent = search.KeywordBudget(deadline=0.0)
    hits = await search.keyword_search(
        session, fts_config="indonesian", concepts=Q2_SPECS, filters=TAX, limit=40,  # type: ignore[arg-type]
        settings=SETTINGS, budget=spent, tier_log=log,
    )
    assert hits == [] and session.statements() == [] and {entry["status"] for entry in log} == {"skipped"}


async def test_a_timeout_in_one_search_stops_the_loose_tier_of_the_next() -> None:
    queries = tiers(Q2_SPECS)
    timeout = OperationalError(
        "SELECT ...", {}, psycopg.errors.QueryCanceled("canceling statement due to statement timeout")
    )
    budget = search.KeywordBudget.start(5000)
    first = FakeSession(keyword_rows({}, fail={queries["all"]: timeout}))
    await search.keyword_search(
        first, fts_config="indonesian", concepts=Q2_SPECS, filters=TAX, limit=40,  # type: ignore[arg-type]
        settings=SETTINGS, budget=budget,
    )
    assert budget.timed_out
    second, log = FakeSession(keyword_rows({})), []
    await search.keyword_search(
        second, fts_config="indonesian", concepts=Q2_SPECS, filters=TAX, limit=40,  # type: ignore[arg-type]
        settings=SETTINGS, budget=budget, tier_log=log,
    )
    assert statuses(log)[-1] == ("any", "skipped", 0)
    assert queries["any"] not in [params["tsq"] for params in second.queries("ts_rank_cd")]


async def test_a_part_search_never_runs_the_loose_tier() -> None:
    queries = tiers(Q2_SPECS)
    session, log = FakeSession(keyword_rows({queries["any"]: 5})), []
    hits = await search.keyword_search(
        session, fts_config="indonesian", concepts=Q2_SPECS, filters=TAX, limit=40,  # type: ignore[arg-type]
        settings=SETTINGS, tier_log=log, allow_any=False,
    )
    assert hits == [] and statuses(log)[-1] == ("any", "skipped", 0)


async def test_set_local_takes_only_integers() -> None:
    session = FakeSession()
    for value in ("400; DROP TABLE documents", 400.0, True):
        with pytest.raises(TypeError):
            await search._set_local(session, "hnsw.ef_search", value)  # type: ignore[arg-type]
    with pytest.raises(KeyError):
        await search._set_local(session, "search_path", 1)
    await search._set_local(session, "statement_timeout", -5)
    assert session.statements() == ["SET LOCAL statement_timeout = 0"]
