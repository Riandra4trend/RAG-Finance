"""Amendment-aware evidence (backend/retrieval/amendments.py): which later restatement of an
article joins the evidence, how it displaces other evidence, and how the prompt links both."""

import uuid
from datetime import date
from typing import Any

from backend.rag import prompts
from backend.retrieval import amendments as amend
from backend.retrieval import context as ctx
from backend.retrieval.query_understanding import analyze_query, keyword_concepts
from backend.retrieval.search import LineageChunk
from backend.retrieval.types import Candidate
from backend.tests.conftest import make_settings
from backend.tests.helpers import make_candidate

OLD_17 = (
    "(1) Tarif pajak yang diterapkan atas Penghasilan Kena Pajak bagi: a. Wajib Pajak orang pribadi dalam negeri "
    "adalah sebagai berikut: Lapisan Penghasilan Kena Pajak sampai dengan Rp50.000.000,00 (lima puluh juta rupiah) "
    "5% (lima persen); di atas Rp50.000.000,00 sampai dengan Rp250.000.000,00 15% (lima belas persen); di atas "
    "Rp250.000.000,00 sampai dengan Rp500.000.000,00 25% (dua puluh lima persen); di atas Rp500.000.000,00 30% "
    "(tiga puluh persen). b. Wajib Pajak badan dalam negeri dan bentuk usaha tetap adalah sebesar 28% (dua puluh "
    "delapan persen)."
)
NEW_17_TABLE = (
    "(1) Tarif pajak yang diterapkan atas Penghasilan Kena Pajak bagi: a. Wajib Pajak orang pribadi dalam negeri "
    "sebagai berikut: Lapisan Penghasilan Kena Pajak sampai dengan Rp60.000.000,00 (enam puluh juta rupiah) 5% "
    "(lima persen); di atas Rp60.000.000,00 sampai dengan Rp250.000.000,00 15% (lima belas persen); di atas "
    "Rp250.000.000,00 sampai dengan Rp500.000.000,00 25% (dua puluh lima persen); di atas Rp500.000.000,00 sampai "
    "dengan Rp5.000.000.000,00 30% (tiga puluh persen); di atas Rp5.000.000.000,00 35% (tiga puluh lima persen)."
)
NEW_17_CORPORATE = (
    "b. Wajib Pajak badan dalam negeri dan bentuk usaha tetap sebesar 22% (dua puluh dua persen) yang mulai "
    "berlaku pada tahun pajak 2022. (2) Tarif sebagaimana dimaksud pada ayat (1) huruf a dapat diubah dengan "
    "Peraturan Pemerintah setelah disampaikan kepada Dewan Perwakilan Rakyat."
)
NEW_17_LATER = (
    "(4) Untuk keperluan penerapan tarif pajak sebagaimana dimaksud pada ayat (1), jumlah Penghasilan Kena Pajak "
    "dibulatkan ke bawah dalam ribuan rupiah penuh. (5) Besarnya pajak yang terutang bagi Wajib Pajak orang "
    "pribadi dalam negeri yang terutang pajak dalam bagian tahun pajak dihitung sebanyak jumlah hari."
)
LEAD_IN = "Ketentuan ayat (1) Pasal 18 diubah sehingga Pasal 18 berbunyi sebagai berikut:"
KUP_17 = (
    "(1) Direktur Jenderal Pajak setelah melakukan pemeriksaan menerbitkan Surat Ketetapan Pajak Lebih Bayar "
    "apabila jumlah kredit pajak atau jumlah pajak yang dibayar lebih besar daripada jumlah pajak yang terutang "
    "atau telah dilakukan pembayaran pajak yang tidak seharusnya terutang."
)
OWN_17 = (
    "(1) Ketentuan sebagaimana dimaksud dalam Pasal 3 mulai berlaku pada Tahun Pajak 2022. (2) Ketentuan "
    "sebagaimana dimaksud dalam Pasal 4 mulai berlaku pada tanggal 1 April 2022. (3) Pajak karbon pertama kali "
    "dikenakan terhadap badan yang bergerak di bidang pembangkit listrik tenaga uap batubara."
)
PPH_CITING = (
    "Pajak Penghasilan Pasal 21 yang terutang selama 1 (satu) Tahun Pajak dihitung menggunakan tarif Pasal 17 "
    "ayat (1) huruf a Undang-Undang Pajak Penghasilan dikalikan dengan penghasilan kena pajak."
)

UU_PPH_2008 = date(2008, 9, 23)
UU_HPP = date(2021, 10, 29)


def law(key: str, *, text: str = OLD_17, article: str | None = "Pasal 17", hierarchy: str | None = None,
        enacted: date = UU_PPH_2008, source: str = "djp_peraturan", document_id: uuid.UUID | None = None,
        chunk_index: int = 0, paragraph: str | None = None, token_count: int = 150, **fields: Any) -> Candidate:
    doc_type, number, year = key.split(":")
    return make_candidate(
        regulation_key=key, document_number=f"{doc_type} {number} Tahun {year}", title=f"{doc_type} {number}",
        article=article, text=text, hierarchy=hierarchy or (f"BAB IV Cara Menghitung Pajak › {article}" if article else None),
        chapter=None, year=int(year), enactment_date=enacted, promulgation_date=enacted, effective_date=None,
        source_key=source, document_id=document_id or uuid.uuid4(), chunk_index=chunk_index, paragraph=paragraph,
        token_count=token_count, domain="tax", **fields,
    )


