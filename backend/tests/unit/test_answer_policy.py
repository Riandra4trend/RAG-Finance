"""Answer policy: calculations in grounded answers, refusal detection, and the optional
general-knowledge fallback (GENERAL_KNOWLEDGE_FALLBACK). No database, no network: the
conversation store and persistence are faked, the LLM is scripted per call."""

import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pytest

from backend.llm.exceptions import LlmProviderError
from backend.models.llm import ChatMessage, LlmStreamChunk, LlmUsage
from backend.rag import citations, prompts
from backend.rag import service as rag_service
from backend.rag.memory import NO_ANSWER_PLACEHOLDER, ConversationMemory
from backend.retrieval.query_understanding import analyze_query
from backend.retrieval.types import RetrievalResult
from backend.tests.conftest import make_settings
from backend.tests.helpers import make_candidate, make_evidence

TODAY = date(2026, 9, 27)
QUESTION = "Gaji saya 200 juta per bulan, berapa PPh 21?"
LABEL_LINE = "> **Jawaban umum — belum diverifikasi dengan dokumen resmi yang terindeks.**"


def two_evidence():  # noqa: ANN201
    doc = uuid.uuid4()
    first = make_candidate(document_id=doc, chunk_index=1, article="Pasal 2",
                           text="Bank wajib menerapkan manajemen risiko teknologi informasi.")
    second = make_candidate(document_id=doc, chunk_index=2, article="Pasal 3",
                            text="Bank wajib menyampaikan laporan paling lambat tanggal 15.")
    return make_evidence(first, second)


# -- citations -----------------------------------------------------------------------------


def test_refusal_is_detected_and_not_flagged_as_missing_citation() -> None:
    evidence = two_evidence()
    full = citations.validate_answer(prompts.NO_EVIDENCE_ANSWER, evidence)
    assert full.is_refusal and full.warnings == []
    cut = citations.validate_answer(  # a refusal the model cut short (seen with gemini-3.7-flash)
        "Saya belum menemukan dasar hukum yang cukup dari sumber yang tersedia untuk memastikan", evidence)
    assert cut.is_refusal and cut.warnings == []
    partial = citations.validate_answer(prompts.NO_EVIDENCE_ANSWER + " Sumber hanya mengatur laporan [2].", evidence)
    assert not partial.is_refusal and partial.cited_numbers == [2]
    plain = citations.validate_answer("Jawaban tanpa rujukan.", evidence)
    assert not plain.is_refusal and citations.MISSING_CITATION_WARNING in plain.warnings


def test_general_answer_validation_strips_markers_silently_and_lists_regulations() -> None:
    text = ("Tarif PPh orang pribadi diatur Pasal 17 UU Nomor 7 Tahun 2021 [1]. Rp 200.000.000 x 12 = "
            "Rp 2.400.000.000 ; lapisan 35% [2, 3]. PTKP diatur PMK 101/PMK.010/2016 .")
    check = citations.validate_general_answer(text)
    assert "Pasal 17 UU Nomor 7 Tahun 2021." in check.answer and "[2" not in check.answer
    assert "Rp 2.400.000.000 ; lapisan 35%." in check.answer  # nothing else is re-spaced
    assert "PMK 101/PMK.010/2016 ." in check.answer
    assert check.warnings == [] and check.cited_numbers == [] and check.invalid_numbers == [1, 2, 3]
    assert check.unverified_references == ["UU 7 Tahun 2021", "PMK 101 Tahun 2016"]
    assert not check.is_refusal


# -- prompts ---------------------------------------------------------------------------------


def answer_kwargs(analysis) -> dict[str, Any]:  # noqa: ANN001
    return {"question": QUESTION, "analysis": analysis, "history": [], "summary": None, "today": TODAY,
            "evidence": make_evidence(make_candidate(domain="tax"))}


