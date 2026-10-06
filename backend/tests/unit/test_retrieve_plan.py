"""Planned retrieval (RetrievalService.retrieve with a QueryPlan): fusion per part, the ranking
fixes, per-part evidence quotas and the per-part sufficiency gate. The search primitives run
against a small in-memory corpus (no database): vector search by feature-hashing cosine, full
text by evaluating the real tier tsqueries on stemmed tokens."""

import asyncio
import copy
import json
import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import pytest

from backend.embeddings.local import HashingEmbedder
from backend.retrieval import context as ctx
from backend.retrieval import lexicon, ranking, search
from backend.retrieval import service as retrieval_service
from backend.retrieval.lexicon import ConceptSpec
from backend.retrieval.planner import PlanPart, QueryPlan, heuristic_plan
from backend.retrieval.query_understanding import analyze_query
from backend.retrieval.service import RetrievalService
from backend.retrieval.types import Candidate, RetrievalFilters
from backend.tests.conftest import make_settings
from backend.tests.helpers import make_candidate

Q1 = "Kalau perusahaan saya bayar jasa ke vendor Rp100 juta, apakah ada pajaknya?"
Q2 = ("Misal saya jual barang ke kawasan berikat, apakah saya kena pajak? Misal juga saya jual barang komoditas "
      "tertentu seperti cangkang sawit, apakah berbeda pajaknya dengan pajak jual barang lain?")
SETTINGS = make_settings()


@pytest.fixture(autouse=True)
def _no_lexeme_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """Word statistics come from the built-in list, whatever LEXEME_STATS_PATH holds."""
    monkeypatch.setattr(lexicon, "lexeme_stats", lambda: None)


def plan_of(question: str, domain: str = "tax") -> tuple[Any, QueryPlan]:
    analysis = analyze_query(question, domain=domain, append_topics=False)
    return analysis, heuristic_plan(analysis, question=question)


# -- fusion ------------------------------------------------------------------------------------


def test_each_part_is_fused_like_the_whole_question() -> None:
    part_top = make_candidate(part_ranks={"p2": [("vector", 1)]})
    question_top = make_candidate(vector_rank=1)
    everywhere = make_candidate(vector_rank=1, part_ranks={"p1": [("vector", 1), ("keyword", 1), ("vector", 3)]})
    ranking.fuse({c.chunk_id: c for c in (part_top, question_top, everywhere)}, settings=SETTINGS)
    # a part's best chunk competes with the question's best, and a chunk keeps its best group
    assert part_top.relevance == pytest.approx(question_top.relevance) == pytest.approx(0.5)
    assert everywhere.relevance == 1.0


def test_planned_regulations_are_lifted_below_named_ones() -> None:
    planned = make_candidate(planned_match=True)
    planned_article = make_candidate(planned_match=True, article_match=True)
    named = make_candidate(identifier_match=True)
    named_article = make_candidate(identifier_match=True, article_match=True)
    unrelated = make_candidate(keyword_rank=30)
    ranking.fuse({c.chunk_id: c for c in (planned, planned_article, named, named_article, unrelated)},
                 settings=SETTINGS)
    assert planned.relevance == pytest.approx(SETTINGS.retrieval_planned_ref_floor) == pytest.approx(0.45)
    assert planned_article.relevance == pytest.approx(0.6)
    assert planned.relevance < named.relevance < planned_article.relevance < named_article.relevance
    assert unrelated.relevance < planned.relevance


# -- ranking: the saved Q2 trace ---------------------------------------------------------------

PPN_KB = "Perlakuan Pajak Pertambahan Nilai atas Barang di Kawasan Berikat"
BKP_FREE = "Barang Kena Pajak Tertentu yang Dibebaskan dari Pengenaan Pajak Pertambahan Nilai"
TITLES = {
    "PP:85:2015": "Perubahan atas Peraturan Pemerintah nomor 32 tahun 2009 tentang Tempat Penimbunan Berikat",
    "KMK:393:2004": "Perlakuan Pajak Pertambahan Nilai, Pajak Penjualan atas Barang Mewah dan Bea Masuk, di Kawasan "
                    "Berikat (bonded Zone) Daerah Industri Pulau Batam",
    "PMK:255:2011": "Perubahan atas Peraturan Menteri Keuangan Republik Indonesia nomor 147/pmk.04/2011 tentang Kawasan "
                    "Berikat",
    "PMK:147:2011": "Kawasan Berikat",
    "PMK:65:2021": "Perubahan atas Peraturan Menteri Keuangan nomor 131/pmk.04/2018 tentang Kawasan Berikat",
    "PMK:177:2016": "Pembebasan Bea Masuk dan Tidak Dipungut Pajak Pertambahan Nilai atas Impor Barang oleh Industri Kecil",
    "PMK:160:2018": "Pembebasan Bea Masuk dan Tidak Dipungut Pajak Pertambahan Nilai atas Impor Barang untuk Diolah",
    "PMK:161:2018": "Pembebasan Bea Masuk dan Tidak Dipungut Pajak Pertambahan Nilai atas Impor Barang untuk Diolah",
    "PP:32:2009": "Tempat Penimbunan Berikat",
    "PMK:16:2005": PPN_KB, "PP:45:2000": BKP_FREE, "PP:13:2001": BKP_FREE, "PP:85:2001": BKP_FREE, "PP:30:2005": BKP_FREE,
    "PMK:131:2018": "Kawasan Berikat",
}
# The fused ranking of Q2 in the tax domain (scratchpad diag/trace_Q2_tax.json, relevance as fused
# there): (regulation key, document number, source, status, article, chunk type, relevance). The
# two PMK 131/2018 rows (vector rank 6, keyword rank 4) finished #31/#33 under the old off-topic
# penalty of its empty DJP category; the revoked 255 and 147/PMK.04/2011 were #3, #5 and #7.
Q2_TRACE = [
    ("PP:85:2015", "85 TAHUN 2015", "djp_peraturan", "active", "Pasal 14", "body", 0.6227),
    ("KMK:393:2004", "393/KMK.03/2004", "djp_peraturan", "active", "Pasal 2", "body", 0.5),
    ("PMK:255:2011", "255/PMK.04/2011", "djp_peraturan", "revoked", "Pasal 14", "body", 0.8099),
    ("KMK:393:2004", "393/KMK.03/2004", "djp_peraturan", "active", "Pasal 3", "body", 0.4919),
    ("PMK:147:2011", "147/PMK.04/2011", "djp_peraturan", "revoked", "Pasal 33", "body", 0.7481),
    ("PMK:65:2021", "65/PMK.04/2021", "djp_peraturan", "active", "Pasal 21", "body", 0.4692),
    ("PMK:147:2011", "147/PMK.04/2011", "djp_peraturan", "revoked", "Pasal 36", "body", 0.7234),
    ("KMK:393:2004", "393/KMK.03/2004", "djp_peraturan", "active", None, "preamble", 0.4841),
    ("PMK:177:2016", "177/PMK.04/2016", "jdih_kemenkeu", "active", "Pasal 40", "body", 0.4296),
    ("PMK:160:2018", "160/PMK.04/2018", "djp_peraturan", "active", "Pasal 37", "body", 0.3961),
    ("PP:32:2009", "32 TAHUN 2009", "djp_peraturan", "active", "Pasal 14", "body", 0.4841),
    ("PMK:65:2021", "65/PMK.04/2021", "djp_peraturan", "active", "Pasal 29B", "body", 0.4296),
    ("PMK:16:2005", "16/PMK.03/2005", "djp_peraturan", "active", "Pasal 2", "body", 0.372),
    ("PP:32:2009", "32 TAHUN 2009", "djp_peraturan", "active", "Pasal 14", "body", 0.4485),
    ("PMK:147:2011", "147/PMK.04/2011", "djp_peraturan", "revoked", "Pasal 50", "body", 0.6638),
    ("PP:45:2000", "45 TAHUN 2000", "djp_peraturan", "active", None, "elucidation", 0.3675),
    ("PP:13:2001", "13 TAHUN 2001", "djp_peraturan", "active", None, "elucidation", 0.3631),
    ("PMK:65:2021", "65/PMK.04/2021", "djp_peraturan", "active", "Pasal 29A", "body", 0.3765),
    ("PP:85:2001", "85 TAHUN 2001", "djp_peraturan", "active", None, "preamble", 0.4067),
    ("PP:13:2001", "13 TAHUN 2001", "djp_peraturan", "active", None, "preamble", 0.4013),
    ("PMK:16:2005", "16/PMK.03/2005", "djp_peraturan", "active", None, "preamble", 0.3812),
    ("PP:85:2015", "85 TAHUN 2015", "djp_peraturan", "active", "Pasal 14", "body", 0.3861),
    ("PMK:65:2021", "65/PMK.04/2021", "djp_peraturan", "active", "Pasal 21", "body", 0.3466),
    ("PMK:16:2005", "16/PMK.03/2005", "jdih_kemenkeu", "active", None, "preamble", 0.372),
    ("PP:85:2001", "85 TAHUN 2001", "djp_peraturan", "active", None, "elucidation", 0.3144),
    ("PMK:16:2005", "16/PMK.03/2005", "jdih_kemenkeu", "active", None, "preamble", 0.3506),
    ("PMK:16:2005", "16/PMK.03/2005", "djp_peraturan", "active", None, "preamble", 0.3466),
    ("PMK:161:2018", "PMK-161/PMK.04/2018", "djp_peraturan", "active", "Pasal 37", "body", 0.3211),
    ("KMK:393:2004", "393/KMK.03/2004", "djp_peraturan", "active", None, "preamble", 0.3427),
    ("PP:30:2005", "30 TAHUN 2005", "djp_peraturan", "revoked", "Pasal I", "body", 0.5),
    ("PMK:131:2018", "131/PMK.04/2018", "djp_peraturan", "active", "Pasal 29", "body", 0.4766),
    ("PMK:131:2018", "131/PMK.04/2018", "djp_peraturan", "active", "Pasal 21", "body", 0.4621),
]