def row(candidate: Candidate, target: str, role: str = "amending", relation: str | None = "amends",
        family: tuple[str, ...] = ()) -> LineageChunk:
    return LineageChunk(candidate=candidate, target_key=target, role=role,
                        relation=None if role == "original" else relation, family=family or (target,))


def hpp(text: str, *, host: str = "BAB III Pajak Penghasilan › Pasal 3", document_id: uuid.UUID,
        chunk_index: int, source: str = "jdih_kemenkeu", paragraph: str | None = None,
        token_count: int = 200) -> Candidate:
    return law("UU:7:2021", text=text, hierarchy=f"{host} › Pasal 17", enacted=UU_HPP, source=source,
               document_id=document_id, chunk_index=chunk_index, paragraph=paragraph, token_count=token_count)


def evidence_target(candidate: Candidate) -> amend.Target:
    return amend.collect_targets([candidate])[0]


# -- targets ----------------------------------------------------------------------------------


def test_cited_articles_need_a_named_regulation() -> None:
    assert amend.cited_articles(PPH_CITING) == [("UU:7:1983", "Pasal 17", "1")]
    assert amend.cited_articles("dikecualikan sebagaimana dimaksud dalam Pasal 4 ayat (2) Undang-Undang Nomor 36 "
                                "Tahun 2008 tentang Perubahan Keempat") == [("UU:36:2008", "Pasal 4", "2")]
    assert amend.cited_articles("sebagaimana dimaksud dalam Pasal 5 ayat (1)") == []
    assert amend.cited_articles("Pasal 21 Undang-Undang ini berlaku untuk pegawai") == []
    assert amend.cited_articles("Mengingat: Pasal 17 ayat (3) Undang-Undang Dasar Negara Republik Indonesia "
                                "Tahun 1945") == []


def test_targets_hold_evidence_articles_first_then_a_few_cited_ones() -> None:
    citing = make_candidate(chunk_type="attachment", article=None, regulation_key="PMK:168:2023", domain="tax",
                            text=f"{PPH_CITING} Tarif Pasal 21 ayat (1) Undang-Undang PPh dan Pasal 26 Undang-Undang "
                                 "Pajak Penghasilan juga berlaku.")
    preamble = make_candidate(chunk_type="preamble", article=None, regulation_key="PMK:1:2024",
                              text="Mengingat: Pasal 5 ayat (1) Undang-Undang Nomor 28 Tahun 2007 tentang KUP;")
    old = law("UU:36:2008", paragraph="(1)–(1)")
    diktum = make_candidate(article="Diktum Kesatu", regulation_key="KMK:100:2026")
    targets = amend.collect_targets([citing, preamble, old, diktum])
    assert [(t.regulation_key, t.article, t.trigger) for t in targets] == [
        ("UU:36:2008", "Pasal 17", "evidence"),
        ("UU:7:1983", "Pasal 17", "cited"),
        ("UU:7:1983", "Pasal 21", "cited"),  # Pasal 26 is over the cited-article limit
    ]
    assert targets[0].paragraph == "1" and targets[0].holding == [old]
    assert targets[1].paragraph == "1" and targets[1].citing == [citing]


# -- planning ---------------------------------------------------------------------------------


def test_only_the_restatement_of_the_same_law_joins_the_evidence() -> None:
    old = law("UU:36:2008", paragraph="(1)–(1)")
    omnibus = uuid.uuid4()
    table = hpp(NEW_17_TABLE, document_id=omnibus, chunk_index=86, paragraph="(1)")
    corporate = hpp(NEW_17_CORPORATE, document_id=omnibus, chunk_index=87)
    kup = hpp(KUP_17, host="BAB II Ketentuan Umum › Pasal 2 (mengubah UU 6 Tahun 1983)", document_id=omnibus,
              chunk_index=20)
    misparsed_own = hpp(OWN_17, host="BAB IX Ketentuan Penutup › Pasal 10", document_id=omnibus, chunk_index=160)
    own = law("UU:7:2021", text=OWN_17, hierarchy="BAB IX Ketentuan Penutup › Pasal 17", enacted=UU_HPP,
              document_id=omnibus, chunk_index=161)
    family = ("UU:36:2008", "UU:7:1983")
    rows = [row(old, "UU:36:2008", "original", family=family)] + [
        row(candidate, "UU:36:2008", family=family) for candidate in (table, corporate, kup, misparsed_own, own)
    ]
    plans = amend.plan_amendments([evidence_target(old)], rows, [old], max_chunks=4)

    assert len(plans) == 1
    plan = plans[0]
    assert plan.amending_key == "UU:7:2021" and plan.relation == "amends"
    assert [c.chunk_id for c in plan.added] == [table.chunk_id, corporate.chunk_id]  # the table and the 22% rate
    assert plan.superseded == [old.chunk_id]
    considered = {entry["host"]: entry for entry in plan.considered}
    assert considered["BAB III Pajak Penghasilan › Pasal 3"]["accepted"] is True
    assert considered["BAB IX Ketentuan Penutup › Pasal 10"]["accepted"] is False  # same number, other content
    assert not any("mengubah UU 6 Tahun 1983" in host for host in considered)  # another law, by its host label
    assert "BAB IX Ketentuan Penutup" not in considered  # the omnibus' own Pasal 17 is not a restatement


