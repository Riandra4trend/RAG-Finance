import asyncio
import json
from datetime import date

import pytest

from backend.models.llm import ChatMessage
from backend.retrieval import glossary, lexicon
from backend.retrieval.planner import (
    PLANNER_PROMPT,
    PlanCache,
    QueryPlan,
    heuristic_plan,
    part_id,
    parts_naming,
    plan_cache_key,
    plan_query,
    plan_with_llm,
    planner_messages,
    resolve_regulations,
    should_call_llm,
)
from backend.retrieval.query_understanding import analyze_query

TODAY = date(2026, 9, 30)
VENDOR_QUESTION = "Kalau perusahaan saya bayar jasa ke vendor Rp100 juta, apakah ada pajaknya?"
BONDED_ZONE_QUESTION = (
    "Misal saya jual barang ke kawasan berikat, apakah saya kena pajak? Misal juga saya jual barang komoditas "
    "tertentu seperti cangkang sawit, apakah berbeda pajaknya dengan pajak jual barang lain?"
)
NEUTRAL_QUESTION = "Apa kewajiban pelaporan berkala yang berlaku saat ini?"
FOLLOWUP = "Kalau vendornya orang pribadi gimana?"
FOLLOWUP_REWRITE = f"{FOLLOWUP} (konteks: {VENDOR_QUESTION})"  # memory.fallback_rewrite


@pytest.fixture(autouse=True)
def _no_lexeme_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lexicon, "lexeme_stats", lambda: None)


def analyze(question: str, domain: str = "tax"):  # noqa: ANN201
    return analyze_query(question, domain=domain, today=TODAY)


def concept_words(part) -> set[str]:  # noqa: ANN001
    return {word for concept in part.concepts for alternative in concept.alternatives for word in alternative.split()}


# -- heuristic plan -----------------------------------------------------------------------------------


def test_heuristic_plan_is_one_part_with_the_question_concepts() -> None:
    question = "Apa isi Pasal 17 UU 36 Tahun 2008 tentang tarif pph 21?"
    analysis = analyze(question)
    plan = heuristic_plan(analysis)
    assert isinstance(plan, QueryPlan)
    assert plan.domain == "tax" and plan.source == "heuristic" and plan.fallback_reason is None
    assert plan.standalone_question == question and plan.clarify == []
    assert plan.part_ids == ["p1"] == [part_id(0)]
    part = plan.parts[0]
    assert part.question == question and part.kind == "question"
    assert part.search == [glossary.TOPIC_SEARCH["pajak penghasilan pasal 21"], question]  # statutory wording first
    assert part.topics == analysis.topics and "pajak penghasilan pasal 21" in part.topics
    assert part.regulations == []  # named regulations take the identifier path, not planned refs
    kinds = [concept.kind for concept in part.concepts]
    assert kinds[: len(analysis.topics)] == ["topic"] * len(analysis.topics)
    assert {"number", "word"} <= set(kinds[len(analysis.topics):])
    assert ("17",) in [concept.alternatives for concept in part.concepts if concept.kind == "number"]


def test_heuristic_plan_of_a_rewritten_followup_and_its_json_form() -> None:
    analysis = analyze("sanksi keterlambatan SPT masa PPN")
    plan = heuristic_plan(analysis, question="sanksi keterlambatan SPT masa PPN")
    data = json.loads(json.dumps(plan.to_dict()))
    assert data["standalone_question"] == "sanksi keterlambatan SPT masa PPN"
    assert data["parts"][0]["id"] == "p1" and data["parts"][0]["concepts"][0]["alternatives"]
    assert data["parts"][0]["kind"] == "question" and data["source"] == "heuristic"


def test_paying_a_vendor_plans_each_tax_that_may_apply() -> None:
    plan = heuristic_plan(analyze(VENDOR_QUESTION))
    assert plan.part_ids == ["p1", "p2", "p3"]
    withholding, individual, vat = plan.parts
    assert withholding.kind == "question" and withholding.question == VENDOR_QUESTION
    assert withholding.topics == ["pajak penghasilan pasal 23"]
    assert withholding.regulations == [("UU:36:2008", "Pasal 23"), ("PMK:141:2015", None)]
    assert withholding.search == [glossary.TOPIC_SEARCH["pajak penghasilan pasal 23"], VENDOR_QUESTION]
    assert withholding.concepts[0].kind == "topic" and "jasa" in concept_words(withholding)
    assert individual.kind == vat.kind == "applicable"
    assert individual.topics == ["bukan pegawai"] and ("PMK:168:2023", None) in individual.regulations
    assert vat.topics == ["penyerahan jasa kena pajak"]
    assert vat.regulations == [("UU:42:2009", None), ("PMK:131:2024", None)]
    assert vat.question == glossary.TOPIC_QUESTIONS["penyerahan jasa kena pajak"]
    assert json.loads(json.dumps(plan.to_dict()))["parts"][1]["regulations"] == [["PMK:168:2023", None],
                                                                              ["PP:58:2023", None]]