def test_grounded_prompt_allows_calculations_and_fallback_rules_are_opt_in() -> None:
    assert "CALCULATIONS AND WORKED EXAMPLES" in prompts.SYSTEM_PROMPT
    assert "Pajak Keluaran dikurangi Pajak Masukan" in prompts.SYSTEM_PROMPT
    assert "Do not refuse only because the user's exact figures" in prompts.SYSTEM_PROMPT
    assert "### Contoh perhitungan" in prompts.SYSTEM_PROMPT
    kwargs = answer_kwargs(analyze_query(QUESTION, domain="tax", today=TODAY))
    strict = prompts.build_answer_messages(**kwargs)
    assert strict[0].content == prompts.SYSTEM_PROMPT
    relaxed = prompts.build_answer_messages(**kwargs, general_fallback=True)
    assert relaxed[0].content == prompts.SYSTEM_PROMPT + prompts.GROUNDED_FALLBACK_RULES
    assert "Catatan umum (belum diverifikasi)" in relaxed[0].content
    assert relaxed[-1].content.rstrip().endswith("Answer using only the evidence above, citing it with [n].")


def test_tax_calculation_guidance() -> None:
    # step by step on the user's figures, each rate cited, UU PPh rates as amended by UU HPP
    assert "cite each one where you use it" in prompts.SYSTEM_PROMPT
    assert "UU Nomor 36 Tahun 2008 (UU PPh) were amended by UU Nomor 7 Tahun 2021 (UU HPP)" in " ".join(
        prompts.SYSTEM_PROMPT.split())
    assert "TER tables" in prompts.SYSTEM_PROMPT

    analysis = analyze_query(QUESTION, domain="tax", today=TODAY)
    kwargs = answer_kwargs(analysis)
    analysis.intents = ["calculation"]
    assert "The user asks for an amount" in prompts.build_answer_messages(**kwargs)[-1].content
    analysis.intents = ["explanation"]
    assert "The user asks for an amount" not in prompts.build_answer_messages(**kwargs)[-1].content