def test_latest_amendment_wins_and_older_restatements_are_superseded() -> None:
    old = law("UU:7:1983", enacted=date(1983, 12, 31), hierarchy="BAB IV › Pasal 17")
    earlier = law("UU:36:2008", text=OLD_17, hierarchy="Pasal I (mengubah UU 7 Tahun 1983) › Pasal 17")
    omnibus = uuid.uuid4()
    latest = hpp(NEW_17_TABLE + " " + NEW_17_CORPORATE, document_id=omnibus, chunk_index=86, paragraph="(1)–(2)")
    rows = [row(old, "UU:7:1983", "original"), row(earlier, "UU:7:1983"), row(latest, "UU:7:1983")]
    selected = [old, earlier]
    targets = amend.collect_targets(selected)
    plans = amend.plan_amendments(targets, rows, selected, max_chunks=4)
    assert plans[0].amending_key == "UU:7:2021"
    assert set(plans[0].superseded) == {old.chunk_id, earlier.chunk_id}
    assert [c.chunk_id for c in plans[0].added] == [latest.chunk_id]


def test_restatement_already_in_the_evidence_is_linked_not_duplicated_across_sources() -> None:
    old = law("UU:36:2008")
    djp, jdih = uuid.uuid4(), uuid.uuid4()
    djp_copy = hpp(NEW_17_TABLE + " " + NEW_17_CORPORATE, document_id=djp, chunk_index=86, source="djp_peraturan")
    jdih_copy = hpp(NEW_17_TABLE + " " + NEW_17_CORPORATE, document_id=jdih, chunk_index=86)
    rows = [row(old, "UU:36:2008", "original"), row(djp_copy, "UU:36:2008"), row(jdih_copy, "UU:36:2008")]

    present = amend.plan_amendments([evidence_target(old)], rows, [old, jdih_copy], max_chunks=4)[0]
    assert present.added == [] and [c.chunk_id for c in present.chunks] == [jdih_copy.chunk_id]
    assert present.superseded == [old.chunk_id]

    pulled = amend.plan_amendments([evidence_target(old)], rows, [old], max_chunks=4)[0]
    assert len(pulled.added) == 1  # one copy of the article, not one per source


def test_amendments_after_a_historical_year_or_not_later_than_the_target_are_ignored() -> None:
    old = law("UU:36:2008")
    newer = hpp(NEW_17_TABLE + " " + NEW_17_CORPORATE, document_id=uuid.uuid4(), chunk_index=86)
    older = law("UU:17:2000", text=OLD_17, hierarchy="Pasal I (mengubah UU 7 Tahun 1983) › Pasal 17",
                enacted=date(2000, 8, 2))
    rows = [row(old, "UU:36:2008", "original"), row(newer, "UU:36:2008"), row(older, "UU:36:2008")]
    assert amend.plan_amendments([evidence_target(old)], rows, [old], max_chunks=4, reference_year=2015) == []
    assert amend.plan_amendments([evidence_target(old)], rows[:1] + rows[2:], [old], max_chunks=4) == []


def test_no_budget_means_no_added_chunks() -> None:
    old = law("UU:36:2008")
    newer = hpp(NEW_17_TABLE, document_id=uuid.uuid4(), chunk_index=86)
    rows = [row(old, "UU:36:2008", "original"), row(newer, "UU:36:2008")]
    assert amend.plan_amendments([evidence_target(old)], rows, [old], max_chunks=0) == []


def test_chunk_choice_follows_the_ayat_or_the_older_wording() -> None:
    document = uuid.uuid4()
    table = hpp(NEW_17_TABLE, document_id=document, chunk_index=86, paragraph="(1)")
    corporate = hpp(NEW_17_CORPORATE, document_id=document, chunk_index=87)
    later = hpp(NEW_17_LATER, document_id=document, chunk_index=88, paragraph="(4)")
    lead_in = hpp(LEAD_IN, document_id=document, chunk_index=89, token_count=40)
    group = [later, lead_in, corporate, table]
    assert amend.covering_chunks(group, "1", 2) == [table, corporate]  # the ayat and its continuation
    assert amend.covering_chunks(group, "2a", 2) == [table, corporate]  # inside the continuation
    assert amend.covering_chunks(group, "5", 2) == [later]  # the lead-in of the next amendment is skipped
    assert amend.covering_chunks(group, None, 1) == [table]
    assert amend.closest_chunks(group, [OLD_17], 2) == [table, corporate]
    assert amend.closest_chunks(group, [NEW_17_LATER], 2) == [later]


# -- applying and prompting ---------------------------------------------------------------------


def planned(old: Candidate, *, citing: list[Candidate] | None = None, tokens: int = 200) -> amend.Amendment:
    document = uuid.uuid4()
    added = [hpp(NEW_17_TABLE, document_id=document, chunk_index=86, token_count=tokens),
             hpp(NEW_17_CORPORATE, document_id=document, chunk_index=87, token_count=tokens)]
    target = amend.Target("UU:36:2008", "Pasal 17", "evidence", holding=[old], citing=citing or [])
    return amend.Amendment(target=target, amending_key="UU:7:2021", relation="amends", overlap=0.8,
                           chunks=list(added), added=list(added), superseded=[old.chunk_id])


