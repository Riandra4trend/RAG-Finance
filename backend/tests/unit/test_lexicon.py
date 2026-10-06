import dataclasses
import json
import os
from pathlib import Path, PurePath

import pytest

from backend.retrieval import lexicon
from backend.retrieval.lexicon import (
    ConceptSpec,
    LexemeStats,
    TextIndex,
    compile_term,
    concept_df,
    df_ratio,
    is_base,
    load_lexeme_stats,
    normalize_text,
    phrase_df,
    stem,
    strip_clitics,
    term_words,
)
from backend.tests.conftest import make_settings

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("pajaknya", "pajak"),
        ("bayarnya", "bayar"),
        ("lainnya", "lain"),
        ("bukunyalah", "buku"),  # particle first, then possessive
        ("siapapun", "siapa"),
        ("pajakku", "pajak"),
        # fewer than 4 letters would remain: whole words
        ("apakah", "apakah"),
        ("hanya", "hanya"),
        ("punya", "punya"),
        ("umum", "umum"),
        ("buku", "buku"),
    ],
)
def test_strip_clitics(word: str, expected: str) -> None:
    assert strip_clitics(word) == expected


def test_normalize_text() -> None:
    assert normalize_text("Kalau  Rp100 juta, apakah ada PAJAKNYA?") == "kalau rp 100 juta, apakah ada pajak?"
    assert normalize_text("Rp100.000.000") == "rp 100.000.000"  # one number, not "100", "000", "000"
    assert normalize_text("rp. 5jt dan Rp 7") == "rp 5jt dan rp 7"
    assert normalize_text("PPN-nya dan PPh-nya") == "ppn dan pph"
    assert normalize_text("rpm mesin") == "rpm mesin"
    assert normalize_text("pph21nya") == "pph21nya"  # only whole alphabetic words lose clitics


def test_concept_spec_formats() -> None:
    spec = ConceptSpec.from_terms([["pajak", "penghasilan", "pasal", "23"], ["pph", "23"], []], "topic")
    assert spec.alternatives == ("pajak penghasilan pasal 23", "pph 23")
    assert spec.terms() == [["pajak", "penghasilan", "pasal", "23"], ["pph", "23"]]
    assert spec.kind == "topic" and spec.df is None and spec.optional is False
    with pytest.raises(dataclasses.FrozenInstanceError):
        spec.optional = True  # type: ignore[misc]
    assert dataclasses.replace(spec, df=0.2, optional=True).optional is True
    assert len({spec, ConceptSpec(("pajak penghasilan pasal 23", "pph 23"), "topic")}) == 1  # hashable


# -- stems ------------------------------------------------------------------------------------------


def test_stems_agree_with_postgres() -> None:
    """ts_lexize('indonesian_stem', word) outputs (regenerate a larger fixture with
    ``python -m backend.scripts.build_lexeme_stats --stem-fixture backend/tests/fixtures/stem_parity.json``)."""
    fixture = json.loads((FIXTURES / "stem_parity.json").read_text(encoding="utf-8"))
    assert len(fixture) >= 10
    mismatches = {word: (stem(word), lexeme) for word, lexeme in fixture.items() if stem(word) != lexeme}
    assert mismatches == {}


def test_numbers_and_alphanumerics_are_not_stemmed() -> None:
    assert stem("100.000") == "100.000" and stem("pph21") == "pph21" and stem("31e") == "31e"
    assert is_base("sewa") and is_base("pajak") and not is_base("persewaan") and not is_base("pendapatan")
    assert not is_base("23")


# -- vocabulary matching ------------------------------------------------------------------------------


def found(text: str | list[str], term: str, exact: frozenset[str] = frozenset()) -> set[int]:
    return TextIndex(text).find(compile_term(term, exact))


def test_a_base_word_matches_its_derived_forms() -> None:
    assert found("Ruko saya disewa sebuah PT", "sewa") == {0}
    assert found("persewaan gudang", "sewa") == {0}
    assert found("ketentuan perpajakan", "pajak") == {0}
    assert found("apakah ada pajaknya?", "pajak") == {0}
    assert found("pembayaran jasa konsultan", "bayar jasa") == {0}  # phrase of base words
    assert found("dikenakan pajak penghasilan", "kena pajak") == {0}


def test_a_derived_word_matches_only_itself() -> None:
    assert found("saya dapat THR", "pendapatan") == set()
    assert found("pendapatannya naik", "pendapatan") == {0}
    assert found("bayar jasa vendor", "sistem pembayaran") == set()
    assert found("pajak masukan yang dapat dikreditkan", "kredit", frozenset({"kredit"})) == set()
    assert found("kreditnya macet", "kredit", frozenset({"kredit"})) == {0}
    assert found("tarif ppnbm", "ppn") == set()  # whole words


