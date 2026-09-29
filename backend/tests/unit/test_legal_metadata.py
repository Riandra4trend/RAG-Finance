from datetime import date

import pytest

from backend.ingestion.legal_metadata import (
    RegulationRef,
    add_period,
    extract_metadata,
    extract_revocations,
    find_article_refs,
    find_regulation_refs,
    make_regulation_key,
    normalize_number,
    normalize_type,
    parse_date,
    parse_identity,
    smart_title,
)
from backend.tests import samples


def keys(text: str, **kwargs) -> list[str]:  # noqa: ANN003
    return [ref.key for ref in find_regulation_refs(text, **kwargs)]


# -- regulation references ------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_key", "expected_label"),
    [
        ("SEOJK Nomor 23/SEOJK.06/2025 tentang pelaporan", "SEOJK:23:2025", "SEOJK 23 Tahun 2025"),
        ("Surat Edaran OJK 23/SEOJK.06/2025", "SEOJK:23:2025", "SEOJK 23 Tahun 2025"),
        ("berdasarkan 23/SEOJK.06/2025", "SEOJK:23:2025", "SEOJK 23 Tahun 2025"),
        ("PMK 168/PMK.010/2023", "PMK:168:2023", "PMK 168 Tahun 2023"),
        ("sesuai 168/PMK.010/2023", "PMK:168:2023", "PMK 168 Tahun 2023"),
        ("Peraturan Menteri Keuangan Nomor 81 Tahun 2024", "PMK:81:2024", "PMK 81 Tahun 2024"),
        ("PER-11/PJ/2025", "PER-DJP:11:2025", "PER-11/PJ/2025"),
        ("Peraturan PER - 11 / PJ / 2025", "PER-DJP:11:2025", "PER-11/PJ/2025"),
        ("SE-12/PJ/2024", "SE-DJP:12:2024", "SE-12/PJ/2024"),
        ("KEP-26/PJ/PJ.06/2023", "KEP-DJP:26:2023", "KEP-26/PJ/2023"),  # a DJP directorate number
        ("POJK Nomor 11/POJK.03/2016", "POJK:11:2016", "POJK 11 Tahun 2016"),
        ("No.11/POJK.03/2016", "POJK:11:2016", "POJK 11 Tahun 2016"),
        # letter and decimal suffixes are part of the number (not KMK 10/1978, PMK 1/2014)
        ("10A/KMK.06/1978", "KMK:10A:1978", "KMK 10A Tahun 1978"),
        ("206.1/PMK.01/2014", "PMK:206.1:2014", "PMK 206.1 Tahun 2014"),
        ("POJK 11 Tahun 2025", "POJK:11:2025", "POJK 11 Tahun 2025"),
        ("PBI 22/23/PBI/2020", "PBI:22/23:2020", "PBI 22/23/2020"),
        ("PADG Nomor 28 Tahun 2026", "PADG:28:2026", "PADG 28 Tahun 2026"),
        ("Peraturan Pemerintah Nomor 55 Tahun 2022", "PP:55:2022", "PP 55 Tahun 2022"),
        ("Peraturan Pemerintah Pengganti Undang-Undang Nomor 1 Tahun 2020", "PERPU:1:2020",
         "PERPU 1 Tahun 2020"),
    ],
)
def test_find_regulation_refs_formats(text: str, expected_key: str, expected_label: str) -> None:
    refs = find_regulation_refs(text)
    assert [ref.key for ref in refs] == [expected_key]
    assert refs[0].label == expected_label


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("apa kewajiban dalam UU HPP", "UU:7:2021"),
        ("Undang-Undang Harmonisasi Peraturan Perpajakan", "UU:7:2021"),
        ("perubahan menurut UU P2SK", "UU:4:2023"),
        ("UU PPN", "UU:8:1983"),
        ("UU KUP", "UU:6:1983"),
    ],
)
def test_law_aliases(text: str, expected: str) -> None:
    assert keys(text) == [expected]


def test_generic_aliases_need_uu_prefix() -> None:
    # "ppn" / "pajak penghasilan" alone are topics, not a reference to the law.
    assert keys("tarif ppn 11 persen untuk pajak penghasilan") == []
    # ...while HPP is unambiguous on its own.
    assert keys("ketentuan HPP") == ["UU:7:2021"]
    assert keys("UU HPP", include_aliases=False) == []


def test_multiple_refs_are_ordered_and_deduplicated() -> None:
    text = "PMK 168/PMK.010/2023 mengubah PER-11/PJ/2025; lihat juga PMK Nomor 168 Tahun 2023 dan UU HPP."
    assert keys(text) == ["PMK:168:2023", "PER-DJP:11:2025", "UU:7:2021"]