def test_added_chunks_go_before_the_older_wording_on_top_of_the_retrieved_evidence() -> None:
    first, low, lowest = (make_candidate(token_count=200) for _ in range(3))
    old = law("UU:36:2008", token_count=200)
    selection = ctx.Selection(selected=[first, old, low, lowest], removed=[], tokens=800)
    plan = planned(old)
    displaced = amend.apply_amendments(selection, [plan], settings=make_settings(context_max_chunks=4))
    # CONTEXT_MAX_CHUNKS bounds retrieval; the (bounded) current wording comes on top of it
    assert [c.chunk_id for c in selection.selected] == [
        first.chunk_id, *[c.chunk_id for c in plan.added], old.chunk_id, low.chunk_id, lowest.chunk_id,
    ]
    assert displaced == [] and selection.tokens == 1200


def test_the_token_budget_displaces_the_lowest_ranked_unlinked_evidence() -> None:
    first, low, lowest = (make_candidate(token_count=200) for _ in range(3))
    old = law("UU:36:2008", token_count=200)
    selection = ctx.Selection(selected=[first, old, low, lowest], removed=[{"chunk_id": "x", "reason": "token_budget"}],
                              tokens=800)
    plan = planned(old)
    displaced = amend.apply_amendments(selection, [plan], settings=make_settings(context_max_tokens=800))
    assert [c.chunk_id for c in selection.selected] == [first.chunk_id, *[c.chunk_id for c in plan.added], old.chunk_id]
    assert displaced == [lowest, low]
    assert selection.removed[:2] == [{"chunk_id": str(lowest.chunk_id), "reason": "amendment_displaced"},
                                     {"chunk_id": str(low.chunk_id), "reason": "amendment_displaced"}]
    assert selection.removed[2]["reason"] == "token_budget" and selection.tokens == 800


def test_only_linked_evidence_left_drops_the_added_chunks_instead() -> None:
    old = law("UU:36:2008", token_count=200)
    citing = make_candidate(text=PPH_CITING, token_count=200)
    selection = ctx.Selection(selected=[old, citing], removed=[], tokens=400)
    plans = [planned(old, citing=[citing])]
    amend.apply_amendments(selection, plans, settings=make_settings(context_max_tokens=600))
    assert len(selection.selected) == 3 and len(plans[0].added) == 1 and selection.tokens == 600
    selection = ctx.Selection(selected=[old, citing], removed=[], tokens=400)
    plans = [planned(old, citing=[citing])]
    displaced = amend.apply_amendments(selection, plans, settings=make_settings(context_max_tokens=400))
    assert selection.selected == [old, citing] and plans == [] and displaced == []


def test_evidence_and_prompt_link_older_and_current_wording() -> None:
    old = law("UU:36:2008")
    citing = make_candidate(text=PPH_CITING, regulation_key="PMK:168:2023", article=None, chunk_type="attachment")
    plan = planned(old, citing=[citing])
    selection = ctx.Selection(selected=[old, citing], removed=[], tokens=300)
    amend.apply_amendments(selection, [plan], settings=make_settings())
    evidence = ctx.number_evidence(selection.selected)
    amend.annotate_evidence(evidence, [plan])
    by_id = {item.candidate.chunk_id: item for item in evidence}
    new_numbers = [by_id[c.chunk_id].number for c in plan.chunks]
    old_number = by_id[old.chunk_id].number
    assert by_id[old.chunk_id].amendments == [{
        "role": "superseded", "article": "Pasal 17", "regulation": "UU 36 Tahun 2008",
        "amended_by": "UU 7 Tahun 2021", "numbers": new_numbers,
    }]
    assert by_id[plan.chunks[0].chunk_id].amendments[0]["role"] == "amending"
    assert by_id[plan.chunks[0].chunk_id].amendments[0]["numbers"] == [old_number]
    assert by_id[citing.chunk_id].amendments[0]["role"] == "cited"

    block = prompts.format_evidence(evidence)
    refs = "".join(f"[{number}]" for number in new_numbers)
    # the latest amendment the sources hold, never asserted to be the wording in force
    assert ("Catatan: teks lama — Pasal 17 ini telah diubah oleh UU 7 Tahun 2021; rumusan perubahan terakhir yang "
            f"ditemukan dalam sumber ada di {refs}.") in block
    assert ("Catatan: teks perubahan — rumusan Pasal 17 UU 36 Tahun 2008 sebagaimana diubah oleh UU 7 Tahun 2021 "
            f"(perubahan terakhir yang ditemukan dalam sumber); menggantikan teks lama di [{old_number}].") in block
    assert "rumusan yang berlaku" not in block
    assert "Catatan: merujuk Pasal 17 UU 36 Tahun 2008" in block
    # the notes are the application's, outside the untrusted evidence text
    assert block.index("Catatan: teks lama") < block.index("28% (dua puluh delapan persen)")
    assert "teks lama" in prompts.SYSTEM_PROMPT and "teks perubahan" in prompts.SYSTEM_PROMPT

    entry = amend.trace_entries([plan])[0]
    assert entry["amending_key"] == "UU:7:2021" and all(chunk["added"] for chunk in entry["chunks"])
    assert entry["superseded"] == [str(old.chunk_id)] and entry["citing"] == [str(citing.chunk_id)]