def q2_trace_candidates() -> list[Candidate]:
    documents: dict[tuple[str, str], uuid.UUID] = {}
    candidates = []
    for key, number, source, status, article, chunk_type, relevance in Q2_TRACE:
        if key == "PMK:131:2018":
            tags: dict = {"jenis_pajak": []}  # not categorised by DJP
        else:
            tags = {} if source == "jdih_kemenkeu" else {"jenis_pajak": ["PPN"]}
        candidates.append(make_candidate(
            document_id=documents.setdefault((key, source), uuid.uuid4()), regulation_key=key, document_number=number,
            source_key=source, status=status, article=article, chunk_type=chunk_type, relevance=relevance,
            domain="tax", title=TITLES[key], subject=TITLES[key], year=int(key.split(":")[2]), tags=tags,
            document_type=key.split(":")[0],
        ))
    return candidates


REVOKED_BY_131 = {
    "PMK:147:2011": [{"relation": "Dicabut oleh", "reference": "131/PMK.04/2018"}],
    "PMK:255:2011": [{"relation": "Diubah oleh", "reference": "65/PMK.04/2021"},
                     {"relation": "Dicabut oleh", "reference": "Peraturan Menteri Keuangan Nomor 131/PMK.04/2018"}],
}


@pytest.mark.parametrize("status_weight", [SETTINGS.ranking_weight_status, 0.5])
def test_saved_q2_trace_ranks_the_regulation_in_force_above_its_revoked_predecessors(status_weight: float) -> None:
    candidates = q2_trace_candidates()
    documents = {candidate.regulation_key: candidate.document_id for candidate in candidates}
    relations = {documents[key]: links for key, links in REVOKED_BY_131.items()}
    superseded = ranking.superseded_documents(candidates, relations)
    assert superseded == {documents["PMK:147:2011"], documents["PMK:255:2011"]}
    ranking.score_candidates(candidates, analyze_query(Q2, domain="tax"),
                             settings=make_settings(ranking_weight_status=status_weight), superseded=superseded)
    ranked = [candidate.regulation_key for candidate in sorted(candidates, key=lambda c: c.score, reverse=True)]
    first_131 = ranked.index("PMK:131:2018")
    assert first_131 < 10
    for revoked in ("PMK:255:2011", "PMK:147:2011"):
        assert ranked.index(revoked) > first_131
    kb = next(c for c in candidates if c.regulation_key == "PMK:131:2018")
    assert kb.features["off_topic"] == 0.0 and kb.features["succession"] == 0.0


def test_succession_needs_the_revoking_regulation_among_the_candidates() -> None:
    old = make_candidate(domain="tax", status="revoked", regulation_key="PMK:147:2011", relevance=0.8)
    new = make_candidate(domain="tax", regulation_key="PMK:131:2018", document_number="131/PMK.04/2018", relevance=0.5)
    pp = make_candidate(domain="tax", status="revoked", regulation_key="PP:30:2005", relevance=0.5)
    relations = {
        old.document_id: [{"relation": "Dicabut oleh", "reference": "131/PMK.04/2018"}],
        pp.document_id: [{"relation": "Dicabut oleh", "reference": "PP 99 Tahun 2020"}],  # successor not retrieved
    }
    assert ranking.superseded_documents([old, new, pp], relations) == {old.document_id}
    # by document number when the reference has no regulation type ("85 TAHUN 2015")
    unnamed = make_candidate(domain="tax", regulation_key="PP:85:2015", document_number="85 TAHUN 2015")
    assert ranking.superseded_documents(
        [old, unnamed], {old.document_id: [{"relation": "Dicabut oleh", "reference": "85  tahun 2015"}]}
    ) == {old.document_id}
    assert ranking.superseded_documents([old], relations) == set()

    superseded = {old.document_id}
    current = analyze_query("Apa ketentuan kawasan berikat?", domain="tax")
    ranking.score_candidates([old, new], current, settings=SETTINGS, superseded=superseded)
    assert old.features["succession"] == 1.0 and new.features["succession"] == 0.0
    demoted = old.score
    historical = analyze_query("Bagaimana aturan kawasan berikat sebelum diubah pada tahun 2015?", domain="tax")
    ranking.score_candidates([old, new], historical, settings=SETTINGS, superseded=superseded)
    assert old.features["succession"] == 0.0
    named = make_candidate(domain="tax", status="revoked", regulation_key="PMK:147:2011", identifier_match=True,
                           document_id=old.document_id, relevance=0.8)
    ranking.score_candidates([named, new], current, settings=SETTINGS, superseded=superseded)
    assert named.features["succession"] == 0.0 and named.score > demoted  # the user asked for it


def test_copies_share_tax_categories_and_tax_titles_are_never_off_topic() -> None:
    analysis = analyze_query("Apakah jasa kebersihan dipotong PPh 23?", domain="tax")
    djp = make_candidate(domain="tax", regulation_key="PMK:141:2015", relevance=0.5, tags={"jenis_pajak": ["KUP", "PPh"]})
    jdih = make_candidate(domain="tax", regulation_key="PMK:141:2015", relevance=0.5, source_key="jdih_kemenkeu", tags={})
    stamp = make_candidate(domain="tax", regulation_key="PP:86:2021", relevance=0.5, title="Bea Meterai",
                           subject="Bea Meterai", tags={"jenis_pajak": ["Lainnya"]})
    court = make_candidate(domain="tax", regulation_key="UU:3:2009", relevance=0.5, title="Mahkamah Agung",
                           subject="Mahkamah Agung", tags={"jenis_pajak": ["Lainnya"]})
    ranking.score_candidates([djp, jdih, stamp, court], analysis, settings=SETTINGS)
    assert ranking.inherited_tax_types([djp, jdih])["PMK:141:2015"] == ["KUP", "PPh"]
    assert jdih.features["metadata"] == djp.features["metadata"] >= 0.2  # the PPh category counts for both copies
    assert stamp.features["off_topic"] == 0.0 and court.features["off_topic"] == 1.0