def test_bonded_zone_and_palm_shells_are_separate_parts() -> None:
    plan = heuristic_plan(analyze(BONDED_ZONE_QUESTION))
    assert [part.kind for part in plan.parts] == ["question", "question", "applicable"]
    bonded, shells, rate = plan.parts
    assert "kawasan berikat" in bonded.question and "cangkang sawit" in shells.question
    assert [key for key, _ in bonded.regulations] == ["PMK:131:2018", "PMK:65:2021", "PP:85:2015", "PP:32:2009"]
    assert shells.regulations == [("PMK:64:2022", None)]
    assert rate.topics == ["tarif pajak pertambahan nilai"] and ("PMK:131:2024", None) in rate.regulations
    assert {"cangkang", "sawit"} <= concept_words(shells) and not {"cangkang", "sawit"} & concept_words(bonded)
    assert "tidak dipungut" in [concept.alternatives[0] for concept in bonded.concepts if concept.kind == "implied"]
    assert bonded.search[0] == glossary.TOPIC_SEARCH["kawasan berikat"]


def test_statements_lead_into_their_question() -> None:
    question = "Saya karyawan swasta dengan gaji 12 juta. Kenapa potongan PPh 21 saya tiap bulan berubah?"
    plan = heuristic_plan(analyze(question))
    assert plan.part_ids == ["p1"] and plan.parts[0].question == question


def test_a_new_specific_topic_starts_a_part() -> None:
    question = "Berapa tarif PPh badan? Selain itu, apakah ada fasilitas pengurangan tarif Pasal 31E?"
    plan = heuristic_plan(analyze(question))
    assert [part.question for part in plan.parts] == [
        "Berapa tarif PPh badan?", "Selain itu, apakah ada fasilitas pengurangan tarif Pasal 31E?",
    ]
    assert "wajib pajak badan" in plan.parts[0].topics and "pengurangan tarif" in plan.parts[1].topics
    # a follow-up clause on the same topic stays in its part
    plan = heuristic_plan(analyze("Berapa tarif PPh badan? Lalu kapan PPh badan harus dibayar?"))
    assert plan.part_ids == ["p1"]


def test_parts_are_capped() -> None:
    single = heuristic_plan(analyze(BONDED_ZONE_QUESTION), max_parts=1)
    assert single.part_ids == ["p1"] and single.parts[0].question == BONDED_ZONE_QUESTION
    assert {"kawasan berikat", "barang hasil pertanian tertentu"} <= set(single.parts[0].topics)
    two = heuristic_plan(analyze(VENDOR_QUESTION), max_parts=2, max_queries=1)
    assert two.part_ids == ["p1", "p2"] and two.parts[0].search == [VENDOR_QUESTION]


def test_a_question_without_vocabulary_is_searched_as_asked() -> None:
    plan = heuristic_plan(analyze(NEUTRAL_QUESTION, domain="finance"))
    assert plan.part_ids == ["p1"] and plan.parts[0].search == [NEUTRAL_QUESTION]
    assert plan.parts[0].regulations == [] and plan.domain == "finance"


def test_a_clause_naming_a_regulation_is_a_part_of_its_own() -> None:
    question = "Apa isi Pasal 23 UU 36 Tahun 2008? Lalu bagaimana ketentuan kawasan berikat untuk cangkang sawit?"
    plan = heuristic_plan(analyze(question))
    named, rest = plan.parts[:2]
    # not the lead-in of the next question: the regulation answers it, the next part needs evidence of its own
    assert named.question == "Apa isi Pasal 23 UU 36 Tahun 2008?" and named.regulations == []
    assert "kawasan berikat" in rest.topics and ("PMK:131:2018", None) in rest.regulations
    assert parts_naming(plan, ["UU:36:2008"]) == {"UU:36:2008": {"p1"}}
    # A law's nickname names no particular text: the glossary's regulations stay (the named path finds the law).
    nickname = heuristic_plan(analyze("Menurut UU PPh, kalau perusahaan bayar jasa ke vendor apakah ada pajaknya?"))
    assert ("PMK:141:2015", None) in nickname.parts[0].regulations
    assert parts_naming(nickname, ["UU:7:1983"]) == {"UU:7:1983": {"p1"}}  # not the taxes the glossary added
    # a regulation no part names (an LLM part reworded without it) belongs to every part
    assert parts_naming(nickname, ["PMK:60:2022"]) == {"PMK:60:2022": set(nickname.part_ids)}


