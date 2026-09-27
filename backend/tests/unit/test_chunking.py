import pytest

from backend.ingestion.chunking import LegalChunker, PageText
from backend.tests import samples


def chunk(text: str | list[PageText], label: str = "DOC", **kwargs) -> list:  # noqa: ANN003
    pages = [PageText(0, 1, text)] if isinstance(text, str) else text
    return LegalChunker(**kwargs).chunk(pages, doc_label=label)


def by_article(drafts: list, article: str, chunk_type: str = "body") -> list:
    return [d for d in drafts if d.article == article and d.chunk_type == chunk_type]


def test_structure_zones_and_hierarchy() -> None:
    drafts = chunk(samples.POJK_TEXT, "POJK 30 Tahun 2026")
    types = [d.chunk_type for d in drafts]
    assert types[0] == "preamble"
    assert "closing" in types and "elucidation" in types
    assert [d.index for d in drafts] == list(range(len(drafts)))

    preamble = drafts[0]
    assert "Menimbang" in preamble.heading and "Mengingat" in preamble.heading

    pasal1 = by_article(drafts, "Pasal 1")[0]
    assert pasal1.chapter == "BAB I" and pasal1.chapter_title == "Ketentuan Umum"
    assert pasal1.heading == "POJK 30 Tahun 2026 › BAB I Ketentuan Umum › Pasal 1"
    assert "1. Bank adalah bank umum" in pasal1.text

    pasal2 = by_article(drafts, "Pasal 2")[0]
    assert pasal2.chapter == "BAB II" and pasal2.section == "Bagian Kesatu" and pasal2.section_title == "Umum"
    assert "Bagian Kesatu Umum" in pasal2.heading
    assert pasal2.paragraph == "(1)–(2)"
    # huruf items stay attached to their ayat
    assert "a. pengawasan aktif direksi" in pasal2.text and "c. sistem pengendalian intern" in pasal2.text

    pasal3 = by_article(drafts, "Pasal 3")[0]
    assert pasal3.section == "Bagian Kedua" and pasal3.section_title == "Pelaporan"


def test_every_chunk_has_embedding_input_and_stable_hash() -> None:
    first = chunk(samples.POJK_TEXT, "X")
    second = chunk(samples.POJK_TEXT, "X")
    assert [d.content_hash for d in first] == [d.content_hash for d in second]
    for draft in first:
        assert draft.embedding_input.startswith(draft.heading)
        assert draft.token_count > 0


def test_elucidation_drops_cukup_jelas() -> None:
    drafts = chunk(samples.POJK_TEXT, "POJK")
    elucidation = [d for d in drafts if d.chunk_type == "elucidation"]
    # Pasal 1 and Pasal 3 only say "Cukup jelas." - they carry no information.
    assert [d.article for d in elucidation] == ["Pasal 2"]
    text = elucidation[0].text
    assert "Cukup jelas" not in text
    assert "Ayat (2)" not in text  # orphan sub-heading of a "Cukup jelas." removed
    assert "Yang dimaksud dengan efektif" in text
    assert elucidation[0].heading.startswith("POJK › Penjelasan")
    assert elucidation[0].location_label.startswith("Penjelasan Pasal 2")


def test_amendment_embedded_articles_and_instruction_lead_in() -> None:
    drafts = chunk(samples.AMENDMENT_TEXT, "PADG 5 Tahun 2026")
    host = by_article(drafts, "Pasal I")[0]
    assert host.hierarchy == "Pasal I"
    assert "Beberapa ketentuan dalam" in host.text
    # The instruction that introduces the amended article moved to that article.
    assert "Ketentuan Pasal 5 diubah" not in host.text

    pasal5 = by_article(drafts, "Pasal 5")[0]
    assert pasal5.hierarchy == "Pasal I (mengubah PADG 21 Tahun 2025) › Pasal 5"
    assert pasal5.text.startswith("1. Ketentuan Pasal 5 diubah")

    inserted = by_article(drafts, "Pasal 134A")[0]
    assert inserted.hierarchy == "Pasal I (mengubah PADG 21 Tahun 2025) › Pasal 134A"
    assert inserted.text.startswith("2. Di antara Pasal 134 dan Pasal 135 disisipkan")
    assert "dikenai sanksi administratif" in inserted.text
    assert "Pasal I (mengubah PADG 21 Tahun 2025) › Pasal 134A" in inserted.heading

    closing_host = by_article(drafts, "Pasal II")[0]
    assert closing_host.hierarchy == "Pasal II"  # next host article, not embedded


def test_decision_diktum() -> None:
    drafts = chunk(samples.KEP_TEXT, "KMK 100/2026")
    diktum = [d for d in drafts if d.article and d.article.startswith("Diktum")]
    assert diktum, "Diktum KESATU/KEDUA must become articles"
    assert diktum[0].article == "Diktum Kesatu"
    assert "0,59% per bulan" in diktum[0].text
    # tiny consecutive diktums merge into one chunk that records the range
    assert diktum[0].article_end == "Diktum Kedua"
    assert "Diktum Kesatu–Kedua" in diktum[0].heading