def test_an_attachment_naming_a_rare_part_concept_keeps_its_rank() -> None:
    analysis, plan = plan_of(Q2)
    lampiran = make_candidate(domain="tax", chunk_type="attachment", relevance=0.5, parts={"p2"},
                              text="Barang hasil perkebunan: kelapa sawit berupa tandan buah segar, cangkang dan inti sawit.")
    # the rare concept of another part than the chunk's own does not count
    other_part = make_candidate(domain="tax", chunk_type="attachment", relevance=0.5, parts={"p1"},
                                text="Daftar cangkang dan inti sawit.")
    plain = make_candidate(domain="tax", chunk_type="attachment", relevance=0.5, text="Contoh formulir laporan.")
    ranking.score_candidates([lampiran, other_part, plain], analysis, settings=SETTINGS, plan=plan)
    assert lampiran.features["chunk_prior"] == 0.0
    assert other_part.features["chunk_prior"] == plain.features["chunk_prior"] == ranking.CHUNK_TYPE_PRIOR["attachment"]
    ranking.score_candidates([lampiran], analysis, settings=SETTINGS)  # no plan: the prior stays
    assert lampiran.features["chunk_prior"] == ranking.CHUNK_TYPE_PRIOR["attachment"]


def test_title_match_ignores_words_common_in_the_domain() -> None:
    stems = ranking._query_stems(analyze_query(Q2, domain="tax"))
    assert {"barang", "jual", "pajak"}.isdisjoint(stems) and ctx.light_stem("berikat") in stems
    generic = make_candidate(domain="tax", title="Pajak atas Penjualan Barang", subject=None)
    specific = make_candidate(domain="tax", title="Kawasan Berikat", subject=None)
    assert ranking.title_match(generic, stems) == 0.0 < ranking.title_match(specific, stems)


# -- evidence selection --------------------------------------------------------------------------


def test_each_part_gets_its_minimum_of_evidence() -> None:
    analysis, _ = plan_of(Q2)
    kawasan = [make_candidate(regulation_key=f"PMK:{n}:2018", text=f"kawasan berikat ketentuan {n}", parts={"p1"})
               for n in range(14)]
    commodity = [make_candidate(regulation_key=f"PMK:{n}:2022", text=f"barang hasil pertanian {n}", parts={"p2"})
                 for n in range(3)]
    ranked = kawasan + commodity
    one_part = ctx.select_evidence(ranked, analysis, settings=SETTINGS)
    assert len(one_part.selected) == SETTINGS.context_max_chunks and not any("p2" in c.parts for c in one_part.selected)

    selection = ctx.select_evidence(ranked, analysis, settings=SETTINGS, part_ids=["p1", "p2", "p3"])
    assert len(selection.selected) == SETTINGS.context_max_chunks_multipart == 12
    assert sum("p2" in c.parts for c in selection.selected) == SETTINGS.context_min_chunks_per_part == 2
    assert [c.chunk_id for c in selection.selected] == [c.chunk_id for c in ranked if c in selection.selected]
    shared = make_candidate(regulation_key="PMK:1:2020", text="kawasan berikat dan hasil pertanian", parts={"p1", "p2"})
    selection = ctx.select_evidence([shared, *ranked], analysis, settings=SETTINGS, part_ids=["p1", "p2"])
    assert sum("p2" in c.parts for c in selection.selected) == 2  # the shared chunk counts for both parts


def test_copies_of_a_regulation_share_one_quota_and_near_identical_copies_are_dropped() -> None:
    analysis, _ = plan_of(Q2)
    djp, jdih = uuid.uuid4(), uuid.uuid4()
    subjects = ["izin", "pembukuan", "pemasukan", "pengeluaran", "pengawasan", "sanksi", "jaminan", "pencabutan"]
    chunks = [
        make_candidate(document_id=djp if n % 2 else jdih, source_key="djp_peraturan" if n % 2 else "jdih_kemenkeu",
                       regulation_key="PMK:131:2018", article=f"Pasal {n}", text=f"Ketentuan {subject} kawasan berikat.")
        for n, subject in enumerate(subjects)
    ]
    selection = ctx.select_evidence(chunks, analysis, settings=SETTINGS)
    assert len(selection.selected) == SETTINGS.context_max_chunks_per_regulation == 4
    assert {item["reason"] for item in selection.removed} == {"regulation_cap"}

    text = ("Pengusaha Kawasan Berikat wajib menyelenggarakan pembukuan atas pemasukan dan pengeluaran barang "
            "sesuai dengan standar akuntansi yang berlaku.")
    original = make_candidate(regulation_key="PMK:131:2018", article="Pasal 30", source_key="djp_peraturan", text=text)
    rechunked = make_candidate(regulation_key="PMK:131:2018", article="Pasal 30 ayat (1)", source_key="jdih_kemenkeu",
                               text=f"(1) {text} (2) Pembukuan disimpan.")
    same_source = make_candidate(regulation_key="PMK:131:2018", article="Pasal 31", source_key="djp_peraturan",
                                 text=f"{text} Lanjutan.")
    selection = ctx.select_evidence([original, rechunked, same_source], analysis, settings=SETTINGS)
    assert selection.selected == [original, same_source]
    assert selection.removed == [{"chunk_id": str(rechunked.chunk_id), "reason": "near_duplicate_other_source"}]


# -- per-part gate -------------------------------------------------------------------------------


def test_a_ppn_collector_chunk_leaves_the_pph23_part_a_gap() -> None:
    analysis, plan = plan_of(Q1)
    assert plan.part_ids == ["p1", "p2", "p3"] and plan.parts[0].topics == ["pajak penghasilan pasal 23"]
    collector = make_candidate(
        domain="tax", heading="PER-DJP 2 Tahun 2024 › Pasal 3", regulation_key="PER-DJP:2:2024", vector_similarity=0.86,
        text="Pemungut PPN wajib memungut, menyetorkan dan melaporkan Pajak Pertambahan Nilai yang terutang atas "
             "penyerahan Jasa Kena Pajak oleh pengusaha.",
        parts={"p1", "p3"}, part_ranks={"p1": [("vector", 1)], "p3": [("vector", 2)]}, part_tiers={"p3": "all"},
    )
    support = ctx.assess_parts([collector], plan, analysis, settings=make_settings(retrieval_min_similarity=0.834))
    assert support["p1"].supported is False  # PPh 23 is not in it
    assert support["p2"].supported is False  # not tagged with p2
    assert support["p3"] == ctx.PartSupport(True, "concepts", collector.chunk_id)