def followup_analysis():  # noqa: ANN201
    """A follow-up as retrieval analyses it: its deterministic rewrite, marked rewritten."""
    analysis = analyze(FOLLOWUP_REWRITE)
    analysis.original, analysis.rewritten = FOLLOWUP, True
    return analysis


def test_a_followup_rewrite_is_one_part() -> None:
    analysis = followup_analysis()
    plan = heuristic_plan(analysis, question=FOLLOWUP_REWRITE)
    # the earlier question's taxes are searched with it, not planned again as parts of their own
    assert plan.part_ids == ["p1"] and plan.parts[0].question == FOLLOWUP_REWRITE
    assert "pajak penghasilan pasal 23" in plan.parts[0].topics
    assert "konteks" not in concept_words(plan.parts[0])  # the rewrite's marker is never a search word


# -- when the LLM planner is called --------------------------------------------------------------------


def test_should_call_llm() -> None:
    vendor = analyze(VENDOR_QUESTION)
    neutral = analyze(NEUTRAL_QUESTION, domain="finance")
    named = analyze("Apa isi Pasal 23 UU 36 Tahun 2008?")
    for mode in ("off", "heuristic"):
        assert should_call_llm(mode, neutral, heuristic_plan(neutral)) is False
    assert should_call_llm("always", vendor, heuristic_plan(vendor)) is True
    assert should_call_llm("auto", vendor, heuristic_plan(vendor)) is False  # the glossary maps every part
    assert should_call_llm("auto", named, heuristic_plan(named)) is False  # regulation and article named
    assert should_call_llm("auto", neutral, heuristic_plan(neutral)) is True
    # a follow-up always gets the LLM's standalone rewrite (it replaces the separate rewrite call)
    followup = followup_analysis()
    assert heuristic_plan(followup).parts[0].regulations  # mapped by the glossary, still worth the call
    assert should_call_llm("auto", followup, heuristic_plan(followup)) is True
    assert should_call_llm("heuristic", followup, heuristic_plan(followup)) is False


# -- LLM plan ------------------------------------------------------------------------------------------


class FakeLlm:
    """A ``PlannerComplete`` that returns ``replies`` in turn (an exception is raised)."""

    def __init__(self, *replies: object, delay: float = 0.0) -> None:
        self.replies = list(replies)
        self.delay = delay
        self.calls: list[list[ChatMessage]] = []

    async def __call__(self, messages: list[ChatMessage]) -> str:
        self.calls.append(messages)
        if self.delay:
            await asyncio.sleep(self.delay)
        reply = self.replies[min(len(self.calls), len(self.replies)) - 1]
        if isinstance(reply, BaseException):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)


VENDOR_PLAN = {
    "domain": "tax",
    "standalone_question": "Apakah pembayaran jasa Rp100 juta ke vendor dikenai pajak?",
    "parts": [
        {
            "question": "PPh Pasal 23 atas jasa vendor",
            "search": ["pemotongan PPh Pasal 23 atas jasa lain", "tarif PPh Pasal 23", "jasa teknik"],
            "taxes": ["PPh Pasal 23"],
            "regulations": [
                "UU 36 Tahun 2008 Pasal 23", "PMK 141/PMK.03/2015", "PMK 999/PMK.03/2031", "peraturan tentang vendor",
            ],
        },
        {"question": "PPN bila vendor PKP", "search": [], "taxes": ["PPN"], "regulations": ["UU 42 Tahun 2009"]},
    ],
    "clarify": ["Vendor badan atau orang pribadi?", "Vendor sudah PKP?", "Jenis jasanya?", "Ada SKB?"],
}


