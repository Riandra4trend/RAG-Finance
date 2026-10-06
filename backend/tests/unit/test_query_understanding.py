import json
import time
from datetime import date
from pathlib import Path

import pytest

from backend.retrieval import glossary, lexicon
from backend.retrieval.lexicon import LexemeStats
from backend.retrieval.planner import heuristic_plan
from backend.retrieval.query_understanding import (
    QueryAnalysis,
    analyze_query,
    auto_domain,
    build_retrieval_query,
    clause_topics,
    domain_scores,
    keyword_concept_specs,
    keyword_concepts,
    keyword_terms,
    split_clauses,
    topics_in,
)

TODAY = date(2026, 9, 22)
EVALUATION = Path(__file__).resolve().parents[2] / "evaluation"


@pytest.fixture(autouse=True)
def _no_lexeme_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """Word statistics come from the built-in list, whatever LEXEME_STATS_PATH holds."""
    monkeypatch.setattr(lexicon, "lexeme_stats", lambda: None)


def analyze(question: str, domain: str = "finance", **kwargs):  # noqa: ANN003, ANN201
    return analyze_query(question, domain=domain, today=TODAY, **kwargs)


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("Apa yang dimaksud dengan bank menurut POJK?", "definition"),
        ("Bandingkan PPN dan PPnBM", "comparison"),
        ("Bagaimana tata cara pengajuan keberatan?", "procedure"),
        ("Apa sanksi bagi bank yang terlambat menyampaikan laporan?", "risk"),
        ("Apa kewajiban bank umum terkait teknologi informasi?", "compliance"),
        ("Apa dasar hukum pengenaan pajak minimum global?", "regulation_lookup"),
        ("Ringkas ketentuan QRIS secara sederhana", "summarization"),
        ("Aturan yang berlaku saat ini tentang QRIS", "current_regulation"),
        ("Jelaskan uang elektronik", "explanation"),
    ],
)
def test_intent(question: str, intent: str) -> None:
    assert analyze(question).intent == intent


def test_intent_priority_comparison_over_definition() -> None:
    analysis = analyze("Apa perbedaan definisi bank umum dan BPR?")
    assert analysis.intent == "comparison"
    assert {"comparison", "definition"} <= set(analysis.intents)


def test_temporal_mode_current_and_historical() -> None:
    assert analyze("Apa kewajiban bank?").temporal_mode == "current"
    historical = analyze("Bagaimana ketentuan PPN pada tahun 2019?", domain="tax")
    assert historical.temporal_mode == "historical" and historical.reference_year == 2019
    assert analyze("Apa ketentuan sebelumnya yang sudah dicabut?").temporal_mode == "historical"
    assert analyze("Peraturan terbaru tentang QRIS").wants_latest is True


@pytest.mark.xfail(
    strict=True,
    reason="BUG query_understanding.py:28/78-83 - _YEAR_PATTERN matches the 'Tahun 2016' that is part "
    "of a regulation citation, so naming any older regulation ('POJK Nomor 11 Tahun 2016', "
    "'UU Nomor 7 Tahun 2021') switches the query to historical mode (status scoring then prefers "
    "old/revoked documents and the prompt tells the LLM the user asks about the past).",
)
@pytest.mark.parametrize(
    "question",
    ["Apa kewajiban bank menurut POJK Nomor 11 Tahun 2016?", "Apa isi UU Nomor 7 Tahun 2021 tentang HPP?"],
)
def test_citing_an_older_regulation_is_not_a_historical_question(question: str) -> None:
    analysis = analyze(question)
    assert analysis.regulation_refs
    assert analysis.temporal_mode == "current"


def test_entities() -> None:
    analysis = analyze("Pasal 5 ayat (2) PMK 168/PMK.010/2023 tentang PPh Pasal 21 oleh DJP", domain="tax")
    assert analysis.regulation_keys == ["PMK:168:2023"]
    assert [ref.label for ref in analysis.article_refs][0] == "Pasal 5 ayat (2)"
    assert "PMK" in analysis.document_types
    assert "DJP" in analysis.institutions
    assert "PPh" in analysis.tax_types
    assert "pajak penghasilan pasal 21" in analysis.topics