def test_regulations_the_plan_proposes_support_their_part() -> None:
    analysis, plan = plan_of(Q1)
    article = make_candidate(domain="tax", regulation_key="UU:36:2008", article="Pasal 23", planned_match=True,
                             parts={"p1"}, text="Atas penghasilan yang dibayarkan dipotong pajak sebesar 2%.")
    listed = make_candidate(domain="tax", regulation_key="PMK:141:2015", article="Pasal 1", planned_match=True,
                            parts={"p1"}, text="Jenis jasa lain yang dipotong Pajak Penghasilan Pasal 23 adalah ...")
    off_article = make_candidate(domain="tax", regulation_key="UU:36:2008", article="Pasal 17", planned_match=True,
                                 parts={"p1"}, text="Tarif bagi Wajib Pajak badan dalam negeri adalah 22%.")
    other_part = make_candidate(domain="tax", regulation_key="PMK:168:2023", planned_match=True, parts={"p1"},
                                text="Imbalan kepada bukan pegawai dipotong Pajak Penghasilan Pasal 21.")
    preamble = make_candidate(domain="tax", regulation_key="PMK:141:2015", article=None, chunk_type="preamble",
                              planned_match=True, parts={"p1"}, text="Menimbang bahwa perlu menetapkan peraturan.")
    for chunk, expected in ((article, "planned"), (listed, "planned"), (off_article, None), (other_part, None),
                            (preamble, None)):
        support = ctx.assess_parts([chunk], plan, analysis, settings=SETTINGS)["p1"]
        assert support.rule == expected, chunk.text


def test_part_topics_must_be_in_a_chunk_close_to_the_part() -> None:
    analysis, plan = plan_of(Q2)
    text = "Penyerahan Barang Hasil Pertanian Tertentu dikenai Pajak Pertambahan Nilai dengan besaran tertentu."
    far = make_candidate(domain="tax", text=text, parts={"p2"}, part_ranks={"p2": [("vector", 15)]})
    near = make_candidate(domain="tax", text=text, parts={"p2"}, part_ranks={"p2": [("vector", 3)]})
    strict = make_candidate(domain="tax", text=text, parts={"p2"}, part_tiers={"p2": "pairs"})
    similar = make_candidate(domain="tax", text=text, parts={"p2"}, vector_similarity=0.9)
    for chunk, supported in ((far, False), (near, True), (strict, True), (similar, True)):
        assert ctx.assess_parts([chunk], plan, analysis, settings=SETTINGS)["p2"].supported is supported
    # "penyerahan barang kena pajak" is a generic topic: it never makes a part supported on its own
    generic = make_candidate(domain="tax", text="Atas penyerahan Barang Kena Pajak terutang PPN.", parts={"p2"},
                             part_ranks={"p2": [("vector", 1)]})
    assert ctx.assess_parts([generic], plan, analysis, settings=SETTINGS)["p2"].supported is False
    # a chunk found only by the whole question's searches counts for every part
    untagged = make_candidate(domain="tax", text=text, vector_rank=2)
    support = ctx.assess_parts([untagged], plan, analysis, settings=SETTINGS)
    assert support["p2"].rule == "topics" and support["p1"].supported is False


def test_shared_words_alone_do_not_support_a_part() -> None:
    """POJK 27/2015 Penjelasan Pasal 41 passed the old gate for Q1 in finance (coverage 0.75, no similarity)."""
    analysis = analyze_query(Q1, domain="finance", append_topics=False)
    plan = heuristic_plan(analysis, question=Q1)
    assert plan.part_ids == ["p1"] and not [t for t in plan.parts[0].topics if t not in ctx.glossary.GENERIC_TOPICS]
    calibrated = make_settings(retrieval_min_similarity=0.834)

    def chunk(**overrides: Any) -> Candidate:
        values = {"heading": "", "vector_similarity": None, "parts": {"p1"},
                  "text": "Perusahaan wajib membayar pajak sesuai ketentuan peraturan perundang-undangan."}
        return make_candidate(**{**values, **overrides})

    assert ctx.assess_parts([chunk()], plan, analysis, settings=calibrated)["p1"].supported is False
    assert ctx.assess_parts([chunk(part_tiers={"p1": "any"})], plan, analysis, settings=calibrated)["p1"].supported is False
    assert ctx.assess_parts([chunk(vector_similarity=0.80)], plan, analysis, settings=calibrated)["p1"].supported is False
    assert ctx.assess_parts([chunk(vector_similarity=0.84)], plan, analysis, settings=calibrated)["p1"].rule == "concepts"
    assert ctx.assess_parts([chunk(part_tiers={"p1": "all_but_one"})], plan, analysis,
                            settings=calibrated)["p1"].rule == "concepts"


def test_named_regulation_and_similarity_rules() -> None:
    analysis = analyze_query("apa itu pajak?", domain="tax")
    plan = heuristic_plan(analysis)
    near = make_candidate(domain="tax", parts={"p1"}, vector_similarity=0.64, text="Pajak adalah kontribusi wajib.")
    far = make_candidate(domain="tax", parts={"p1"}, vector_similarity=0.5, text="Pajak adalah kontribusi wajib.")
    calibrated = make_settings(retrieval_min_similarity=0.60)
    assert ctx.assess_parts([near], plan, analysis, settings=calibrated)["p1"].rule == "similarity"
    assert ctx.assess_parts([far], plan, analysis, settings=calibrated)["p1"].supported is False
    named = make_candidate(domain="tax", identifier_match=True, text="teks lain sama sekali")
    assert ctx.assess_parts([far, named], plan, analysis, settings=calibrated)["p1"].rule == "identifier"
    # A regulation named in one part of a question answers that part only (planner.parts_naming).
    two = QueryPlan(domain="tax", standalone_question="q",
                    parts=[PlanPart(id="p1", question="a"), PlanPart(id="p2", question="b")])
    pasal = make_candidate(domain="tax", identifier_match=True, regulation_key="UU:36:2008", parts={"p1", "p2"},
                           text="teks lain sama sekali")
    support = ctx.assess_parts([pasal], two, analysis, settings=calibrated, named_parts={"UU:36:2008": {"p1"}})
    assert support["p1"].rule == "identifier" and support["p2"].supported is False
    assert ctx.assess_parts([pasal], two, analysis, settings=calibrated)["p2"].rule == "identifier"  # no mapping


def test_without_topics_a_strict_match_needs_most_of_the_parts_words() -> None:
    words = ("leasing", "vendor", "armada", "kendaraan")
    part = PlanPart(id="p1", question=" ".join(words), concepts=[ConceptSpec((word,), "word") for word in words])
    plan = QueryPlan(domain="finance", standalone_question=part.question, parts=[part])
    analysis = analyze_query(part.question, domain="finance")
    calibrated = make_settings(retrieval_min_similarity=0.834)

    def supported(text: str, **overrides: Any) -> bool:
        chunk = make_candidate(domain="finance", heading="", text=text, parts={"p1"}, **overrides)
        return ctx.assess_parts([chunk], plan, analysis, settings=calibrated)["p1"].supported

    half, most = "Perusahaan leasing membayar vendor.", "Perusahaan leasing membayar vendor armada."
    assert not supported(half, part_tiers={"p1": "all_but_one"})  # 2 of 4 words: shared by chance
    assert supported(most, part_tiers={"p1": "all_but_one"})  # 3 of 4, as the whole-question gate asks
    assert supported(half, vector_similarity=0.9)  # a similar chunk needs half


# -- the whole flow on an in-memory corpus ---------------------------------------------------------

_QUERY_TOKEN = re.compile(r"<->|[()&|]|[a-z0-9]+")
_TEXT_TOKEN = re.compile(r"[a-z0-9]+")