async def test_llm_plan_is_parsed_clamped_resolved_and_merged() -> None:
    analysis = analyze(VENDOR_QUESTION)
    llm = FakeLlm("```json\n" + json.dumps(VENDOR_PLAN) + "\n```")
    plan = await plan_with_llm(VENDOR_QUESTION, [], analysis, llm, timeout=1, today=TODAY)
    assert plan.source == "llm" and plan.fallback_reason is None and plan.domain == "tax"
    assert plan.standalone_question == VENDOR_PLAN["standalone_question"]
    assert plan.clarify == VENDOR_PLAN["clarify"][:3]
    withholding, vat, individual = plan.parts
    assert plan.part_ids == ["p1", "p2", "p3"]
    # the LLM's searches first (at most QUERY_PLANNER_MAX_QUERIES_PER_PART), then the glossary's
    assert withholding.search == ["pemotongan PPh Pasal 23 atas jasa lain", "tarif PPh Pasal 23"]
    # a future (hallucinated) regulation and an unparseable one are dropped
    assert withholding.regulations == [("UU:36:2008", "Pasal 23"), ("PMK:141:2015", None)]
    assert "pajak penghasilan pasal 23" in withholding.topics and withholding.concepts[0].kind == "topic"
    assert vat.regulations == [("UU:42:2009", None)] and "pajak pertambahan nilai" in vat.topics
    assert vat.search == ["PPN bila vendor PKP"]  # no search of its own: the part as written; not merged with PPh 23
    # the glossary's part the LLM left out is kept while there is room
    assert individual.topics == ["bukan pegawai"] and individual.kind == "applicable"


async def test_an_llm_plan_of_a_followup_does_not_keep_the_rewrite_as_a_part() -> None:
    analysis = followup_analysis()
    reply = {
        "standalone_question": "Apakah pembayaran jasa ke vendor orang pribadi dipotong PPh Pasal 21?",
        "parts": [
            {"question": "PPh Pasal 21 atas imbalan jasa orang pribadi", "taxes": ["PPh Pasal 21"],
             "search": ["pemotongan PPh Pasal 21 atas imbalan kepada bukan pegawai"]},
            {"question": "Bukti potong untuk orang pribadi", "taxes": [], "search": ["bukti pemotongan PPh Pasal 21"]},
        ],
    }
    plan = await plan_with_llm(FOLLOWUP_REWRITE, [], analysis, FakeLlm(reply), timeout=1, today=TODAY)
    assert plan.source == "llm" and plan.standalone_question == reply["standalone_question"]
    # the deterministic rewrite ("... (konteks: ...)") is replaced by the model's reading, not added to it
    assert [part.question for part in plan.parts] == [part["question"] for part in reply["parts"]]


async def test_llm_plan_with_too_many_parts_is_cut() -> None:
    reply = {"parts": [{"question": f"bagian {n}", "search": [f"cari {n}"]} for n in range(6)], "domain": "crypto"}
    analysis = analyze(NEUTRAL_QUESTION, domain="finance")
    plan = await plan_with_llm(NEUTRAL_QUESTION, None, analysis, FakeLlm(reply), timeout=1, today=TODAY)
    assert plan.part_ids == ["p1", "p2", "p3"] and plan.domain == "finance"  # an unknown domain is ignored
    assert plan.standalone_question == NEUTRAL_QUESTION and plan.clarify == []
    # the LLM split a question the glossary could not: its parts stand on their own
    assert [part.search for part in plan.parts] == [["cari 0"], ["cari 1"], ["cari 2"]]


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ("Maaf, saya tidak bisa.", "invalid_plan: no JSON object"),
        ("{parts: [oops]", "invalid_plan: no JSON object"),
        ('{"parts": [oops]}', "invalid_plan: invalid JSON"),
        ('["a list"]', "invalid_plan: no JSON object"),
        ('{"parts": "p1"}', "invalid_plan: no parts"),
        ('{"parts": [1, 2]}', "invalid_plan: no valid parts"),
        (RuntimeError("quota exceeded"), "error: RuntimeError"),
    ],
)
async def test_an_unusable_reply_falls_back_to_the_heuristic_plan(reply: object, reason: str) -> None:
    analysis = analyze(VENDOR_QUESTION)
    plan = await plan_with_llm(VENDOR_QUESTION, [], analysis, FakeLlm(reply), timeout=1, today=TODAY)
    assert plan.source == "heuristic" and plan.fallback_reason is not None
    assert plan.fallback_reason.startswith(reason)
    assert plan.part_ids == heuristic_plan(analysis).part_ids


async def test_a_slow_planner_times_out_to_the_heuristic_plan() -> None:
    analysis = analyze(BONDED_ZONE_QUESTION)
    llm = FakeLlm(VENDOR_PLAN, delay=5)
    started = asyncio.get_running_loop().time()
    plan = await plan_with_llm(BONDED_ZONE_QUESTION, [], analysis, llm, timeout=0.05, today=TODAY)
    assert asyncio.get_running_loop().time() - started < 2
    assert plan.fallback_reason == "timeout" and plan.source == "heuristic" and len(plan.parts) == 3