def test_an_article_held_and_cited_gets_one_note_per_side() -> None:
    old = law("UU:36:2008")
    citing = make_candidate(text=PPH_CITING, regulation_key="PMK:168:2023", article=None, chunk_type="attachment")
    held = planned(old)
    cited = amend.Amendment(
        target=amend.Target("UU:7:1983", "Pasal 17", "cited", citing=[citing]), amending_key="UU:7:2021",
        relation="amends", overlap=0.66, chunks=list(held.chunks), added=[], superseded=[],
    )
    selection = ctx.Selection(selected=[old, citing], removed=[], tokens=300)
    amend.apply_amendments(selection, [held, cited], settings=make_settings())
    evidence = ctx.number_evidence(selection.selected)
    amend.annotate_evidence(evidence, [held, cited])
    current = next(item for item in evidence if item.candidate.chunk_id == held.chunks[0].chunk_id)
    old_number = next(item.number for item in evidence if item.candidate.chunk_id == old.chunk_id)
    assert current.amendments == [{"role": "amending", "article": "Pasal 17", "regulation": "UU 36 Tahun 2008",
                                   "amended_by": "UU 7 Tahun 2021", "numbers": [old_number]}]


def test_regulation_labels() -> None:
    assert amend.regulation_label("UU:36:2008") == "UU 36 Tahun 2008"
    assert amend.regulation_label("PER-DJP:11:2025") == "PER-11/PJ/2025"
    assert amend.regulation_label("odd") == "odd"


# -- query understanding: what a calculation needs ------------------------------------------------


def test_a_salary_calculation_also_searches_for_the_tariff_layers() -> None:
    analysis = analyze_query("Kalau gaji saya 200 juta per bulan, kena PPh berapa?", domain="tax")
    assert analysis.implied_topics == ["lapisan penghasilan kena pajak"]
    assert "lapisan penghasilan kena pajak" not in analysis.topics  # never required of the evidence
    assert "lapisan penghasilan kena pajak" in analysis.retrieval_query
    heads = [concept[0] for concept in keyword_concepts(analysis, implied=True)]
    assert ["lapisan", "penghasilan", "kena", "pajak"] in heads
    assert ["lapisan", "penghasilan", "kena", "pajak"] not in [c[0] for c in keyword_concepts(analysis)]
    # not a calculation, not about salary, or no amount to calculate: nothing implied
    assert analyze_query("Apakah THR karyawan kena PPh 21?", domain="tax").implied_topics == []
    assert analyze_query("Berapa PTKP untuk karyawan lajang?", domain="tax").implied_topics == []
    assert analyze_query("Berapa pajak atas bonus tahunan karyawan?", domain="tax").implied_topics == []
    assert analyze_query("Berapa PPh 21 pegawai tetap tahun 2024?", domain="tax").implied_topics == []
    assert analyze_query("Gaji Rp15.000.000 sebulan, PPh 21 berapa?", domain="tax").implied_topics == [
        "lapisan penghasilan kena pajak"
    ]
    assert analyze_query("Berapa tarif PPN?", domain="tax").implied_topics == []
    assert analyze_query("Kalau gaji saya 200 juta per bulan, kena PPh berapa?", domain="finance").implied_topics == []


# -- review regressions ---------------------------------------------------------------------------

OLD_4A = (
    "(1) Dihapus. (2) Jenis barang yang tidak dikenai Pajak Pertambahan Nilai adalah barang tertentu dalam kelompok "
    "barang sebagai berikut: a. barang hasil pertambangan atau hasil pengeboran yang diambil langsung dari sumbernya; "
    "b. barang kebutuhan pokok yang sangat dibutuhkan oleh rakyat banyak; c. makanan dan minuman yang disajikan di hotel, "
    "restoran, rumah makan, warung; d. uang, emas batangan, dan surat berharga. (3) Jenis jasa yang tidak dikenai Pajak "
    "Pertambahan Nilai adalah jasa tertentu dalam kelompok jasa sebagai berikut: a. jasa pelayanan kesehatan medis; "
    "b. jasa pelayanan sosial; c. jasa pendidikan; d. jasa kesenian dan hiburan."
)
NEW_4A = (  # UU HPP deleted the staples and education exemptions
    "(1) Dihapus. (2) Jenis barang yang tidak dikenai Pajak Pertambahan Nilai yaitu: a. dihapus; b. dihapus; "
    "c. makanan dan minuman yang disajikan di hotel, restoran, rumah makan, warung, dan sejenisnya, meliputi makanan dan "
    "minuman baik yang dikonsumsi di tempat maupun tidak, termasuk makanan dan minuman yang diserahkan oleh usaha jasa "
    "boga atau katering, yang merupakan objek pajak daerah; d. uang dan emas batangan untuk kepentingan cadangan devisa "
    "negara. (3) Jenis jasa yang tidak dikenai Pajak Pertambahan Nilai yaitu: a. dihapus; b. dihapus; c. jasa keagamaan; "
    "d. jasa kesenian dan hiburan yang merupakan objek pajak daerah; e. jasa perhotelan; f. jasa parkir."
)
TEXT_1983 = (
    "(1) Tarif pajak yang diterapkan atas Penghasilan Kena Pajak adalah sebagai berikut: Lapisan Penghasilan Kena Pajak "
    "sampai dengan Rp10.000.000,00 15% (lima belas persen); di atas Rp10.000.000,00 sampai dengan Rp50.000.000,00 25% "
    "(dua puluh lima persen); di atas Rp50.000.000,00 35% (tiga puluh lima persen). (2) Jumlah Penghasilan Kena Pajak "
    "dibulatkan ke bawah dalam ribuan rupiah penuh; besarnya lapisan dapat disesuaikan dengan Keputusan Menteri Keuangan "
    "berdasarkan faktor penyesuaian yang ditetapkan setiap tahun."
)
CIPTA_KERJA = date(2020, 11, 2)