def test_general_messages_and_notice() -> None:
    analysis = analyze_query("Saham saya naik 20 kali lipat, apakah kena pajak?", domain="tax", today=TODAY)
    history = [ChatMessage(role="user", content="halo"), ChatMessage(role="assistant", content="hai")]
    messages = prompts.build_general_messages(question="Saham saya naik 20 kali lipat, apakah kena pajak?",
                                              analysis=analysis, history=history, summary="Ringkas <x>", today=TODAY)
    assert [m.role for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[0].content == prompts.GENERAL_SYSTEM_PROMPT
    assert "Never write citation markers" in messages[0].content
    assert "outside what this assistant covers" in " ".join(messages[0].content.split())
    user = messages[-1].content
    assert "<evidence>" not in user and "Knowledge domain: Tax / Perpajakan" in user
    assert "‹x›" in user and user.rstrip().endswith("without [n] citation markers.")

    notice = prompts.general_answer_notice(domain_label="Tax / Perpajakan")
    assert notice.splitlines()[0] == LABEL_LINE and "**Tax / Perpajakan**" in notice
    moved = prompts.general_answer_notice(domain_label="Finance / Keuangan", suggested_domain_label="Tax / Perpajakan")
    assert "termasuk domain **Tax / Perpajakan**" in moved
    missing = prompts.general_answer_notice(domain_label="Tax / Perpajakan", missing_regulations=["PMK 60 Tahun 2022"])
    assert "(PMK 60 Tahun 2022) belum terindeks" in missing


# -- memory ---------------------------------------------------------------------------------


@dataclass
class Row:
    role: str
    content: str
    meta: dict = field(default_factory=dict)
    status: str = "complete"


def test_no_answer_turns_are_neutralised_in_history() -> None:
    memory = ConversationMemory(make_settings(memory_recent_messages=8), client=None)  # type: ignore[arg-type]
    canned = prompts.no_evidence_answer(domain_label="Tax / Perpajakan", suggested_domain_label=None,
                                        has_near_misses=True)
    general = prompts.general_answer_notice(domain_label="Tax / Perpajakan") + "\n\nPPh final 0,1% [1]."
    rows = [Row("user", "dividen saham?"), Row("assistant", canned),
            Row("user", "gaji 200 juta?"), Row("assistant", "Saya belum menemukan", {"answer_mode": "no_answer"}),
            Row("user", "PPN?"), Row("assistant", "PPN terutang [1].", {"answer_mode": "grounded"}),
            Row("user", "saham?"), Row("assistant", general, {"answer_mode": "general"})]
    history = memory.history_messages(rows)  # type: ignore[arg-type]
    assert history[1].content == NO_ANSWER_PLACEHOLDER and history[3].content == NO_ANSWER_PLACEHOLDER
    assert history[5].content == "PPN terutang."
    assert history[7].content.startswith(LABEL_LINE)  # general answers keep their label
    # A cited partial answer opening with the rule-14 sentence is grounded and keeps its text.
    partial = prompts.NO_EVIDENCE_ANSWER + " Namun, Pasal 7 UU KUP mengatur denda [1]."
    rows = [Row("user", "denda?"), Row("assistant", partial, {"answer_mode": "grounded"})]
    kept = memory.history_messages(rows)  # type: ignore[arg-type]
    assert kept[1].content == prompts.NO_EVIDENCE_ANSWER + " Namun, Pasal 7 UU KUP mengatur denda."


# -- service flow ------------------------------------------------------------------------------


@dataclass
class ScriptedLLM:
    """One list of chunks per stream_chat call; ``fail_on_call`` raises before any chunk."""

    answers: list[list[str]]
    configured: bool = True
    fail_on_call: int | None = None
    stream_calls: list[list[ChatMessage]] = field(default_factory=list)

    @property
    def is_configured(self) -> bool:
        return self.configured

    async def stream_chat(self, messages, *, model=None, temperature=None, max_tokens=None):  # noqa: ANN001
        self.stream_calls.append(list(messages))
        if self.fail_on_call == len(self.stream_calls):
            raise LlmProviderError("Gemini returned HTTP 429: quota")
        for chunk in self.answers.pop(0):
            yield LlmStreamChunk(content=chunk, model=model)
        yield LlmStreamChunk(model=model, usage=LlmUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120))
        yield LlmStreamChunk(is_done=True)


class FakeSession:
    async def commit(self) -> None:
        return None


class FakeDatabase:
    @asynccontextmanager
    async def session(self):  # noqa: ANN201
        yield FakeSession()


class FakeRetrieval:
    def __init__(self, result: RetrievalResult) -> None:
        self.result = result

    async def retrieve(self, analysis, *, filters, use_reranker=True):  # noqa: ANN001, ANN201
        return self.result


def retrieval_result(sufficient: bool, missing: list[str] | None = None) -> RetrievalResult:
    candidates = [make_candidate(domain="tax", title=f"UU {n}", document_number=f"UU {n} Tahun 2009",
                                 regulation_key=f"UU:{n}:2009", score=1.0 / n) for n in (1, 2, 3, 4)]
    return RetrievalResult(
        evidence=make_evidence(*candidates) if sufficient else [], candidates=candidates, is_sufficient=sufficient,
        context_tokens=80 if sufficient else 0,
        trace={"missing_regulations": missing or [], "other_domain_matches": [], "ranked": []},
        near_misses=[] if sufficient else candidates[:3],
    )