def test_alias_reference_and_institutions() -> None:
    analysis = analyze("apa kewajiban wajib pajak dalam UU HPP menurut Otoritas Jasa Keuangan", domain="tax")
    assert analysis.regulation_keys == ["UU:7:2021"]
    assert "OJK" in analysis.institutions
    assert "UU" in analysis.document_types


def test_synonym_expansion_and_retrieval_query() -> None:
    analysis = analyze("Apa aturan pinjol untuk konsumen?")
    assert "layanan pendanaan bersama berbasis teknologi informasi" in analysis.topics
    assert "p2p lending" in analysis.expansions
    assert analysis.retrieval_query.startswith("Apa aturan pinjol untuk konsumen?")
    assert "layanan pendanaan bersama berbasis teknologi informasi" in analysis.retrieval_query
    assert "aturan" not in analysis.keywords and "apa" not in analysis.keywords  # stopwords
    terms = keyword_terms(analysis)
    assert ["pinjol"] in terms
    assert ["layanan", "pendanaan", "bersama", "berbasis", "teknologi", "informasi"] in terms


def test_followup_detection_requires_history() -> None:
    assert analyze("bagaimana dengan sanksinya?", has_history=True).is_followup is True
    assert analyze("bagaimana dengan sanksinya?", has_history=False).is_followup is False
    long_question = "Apa kewajiban bank umum dalam penerapan manajemen risiko teknologi informasi dan pelaporan?"
    assert analyze(long_question, has_history=True).is_followup is False


def test_suggested_domain_for_cross_domain_question() -> None:
    assert analyze("Berapa tarif PPh Pasal 21 untuk karyawan?", domain="finance").suggested_domain == "tax"
    assert analyze("Apa kewajiban bank dalam POJK tentang kredit?", domain="tax").suggested_domain == "finance"
    assert analyze("Apa kewajiban bank dalam POJK tentang kredit?", domain="finance").suggested_domain is None


VENDOR_QUESTION = "Kalau perusahaan saya bayar jasa ke vendor Rp100 juta, apakah ada pajaknya?"
BONDED_ZONE_QUESTION = (
    "Misal saya jual barang ke kawasan berikat, apakah saya kena pajak? Misal juga saya jual barang komoditas "
    "tertentu seperti cangkang sawit, apakah berbeda pajaknya dengan pajak jual barang lain?"
)


def test_domain_words_count_in_inflected_forms() -> None:
    assert domain_scores("apakah ada pajaknya?") == {"tax": 1, "finance": 0}
    assert domain_scores("PPN-nya berapa persen?")["tax"] == 1
    assert domain_scores("bagaimana klaim asuransinya?") == {"tax": 0, "finance": 1}
    assert domain_scores("berapa gajian bulan ini")["tax"] == 1  # -an
    # still whole words: no "kredit" in "dikreditkan", no "ppn" in "ppnbm" (its own hint)
    assert domain_scores("pajak masukan yang dapat dikreditkan")["finance"] == 0
    assert domain_scores("tarif ppnbm") == {"tax": 1, "finance": 0}
    assert domain_scores("resep rendang daging sapi") == {"tax": 0, "finance": 0}


def test_colloquial_tax_questions_suggest_the_tax_domain() -> None:
    assert domain_scores(VENDOR_QUESTION) == {"tax": 1, "finance": 0}  # only "pajaknya"
    assert analyze(VENDOR_QUESTION, domain="finance").suggested_domain == "tax"
    assert analyze(BONDED_ZONE_QUESTION, domain="finance").suggested_domain == "tax"
    assert analyze(VENDOR_QUESTION, domain="tax").suggested_domain is None
    assert analyze(VENDOR_QUESTION, domain="finance").extra["domain_scores"] == {"tax": 1, "finance": 0}