def tsquery_matcher(tsquery: str):  # noqa: ANN201
    """A matcher for the tsqueries search.build_concept_queries writes ('(a | b <-> c) & (d)'),
    on stemmed tokens as Postgres' ``indonesian`` configuration stores them."""
    items = _QUERY_TOKEN.findall(tsquery)
    position = 0

    def peek() -> str | None:
        return items[position] if position < len(items) else None

    def take() -> str:
        nonlocal position
        position += 1
        return items[position - 1]

    def expression():  # noqa: ANN202
        options = [conjunction()]
        while peek() == "|":
            take()
            options.append(conjunction())
        return lambda tokens: any(option(tokens) for option in options)

    def conjunction():  # noqa: ANN202
        factors = [factor()]
        while peek() == "&":
            take()
            factors.append(factor())
        return lambda tokens: all(item(tokens) for item in factors)

    def factor():  # noqa: ANN202
        if peek() == "(":
            take()
            inner = expression()
            take()
            return inner
        words = [lexicon.stem(take())]
        while peek() == "<->":
            take()
            words.append(lexicon.stem(take()))
        return lambda tokens: any(tokens[i:i + len(words)] == words for i in range(len(tokens) - len(words) + 1))

    return expression()


@dataclass
class Document:
    key: str
    number: str
    title: str
    domain: str = "tax"
    status: str = "active"
    source: str = "djp_peraturan"
    tags: dict = field(default_factory=dict)
    document_id: uuid.UUID = field(default_factory=uuid.uuid4)


class Corpus:
    """The search primitives of backend/retrieval/search.py over a few chunks in memory."""

    def __init__(self) -> None:
        self.embedder = HashingEmbedder(dimension=256)
        self.chunks: list[Candidate] = []
        self.relations: dict[uuid.UUID, list[dict[str, str]]] = {}
        self.calls: Counter = Counter()
        self.any_allowed: list[bool] = []  # keyword_search(allow_any=...) per call

    def add(self, document: Document, text: str, *, article: str | None = None, chunk_type: str = "body") -> Candidate:
        chunk = make_candidate(
            document_id=document.document_id, chunk_index=len(self.chunks), chunk_type=chunk_type,
            heading=f"{document.number} › {article or chunk_type}", text=text, token_count=len(text.split()),
            article=article, title=document.title, subject=document.title, document_number=document.number,
            document_type=document.key.split(":")[0], regulation_key=document.key, status=document.status,
            year=int(document.key.split(":")[2]), domain=document.domain, source_key=document.source,
            tags=document.tags,
        )
        self.chunks.append(chunk)
        return chunk

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name in ("vector_search_many", "vector_search", "keyword_search", "documents_by_regulation_key",
                     "article_chunks", "relations_for_documents", "amendment_lineage_chunks"):
            monkeypatch.setattr(search, name, getattr(self, name))

    def _passing(self, filters: RetrievalFilters) -> list[Candidate]:
        return [
            chunk for chunk in self.chunks
            if chunk.domain == filters.domain
            and (not filters.document_ids or chunk.document_id in filters.document_ids)
            and (not filters.sources or chunk.source_key in filters.sources)
            and (not filters.statuses or chunk.status in filters.statuses)
        ]

    async def vector_search_many(self, session, *, spec, vectors, filters, limit, settings=None):  # noqa: ANN001, ANN201
        self.calls["vector_search_many"] += 1
        return self._nearest(vectors, filters, limit)

    async def vector_search(self, session, *, spec, query_vector, filters, limit, settings=None):  # noqa: ANN001, ANN201
        self.calls["vector_search"] += 1
        return self._nearest([query_vector], filters, limit)[0]

    def _nearest(self, vectors: list[str], filters: RetrievalFilters, limit: Any) -> list[list[tuple[Candidate, float]]]:
        limits = [limit] * len(vectors) if isinstance(limit, int) else list(limit)
        results = []
        for vector, count in zip(vectors, limits, strict=True):
            query = json.loads(vector)
            scored = []
            for chunk in self._passing(filters):
                values = self.embedder._vector(chunk.text)
                scored.append((sum(a * b for a, b in zip(query, values, strict=True)), chunk))
            scored.sort(key=lambda item: item[0], reverse=True)
            results.append([(copy.deepcopy(chunk), similarity) for similarity, chunk in scored[:count]])
        return results

    async def keyword_search(self, session, *, fts_config, concepts, filters, limit, settings=None,  # noqa: ANN001, ANN201
                             tier_log=None, budget=None, allow_any=True):
        self.calls["keyword_search"] += 1
        self.any_allowed.append(allow_any)
        rank_query = search.build_rank_query(concepts)
        rank = tsquery_matcher(rank_query) if rank_query else None
        results: list[tuple[Candidate, float]] = []
        seen: set[uuid.UUID] = set()
        for name, tsquery in search.build_concept_queries(concepts, settings=settings or SETTINGS):
            if len(results) >= limit or (name == "any" and (not allow_any or len(results) >= search.ANY_TIER_MIN_ROWS)):
                continue
            matcher = tsquery_matcher(tsquery)
            for chunk in self._passing(filters):
                tokens = [lexicon.stem(token) for token in _TEXT_TOKEN.findall(chunk.text.lower())]
                if chunk.chunk_id not in seen and matcher(tokens):
                    seen.add(chunk.chunk_id)
                    hit = copy.deepcopy(chunk)
                    hit.keyword_tier = name
                    results.append((hit, float(bool(rank and rank(tokens)))))
            if tier_log is not None:
                tier_log.append({"tier": name, "tsquery": tsquery, "status": "ok", "rows": len(results), "ms": 0.0})
        return results[:limit]

    async def documents_by_regulation_key(self, session, *, keys, domain=None):  # noqa: ANN001, ANN201
        self.calls["documents_by_regulation_key"] += 1
        found = {(chunk.document_id, chunk.regulation_key, chunk.domain) for chunk in self.chunks
                 if chunk.regulation_key in keys and (domain is None or chunk.domain == domain)}
        return sorted(found, key=str)

    async def article_chunks(self, session, *, document_ids, articles, filters, limit=12):  # noqa: ANN001, ANN201
        return [copy.deepcopy(chunk) for chunk in self._passing(filters)
                if chunk.document_id in document_ids and chunk.article in articles][:limit]

    async def relations_for_documents(self, session, document_ids):  # noqa: ANN001, ANN201
        self.calls["relations_for_documents"] += 1
        return {document_id: self.relations[document_id] for document_id in document_ids if document_id in self.relations}

    async def amendment_lineage_chunks(self, session, **kwargs: Any) -> list:
        return []


class NoDatabase:
    def session(self):  # noqa: ANN201
        return _NoSession()


class _NoSession:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *args: object) -> None:
        return None


class CountingEmbedder(HashingEmbedder):
    def __init__(self) -> None:
        super().__init__(dimension=256)
        self.texts: list[str] = []

    async def embed_query(self, text: str) -> list[float]:
        self.texts.append(text)
        await asyncio.sleep(0)
        return await super().embed_query(text)


def make_service(monkeypatch: pytest.MonkeyPatch, corpus: Corpus, **overrides: Any) -> RetrievalService:
    corpus.install(monkeypatch)
    settings = make_settings(**{"retrieval_min_similarity": 0.5, **overrides})
    return RetrievalService(settings=settings, database=NoDatabase(), embedder=CountingEmbedder())  # type: ignore[arg-type]