def build(monkeypatch: pytest.MonkeyPatch, *, fallback: bool, sufficient: bool, llm: ScriptedLLM,  # noqa: ANN201
          missing: list[str] | None = None):
    conversation = type("Conversation", (), {"id": uuid.uuid4(), "title": "t", "summary": None, "domain": "tax"})()

    async def create_conversation(session, **kwargs):  # noqa: ANN001, ANN003, ANN202
        return conversation

    async def messages_for(session, conversation_id):  # noqa: ANN001, ANN202
        return []

    async def add_message(session, **kwargs):  # noqa: ANN001, ANN003, ANN202
        return type("Message", (), {"id": uuid.uuid4()})()

    monkeypatch.setattr(rag_service.conversation_store, "create_conversation", create_conversation)
    monkeypatch.setattr(rag_service.conversation_store, "messages_for", messages_for)
    monkeypatch.setattr(rag_service.conversation_store, "add_message", add_message)
    settings = make_settings(general_knowledge_fallback=fallback)
    rag = rag_service.RagService(settings=settings, database=FakeDatabase(),  # type: ignore[arg-type]
                                 retrieval=FakeRetrieval(retrieval_result(sufficient, missing)),  # type: ignore[arg-type]
                                 llm=llm, memory=ConversationMemory(settings, llm))  # type: ignore[arg-type]
    persisted: dict[str, Any] = {}
    failures: list[tuple] = []

    async def persist(**kwargs: Any) -> None:
        persisted.update(kwargs)

    async def persist_failure(*args: Any) -> None:
        failures.append(args)

    rag._persist = persist  # type: ignore[method-assign]
    rag._persist_failure = persist_failure  # type: ignore[method-assign]
    rag._maybe_summarize = lambda conversation_id: None  # type: ignore[method-assign]
    return rag, persisted, failures


async def run(rag, question: str = QUESTION) -> list:  # noqa: ANN001
    return [event async for event in rag.stream(rag_service.ChatInput(message=question, domain="tax"), user_id=None)]


def shown(events: list) -> str:
    """What the chat UI shows before `done`: tokens are appended, `answer_mode` clears the text."""
    text = ""
    for event in events:
        if event.event == "answer_mode":
            text = ""
        elif event.event == "token":
            text += event.data["text"]
    return text


def modes(events: list) -> list[dict]:
    return [event.data for event in events if event.event == "answer_mode"]


async def test_default_off_insufficient_is_the_deterministic_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM(answers=[])
    rag, persisted, _ = build(monkeypatch, fallback=False, sufficient=False, llm=llm)
    events = await run(rag)
    names = [e.event for e in events]
    done = events[-1].data
    assert llm.stream_calls == []
    assert done["answer_mode"] == "no_answer" and done["answer"].startswith(prompts.NO_EVIDENCE_ANSWER)
    assert done["warnings"] == [] and done["model"] is None and done["citations"] == []
    assert len(done["near_misses"]) == 3
    assert "generating" not in [e.data.get("stage") for e in events if e.event == "status"]
    assert modes(events) == [{"mode": "no_answer", "reason": "insufficient_evidence"}]
    assert names.index("sources") < names.index("answer_mode") < names.index("token")
    assert shown(events) == done["answer"]
    assert persisted["answer_mode"] == "no_answer" and persisted["model"] is None
    assert persisted["meta"]["answer_mode"] == "no_answer"
    assert persisted["meta"]["answer_mode_reason"] == "insufficient_evidence"


async def test_default_off_grounded_refusal_is_a_no_answer_without_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM(answers=[["Saya belum menemukan dasar hukum yang cukup dari sumber yang tersedia ",
                                "untuk memastikan hal tersebut."]])
    rag, persisted, _ = build(monkeypatch, fallback=False, sufficient=True, llm=llm)
    events = await run(rag)
    done = events[-1].data
    assert len(llm.stream_calls) == 1 and llm.stream_calls[0][0].content == prompts.SYSTEM_PROMPT
    assert done["answer_mode"] == "no_answer" and done["is_sufficient"] is True
    assert done["answer"] == prompts.NO_EVIDENCE_ANSWER
    assert done["warnings"] == [] and done["model"] == "test/model-a"
    assert done["citations"] and all(c["cited"] is False for c in done["citations"])
    # announced after the streamed refusal, which is then sent again as the no-answer text
    assert modes(events) == [{"mode": "no_answer", "reason": "evidence_not_relevant"}]
    assert shown(events) == prompts.NO_EVIDENCE_ANSWER
    assert persisted["answer_mode"] == "no_answer" and persisted["meta"]["answer_mode_reason"] == "evidence_not_relevant"


