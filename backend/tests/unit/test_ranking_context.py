import uuid
from datetime import date

from backend.retrieval import context as ctx
from backend.retrieval import ranking
from backend.retrieval.query_understanding import analyze_query
from backend.tests.conftest import make_settings
from backend.tests.helpers import make_candidate

TODAY = date(2026, 9, 22)
SETTINGS = make_settings()


def analyze(question: str, domain: str = "finance"):  # noqa: ANN201
    return analyze_query(question, domain=domain, today=TODAY)


# -- fusion ------------------------------------------------------------------------------


def test_rrf_fusion_normalised_and_both_lists_beat_one() -> None:
    both = make_candidate(vector_rank=1, keyword_rank=1)
    vector_only = make_candidate(vector_rank=1)
    keyword_only_low = make_candidate(keyword_rank=30)
    none = make_candidate()
    pool = {c.chunk_id: c for c in (both, vector_only, keyword_only_low, none)}
    ranking.fuse(pool, settings=SETTINGS)
    assert both.relevance == 1.0
    assert 0.0 < keyword_only_low.relevance < vector_only.relevance < both.relevance
    assert none.relevance == 0.0


def test_identifier_match_lifts_named_regulation() -> None:
    named = make_candidate(keyword_rank=40, identifier_match=True)
    named_article = make_candidate(keyword_rank=40, identifier_match=True, article_match=True)
    other = make_candidate(vector_rank=1, keyword_rank=1)
    ranking.fuse({c.chunk_id: c for c in (named, named_article, other)}, settings=SETTINGS)
    assert named.relevance >= 0.55
    assert named_article.relevance >= 0.7 > named.relevance


def test_weights_come_from_settings() -> None:
    keyword_heavy = make_settings(ranking_weight_semantic=0.0, ranking_weight_keyword=1.0)
    vector_only = make_candidate(vector_rank=1)
    keyword_only = make_candidate(keyword_rank=1)
    ranking.fuse({c.chunk_id: c for c in (vector_only, keyword_only)}, settings=keyword_heavy)
    assert vector_only.relevance == 0.0 and keyword_only.relevance == 1.0


# -- feature scoring ---------------------------------------------------------------------


def test_current_mode_prefers_active_over_revoked() -> None:
    active = make_candidate(status="active", relevance=0.5)
    revoked = make_candidate(status="revoked", relevance=0.5)
    unknown = make_candidate(status="unknown", relevance=0.5)
    ranking.score_candidates([active, revoked, unknown], analyze("Apa kewajiban bank saat ini?"), settings=SETTINGS)
    assert active.features["status"] == 1.0 and unknown.features["status"] == 0.6 and revoked.features["status"] == 0.0
    assert active.score > unknown.score > revoked.score


def test_official_text_beats_lower_authority_with_slightly_higher_similarity() -> None:
    official = make_candidate(relevance=0.80, authority=1.0)
    upload = make_candidate(relevance=0.83, authority=0.6, source_type="upload")
    ranking.score_candidates([official, upload], analyze("kewajiban bank"), settings=SETTINGS)
    assert official.score > upload.score


def test_historical_mode_prefers_documents_existing_at_reference_year() -> None:
    analysis = analyze("Bagaimana ketentuan PPN pada tahun 2019?", domain="tax")
    old = make_candidate(status="revoked", year=2015, relevance=0.5)
    new = make_candidate(status="active", year=2024, relevance=0.5)
    ranking.score_candidates([old, new], analysis, settings=SETTINGS)
    assert old.features["status"] == 1.0 and new.features["status"] == 0.2
    assert old.score > new.score


def test_metadata_match_on_regulation_key_article_and_tax_type() -> None:
    analysis = analyze("Pasal 2 PMK 77 Tahun 2026 tentang PPN", domain="tax")
    matching = make_candidate(regulation_key="PMK:77:2026", article="Pasal 2", document_type="PMK",
                              identifier_match=True, tags={"jenis_pajak": ["PPN"]}, relevance=0.5)
    other = make_candidate(regulation_key="PMK:1:2020", article="Pasal 9", document_type="PMK", relevance=0.5)
    ranking.score_candidates([matching, other], analysis, settings=SETTINGS)
    assert matching.features["metadata"] == 1.5  # capped (1.0 + 0.5 + 0.2 + 0.2)
    assert other.features["metadata"] == 0.2
    assert matching.score > other.score


def test_chunk_type_prior_and_recency() -> None:
    body = make_candidate(chunk_type="body", relevance=0.5, year=2020)
    closing = make_candidate(chunk_type="closing", relevance=0.5, year=2020)
    newer = make_candidate(chunk_type="body", relevance=0.5, year=2026)
    ranking.score_candidates([body, closing, newer], analyze("Peraturan terbaru tentang QRIS"), settings=SETTINGS)
    assert body.score > closing.score
    assert newer.features["recency"] == 1.0 and body.features["recency"] == 0.0
    assert newer.score > body.score