def test_services_are_a_concept_in_tax_only_and_rupiah_amounts_are_not() -> None:
    tax = [word for head in concept_heads(analyze(VENDOR_QUESTION, domain="tax")) for word in head]
    assert "jasa" in tax and "vendor" not in tax  # "vendor" found PPh 23; regulations never say it
    assert "rp100" not in tax and "100" not in tax
    finance = [word for head in concept_heads(analyze(VENDOR_QUESTION, domain="finance")) for word in head]
    assert "jasa" not in finance and "rp100" not in finance  # "Otoritas Jasa Keuangan" is everywhere in finance
    amounts = concept_heads(analyze("biaya jasa rp100 atau 15jt atau 100rb atau 2miliar atau 5juta", domain="tax"))
    assert [word for head in amounts for word in head] == ["biaya", "jasa"]


def test_to_dict_is_json_friendly() -> None:
    import json

    data = analyze("POJK 30 Tahun 2026 Pasal 2").to_dict()
    json.dumps(data)
    assert data["regulation_refs"] == [{"key": "POJK:30:2026", "label": "POJK 30 Tahun 2026"}]
    assert data["article_refs"] == ["Pasal 2"]


# -- tax vocabulary, filler words and amounts ----------------------------------------------


def concept_heads(analysis: QueryAnalysis) -> list[list[str]]:
    return [concept[0] for concept in keyword_concepts(analysis, analysis.original)]


def test_salary_maps_to_pph21_only_in_the_tax_domain() -> None:
    tax = analyze("kalau gaji saya 200 juta per bulan kena pph berapa", domain="tax")
    assert {"pajak penghasilan pasal 21", "penghasilan sehubungan dengan pekerjaan"} <= set(tax.topics)
    assert "PPh" in tax.tax_types
    assert "penghasilan sehubungan dengan pekerjaan" in tax.retrieval_query
    finance = analyze("kalau gaji saya 200 juta per bulan kena pph berapa", domain="finance")
    assert "pajak penghasilan pasal 21" not in finance.topics
    assert "penghasilan sehubungan dengan pekerjaan" not in finance.retrieval_query
    assert finance.suggested_domain == "tax"


def test_company_and_revenue_map_to_corporate_tax_concepts() -> None:
    analysis = analyze("misal saya punya PT dengan pendapatan 10 miliar per tahun pajak saya berapa", domain="tax")
    assert {"wajib pajak badan", "peredaran bruto"} <= set(analysis.topics)
    assert "wajib pajak badan" in analyze("berapa pajak perusahaan dengan omzet 5 miliar", domain="tax").topics
    assert "peredaran bruto" in analyze("berapa pajak perusahaan dengan omzet 5 miliar", domain="tax").topics
    assert "wajib pajak badan" not in analyze("kewajiban PT bank dalam pelaporan", domain="finance").topics


def test_vat_difference_maps_to_input_tax_crediting() -> None:
    analysis = analyze(
        "misal PT saya beli barang dengan PPN apakah ketika saya jual kena PPN yang sama atau hanya selisihnya saja",
        domain="tax",
    )
    assert "pengkreditan pajak masukan" in analysis.topics
    assert "PPN" in analysis.tax_types


def test_share_questions_and_broker_apps() -> None:
    rise = analyze("misal saya punya saham sekian juta dan tiba-tiba naik 20x lipat apakah kena pajak", domain="tax")
    assert {"transaksi penjualan saham di bursa efek", "tambahan kemampuan ekonomis"} <= set(rise.topics)
    dividend = analyze("misal saya punya saham sebesar 1 miliar di sebuah aplikasi stockbit dan saya dapet dividen",
                       domain="tax")
    assert {"perantara pedagang efek", "dividen"} <= set(dividend.topics)
    # "saham" alone must not turn a dividend question into a share-sale question
    assert "transaksi penjualan saham di bursa efek" not in dividend.topics
    assert ["dividen"] in concept_heads(dividend)[:6]  # inside the strict full-text tiers
    assert "perantara pedagang efek" in analyze("aplikasi stockbit aman?", domain="finance").topics