async def test_default_off_uncited_answer_is_grounded_and_keeps_the_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM(answers=[["Jawaban tanpa rujukan."]])
    rag, persisted, _ = build(monkeypatch, fallback=False, sufficient=True, llm=llm)
    events = await run(rag)
    done = events[-1].data
    assert done["answer_mode"] == "grounded" and modes(events) == []
    assert citations.MISSING_CITATION_WARNING in done["warnings"]
    assert persisted["answer_mode"] == "grounded" and persisted["meta"]["answer_mode_reason"] is None


async def test_fallback_on_insufficient_gives_labelled_general_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM(answers=[["### Jawaban singkat\nPPh 21 memakai tarif Pasal 17 UU Nomor 7 Tahun 2021 [1]. ",
                                "Estimasi Rp 55 juta per bulan."]])
    rag, persisted, _ = build(monkeypatch, fallback=True, sufficient=False, llm=llm)
    events = await run(rag)
    names = [e.event for e in events]
    done = events[-1].data
    assert len(llm.stream_calls) == 1 and llm.stream_calls[0][0].content == prompts.GENERAL_SYSTEM_PROMPT
    assert names.index("sources") < names.index("answer_mode") < names.index("token")
    assert modes(events) == [{"mode": "general", "reason": "insufficient_evidence"}]
    assert done["answer_mode"] == "general" and done["is_sufficient"] is False
    assert done["answer"].splitlines()[0] == LABEL_LINE
    assert "[1]" not in done["answer"] and done["citations"] == [] and done["warnings"] == []
    assert done["unverified_references"] == ["UU 7 Tahun 2021"]
    assert len(done["near_misses"]) == 3 and done["model"] == "test/model-a"
    assert shown(events).startswith(LABEL_LINE)
    assert persisted["answer_mode"] == "general" and persisted["meta"]["answer_mode_reason"] == "insufficient_evidence"