def test_phrases_and_pairs_stay_within_a_clause() -> None:
    clauses = ["Saya punya ruko di Jakarta.", "Apakah sewa gudang kena pajak?"]
    assert found(clauses, "sewa + ruko") == set()
    assert found(clauses, "sewa + gudang") == {1}
    assert found(["Ruko saya disewa sebuah PT 120 juta setahun."], "sewa + ruko") == {0}
    assert found(["pajak penghasilan", "pasal 23"], "penghasilan pasal") == set()
    assert found("PPh21 karyawan", "pph 21") == {0}  # letters and digits apart
    assert found("PPh 4(2) atas sewa tanah", "pph 4 2") == {0}


def test_term_words_are_lexemes() -> None:
    assert term_words(compile_term("persewaan + ruko")) == {"sewa", "ruko"}
    assert term_words(compile_term("pajak penghasilan")) == {"pajak", "hasil"}


# -- word statistics ------------------------------------------------------------------------------


def stats_file(tmp_path: Path) -> Path:
    path = tmp_path / "lexeme_df.json"
    path.write_text(json.dumps({
        "version": 1, "min_ndoc": 3,
        "domains": {"tax": {"chunks": 1000, "lexemes": {"pajak": 880, "usaha": 380, "jasa": 150, "vendor": 1}}},
    }), encoding="utf-8")
    return path


def test_df_from_the_statistics_file(tmp_path: Path) -> None:
    stats = load_lexeme_stats(str(stats_file(tmp_path)))
    assert isinstance(stats, LexemeStats) and stats.min_ndoc == 3
    assert df_ratio("tax", "perusahaan", stats=stats) == pytest.approx(0.38)  # by lexeme
    assert df_ratio("tax", "pajaknya", stats=stats) == pytest.approx(0.88)
    assert df_ratio("tax", "cangkang", stats=stats) == 0.0  # below min_ndoc: rare
    # a domain the file does not count: the built-in list, else unknown
    assert df_ratio("finance", "jasa", stats=stats) is None
    assert phrase_df("tax", "jasa vendor", stats=stats) == pytest.approx(0.15 * 0.001)
    assert concept_df("tax", ["pajak", "jasa"], stats=stats) == pytest.approx(0.88)
    assert concept_df("tax", ["pajak", "vendor"], stats=None) is None  # "vendor" unknown without a file


def test_without_a_file_the_built_in_list_is_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert load_lexeme_stats(str(tmp_path / "missing.json")) is None
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert load_lexeme_stats(str(broken)) is None
    monkeypatch.setattr(lexicon, "lexeme_stats", lambda: None)
    assert df_ratio("tax", "perusahaan") == lexicon.HIGH_DF_WORDS["tax"]["usaha"]
    assert df_ratio("tax", "kawasan") is None and df_ratio("finance", "bank") is None


def test_a_file_built_or_rebuilt_while_running_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "lexeme_df.json"
    monkeypatch.setattr(lexicon, "STATS_RECHECK_SECONDS", 0.0)  # look again on every call
    assert load_lexeme_stats(str(path)) is None  # not built yet: not remembered for good
    stats_file(tmp_path)
    first = load_lexeme_stats(str(path))
    assert first is not None and first.ratio("tax", "jasa") == pytest.approx(0.15)
    assert load_lexeme_stats(str(path)) is first  # unchanged: not parsed again
    path.write_text(json.dumps({"domains": {"tax": {"chunks": 10, "lexemes": {"jasa": 5}}}}), encoding="utf-8")
    later = path.stat().st_mtime + 5
    os.utime(path, (later, later))
    rebuilt = load_lexeme_stats(str(path))
    assert rebuilt is not None and rebuilt.ratio("tax", "jasa") == pytest.approx(0.5)
    # between checks the file is not even looked at
    monkeypatch.setattr(lexicon, "STATS_RECHECK_SECONDS", 3600.0)
    path.unlink()
    assert load_lexeme_stats(str(path)) is rebuilt


def test_the_statistics_live_next_to_the_stored_files_unless_configured() -> None:
    settings = make_settings(storage_dir="/app/data/files")
    assert settings.lexeme_stats_file == str(PurePath("/app/data") / "lexeme_df.json")  # Docker's volume
    assert make_settings(lexeme_stats_path="/tmp/df.json").lexeme_stats_file == "/tmp/df.json"
    assert make_settings(lexeme_stats_path="").lexeme_stats_path is None  # an empty .env value: the default