def test_regulation_citations_are_resolved() -> None:
    assert resolve_regulations(
        ["UU 36 Tahun 2008 Pasal 23 ayat (1)", "PMK 64/PMK.03/2022", "UU HPP", "PMK 5/2099", "UU PPh baru", "PMK 64/2022"],
        today=TODAY,
    ) == [("UU:36:2008", "Pasal 23"), ("PMK:64:2022", None), ("UU:7:2021", None), ("UU:7:1983", None)]


def test_planner_messages() -> None:
    analysis = analyze(VENDOR_QUESTION)
    history = [ChatMessage(role="user", content=f"pesan {n}") for n in range(6)]
    system, user = planner_messages(VENDOR_QUESTION, history, analysis, heuristic_plan(analysis), today=TODAY)
    assert system.role == "system" and system.content == PLANNER_PROMPT.format(max_parts=3, max_queries=2)
    assert "Never invent numbers" in system.content and "JSON" in system.content
    assert f"Pertanyaan: {VENDOR_QUESTION}" in user.content and "2026-09-30" in user.content
    assert "pesan 5" in user.content and "pesan 1" not in user.content  # the recent turns only
    assert "UU:36:2008 Pasal 23" in user.content  # the glossary's reading, to use or correct


# -- cache ----------------------------------------------------------------------------------------------


async def test_llm_plans_are_cached_and_failures_are_not() -> None:
    analysis = analyze(VENDOR_QUESTION)
    cache = PlanCache(max_size=4)
    failing = FakeLlm(RuntimeError("503"), VENDOR_PLAN)
    first = await plan_with_llm(VENDOR_QUESTION, [], analysis, failing, timeout=1, cache=cache, today=TODAY)
    assert first.fallback_reason and len(cache) == 0
    second = await plan_with_llm(VENDOR_QUESTION, [], analysis, failing, timeout=1, cache=cache, today=TODAY)
    third = await plan_with_llm(VENDOR_QUESTION, [], analysis, failing, timeout=1, cache=cache, today=TODAY)
    assert second.source == third.source == "llm" and len(failing.calls) == 2  # the third came from the cache
    third.parts[0].search.append("changed")
    assert cache.get(plan_cache_key(VENDOR_QUESTION, [], "tax")).parts[0].search[-1] != "changed"  # copies
    # another conversation, another plan
    other = [ChatMessage(role="user", content="Tadi soal PPN")]
    assert plan_cache_key(VENDOR_QUESTION, other, "tax") != plan_cache_key(VENDOR_QUESTION, [], "tax")
    assert plan_cache_key("  Kalau PERUSAHAAN saya bayar jasa ke vendor Rp100 juta, apakah ada pajaknya? ",
                          [], "tax") == plan_cache_key(VENDOR_QUESTION, [], "tax")


def test_cache_expiry_and_size() -> None:
    now = [0.0]
    cache = PlanCache(max_size=2, ttl_seconds=10, clock=lambda: now[0])
    plan = heuristic_plan(analyze(VENDOR_QUESTION))
    cache.put("a", plan)
    cache.put("b", plan)
    assert cache.get("a") is not None  # "a" is now the most recent
    cache.put("c", plan)
    assert cache.get("b") is None and len(cache) == 2  # the least recently used went out
    now[0] = 11
    assert cache.get("a") is None and cache.get("c") is None
    disabled = PlanCache(max_size=0)
    disabled.put("a", plan)
    assert disabled.get("a") is None


# -- entry point ----------------------------------------------------------------------------------------


async def test_plan_query_modes() -> None:
    vendor = analyze(VENDOR_QUESTION)
    neutral = analyze(NEUTRAL_QUESTION, domain="finance")
    llm = FakeLlm({"parts": [{"question": NEUTRAL_QUESTION, "search": ["kewajiban laporan berkala"]}]})
    assert await plan_query(vendor, mode="off", complete=llm) is None
    assert (await plan_query(neutral, mode="heuristic", complete=llm)).source == "heuristic"
    assert (await plan_query(vendor, mode="auto", complete=llm)).source == "heuristic"  # mapped by the glossary
    assert (await plan_query(neutral, mode="auto")).source == "heuristic"  # no LLM configured
    assert llm.calls == []
    plan = await plan_query(neutral, mode="auto", complete=llm, timeout=1, today=TODAY)
    assert plan.source == "llm" and plan.parts[0].search[0] == "kewajiban laporan berkala" and len(llm.calls) == 1