def vendor_corpus() -> Corpus:
    corpus = Corpus()
    uu_pph = Document("UU:36:2008", "36 TAHUN 2008", "Perubahan Keempat atas Undang-Undang Pajak Penghasilan",
                      tags={"jenis_pajak": ["PPh"]})
    corpus.add(uu_pph, "(1) Atas penghasilan berupa imbalan sehubungan dengan jasa teknik, jasa manajemen, jasa "
                       "konsultan, dan jasa lain dipotong pajak oleh pihak yang wajib membayarkan sebesar 2% dari jumlah "
                       "bruto tidak termasuk Pajak Pertambahan Nilai.", article="Pasal 23")
    corpus.add(uu_pph, "Tarif pajak yang diterapkan atas Penghasilan Kena Pajak bagi Wajib Pajak badan dalam negeri "
                       "adalah sebesar 22%.", article="Pasal 17")
    pmk_141 = Document("PMK:141:2015", "141/PMK.03/2015", "Jenis Jasa Lain sebagaimana Dimaksud dalam Pasal 23 Undang-"
                       "Undang Pajak Penghasilan", tags={"jenis_pajak": ["KUP", "PPN"]})
    listed = ("Jenis jasa lain yang atas imbalannya dipotong Pajak Penghasilan Pasal 23 meliputi jasa penilai, jasa "
              "aktuaris, jasa akuntansi, jasa kebersihan, jasa katering dan jasa penyediaan tenaga kerja.")
    corpus.add(pmk_141, listed, article="Pasal 1")
    corpus.add(Document("PMK:141:2015", "141/PMK.03/2015", pmk_141.title, source="jdih_kemenkeu",
                        document_id=uuid.uuid4()), f"Pasal 1 {listed} Lihat lampiran.", article="Pasal 1 ayat (1)")
    pmk_168 = Document("PMK:168:2023", "168 TAHUN 2023", "Petunjuk Pelaksanaan Pemotongan Pajak atas Penghasilan "
                       "sehubungan dengan Pekerjaan, Jasa, atau Kegiatan Orang Pribadi", tags={"jenis_pajak": ["PPh"]})
    corpus.add(pmk_168, "Imbalan kepada bukan pegawai berupa honorarium dan komisi kepada tenaga ahli dipotong Pajak "
                        "Penghasilan Pasal 21.", article="Pasal 8")
    pmk_131 = Document("PMK:131:2024", "131 TAHUN 2024", "Perlakuan Pajak Pertambahan Nilai atas Impor dan Penyerahan "
                       "Barang Kena Pajak dan Jasa Kena Pajak", tags={"jenis_pajak": ["PPN"]})
    corpus.add(pmk_131, "Pajak Pertambahan Nilai dihitung dengan tarif 12% dikalikan dasar pengenaan pajak berupa nilai "
                        "lain sebesar 11/12 dari penggantian atas penyerahan Jasa Kena Pajak.", article="Pasal 3")
    uu_ppn = Document("UU:42:2009", "42 TAHUN 2009", "Perubahan Ketiga atas Undang-Undang Pajak Pertambahan Nilai",
                      tags={"jenis_pajak": ["PPN"]})
    corpus.add(uu_ppn, "Pajak Pertambahan Nilai dikenakan atas penyerahan Jasa Kena Pajak di dalam Daerah Pabean yang "
                       "dilakukan oleh pengusaha.", article="Pasal 4")
    collector = Document("PER-DJP:2:2024", "PER-2/PJ/2024", "Pemungut Pajak Pertambahan Nilai",
                         tags={"jenis_pajak": ["PPN"]})
    corpus.add(collector, "Pemungut PPN wajib memungut, menyetorkan dan melaporkan PPN yang terutang atas pembayaran "
                          "kepada perusahaan rekanan.", article="Pasal 3")
    pojk = Document("POJK:27:2015", "POJK 27 Tahun 2015", "Perusahaan Pembiayaan", domain="finance",
                    source="ojk_regulasi")
    corpus.add(pojk, "Perusahaan wajib membayar pajak sesuai ketentuan peraturan perundang-undangan.",
               chunk_type="elucidation")
    return corpus


def bonded_zone_corpus() -> Corpus:
    corpus = Corpus()
    kb = Document("PMK:131:2018", "131/PMK.04/2018", "Kawasan Berikat", tags={"jenis_pajak": []})
    corpus.add(kb, "(1) Pemasukan barang dari tempat lain dalam daerah pabean ke Kawasan Berikat tidak dipungut Pajak "
                   "Pertambahan Nilai.", article="Pasal 29")
    corpus.add(kb, "Penyelenggara Kawasan Berikat wajib memiliki izin.", article="Pasal 21")
    amending = Document("PMK:65:2021", "65/PMK.04/2021", "Perubahan atas PMK 131/PMK.04/2018 tentang Kawasan Berikat",
                        tags={"jenis_pajak": ["PPN"]})
    corpus.add(amending, "Barang yang dimasukkan ke Kawasan Berikat tidak dipungut Pajak Pertambahan Nilai dan bea masuk "
                         "ditangguhkan.", article="Pasal 21")
    old = Document("PMK:147:2011", "147/PMK.04/2011", "Kawasan Berikat", status="revoked", tags={"jenis_pajak": ["PPN"]})
    corpus.add(old, "Pemasukan barang ke Kawasan Berikat dari tempat lain dalam daerah pabean tidak dipungut Pajak "
                    "Pertambahan Nilai. Kawasan Berikat, kawasan berikat.", article="Pasal 33")
    corpus.relations[old.document_id] = [{"relation": "Dicabut oleh", "reference": "131/PMK.04/2018"}]
    bhpt = Document("PMK:64:2022", "64 TAHUN 2022", "Pajak Pertambahan Nilai atas Penyerahan Barang Hasil Pertanian "
                    "Tertentu", tags={"jenis_pajak": ["PPN"]})
    corpus.add(bhpt, "Penyerahan Barang Hasil Pertanian Tertentu dikenai Pajak Pertambahan Nilai dengan besaran "
                     "tertentu sebesar 1,1% dari harga jual.", article="Pasal 2")
    corpus.add(bhpt, "Barang hasil perkebunan: kelapa sawit berupa tandan buah segar, cangkang dan inti sawit.",
               chunk_type="attachment")
    rate = Document("PMK:131:2024", "131 TAHUN 2024", "Perlakuan Pajak Pertambahan Nilai atas Penyerahan Barang Kena "
                    "Pajak", tags={"jenis_pajak": ["PPN"]})
    corpus.add(rate, "Tarif Pajak Pertambahan Nilai 12% dikalikan dasar pengenaan pajak berupa nilai lain 11/12 dari "
                     "harga jual atas penyerahan Barang Kena Pajak.", article="Pasal 3")
    batam = Document("KMK:393:2004", "393/KMK.03/2004", "Perlakuan Pajak Pertambahan Nilai di Kawasan Berikat Batam")
    for n in range(8):
        corpus.add(batam, f"Ketentuan jual barang dan kena pajak di kawasan berikat Batam bagian {n}: barang lain.",
                   article=f"Pasal {n + 2}")
    return corpus