def test_filler_words_and_amounts_are_not_concepts() -> None:
    questions = [
        "misal gaji saya 200 juta per bulan, kira-kira pajak yang dibayarkan berapa?",
        "misal saya punya saham sekian juta dan tiba-tiba naik 20x lipat apakah kena pajak",
        "misal saya punya saham sebesar 1 miliar di sebuah aplikasi stockbit dan saya dapet dividen",
    ]
    noise = {"misal", "punya", "per", "juta", "miliar", "kira", "sekian", "tiba", "lipat", "dapet", "sebesar",
             "200", "20x", "1"}
    for question in questions:
        analysis = analyze(question, domain="tax")
        words = {word for alternative in concept_heads(analysis) for word in alternative}
        assert not words & noise, question
        assert not {word for word in analysis.keywords if not word[0].isdigit()} & noise, question


def test_cited_article_and_regulation_numbers_stay_concepts() -> None:
    analysis = analyze("Apa isi Pasal 17 UU 36 Tahun 2008 tentang tarif?", domain="tax")
    heads = concept_heads(analysis)
    assert ["17"] in heads and ["36"] in heads and ["2008"] in heads
    assert ["2019"] not in concept_heads(analyze("berapa tarif PPN tahun 2019 untuk 500 juta?", domain="tax"))


def concept_words(analysis: QueryAnalysis) -> set[str]:
    """Every word of every alternative of the question's concepts."""
    return {
        word for concept in keyword_concepts(analysis, analysis.original) for alternative in concept
        for word in alternative
    }


def test_colloquial_tax_article_numbers_stay_concepts() -> None:
    # searched as part of the tax's topic phrase ("pph <-> 22"), or on their own
    assert "22" in concept_words(analyze("Berapa tarif PPh 22 impor?", domain="tax"))
    assert "25" in concept_words(analyze("Kapan jatuh tempo SPT Masa PPh 25?", domain="tax"))
    words = concept_words(analyze("PPh 4(2) atas sewa tanah", domain="tax"))
    assert {"4", "2"} <= words
    assert any(["pph", "4", "2"] in concept for concept in keyword_concepts(analyze("PPh 4(2) atas sewa tanah", "tax")))
    assert ["21"] in concept_heads(analyze("Pasal 21 ayat 3 tentang tarif", domain="tax"))
    assert "20" not in concept_words(analyze("PPh 21 atas gaji 20 juta", domain="tax"))  # still an amount


def test_generic_tax_words_are_not_single_word_concepts() -> None:
    assert concept_heads(analyze("apa itu pajak?", domain="tax")) == []
    assert ["pajak"] in concept_heads(analyze("apa itu pajak?", domain="finance"))
    # still part of topic phrases
    assert ["pajak", "penghasilan"] in concept_heads(analyze("apa itu pajak penghasilan?", domain="tax"))


def test_calculation_intent() -> None:
    assert analyze("kalau gaji saya 200 juta per bulan kena pph berapa", domain="tax").intent == "calculation"
    assert analyze("Bagaimana perhitungan PPh Pasal 21 pegawai tetap?", domain="tax").intent == "calculation"
    assert analyze("Berapa perbedaan tarif PPh badan dan UMKM?", domain="tax").intent == "comparison"
    assert "calculation" in analyze("Berapa perbedaan tarif PPh badan dan UMKM?", domain="tax").intents


def test_domain_synonyms_extend_without_mutating_the_shared_table() -> None:
    tax = glossary.synonyms_for("tax")
    assert "gaji" in tax["pajak penghasilan pasal 21"] and "pph 21" in tax["pajak penghasilan pasal 21"]
    assert "gaji" not in glossary.SYNONYMS["pajak penghasilan pasal 21"]
    assert "wajib pajak badan" not in glossary.synonyms_for("finance")


# -- colloquial tax questions -----------------------------------------------------------------------


