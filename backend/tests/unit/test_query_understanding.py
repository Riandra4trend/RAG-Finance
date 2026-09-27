from datetime import date

import pytest

from backend.retrieval.query_understanding import analyze_query, keyword_terms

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