async def test_q1_is_answered_from_the_regulations_of_every_tax_that_may_apply(monkeypatch: pytest.MonkeyPatch) -> None:
    corpus = vendor_corpus()
    service = make_service(monkeypatch, corpus, query_planner_mode="heuristic")
    result = await service.retrieve_question(Q1, requested_domain=None)
    assert result.domain_used == "tax" and result.domain_reason == "hints"
    assert result.plan is not None and result.plan.part_ids == ["p1", "p2", "p3"]
    assert result.part_coverage == {"p1": True, "p2": True, "p3": True} and result.gaps == []
    assert result.is_sufficient and result.trace["missing_regulations"] == []
    keys = {item.candidate.regulation_key for item in result.evidence}
    assert {"UU:36:2008", "PMK:141:2015", "PMK:168:2023"} <= keys and keys & {"PMK:131:2024", "UU:42:2009"}
    pasal_23 = next(item.candidate for item in result.evidence
                    if item.candidate.regulation_key == "UU:36:2008" and item.candidate.article == "Pasal 23")
    assert pasal_23.planned_match and pasal_23.article_match and not pasal_23.identifier_match and "p1" in pasal_23.parts
    # the two copies of PMK 141/2015 are one piece of evidence
    assert sum(item.candidate.regulation_key == "PMK:141:2015" for item in result.evidence) == 1
    parts = {entry["id"]: entry for entry in result.trace["parts"]}
    assert parts["p1"]["supported"] and parts["p1"]["rule"] == "planned"
    assert parts["p1"]["planned"]["found"] == ["PMK:141:2015", "UU:36:2008"]
    # part 1 searches its statutory wording and shares the question's own searches (its only clause)
    assert [(search["text"][:30], search["shared"]) for search in parts["p1"]["vector"]] == [
        (Q1[:30], True), ("pemotongan Pajak Penghasilan P", False)]
    assert parts["p2"]["kind"] == "applicable" and parts["p2"]["keyword"][0]["queries"]
    assert parts["p2"]["vector"][0]["hits"][0]["rank"] == 1
    assert result.trace["plan"]["parts"][0]["regulations"] == [["UU:36:2008", "Pasal 23"], ["PMK:141:2015", None]]
    assert result.trace["part_coverage"] == result.part_coverage and "plan_ms" in result.trace["timings"]
    json.dumps(result.trace)  # stored with the retrieval log
    # 1 + 3 parts' statutory searches (the question is part 1's clause): 4 texts, one vector call
    assert len(service.embedder.texts) == 4 and corpus.calls["vector_search_many"] == 1
    # only the whole question's full-text search may loosen to "any"; the parts' never do
    part_searches = sum(not search["shared"] for entry in result.trace["parts"] for search in entry["keyword"])
    assert corpus.any_allowed[0] is True and corpus.any_allowed[1 : 1 + part_searches] == [False] * part_searches


async def test_q2_gets_evidence_for_each_part_and_the_rule_in_force(monkeypatch: pytest.MonkeyPatch) -> None:
    corpus = bonded_zone_corpus()
    service = make_service(monkeypatch, corpus, query_planner_mode="heuristic")
    result = await service.retrieve_question(Q2, requested_domain=None)
    assert result.domain_used == "tax" and result.plan is not None and result.plan.part_ids == ["p1", "p2", "p3"]
    assert result.part_coverage == {"p1": True, "p2": True, "p3": True}
    keys = [item.candidate.regulation_key for item in result.evidence]
    assert {"PMK:131:2018", "PMK:64:2022", "PMK:131:2024"} <= set(keys)
    for part in ("p1", "p2"):
        assert sum(part in item.candidate.parts for item in result.evidence) >= 2
    assert keys.count("KMK:393:2004") <= SETTINGS.context_max_chunks_per_regulation
    ranked = [candidate.regulation_key for candidate in result.candidates]
    assert ranked.index("PMK:131:2018") < ranked.index("PMK:147:2011")
    old = next(candidate for candidate in result.candidates if candidate.regulation_key == "PMK:147:2011")
    assert old.features["succession"] == 1.0 and corpus.calls["relations_for_documents"] >= 1
    lampiran = next(candidate for candidate in result.candidates if candidate.chunk_type == "attachment")
    assert lampiran.features["chunk_prior"] == 0.0 and "p2" in lampiran.parts


async def test_planned_regulations_are_never_reported_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    corpus = vendor_corpus()
    service = make_service(monkeypatch, corpus)
    analysis = analyze_query(Q1, domain="tax", append_topics=False)
    plan = heuristic_plan(analysis, question=Q1)
    plan.parts[0].regulations = [("PMK:999:2020", None), ("POJK:27:2015", None)]  # not indexed / another domain
    result = await service.retrieve(analysis, filters=RetrievalFilters(domain="tax"), plan=plan)
    assert result.trace["missing_regulations"] == [] and result.trace["other_domain_matches"] == []
    assert result.is_sufficient and not any(candidate.planned_match and candidate.regulation_key == "POJK:27:2015"
                                            for candidate in result.candidates)
    # a regulation the user names that is not indexed here is missing, whatever the plan found
    named = analyze_query("Apakah jasa lain dipotong PPh 23 menurut PMK 999 Tahun 2020?", domain="tax")
    result = await service.retrieve(named, filters=RetrievalFilters(domain="tax"), plan=heuristic_plan(named))
    assert result.trace["missing_regulations"] == ["PMK 999 Tahun 2020"]
    assert result.is_sufficient is False and not any(result.part_coverage.values()) and result.evidence == []


async def test_a_requested_domain_with_only_shared_words_gives_way(monkeypatch: pytest.MonkeyPatch) -> None:
    # Q1 asked in finance (or in a finance conversation): the POJK 27/2015 elucidation shares "perusahaan",
    # "bayar" and "pajak" with it, which only the "concepts" rule accepts; its words point to tax.
    corpus = vendor_corpus()
    service = make_service(monkeypatch, corpus, query_planner_mode="heuristic", retrieval_min_similarity=0.834)
    result = await service.retrieve_question(Q1, requested_domain="finance")
    assert result.domain_used == "tax" and result.domain_reason == "rerouted"
    assert result.trace["domain"]["also_searched"] == [{"domain": "finance", "is_sufficient": True, "evidence": 1}]
    assert result.part_coverage == {"p1": True, "p2": True, "p3": True}
    assert {candidate.domain for candidate in result.candidates} == {"tax"}


async def test_a_requested_domain_that_answers_from_the_parts_topics_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    corpus = bonded_zone_corpus()
    service = make_service(monkeypatch, corpus, query_planner_mode="heuristic")
    question = "Bagaimana ketentuan kawasan berikat menurut OJK dan Bank Indonesia?"
    assert retrieval_service.rank_domains(retrieval_service.domain_scores(question), margin=1)[0] == "finance"
    result = await service.retrieve_question(question, requested_domain="tax")
    assert result.domain_used == "tax" and result.domain_reason == "requested"
    assert {entry["rule"] for entry in result.trace["parts"] if entry["supported"]} & {"planned", "topics"}


async def test_a_named_regulation_supports_only_the_part_that_names_it(monkeypatch: pytest.MonkeyPatch) -> None:
    corpus = vendor_corpus()  # no Kawasan Berikat text
    service = make_service(monkeypatch, corpus, query_planner_mode="heuristic")
    question = ("Berapa tarif PPh Pasal 23 atas jasa menurut UU 36 Tahun 2008? "
                "Lalu apakah penjualan barang ke kawasan berikat tidak dipungut PPN?")
    result = await service.retrieve_question(question, requested_domain=None)
    assert result.plan is not None
    named, bonded = result.plan.parts[:2]
    assert named.regulations == [] and ("PMK:131:2018", None) in bonded.regulations  # planned where not named
    parts = {entry["id"]: entry for entry in result.trace["parts"]}
    assert parts["p1"]["supported"] and parts["p1"]["rule"] == "identifier"
    # the Pasal 23 chunks answer the part that names UU 36/2008, and nothing answers the Kawasan Berikat part
    assert result.part_coverage["p2"] is False and bonded.question in result.gaps
    named_chunks = [candidate for candidate in result.candidates if candidate.identifier_match]
    assert named_chunks and all("p1" in candidate.parts for candidate in named_chunks)