def test_paying_a_vendor_is_about_withholding_pph23_not_corporate_income_tax() -> None:
    analysis = analyze(VENDOR_QUESTION, domain="tax")
    assert "pajak penghasilan pasal 23" in analysis.topics
    assert "wajib pajak badan" not in analysis.topics  # the company pays; it is not the one taxed here
    assert "PPh" in analysis.tax_types
    assert analysis.intent == "applicability" and analysis.extra["has_amount"] is True
    heads = concept_heads(analysis)
    assert heads[0] == ["pajak", "penghasilan", "pasal", "23"] and ["jasa"] in heads
    alternatives = keyword_concepts(analysis, analysis.original)[0]
    assert ["pph", "23"] in alternatives and ["jasa", "lain"] in alternatives
    assert ["vendor"] not in alternatives and ["bayar", "jasa"] not in alternatives  # found it, never searched
    assert "rp100" not in concept_words(analysis) and "100" not in concept_words(analysis)
    # the company's own tax still is corporate income tax
    assert "wajib pajak badan" in analyze("PT saya omzetnya 4 miliar, pajaknya berapa?", domain="tax").topics
    assert "wajib pajak badan" in analyze("berapa tarif pajak perusahaan?", domain="tax").topics


def test_bonded_zone_and_palm_shells_are_two_clauses_with_their_own_topics() -> None:
    clauses = split_clauses(BONDED_ZONE_QUESTION)
    assert len(clauses) == 2 and "kawasan berikat" in clauses[0] and "cangkang sawit" in clauses[1]
    analysis = analyze(BONDED_ZONE_QUESTION, domain="tax")
    assert {"kawasan berikat", "barang hasil pertanian tertentu", "penyerahan barang kena pajak"} <= set(analysis.topics)
    assert analysis.extra["topic_clauses"]["kawasan berikat"] == [0]
    assert analysis.extra["topic_clauses"]["barang hasil pertanian tertentu"] == [1]
    assert {"tidak dipungut", "pajak pertambahan nilai"} <= set(analysis.implied_topics)  # searched, never gated
    assert {"comparison", "applicability"} <= set(analysis.intents) and analysis.tax_types == ["PPN"]
    # single words: the text of PMK 64/2022 reads "cangkang dan inti sawit", never "cangkang sawit"
    shells = next(concept for concept in keyword_concepts(analysis) if concept[0][:3] == ["barang", "hasil", "pertanian"])
    assert ["cangkang"] in shells and ["sawit"] in shells
    assert clause_topics(analysis, clauses) == [
        ["penyerahan barang kena pajak", "kawasan berikat"],
        ["penyerahan barang kena pajak", "barang hasil pertanian tertentu"],
    ]


@pytest.mark.parametrize(
    ("question", "expected", "absent"),
    [
        ("gaji 10 juta sebulan kena pajak berapa?", {"pajak penghasilan pasal 21"}, set()),
        ("jual saham di bursa kena pajak apa?", {"transaksi penjualan saham di bursa efek"}, set()),
        ("sewa ruko ke PT dipotong pajak apa?", {"persewaan tanah"}, {"wajib pajak badan"}),
        ("Gudang kami disewa CV lain, dipotong PPh berapa?", {"persewaan tanah"}, {"wajib pajak badan"}),
        ("bayar konsultan perorangan 20 juta, potong pajak apa?", {"bukan pegawai"}, set()),
        ("ekspor barang ke luar negeri kena PPN gak?", {"ekspor barang kena pajak"}, set()),
        ("THR karyawan kena pajak juga?", {"penghasilan sehubungan dengan pekerjaan"}, set()),
        ("Klien luar negeri bayar jasa desain saya, kena PPN?", {"ekspor jasa kena pajak"}, set()),
        ("Kami rental alat berat untuk proyek, harus potong PPh?", {"pajak penghasilan pasal 23"}, set()),
        ("Telat lapor SPT masa PPN kena denda berapa?", {"surat pemberitahuan tidak disampaikan"}, set()),
        ("Pajak jual beli kripto di Indodax berapa persen?", {"aset kripto"}, set()),
        ("Jualan di Tokopedia sekarang dipotong pajak oleh marketplace?",
         {"penyelenggara perdagangan melalui sistem elektronik"}, set()),
    ],
)
def test_colloquial_tax_vocabulary(question: str, expected: set[str], absent: set[str]) -> None:
    topics = set(analyze(question, domain="tax").topics)
    assert expected <= topics and not absent & topics
    tax_only = expected - set(glossary.SYNONYMS)  # "aset kripto" is shared with finance
    assert not tax_only & set(analyze(question, domain="finance").topics)