def test_page_numbers_catchwords_and_boilerplate_removed_and_pages_tracked() -> None:
    pages = [
        PageText(0, 1, "PERATURAN OTORITAS JASA KEUANGAN\nNOMOR 30 TAHUN 2026\nBAB I\nKETENTUAN UMUM\nPasal 1\n"
                       "Dalam Peraturan ini yang dimaksud dengan Bank adalah bank umum sebagaimana dimaksud "
                       "dalam undang-undang mengenai perbankan termasuk kantor cabang bank asing.\nPasal 2 . . ."),
        PageText(0, 2, "- 2 -\nPasal 2\n(1) Bank wajib menerapkan manajemen risiko secara efektif dalam penggunaan "
                       "teknologi informasi yang dilakukan secara mandiri maupun oleh pihak penyedia jasa.\n"
                       "(2) Penerapan manajemen risiko sebagaimana dimaksud pada ayat (1) paling sedikit "
                       "mencakup pengawasan aktif direksi dan dewan komisaris.\nwww.ojk.go.id"),
        PageText(0, 3, "- 3 -\nPasal 3\nBank wajib menyampaikan laporan penggunaan teknologi informasi kepada "
                       "Otoritas Jasa Keuangan paling lambat tanggal 15 bulan berikutnya secara daring.\n3"),
    ]
    drafts = chunk(pages, "POJK", min_tokens=10, target_tokens=60, max_tokens=120)
    joined = "\n".join(d.text for d in drafts)
    assert "- 2 -" not in joined and "- 3 -" not in joined
    assert ". . ." not in joined
    assert "www.ojk.go.id" not in joined
    assert not any(line.strip() == "3" for line in joined.split("\n"))

    pasal1 = by_article(drafts, "Pasal 1")[0]
    assert (pasal1.page_start, pasal1.page_end) == (1, 1)
    pasal2 = by_article(drafts, "Pasal 2")
    assert pasal2 and all((d.page_start, d.page_end) == (2, 2) for d in pasal2)
    # an oversized Pasal splits at ayat boundaries; continuation chunks are labelled
    assert [d.paragraph for d in pasal2] == ["(1)", "(2)"]
    assert "(lanjutan)" in pasal2[1].heading
    pasal3 = by_article(drafts, "Pasal 3")[0]
    assert (pasal3.page_start, pasal3.page_end) == (3, 3)


def test_repeating_running_header_is_removed() -> None:
    topics = ["permodalan", "likuiditas", "tata kelola", "pelaporan"]
    pages = [
        PageText(
            0, n,
            f"OTORITAS JASA KEUANGAN REPUBLIK INDONESIA\nPasal {n}\nBank wajib memenuhi ketentuan {topic}.\n"
            f"Ketentuan mengenai {topic} berlaku bagi bank umum.\nPengawasan {topic} dilakukan oleh OJK.",
        )
        for n, topic in enumerate(topics, start=1)
    ]
    drafts = chunk(pages, "POJK")
    assert drafts
    assert all("OTORITAS JASA KEUANGAN REPUBLIK INDONESIA" not in d.text for d in drafts)


def test_unknown_pages_are_never_cited() -> None:
    # DOCX/HTML pages have page number 0 ("unknown")
    drafts = chunk([PageText(0, 0, samples.POJK_TEXT)], "POJK")
    assert drafts and all(d.page_start is None and d.page_end is None for d in drafts)


def test_plain_text_fallback_and_long_text_windows() -> None:
    sentence = "Ini adalah kalimat panjang tentang kebijakan umum lembaga yang tidak memiliki struktur pasal. "
    drafts = chunk(sentence * 120, "Memo", target_tokens=100, max_tokens=150, min_tokens=20)
    assert len(drafts) > 3
    assert all(d.chunk_type == "text" for d in drafts)
    assert all(d.token_count <= 150 for d in drafts)


def test_markdown_headings_become_chapters() -> None:
    drafts = chunk("# Ringkasan\nIsi ringkasan dokumen.\n## Detail\nIsi detail dokumen yang lebih panjang.", "MD")
    assert [d.chapter for d in drafts] == ["Ringkasan", "Detail"]


def test_empty_input() -> None:
    assert chunk([PageText(0, 1, "   \n  ")]) == []


def test_merged_small_articles_keep_every_article_label() -> None:
    drafts = chunk(samples.PMK_TEXT, "PMK 77 Tahun 2026")
    merged = [d for d in drafts if d.article == "Pasal 1"][0]
    assert merged.article_end == "Pasal 3"
    assert "Pasal 2" in merged.text  # the merged article's own heading is kept inline
    assert "Pasal 1–3" in merged.heading


@pytest.mark.xfail(
    strict=True,
    reason="BUG chunking.py:531 - _paragraph_range runs over a block produced by _merge_small_blocks "
    "(Pasal 1–3), so the ayat numbers of Pasal 2 are reported as the chunk's paragraph and the citation "
    "location reads 'Pasal 1–3 ayat (1)–(2)', attributing Pasal 2's ayat to the whole range.",
)
def test_merged_articles_do_not_claim_one_articles_ayat() -> None:
    drafts = chunk(samples.PMK_TEXT, "PMK 77 Tahun 2026")
    merged = [d for d in drafts if d.article == "Pasal 1"][0]
    assert merged.paragraph is None
    assert not merged.heading.endswith("Pasal 1–3 ayat (1)–(2)")