def ppn_4a(key: str, text: str, *, host: str | None, enacted: date, source: str = "djp_peraturan") -> Candidate:
    hierarchy = f"{host} › Pasal 4A" if host else "BAB II › Pasal 4A"
    return law(key, text=text, article="Pasal 4A", hierarchy=hierarchy, enacted=enacted, source=source)


def test_a_later_labelled_rewrite_wins_over_an_earlier_verbatim_restatement() -> None:
    old = ppn_4a("UU:42:2009", OLD_4A, host="Pasal I (mengubah UU 8 Tahun 1983)", enacted=date(2009, 10, 15))
    omnibus = ppn_4a("UU:11:2020", OLD_4A, host="Pasal 112 (mengubah UU 8 Tahun 1983)", enacted=CIPTA_KERJA)
    rewritten = ppn_4a("UU:7:2021", NEW_4A, host="BAB IV PPN › Pasal 4 (mengubah UU 8 Tahun 1983)", enacted=UU_HPP,
                       source="jdih_kemenkeu")
    family = ("UU:42:2009", "UU:8:1983")
    rows = [row(old, "UU:42:2009", "original", family=family), row(omnibus, "UU:42:2009", family=family),
            row(rewritten, "UU:42:2009", family=family)]
    [plan] = amend.plan_amendments([evidence_target(old)], rows, [old], max_chunks=4)
    considered = {entry["regulation_key"]: entry for entry in plan.considered}
    assert 0.3 <= considered["UU:7:2021"]["overlap"] < amend.MIN_RESTATEMENT_OVERLAP  # rewritten, confirmed by label
    assert considered["UU:7:2021"]["labelled"] and considered["UU:7:2021"]["accepted"]
    assert plan.amending_key == "UU:7:2021" and [c.chunk_id for c in plan.added] == [rewritten.chunk_id]


def test_a_later_restatement_is_also_compared_with_the_earlier_one() -> None:
    # the 1983 wording, restated by UU 36/2008 (labelled) and again by UU HPP (unlabelled host)
    original = law("UU:7:1983", text=TEXT_1983, enacted=date(1983, 12, 31), hierarchy="BAB IV › Pasal 17")
    earlier = law("UU:36:2008", text=OLD_17, hierarchy="Pasal I (mengubah UU 7 Tahun 1983) › Pasal 17")
    latest = hpp(NEW_17_TABLE + " " + NEW_17_CORPORATE, document_id=uuid.uuid4(), chunk_index=86)
    rows = [row(original, "UU:7:1983", "original"), row(earlier, "UU:7:1983"), row(latest, "UU:7:1983")]
    [plan] = amend.plan_amendments([evidence_target(original)], rows, [original], max_chunks=4)
    reference = amend._vocabulary(TEXT_1983)
    assert amend._containment(reference, amend._vocabulary(latest.text)) < amend.MIN_RESTATEMENT_OVERLAP
    assert plan.amending_key == "UU:7:2021"  # not UU 36/2008, which UU HPP amended again
    assert plan.superseded == [original.chunk_id]


def test_an_unconfirmed_later_rewrite_leaves_the_article_without_a_note() -> None:
    old = ppn_4a("UU:42:2009", OLD_4A, host=None, enacted=date(2009, 10, 15))
    omnibus = ppn_4a("UU:11:2020", OLD_4A, host="Pasal 112", enacted=CIPTA_KERJA)
    rewritten = ppn_4a("UU:7:2021", NEW_4A, host="BAB IV PPN › Pasal 4", enacted=UU_HPP)  # no host label
    rows = [row(old, "UU:42:2009", "original"), row(omnibus, "UU:42:2009"), row(rewritten, "UU:42:2009")]
    skipped: list[dict[str, Any]] = []
    assert amend.plan_amendments([evidence_target(old)], rows, [old], max_chunks=4, skipped=skipped) == []
    assert skipped[0]["accepted_key"] == "UU:11:2020" and skipped[0]["later_key"] == "UU:7:2021"
    assert amend.DOUBT_OVERLAP <= skipped[0]["later_overlap"] < amend.MIN_RESTATEMENT_OVERLAP


