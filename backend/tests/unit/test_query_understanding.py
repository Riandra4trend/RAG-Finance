from datetime import date

import pytest

from backend.retrieval import glossary
from backend.retrieval.query_understanding import QueryAnalysis, analyze_query, keyword_concepts, keyword_terms

TODAY = date(2026, 9, 22)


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


def test_colloquial_tax_article_numbers_stay_concepts() -> None:
    assert ["22"] in concept_heads(analyze("Berapa tarif PPh 22 impor?", domain="tax"))
    assert ["25"] in concept_heads(analyze("Kapan jatuh tempo SPT Masa PPh 25?", domain="tax"))
    heads = concept_heads(analyze("PPh 4(2) atas sewa tanah", domain="tax"))
    assert ["4"] in heads and ["2"] in heads
    heads = concept_heads(analyze("PPh 21 atas gaji 20 juta", domain="tax"))
    assert ["20"] not in heads  # still an amount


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