def test_apply_rerank_blends_scores() -> None:
    first = make_candidate(score=2.0)
    second = make_candidate(score=1.0)
    ranking.apply_rerank([first, second], [0.0, 1.0], weight=0.65)
    assert second.score > first.score
    assert first.rerank_score == 0.0 and second.features["rerank"] == 1.0


# -- evidence selection ------------------------------------------------------------------


def test_duplicate_text_is_removed() -> None:
    a = make_candidate(text="Bank wajib   melapor.")
    b = make_candidate(text="bank WAJIB melapor.", regulation_key=None)
    selection = ctx.select_evidence([a, b], analyze("bank melapor"), settings=SETTINGS)
    assert selection.selected == [a]
    assert selection.removed == [{"chunk_id": str(b.chunk_id), "reason": "duplicate_text"}]


def test_same_article_from_another_source_is_deduplicated() -> None:
    ojk = make_candidate(source_key="ojk_regulasi", text="Versi OJK Pasal 2.")
    sikepo = make_candidate(source_key="sikepo", text="Versi SIKePO Pasal 2 (teks sedikit berbeda).")
    same_source_other_chunk = make_candidate(source_key="ojk_regulasi", text="Lanjutan Pasal 2 dari OJK.")
    selection = ctx.select_evidence([ojk, sikepo, same_source_other_chunk], analyze("kewajiban bank"),
                                    settings=SETTINGS)
    assert selection.selected == [ojk, same_source_other_chunk]
    assert selection.removed == [{"chunk_id": str(sikepo.chunk_id), "reason": "same_article_other_source"}]


def test_per_document_cap_and_targeted_bonus() -> None:
    document_id = uuid.uuid4()
    many = [make_candidate(document_id=document_id, article=f"Pasal {n}", text=f"isi pasal {n}") for n in range(10)]
    untargeted = ctx.select_evidence(many, analyze("kewajiban bank"), settings=SETTINGS)
    assert len(untargeted.selected) == SETTINGS.context_max_chunks_per_document
    assert {r["reason"] for r in untargeted.removed} == {"document_cap"}
    targeted = ctx.select_evidence(many, analyze("kewajiban bank dalam POJK 30 Tahun 2026"), settings=SETTINGS)
    assert len(targeted.selected) == SETTINGS.context_max_chunks_per_document + 3


def test_token_budget_and_max_chunks() -> None:
    settings = make_settings(context_max_tokens=100, context_max_chunks=2)
    big = [make_candidate(token_count=60, text=f"teks {n}") for n in range(4)]
    selection = ctx.select_evidence(big, analyze("kewajiban"), settings=settings)
    assert len(selection.selected) == 1  # second would exceed 100 tokens
    assert any(r["reason"] == "token_budget" for r in selection.removed)
    small = [make_candidate(token_count=5, text=f"teks kecil {n}") for n in range(5)]
    assert len(ctx.select_evidence(small, analyze("kewajiban"), settings=settings).selected) == 2


def test_number_evidence_groups_by_document_and_orders_by_position() -> None:
    doc_a, doc_b = uuid.uuid4(), uuid.uuid4()
    a2 = make_candidate(document_id=doc_a, chunk_index=2)
    b0 = make_candidate(document_id=doc_b, chunk_index=0)
    a1 = make_candidate(document_id=doc_a, chunk_index=1)
    evidence = ctx.number_evidence([a2, b0, a1])
    assert [(e.number, e.candidate) for e in evidence] == [(1, a1), (2, a2), (3, b0)]


def test_sufficiency_rules() -> None:
    analysis = analyze("kewajiban pelaporan teknologi informasi bank")
    relevant = make_candidate(text="Bank wajib menyampaikan laporan penggunaan teknologi informasi.",
                              vector_similarity=0.5)
    assert ctx.is_sufficient([relevant], analysis, settings=SETTINGS) is True
    assert relevant.features["keyword_coverage"] >= 0.6

    unrelated = make_candidate(heading="", text="Ketentuan tentang bea meterai atas dokumen.", vector_similarity=0.9)
    assert ctx.is_sufficient([unrelated], analysis, settings=SETTINGS) is False

    named = make_candidate(heading="", text="teks lain sama sekali", identifier_match=True)
    assert ctx.is_sufficient([named], analysis, settings=SETTINGS) is True
    assert ctx.is_sufficient([], analysis, settings=SETTINGS) is False


def test_light_stem_matches_affixed_forms() -> None:
    assert ctx.light_stem("kewajiban") == "wajib"
    assert ctx.light_stem("dilaporkan") == ctx.light_stem("laporkan")
    candidate = make_candidate(heading="", text="kewajiban bank untuk dilaporkan")
    assert ctx.keyword_coverage(candidate, ["wajib", "laporkan", "2026"]) == 1.0  # digits ignored