def test_replacing_lower_ranked_or_revoked_regulations_are_no_restatements() -> None:
    old = law("PMK:48:2021", text=OLD_17, hierarchy="BAB III › Pasal 17", enacted=date(2021, 5, 17))
    target = evidence_target(old)
    replacing = law("PMK:81:2024", text=OLD_17 + " " + KUP_17, hierarchy="Pasal I › Pasal 17",
                    enacted=date(2024, 10, 14))
    # a regulation linked only as "revokes" numbers its own articles, unless its host label says otherwise
    only_revokes = [row(old, "PMK:48:2021", "original"), row(replacing, "PMK:48:2021", relation="revokes")]
    assert amend.plan_amendments([target], only_revokes, [old], max_chunks=4) == []
    labelled = law("PMK:81:2024", text=OLD_17, hierarchy="Pasal I (mengubah PMK 48 Tahun 2021) › Pasal 17",
                   enacted=date(2024, 10, 14))
    rows = [row(old, "PMK:48:2021", "original"), row(labelled, "PMK:48:2021", relation="revokes")]
    [plan] = amend.plan_amendments([target], rows, [old], max_chunks=4)
    assert plan.amending_key == "PMK:81:2024"

    pp = law("PP:78:2019", text=OLD_17, hierarchy="BAB I › Pasal 17", enacted=date(2019, 10, 1))
    pmk = law("PMK:81:2024", text=OLD_17, hierarchy="Pasal I › Pasal 17", enacted=date(2024, 10, 14))
    assert amend.plan_amendments([evidence_target(pp)], [row(pp, "PP:78:2019", "original"), row(pmk, "PP:78:2019")],
                                 [pp], max_chunks=4) == []  # a PMK does not amend a PP

    older_pp = law("PP:42:2000", text=OLD_17, hierarchy="BAB I › Pasal 17", enacted=date(2000, 6, 23), status="revoked")
    revoked = [law("PP:41:2001", text=OLD_17, hierarchy="Pasal I › Pasal 17", enacted=date(2001, 5, 28),
                   source=source, status="revoked") for source in ("djp_peraturan", "jdih_kemenkeu")]
    rows = [row(older_pp, "PP:42:2000", "original"), *(row(copy, "PP:42:2000") for copy in revoked)]
    assert amend.plan_amendments([evidence_target(older_pp)], rows, [older_pp], max_chunks=4) == []
    # sources disagree: one copy still in force is enough, and that copy is the one used
    revoked[1].status = "active"
    [plan] = amend.plan_amendments([evidence_target(older_pp)], rows, [older_pp], max_chunks=4)
    assert [c.source_key for c in plan.added] == ["jdih_kemenkeu"]


def test_a_huge_misparsed_host_does_not_contain_a_short_article() -> None:
    old = law("PP:42:2000", text="Orang pribadi yang akan bertolak ke luar negeri diwajibkan membayar pajak penghasilan "
                                 "sebesar satu juta rupiah untuk setiap kali perjalanan dengan pesawat udara atau "
                                 "kapal laut dari bandar udara internasional.", article="Pasal 1",
              hierarchy="Pasal 1", enacted=date(2000, 6, 23))
    document = uuid.uuid4()
    spread = [  # the words recur, but scattered over a restatement of other articles
        "Orang pribadi warga negara asing yang tinggal di Indonesia tidak lebih dari sembilan puluh hari.",
        "Pejabat perwakilan diplomatik dan konsulat serta anggota keluarganya yang bertolak ke luar negeri.",
        "Jemaah haji yang diberangkatkan melalui bandar udara internasional oleh penyelenggara resmi.",
        "Penduduk yang melakukan perjalanan dengan kapal laut atau pesawat udara untuk tugas negara.",
        "Mahasiswa yang akan belajar di luar negeri dengan membayar biaya pendidikan setiap kali semester.",
        "Pekerja migran yang diwajibkan memiliki dokumen perjalanan dan membayar iuran perlindungan.",
    ]
    group = [law("PP:41:2001", text=text, article="Pasal 1", hierarchy="Pasal 5 › Pasal 1", enacted=date(2001, 5, 28),
                 document_id=document, chunk_index=index) for index, text in enumerate(spread)]
    rows = [row(old, "PP:42:2000", "original"), *(row(candidate, "PP:42:2000") for candidate in group)]
    groups, references = amend.restatements(evidence_target(old), rows)
    whole = amend._containment(references[0].vocabulary, amend._vocabulary(" ".join(spread)))
    assert whole >= amend.MIN_RESTATEMENT_OVERLAP > groups[0].overlap  # a stretch as long as the article: no match
    assert amend.plan_amendments([evidence_target(old)], rows, [old], max_chunks=4) == []


def test_an_elucidation_neither_dilutes_the_older_wording_nor_points_to_the_amended_body() -> None:
    document = uuid.uuid4()
    body = law("UU:6:1983", text=OLD_17, hierarchy="BAB II › Pasal 17", enacted=date(1983, 12, 31),
               document_id=document, chunk_index=10)
    elucidation = law("UU:6:1983", text="Ayat (1) Cukup jelas. Ayat (2) Ketentuan ini memberikan kepastian hukum "
                                         "mengenai perhitungan kewajiban perpajakan, pembukuan, pencatatan, pemeriksaan, "
                                         "penagihan, keberatan, banding, gugatan, peninjauan kembali, serta penyidikan.",
                      hierarchy="Penjelasan › Pasal 17", enacted=date(1983, 12, 31), document_id=document,
                      chunk_index=40, chunk_type="elucidation")
    assert body.parent_context is None and elucidation.parent_context is None  # the same (document, host)
    newer = hpp(NEW_17_TABLE + " " + NEW_17_CORPORATE, document_id=uuid.uuid4(), chunk_index=86)
    rows = [row(body, "UU:6:1983", "original"), row(newer, "UU:6:1983")]
    selected = [body, elucidation]
    [plan] = amend.plan_amendments(amend.collect_targets(selected), rows, selected, max_chunks=4)
    assert plan.overlap >= amend.MIN_RESTATEMENT_OVERLAP  # scored against the body alone
    assert set(plan.superseded) == {body.chunk_id, elucidation.chunk_id}

    selection = ctx.Selection(selected=list(selected), removed=[], tokens=300)
    amend.apply_amendments(selection, [plan], settings=make_settings())
    evidence = ctx.number_evidence(selection.selected)
    amend.annotate_evidence(evidence, [plan])
    notes = {item.candidate.chunk_id: item.amendments[0] for item in evidence if item.amendments}
    assert notes[body.chunk_id]["numbers"] and notes[elucidation.chunk_id]["numbers"] == []
    block = prompts.format_evidence(evidence)
    assert "rumusan perubahan untuk bagian ini tidak termuat dalam bukti" in block