def test_implausible_year_is_ignored() -> None:
    assert keys("POJK 11 Tahun 1850") == []


def test_normalizers_and_key() -> None:
    assert normalize_number("028") == "28"
    assert normalize_number("22/023") == "22/23"
    assert normalize_number("15/28/dkmp") == "15/28/DKMP"
    assert normalize_type("Peraturan Otoritas Jasa Keuangan Republik Indonesia") == "POJK"
    assert normalize_type("Peraturan Pemerintah Pengganti Undang-Undang") == "PERPU"
    assert normalize_type("se ojk") == "SEOJK"
    assert normalize_type("Something else") is None
    assert make_regulation_key("pojk", "011", 2016) == "POJK:11:2016"
    assert RegulationRef("PER-DJP", "11", 2025).label == "PER-11/PJ/2025"


def test_parse_identity_with_source_type_hint() -> None:
    ref = parse_identity("11 Tahun 2026", "Peraturan OJK")
    assert ref is not None and ref.key == "POJK:11:2026"
    assert parse_identity("PADG Nomor 28 Tahun 2026").key == "PADG:28:2026"
    assert parse_identity("23/SEOJK.06/2025", "Surat Edaran OJK").key == "SEOJK:23:2025"
    assert parse_identity("no number", "Peraturan OJK") is None
    assert parse_identity(None) is None


# -- dates ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "kwargs", "expected"),
    [
        ("2025-03-04", {}, date(2025, 3, 4)),
        ("2025-03-04T12:00:00Z", {}, date(2025, 3, 4)),
        ("04/03/2025", {}, date(2025, 3, 4)),
        ("3/4/2025", {"day_first": False}, date(2025, 3, 4)),
        ("17 Agustus 2025", {}, date(2025, 8, 17)),
        ("1 Nopember 2019", {}, date(2019, 11, 1)),
        ("Ditetapkan 5 Pebruari 2010", {}, date(2010, 2, 5)),
        ("31/02/2025", {}, None),
        ("tanggal diundangkan", {}, None),
        ("", {}, None),
        (None, {}, None),
    ],
)
def test_parse_date(value, kwargs, expected) -> None:  # noqa: ANN001
    assert parse_date(value, **kwargs) == expected


def test_add_period_clamps_month_end() -> None:
    assert add_period(date(2024, 1, 31), 1, "bulan") == date(2024, 2, 29)
    assert add_period(date(2024, 2, 29), 1, "tahun") == date(2025, 2, 28)
    assert add_period(date(2024, 12, 20), 30, "hari") == date(2025, 1, 19)


def test_smart_title_keeps_acronyms_and_small_words() -> None:
    assert smart_title("PENERAPAN MANAJEMEN RISIKO BAGI BANK UMUM DAN PPH") == (
        "Penerapan Manajemen Risiko bagi Bank Umum dan PPh"
    )
    assert smart_title("Already Mixed Case") == "Already Mixed Case"


def test_find_article_refs() -> None:
    refs = find_article_refs("Pasal 5 ayat (2) huruf a, Pasal 134A dan Pasal II; Pasal 5 ayat (2) huruf a")
    assert [ref.label for ref in refs] == ["Pasal 5 ayat (2) huruf a", "Pasal 134A", "Pasal II"]


# -- document metadata -------------------------------------------------------------------


def test_extract_metadata_from_regulation_body() -> None:
    meta = extract_metadata(samples.POJK_TEXT)
    assert meta.ref is not None and meta.ref.key == "POJK:30:2026"
    assert meta.subject == "Penerapan Manajemen Risiko Teknologi Informasi bagi Bank Umum"
    assert meta.enactment_date == date(2026, 3, 10)
    assert meta.promulgation_date == date(2026, 3, 12)
    assert meta.effective_date == date(2026, 3, 12)  # "mulai berlaku pada tanggal diundangkan"
    assert meta.is_amendment is False
    assert [(rev.ref.key, rev.partial) for rev in meta.revokes] == [("POJK:38:2016", False)]


def test_extract_metadata_effective_after_period() -> None:
    text = samples.PMK_TEXT.replace(
        "Peraturan Menteri ini mulai berlaku pada tanggal diundangkan.",
        "Peraturan Menteri ini mulai berlaku setelah 6 (enam) bulan terhitung sejak tanggal diundangkan.",
    )
    meta = extract_metadata(text)
    assert meta.ref.key == "PMK:77:2026"
    assert meta.promulgation_date == date(2026, 1, 6)
    assert meta.effective_date == date(2026, 7, 6)
    assert "6 (enam) bulan" in meta.effective_rule