def test_a_rupiah_amount_stays_one_number() -> None:
    analysis = analyze("Tagihan jasa Rp100.000.000 sudah termasuk PPN?", domain="tax")
    assert analysis.extra["has_amount"] is True
    assert not {"100", "000", "100.000.000", "rp100"} & concept_words(analysis)
    assert analyze("Apa itu PPN?", domain="tax").extra["has_amount"] is False


def test_split_clauses() -> None:
    assert split_clauses("Saya punya toko online. Omzet 600 juta setahun, lalu apakah wajib PKP?") == [
        "Saya punya toko online.", "Omzet 600 juta setahun,", "lalu apakah wajib PKP?",
    ]
    # a clause with fewer than two content words joins its neighbour
    assert split_clauses("Saya lupa lapor SPT tahunan. Dendanya berapa?") == [
        "Saya lupa lapor SPT tahunan. Dendanya berapa?"
    ]
    assert split_clauses("Rp100.000.000 kena PPN berapa?") == ["Rp100.000.000 kena PPN berapa?"]
    assert split_clauses("Bagaimana dengan PPh 26 atas jasa luar negeri?") == [
        "Bagaimana dengan PPh 26 atas jasa luar negeri?"
    ]
    assert split_clauses("Apa tarif PPN? Selain itu, bagaimana tarif PPnBM mobil?") == [
        "Apa tarif PPN?", "Selain itu, bagaimana tarif PPnBM mobil?",
    ]
    assert split_clauses("   ") == []


def test_applicability_and_comparison_intents() -> None:
    assert "applicability" in analyze("apakah ada pajaknya?", domain="tax").intents
    assert "applicability" in analyze("jual cangkang sawit kena PPN gak?", domain="tax").intents
    assert "applicability" in analyze("perlu dipotong pajak nggak waktu bayar?", domain="tax").intents
    assert "applicability" not in analyze("Apa itu PPN?", domain="tax").intents
    assert analyze("apakah berbeda pajaknya dengan barang lain?", domain="tax").intent == "comparison"


def test_colloquial_words_do_not_make_a_question_historical() -> None:
    for question in (
        "Mereka mau motong pajak dulu sebelum transfer, boleh?",
        "Saya belum pernah punya NPWP, perlu daftar dulu?",
        "Berapa lama restitusi PPN diproses?",
    ):
        analysis = analyze(question, domain="tax")
        assert analysis.temporal_mode == "current" and "historical" not in analysis.intents, question
    assert analyze("Bagaimana aturan yang lama sebelum diubah?", domain="tax").temporal_mode == "historical"
    assert analyze("Apa ketentuan sebelumnya yang sudah dicabut?").temporal_mode == "historical"


def test_analysis_without_a_domain_follows_the_words() -> None:
    assert analyze_query(VENDOR_QUESTION).domain == "tax"
    assert analyze_query(VENDOR_QUESTION).extra["auto_domain"] is True
    assert analyze_query("Apa kewajiban bank umum terkait likuiditas?").domain == "finance"
    assert analyze_query("Apa kewajiban pelaporan berkala?").domain == "finance"  # no domain word
    assert auto_domain({"tax": 1, "finance": 1}) == "tax" and auto_domain({"tax": 0, "finance": 0}) == "finance"
    assert "auto_domain" not in analyze(VENDOR_QUESTION, domain="tax").extra


def test_topics_of_a_text_and_embedding_without_topics() -> None:
    assert "pajak penghasilan pasal 23" in topics_in("pemotongan PPh Pasal 23 atas jasa", "tax")
    assert topics_in("pemotongan PPh Pasal 23 atas jasa", "finance") == ["pajak penghasilan", "pajak penghasilan pasal 23"]
    analysis = analyze("sewa ruko ke PT dipotong pajak apa?", domain="tax", append_topics=False)
    assert analysis.retrieval_query == "sewa ruko ke PT dipotong pajak apa?"
    assert "persewaan tanah" in build_retrieval_query(analysis, analysis.original)  # the suffix, when asked