def test_an_older_chunk_points_only_to_amended_chunks_holding_its_ayat() -> None:
    document = uuid.uuid4()
    table = hpp(NEW_17_TABLE, document_id=document, chunk_index=86, paragraph="(1)")
    corporate = hpp(NEW_17_CORPORATE, document_id=document, chunk_index=87)
    later = hpp(NEW_17_LATER, document_id=document, chunk_index=88, paragraph="(4)")
    old_table = law("UU:36:2008", text=OLD_17.split(" b. ")[0], paragraph="(1)")  # ayat (1) huruf a only
    old_later = law("UU:36:2008", text=NEW_17_LATER.replace("dibulatkan", "dibulatkan seluruhnya"), paragraph="(4)")
    # generic words alone ("tarif", "penghasilan kena pajak") must not make ayat (4) "cover" the ayat (1) table
    assert not amend.covers(old_table.text, [later])
    assert amend.covers(old_table.text, [table]) and amend.covers(old_later.text, [later])
    # the highest-ranked older chunk is covered first, each by the chunk holding its ayat
    assert amend.closest_chunks([table, corporate, later], [old_later.text, old_table.text], 2) == [table, later]

    plan = amend.Amendment(
        target=amend.Target("UU:36:2008", "Pasal 17", "evidence", holding=[old_table, old_later]),
        amending_key="UU:7:2021", relation="amends", overlap=0.8, chunks=[corporate, later], added=[corporate, later],
        superseded=[old_table.chunk_id, old_later.chunk_id],
    )
    evidence = ctx.number_evidence([corporate, later, old_table, old_later])
    amend.annotate_evidence(evidence, [plan])
    by_id = {item.candidate.chunk_id: item for item in evidence}
    assert by_id[old_table.chunk_id].amendments[0]["numbers"] == []  # the rate table is not in the evidence
    assert by_id[old_later.chunk_id].amendments[0]["numbers"] == [by_id[c.chunk_id].number for c in (corporate, later)]
    assert by_id[later.chunk_id].amendments[0]["numbers"] == [by_id[old_later.chunk_id].number]


def test_notes_name_the_law_an_embedded_restatement_belongs_to() -> None:
    omnibus = law("UU:11:2020", text=OLD_17, hierarchy="Pasal 111 (mengubah UU 7 Tahun 1983) › Pasal 17",
                  enacted=CIPTA_KERJA)
    target = evidence_target(omnibus)
    assert target.host_law == "UU:7:1983"
    assert amend.lookup_keys([target]) == [("UU:11:2020", "Pasal 17", 2020, "UU:7:1983")]
    plan = planned(omnibus)
    plan.target = target
    evidence = ctx.number_evidence([*plan.chunks, omnibus])
    amend.annotate_evidence(evidence, [plan])
    block = prompts.format_evidence(evidence)
    assert "rumusan Pasal 17 UU 7 Tahun 1983 sebagaimana diubah oleh UU 7 Tahun 2021" in block
    assert "UU 11 Tahun 2020 sebagaimana" not in block


def test_a_question_naming_the_older_law_and_historical_questions_are_worded_for_it() -> None:
    old = law("UU:36:2008")
    newer = hpp(NEW_17_TABLE + " " + NEW_17_CORPORATE, document_id=uuid.uuid4(), chunk_index=86)
    rows = [row(old, "UU:36:2008", "original"), row(newer, "UU:36:2008")]
    [plan] = amend.plan_amendments([evidence_target(old)], rows, [old], max_chunks=4, asked={"UU:36:2008"})
    evidence = ctx.number_evidence([newer, old])
    amend.annotate_evidence(evidence, [plan])
    block = prompts.format_evidence(evidence)
    assert "Pertanyaan menyebut UU 36 Tahun 2008: jawab dahulu menurut teks ini, lalu sebutkan perubahannya." in block
    assert "names the older regulation" in prompts.SYSTEM_PROMPT

    earlier = law("UU:17:2000", text=OLD_17, hierarchy="Pasal I (mengubah UU 7 Tahun 1983) › Pasal 17",
                  enacted=date(2000, 8, 2))
    original = law("UU:7:1983", text=TEXT_1983, enacted=date(1983, 12, 31), hierarchy="BAB IV › Pasal 17")
    rows = [row(original, "UU:7:1983", "original"), row(earlier, "UU:7:1983"), row(newer, "UU:7:1983")]
    [plan] = amend.plan_amendments([evidence_target(original)], rows, [original], max_chunks=4, reference_year=2015)
    assert plan.amending_key == "UU:17:2000" and plan.as_of == 2015
    evidence = ctx.number_evidence([earlier, original])
    amend.annotate_evidence(evidence, [plan])
    assert "perubahan terakhir sampai tahun 2015 yang ditemukan dalam sumber" in prompts.format_evidence(evidence)


def test_only_regulations_named_by_number_count_as_asked() -> None:
    from backend.retrieval.service import _named_regulations

    named = analyze_query("Berapa tarif PPh badan menurut Pasal 17 UU 36 Tahun 2008?", domain="tax")
    assert _named_regulations(named) == {"UU:36:2008"}
    assert _named_regulations(analyze_query("Berapa tarif Pasal 17 UU PPh?", domain="tax")) == frozenset()