async def test_fallback_on_named_regulation_not_indexed(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM(answers=[["Jawaban umum."]])
    rag, _, _ = build(monkeypatch, fallback=True, sufficient=False, llm=llm, missing=["PMK 60 Tahun 2022"])
    events = await run(rag, "Apa kewajiban pemungut PPN menurut PMK Nomor 60 Tahun 2022?")
    done = events[-1].data
    assert done["answer_mode"] == "general" and len(llm.stream_calls) == 1
    assert "(PMK 60 Tahun 2022) belum terindeks" in done["answer"]


async def test_fallback_on_grounded_refusal_switches_to_general(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM(answers=[[prompts.NO_EVIDENCE_ANSWER], ["Jawaban umum tentang PPh 21."]])
    rag, persisted, _ = build(monkeypatch, fallback=True, sufficient=True, llm=llm)
    events = await run(rag)
    done = events[-1].data
    assert len(llm.stream_calls) == 2
    assert llm.stream_calls[0][0].content == prompts.SYSTEM_PROMPT + prompts.GROUNDED_FALLBACK_RULES
    assert llm.stream_calls[1][0].content == prompts.GENERAL_SYSTEM_PROMPT
    assert modes(events) == [{"mode": "general", "reason": "evidence_not_relevant"}]
    assert done["answer_mode"] == "general" and done["is_sufficient"] is True
    assert prompts.NO_EVIDENCE_ANSWER not in done["answer"] and prompts.NO_EVIDENCE_ANSWER not in shown(events)
    assert shown(events) == done["answer"]
    assert done["citations"] == [] and [c["title"] for c in done["near_misses"]] == ["UU 1", "UU 2", "UU 3"]
    assert done["usage"]["prompt_tokens"] == 200 and done["usage"]["completion_tokens"] == 40
    assert persisted["cited_numbers"] == []


async def test_fallback_on_cited_grounded_answer_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM(answers=[["Tarif lapisan pertama 5% [1]."]])
    rag, persisted, _ = build(monkeypatch, fallback=True, sufficient=True, llm=llm)
    events = await run(rag)
    done = events[-1].data
    assert len(llm.stream_calls) == 1 and done["answer_mode"] == "grounded"
    assert done["answer"] == "Tarif lapisan pertama 5% [1]." and done["citations"][0]["cited"] is True
    assert modes(events) == [] and persisted["answer_mode"] == "grounded"


async def test_general_call_failure_degrades_to_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM(answers=[], fail_on_call=1)
    rag, _, _ = build(monkeypatch, fallback=True, sufficient=False, llm=llm)
    events = await run(rag)
    done = events[-1].data
    assert done["answer_mode"] == "no_answer" and done["answer"].startswith(prompts.NO_EVIDENCE_ANSWER)
    assert rag_service.GENERAL_ANSWER_FAILED_WARNING in done["warnings"] and done["model"] is None
    assert [m["mode"] for m in modes(events)] == ["general", "no_answer"]
    assert shown(events) == done["answer"]

    llm = ScriptedLLM(answers=[[prompts.NO_EVIDENCE_ANSWER]], fail_on_call=2)
    rag, _, _ = build(monkeypatch, fallback=True, sufficient=True, llm=llm)
    events = await run(rag)
    done = events[-1].data
    assert done["answer_mode"] == "no_answer" and done["answer"] == prompts.NO_EVIDENCE_ANSWER
    assert shown(events) == prompts.NO_EVIDENCE_ANSWER and done["model"] == "test/model-a"
    assert rag_service.GENERAL_ANSWER_FAILED_WARNING in done["warnings"]


async def test_general_answer_failing_mid_stream_is_saved_as_general(monkeypatch: pytest.MonkeyPatch) -> None:
    class Breaking(ScriptedLLM):
        async def stream_chat(self, messages, *, model=None, temperature=None, max_tokens=None):  # noqa: ANN001
            self.stream_calls.append(list(messages))
            yield LlmStreamChunk(content="Sebagian ", model=model)
            raise LlmProviderError("Gemini stream interrupted: boom")

    rag, _, failures = build(monkeypatch, fallback=True, sufficient=False, llm=Breaking(answers=[]))
    events = await run(rag)
    assert events[-1].event == "error" and events[-1].data["code"] == "llm_unavailable"
    partial, answer_mode = failures[0][5], failures[0][-1]
    assert partial.startswith(LABEL_LINE) and partial.endswith("Sebagian")
    assert answer_mode == "general"


async def test_fallback_needs_a_configured_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM(answers=[], configured=False)
    rag, _, _ = build(monkeypatch, fallback=True, sufficient=False, llm=llm)
    events = await run(rag)
    assert llm.stream_calls == [] and events[-1].data["answer_mode"] == "no_answer"
    assert modes(events) == [{"mode": "no_answer", "reason": "insufficient_evidence"}]


async def test_stopped_general_answer_is_saved_without_citations(monkeypatch: pytest.MonkeyPatch) -> None:
    # The evidence the model refused is shown as the closest sources, as when the answer completes.
    rag, _, _ = build(monkeypatch, fallback=True, sufficient=True, llm=ScriptedLLM(answers=[]))
    saved: dict[str, Any] = {}

    async def add_message(session, **kwargs):
        saved.update(kwargs)

    class Session(FakeSession):
        async def get(self, model, key):
            return object()

        def add(self, row) -> None:
            return None

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    monkeypatch.setattr(rag_service.conversation_store, "add_message", add_message)
    rag.database = Database()
    analysis = analyze_query(QUESTION, domain="tax")
    await rag_service.RagService._persist_failure(
        rag, uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), None, QUESTION, LABEL_LINE, "stopped",
        "Generation stopped by the user.", "tax", "test/model-a", analysis, retrieval_result(True), 1.0, "general",
    )
    assert saved["citations"] == [] and saved["meta"]["answer_mode"] == "general"
    assert [item["document_number"] for item in saved["meta"]["near_misses"]] == [
        "UU 1 Tahun 2009", "UU 2 Tahun 2009", "UU 3 Tahun 2009"
    ]