def test_concept_specs_put_topics_first_then_rare_words(monkeypatch: pytest.MonkeyPatch) -> None:
    stats = LexemeStats(
        chunks={"tax": 1000},
        lexemes={"tax": {"usaha": 380, "bayar": 230, "jasa": 150, "pajak": 880, "hasil": 500, "pasal": 900, "23": 40}},
    )
    analysis = analyze(VENDOR_QUESTION, domain="tax")
    specs = keyword_concept_specs(analysis, VENDOR_QUESTION, stats=stats, high_df_ratio=0.12)
    assert [spec.kind for spec in specs] == ["topic", "word", "word", "word"]
    assert [spec.alternatives[0] for spec in specs[1:]] == ["jasa", "bayar", "perusahaan"]  # rarest first
    assert all(spec.optional for spec in specs[1:]) and not specs[0].optional  # topics are never optional
    assert specs[1].df == pytest.approx(0.15) and specs[3].df == pytest.approx(0.38)
    # the legacy format keeps the question's order
    assert keyword_concepts(analysis, VENDOR_QUESTION)[1:] == [[["perusahaan"]], [["bayar"]], [["jasa"]]]
    # one concept per lexeme ("pengusaha" and "perusahaan" are both "usaha" in the index)
    heads = [spec.alternatives for spec in keyword_concept_specs(analyze("pengusaha perusahaan", "finance"), stats=None)]
    assert heads == [("pengusaha",)]
    # cited numbers are concepts of their own kind; without statistics nothing is optional
    specs = keyword_concept_specs(analyze("Apa isi Pasal 17 UU 36 Tahun 2008?", domain="tax"), stats=None)
    assert {spec.kind for spec in specs} == {"number"} and not any(spec.optional for spec in specs)


# -- the evaluation datasets ------------------------------------------------------------------------


def dataset(name: str) -> list[dict]:
    return [json.loads(line) for line in (EVALUATION / name).read_text(encoding="utf-8").splitlines() if line.strip()]


def decided(scores: dict[str, int], margin: int = 1) -> str | None:
    """The domain the words decide (as retrieval.service.rank_domains with DOMAIN_ROUTING_MARGIN=1)."""
    (best, top), (_, runner_up) = sorted(scores.items(), key=lambda item: -item[1])[:2]
    return best if top >= 1 and top - runner_up >= margin else None


def test_every_colloquial_tax_question_routes_to_tax() -> None:
    rows = dataset("dataset_tax.jsonl")
    assert len(rows) == 34
    wrong = [row["id"] for row in rows if decided(domain_scores(row["question"])) != "tax"]
    assert wrong == []


def test_finance_questions_route_to_finance() -> None:
    rows = {row["id"]: row for row in dataset("dataset.jsonl")}
    finance = [key for key in rows if key.startswith("fin-")]
    assert len(finance) == 17
    assert [key for key in finance if decided(domain_scores(rows[key]["question"])) != "finance"] == []
    assert decided(domain_scores(rows["noans-fictitious-01"]["question"])) == "finance"  # "POJK"
    assert decided(domain_scores(rows["noans-domain-01"]["question"])) == "tax"  # labelled finance to test routing
    for key in ("noans-offtopic-01", "noans-offtopic-02", "ambiguous-01"):
        assert domain_scores(rows[key]["question"]) == {"tax": 0, "finance": 0}
    tax = [row for row in rows.values() if row["domain"] == "tax" and row["id"].startswith("tax-")]
    assert all(decided(domain_scores(row["question"])) == "tax" for row in tax)


def test_most_colloquial_tax_questions_find_a_topic() -> None:
    rows = dataset("dataset_tax.jsonl")
    with_topics = sum(1 for row in rows if analyze(row["question"], domain="tax").topics)
    assert with_topics >= 30


def test_analysis_and_heuristic_plan_take_under_10_ms() -> None:
    rows = dataset("dataset_tax.jsonl") + dataset("dataset.jsonl")
    for row in rows:  # compiled vocabulary and stems are cached per process
        heuristic_plan(analyze(row["question"], domain=row["domain"]))
    started = time.perf_counter()
    for row in rows:
        heuristic_plan(analyze(row["question"], domain=row["domain"]))
    assert (time.perf_counter() - started) / len(rows) < 0.010