async def test_planner_failures_never_fail_retrieval(monkeypatch: pytest.MonkeyPatch) -> None:
    corpus = vendor_corpus()
    service = make_service(monkeypatch, corpus, query_planner_timeout_seconds=0.05)

    async def broken(messages: list) -> str:
        raise RuntimeError("provider down")

    async def slow(messages: list) -> str:
        await asyncio.sleep(1)
        return "{}"

    for complete, reason in ((broken, "error: RuntimeError"), (slow, "timeout")):
        result = await service.retrieve_question(Q1, requested_domain=None, planner_complete=complete,
                                                 planner_mode="always")
        assert result.plan is not None and result.plan.fallback_reason == reason
        assert result.plan.part_ids == ["p1", "p2", "p3"] and result.is_sufficient

    async def raising_plan_query(*args: object, **kwargs: object) -> None:
        raise ValueError("planner bug")

    monkeypatch.setattr(retrieval_service, "plan_query", raising_plan_query)
    result = await service.retrieve_question(Q1, requested_domain=None, planner_mode="auto")
    assert result.plan is not None and result.plan.source == "heuristic" and result.is_sufficient

    def raising_heuristic(*args: object, **kwargs: object) -> None:
        raise ValueError("glossary bug")

    monkeypatch.setattr(retrieval_service, "heuristic_plan", raising_heuristic)
    result = await service.retrieve_question(Q1, requested_domain=None, planner_mode="auto")
    assert result.plan is None and result.part_coverage == {} and result.is_sufficient  # the whole question's gate
    assert "parts" not in result.trace


async def test_an_llm_plan_is_searched_and_rewrites_a_followup(monkeypatch: pytest.MonkeyPatch) -> None:
    corpus = vendor_corpus()
    service = make_service(monkeypatch, corpus)
    reply = {
        "domain": "tax",
        "standalone_question": "Apakah pembayaran jasa kebersihan ke vendor dipotong PPh Pasal 23?",
        "parts": [{"question": "PPh Pasal 23 atas jasa kebersihan",
                   "search": ["jenis jasa lain yang dipotong Pajak Penghasilan Pasal 23"],
                   "taxes": ["PPh Pasal 23"], "regulations": ["PMK 141/PMK.03/2015"]}],
        "clarify": ["Apakah vendornya badan atau orang pribadi?"],
    }
    prompts: list[list] = []

    async def complete(messages: list) -> str:
        prompts.append(messages)
        return json.dumps(reply)

    history = [
        retrieval_service.ChatMessage(role="user", content="Saya bayar vendor kebersihan kantor."),
        retrieval_service.ChatMessage(role="assistant", content="Baik."),
    ]
    result = await service.retrieve_question(
        "kalau itu gimana?", requested_domain=None, history=history, planner_complete=complete,
        planner_mode="always", rewritten_question="kalau itu gimana? (konteks: vendor kebersihan kantor)",
    )
    assert len(prompts) == 1
    assert result.plan is not None and result.plan.source == "llm" and result.plan.clarify == reply["clarify"]
    analysis = result.analysis
    assert analysis is not None and analysis.rewritten and analysis.original == "kalau itu gimana?"
    assert analysis.retrieval_query == reply["standalone_question"]  # the planner's rewrite is searched
    assert result.domain_used == "tax" and result.domain_reason == "hints"  # its words route it
    assert "jenis jasa lain yang dipotong Pajak Penghasilan Pasal 23" in service.embedder.texts
    assert any(candidate.planned_match and candidate.regulation_key == "PMK:141:2015" for candidate in result.candidates)
    assert result.part_coverage["p1"] is True


async def test_tied_domains_embed_each_text_once(monkeypatch: pytest.MonkeyPatch) -> None:
    corpus = vendor_corpus()
    service = make_service(monkeypatch, corpus, query_planner_mode="heuristic")
    question = "Apa kewajiban pelaporan berkala yang berlaku saat ini?"  # no domain word: both domains
    result = await service.retrieve_question(question, requested_domain=None)
    assert result.domain_reason == "compared" and len(result.trace["domain"]["also_searched"]) == 1
    assert service.embedder.texts.count(question) == 1
    again = await service.retrieve_question(question, requested_domain="finance")
    assert service.embedder.texts.count(question) == 1 and again.domain_used == "finance"


async def test_retrieve_without_a_plan_judges_the_whole_question(monkeypatch: pytest.MonkeyPatch) -> None:
    corpus = vendor_corpus()
    service = make_service(monkeypatch, corpus)
    analysis = analyze_query("Apa saja jenis jasa lain yang dipotong PPh Pasal 23?", domain="tax")
    result = await service.retrieve(analysis, filters=RetrievalFilters(domain="tax"))
    assert result.plan is None and result.part_coverage == {} and result.gaps == []
    assert "parts" not in result.trace and result.trace["keyword_queries"]
    assert not any(candidate.parts or candidate.planned_match for candidate in result.candidates)
    listed = next(item.candidate for item in result.evidence if item.candidate.regulation_key == "PMK:141:2015")
    assert result.is_sufficient and listed.keyword_tier == "all"  # the strict tier passes the whole question's gate
    with pytest.raises(ValueError, match="domain is required"):
        await service.retrieve(analysis, filters=RetrievalFilters())


def test_plan_parts_found_again_in_another_domain() -> None:
    llm_plan = QueryPlan(domain="tax", standalone_question=Q1, source="llm", parts=[
        PlanPart(id="p1", question="PPh Pasal 23 atas jasa", search=["pemotongan PPh Pasal 23 atas jasa lain"],
                 topics=["pajak penghasilan pasal 23"], regulations=[("PMK:141:2015", None)],
                 concepts=[ConceptSpec(("pph 23",), "topic")]),
    ])
    finance = analyze_query(Q1, domain="finance", append_topics=False)
    moved = retrieval_service._plan_in_domain(llm_plan, finance)
    part = moved.parts[0]
    # the model's searches, regulations and wording stay; topics and concepts are the finance vocabulary's
    assert part.search == llm_plan.parts[0].search and part.regulations == [("PMK:141:2015", None)]
    assert moved.source == "llm" and moved.domain == "tax" and part.question == "PPh Pasal 23 atas jasa"
    assert part.topics == retrieval_service.topics_in("pemotongan PPh Pasal 23 atas jasa lain PPh Pasal 23 atas jasa",
                                                      "finance")
    assert [spec.alternatives for spec in part.concepts if spec.kind == "word"] == []  # "jasa" is generic in finance
    in_tax = retrieval_service._plan_in_domain(llm_plan, analyze_query(Q1, domain="tax", append_topics=False))
    assert ("jasa",) in [spec.alternatives for spec in in_tax.parts[0].concepts]


async def test_texts_that_cannot_be_embedded_leave_keyword_search(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.embeddings import EmbeddingQuotaExhausted

    corpus = vendor_corpus()
    service = make_service(monkeypatch, corpus, query_planner_mode="heuristic")
    embedder = service.embedder
    real = embedder.embed_query

    async def quota_gone(text: str) -> list[float]:
        raise EmbeddingQuotaExhausted("The Gemini embedding quota is exhausted", details={"retry_at": None})

    monkeypatch.setattr(embedder, "embed_query", quota_gone)
    result = await service.retrieve_question(Q1, requested_domain=None)
    assert result.trace["timings"]["vector_unavailable"] == 1.0 and corpus.calls["vector_search_many"] == 0
    assert result.trace["vector_candidates"] == [] and result.part_coverage["p1"] is True  # planned + keyword
    monkeypatch.setattr(embedder, "embed_query", real)  # failures are not kept: the next question embeds again
    result = await service.retrieve_question(Q1, requested_domain=None)
    assert "vector_unavailable" not in result.trace["timings"] and corpus.calls["vector_search_many"] == 1


async def test_a_failing_search_branch_cancels_the_other_one() -> None:
    finished: list[str] = []

    async def failing() -> float:
        await asyncio.sleep(0)
        raise RuntimeError("keyword search failed")

    async def slow() -> float:
        await asyncio.sleep(5)
        finished.append("slow")
        return 1.0

    with pytest.raises(RuntimeError, match="keyword search failed"):
        await asyncio.wait_for(retrieval_service._together(slow(), failing()), timeout=2)
    assert finished == []
    assert await retrieval_service._together(asyncio.sleep(0, result=1.0), asyncio.sleep(0, result=2.0)) == [1.0, 2.0]