def test_extract_metadata_decision_with_kmk_number() -> None:
    meta = extract_metadata(samples.KEP_TEXT)
    assert meta.ref.key == "KMK:100:2026"
    assert meta.effective_date == date(2026, 2, 27)  # "... pada tanggal ditetapkan"


def test_amendment_with_abbreviated_target_is_linked() -> None:
    text = samples.AMENDMENT_TEXT.replace(
        "PERUBAHAN ATAS PERATURAN ANGGOTA DEWAN GUBERNUR NOMOR 21 TAHUN 2025", "PERUBAHAN ATAS PADG 21 TAHUN 2025"
    )
    meta = extract_metadata(text)
    assert meta.is_amendment is True
    assert [ref.key for ref in meta.amends] == ["PADG:21:2025"]


@pytest.mark.xfail(
    strict=True,
    reason="BUG legal_metadata.py:538-545 - the lazy _HEADER subject stops at the first issuer "
    "phrase (ANGGOTA DEWAN / MENTERI KEUANGAN / DEWAN KOMISIONER) even inside the title, so the "
    "subject of 'Perubahan atas Peraturan Anggota Dewan Gubernur Nomor 21 ...' is truncated and "
    "the amended regulation is never linked.",
)
@pytest.mark.parametrize(
    ("text", "target"),
    [
        (samples.AMENDMENT_TEXT, "PADG:21:2025"),
        (
            "SALINAN\nPERATURAN MENTERI KEUANGAN REPUBLIK INDONESIA\nNOMOR 12 TAHUN 2026\nTENTANG\n"
            "PERUBAHAN ATAS PERATURAN MENTERI KEUANGAN NOMOR 168 TAHUN 2023 TENTANG PETUNJUK PELAKSANAAN "
            "PEMOTONGAN PAJAK\nDENGAN RAHMAT TUHAN YANG MAHA ESA\nMENTERI KEUANGAN REPUBLIK INDONESIA,\n"
            "Menimbang : a. bahwa perlu;",
            "PMK:168:2023",
        ),
    ],
    ids=["padg-amends-padg", "pmk-amends-pmk"],
)
def test_amendment_of_same_regulation_type_is_linked(text: str, target: str) -> None:
    meta = extract_metadata(text)
    assert meta.is_amendment is True
    assert meta.subject.lower().startswith("perubahan atas peraturan") and "nomor" in meta.subject.lower()
    assert [ref.key for ref in meta.amends] == [target]


# -- revocations -------------------------------------------------------------------------


def test_partial_revocation_and_not_applicable_are_distinguished() -> None:
    revocations = extract_revocations(samples.PARTIAL_REVOCATION_TEXT, own=RegulationRef("POJK", "30", 2026))
    # Only item c revokes (and only articles of it); "tetap berlaku" and "tidak berlaku bagi"
    # items are not revocations.
    assert len(revocations) == 1
    revocation = revocations[0]
    assert revocation.ref.key == "POJK:11:2025"
    assert revocation.partial is True
    assert revocation.scope == "Pasal 71 sampai dengan Pasal 75"


def test_not_applicable_for_a_group_is_not_a_revocation() -> None:
    text = (
        "Pada saat Peraturan ini mulai berlaku, Peraturan Otoritas Jasa Keuangan Nomor 20 Tahun 2023 "
        "dinyatakan tidak berlaku bagi Lembaga Penjamin."
    )
    assert extract_revocations(text, own=None) == []


def test_enumerated_items_share_the_final_predicate() -> None:
    text = (
        "Pada saat Peraturan Bank Indonesia ini mulai berlaku: a. Peraturan Bank Indonesia Nomor "
        "1/2/PBI/2010 tentang X; b. Peraturan Bank Indonesia Nomor 3/4/PBI/2012 tentang Y; dan c. "
        "Peraturan Bank Indonesia Nomor 5/6/PBI/2014 tentang Z, dicabut dan dinyatakan tidak berlaku."
    )
    revocations = extract_revocations(text, own=None)
    assert sorted(rev.ref.key for rev in revocations) == ["PBI:1/2:2010", "PBI:3/4:2012", "PBI:5/6:2014"]
    assert not any(rev.partial for rev in revocations)


def test_own_regulation_is_never_revoked() -> None:
    text = "Peraturan Otoritas Jasa Keuangan Nomor 30 Tahun 2026 dicabut dan dinyatakan tidak berlaku."
    assert extract_revocations(text, own=RegulationRef("POJK", "30", 2026)) == []
