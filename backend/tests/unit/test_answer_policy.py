"""Answer policy: calculations in grounded answers, refusal detection, the optional
general-knowledge fallback (GENERAL_KNOWLEDGE_FALLBACK), hybrid answers, the relevance line,
the practical tax template and the query-planner call. No database, no network: the
conversation store and persistence are faked, the LLM is scripted per call."""

import asyncio
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pytest

from backend.llm.connections import Catalog, ModelOption
from backend.llm.exceptions import LlmError, LlmProviderError
from backend.models.llm import ChatMessage, LlmResponse, LlmStreamChunk, LlmUsage
from backend.rag import citations, prompts
from backend.rag import service as rag_service
from backend.rag.memory import NO_ANSWER_PLACEHOLDER, ConversationMemory
from backend.retrieval.planner import PlanPart, QueryPlan
from backend.retrieval.query_understanding import analyze_query
from backend.retrieval.types import RetrievalResult
from backend.tests.conftest import FakeLLM, make_settings
from backend.tests.helpers import make_candidate, make_evidence

TODAY = date(2026, 9, 27)
QUESTION = "Gaji saya 200 juta per bulan, berapa PPh 21?"
LABEL_LINE = "> **Jawaban umum: belum diverifikasi dengan dokumen resmi yang terindeks.**"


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
    # Calculations are written as plain text and tables: the chat does not typeset LaTeX.
    for prompt in (prompts.SYSTEM_PROMPT, prompts.GENERAL_SYSTEM_PROMPT):
        assert "never as LaTeX" in prompt and "Markdown table" in prompt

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
    # The server's notice is left out: a model that sees it copies it into its next answer.
    assert history[7].content == "PPh final 0,1%."
    # A cited partial answer opening with the rule-14 sentence is grounded and keeps its text.
    partial = prompts.NO_EVIDENCE_ANSWER + " Namun, Pasal 7 UU KUP mengatur denda [1]."
    rows = [Row("user", "denda?"), Row("assistant", partial, {"answer_mode": "grounded"})]
    kept = memory.history_messages(rows)  # type: ignore[arg-type]
    assert kept[1].content == prompts.NO_EVIDENCE_ANSWER + " Namun, Pasal 7 UU KUP mengatur denda."


def test_notice_is_left_out_of_history_and_hybrid_answers_keep_their_text() -> None:
    memory = ConversationMemory(make_settings(), client=None)  # type: ignore[arg-type]
    notice = prompts.general_answer_notice(domain_label="Tax / Perpajakan", suggested_domain_label="Finance / Keuangan")
    hybrid = f"> Kutipan Pasal 23 [1].\n\nPPh 23 2% [1].\n\n{prompts.GENERAL_SECTION_HEADING}\nPPN bila PKP."
    rows = [Row("user", "a?"), Row("assistant", f"{notice}\n\nJawaban umum.", {"answer_mode": "general", "notice": notice}),
            Row("user", "b?"), Row("assistant", hybrid, {"answer_mode": "hybrid", "notice": None})]
    history = memory.history_messages(rows)  # type: ignore[arg-type]
    assert history[1].content == "Jawaban umum."
    # a hybrid answer has no notice: a quote it starts with is its own text
    assert history[3].content == hybrid.replace(" [1]", "")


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

    async def resolve_model(self, requested: str | None) -> str | None:
        return requested or ("openrouter:test/model-a" if self.configured else None)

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
    """Returns the scripted result; a request without a domain is routed to ``routed``."""

    def __init__(self, result: RetrievalResult, routed: tuple[str, str] = ("tax", "hints")) -> None:
        self.result = result
        self.routed = routed
        self.calls: list[dict[str, Any]] = []

    async def retrieve_question(self, question, *, requested_domain, filters=None, history=None,  # noqa: ANN001, ANN201
                                rewritten_question=None, planner_complete=None, planner_mode=None, **kwargs):
        self.calls.append({"question": question, "requested_domain": requested_domain, "filters": filters,
                           "history": history, "rewritten_question": rewritten_question,
                           "planner_complete": planner_complete, "planner_mode": planner_mode})
        domain, reason = (requested_domain, "requested") if requested_domain else self.routed
        self.result.domain_used, self.result.domain_reason = domain, reason
        if self.result.analysis is None or self.result.analysis.domain != domain:
            self.result.analysis = analyze_query(rewritten_question or question, domain=domain)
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


def build(monkeypatch: pytest.MonkeyPatch, *, fallback: bool, sufficient: bool, llm: Any,  # noqa: ANN201
          missing: list[str] | None = None, retrieval: FakeRetrieval | None = None,
          history_rows: list | None = None, conversation_domain: str = "tax", **settings: Any):
    conversation = type("Conversation", (), {"id": uuid.uuid4(), "title": "t", "summary": None,
                                             "domain": conversation_domain})()
    created: list[dict[str, Any]] = []

    async def create_conversation(session, **kwargs):  # noqa: ANN001, ANN003, ANN202
        created.append(kwargs)
        conversation.domain = kwargs["domain"]
        return conversation

    async def get_conversation(session, conversation_id, *, user_id):  # noqa: ANN001, ANN202
        return conversation

    async def messages_for(session, conversation_id):  # noqa: ANN001, ANN202
        return list(history_rows or [])

    async def add_message(session, **kwargs):  # noqa: ANN001, ANN003, ANN202
        return type("Message", (), {"id": uuid.uuid4()})()

    monkeypatch.setattr(rag_service.conversation_store, "create_conversation", create_conversation)
    monkeypatch.setattr(rag_service.conversation_store, "get_conversation", get_conversation)
    monkeypatch.setattr(rag_service.conversation_store, "messages_for", messages_for)
    monkeypatch.setattr(rag_service.conversation_store, "add_message", add_message)
    config = make_settings(general_knowledge_fallback=fallback, **settings)
    retrieval = retrieval or FakeRetrieval(retrieval_result(sufficient, missing))
    rag = rag_service.RagService(settings=config, database=FakeDatabase(),  # type: ignore[arg-type]
                                 retrieval=retrieval,  # type: ignore[arg-type]
                                 llm=llm, memory=ConversationMemory(config, llm))  # type: ignore[arg-type]
    rag.created_conversations = created  # type: ignore[attr-defined]
    persisted: dict[str, Any] = {}
    failures: list[tuple] = []

    async def persist(**kwargs: Any) -> None:
        persisted.update(kwargs)

    async def persist_failure(*args: Any, **kwargs: Any) -> None:
        failures.append(args)

    rag._persist = persist  # type: ignore[method-assign]
    rag._persist_failure = persist_failure  # type: ignore[method-assign]
    rag._maybe_summarize = lambda conversation_id: None  # type: ignore[method-assign]
    return rag, persisted, failures


async def run(rag, question: str = QUESTION, domain: str | None = "tax", **kwargs: Any) -> list:  # noqa: ANN001
    chat_input = rag_service.ChatInput(message=question, domain=domain, **kwargs)
    return [event async for event in rag.stream(chat_input, user_id=None)]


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
    # a tax question with an amount gets the practical template
    assert len(llm.stream_calls) == 1
    assert llm.stream_calls[0][0].content == prompts.SYSTEM_PROMPT + prompts.TAX_PRACTICAL_RULES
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
    assert len(llm.stream_calls) == 1
    assert llm.stream_calls[0][0].content == prompts.GENERAL_SYSTEM_PROMPT + prompts.TAX_PRACTICAL_RULES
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
    # A bare refusal (the model ignored the hybrid rules): one more call writes the general answer.
    assert len(llm.stream_calls) == 2
    assert llm.stream_calls[0][0].content == (
        prompts.SYSTEM_PROMPT + prompts.GROUNDED_HYBRID_RULES + prompts.RELEVANCE_TAG_RULES + prompts.TAX_PRACTICAL_RULES
    )
    assert llm.stream_calls[1][0].content == prompts.GENERAL_SYSTEM_PROMPT + prompts.TAX_PRACTICAL_RULES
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


# -- domain routing ----------------------------------------------------------------------------

VENDOR_QUESTION = "Kalau perusahaan saya bayar jasa ke vendor Rp100 juta, apakah ada pajaknya?"


def domain_events(events: list) -> list[dict]:
    return [event.data for event in events if event.event == "domain"]


async def test_question_without_a_domain_is_routed_and_announced(monkeypatch: pytest.MonkeyPatch) -> None:
    retrieval = FakeRetrieval(retrieval_result(True), routed=("tax", "hints"))
    rag, persisted, _ = build(monkeypatch, fallback=False, sufficient=True, llm=ScriptedLLM(answers=[["PPh 23 [1]."]]),
                              retrieval=retrieval)
    events = await run(rag, VENDOR_QUESTION, domain=None)
    names = [event.event for event in events]
    assert retrieval.calls[0]["requested_domain"] is None and retrieval.calls[0]["rewritten_question"] is None
    assert retrieval.calls[0]["filters"].domain == ""  # the retrieval service resolves it
    # a new chat is filed under the domain its words point to until retrieval confirms it
    assert rag.created_conversations[0]["domain"] == "tax"
    assert events[0].data["domain"] == "tax"
    assert domain_events(events) == [{"requested": None, "used": "tax", "reason": "hints"}]
    assert names.index("domain") < names.index("analysis") < names.index("sources") < names.index("token")
    done = events[-1].data
    assert done["domain"] == "tax" and done["answer_mode"] == "grounded"
    assert persisted["meta"]["domain"] == "tax" and persisted["meta"]["domain_reason"] == "hints"


async def test_requested_domain_is_passed_through(monkeypatch: pytest.MonkeyPatch) -> None:
    retrieval = FakeRetrieval(retrieval_result(False))
    rag, persisted, _ = build(monkeypatch, fallback=False, sufficient=False, llm=ScriptedLLM(answers=[]),
                              retrieval=retrieval)
    events = await run(rag, "Apa kewajiban bank umum terkait TI?", domain="finance")
    assert retrieval.calls[0]["requested_domain"] == "finance"
    assert rag.created_conversations[0]["domain"] == "finance"
    assert domain_events(events) == [{"requested": "finance", "used": "finance", "reason": "requested"}]
    assert "Pencarian pada domain **Finance / Keuangan**" in events[-1].data["answer"]  # the no-answer names it
    assert persisted["meta"]["domain"] == "finance"


@pytest.mark.parametrize(("requested", "reason", "warned"), [("tax", "requested", True), (None, "compared", False)])
async def test_domain_suggestion_only_when_the_domain_was_kept_as_asked(
    monkeypatch: pytest.MonkeyPatch, requested: str | None, reason: str, warned: bool
) -> None:
    result = retrieval_result(True)
    result.analysis = analyze_query("Apa kewajiban bank dalam POJK tentang kredit?", domain="tax")
    assert result.analysis.suggested_domain == "finance"
    rag, _, _ = build(monkeypatch, fallback=False, sufficient=True, llm=ScriptedLLM(answers=[["Jawaban [1]."]]),
                      retrieval=FakeRetrieval(result, routed=("tax", reason)))
    events = await run(rag, "Apa kewajiban bank dalam POJK tentang kredit?", domain=requested)
    warnings = events[-1].data["warnings"]
    assert any("mungkin lebih sesuai untuk domain Finance" in warning for warning in warnings) is warned


async def test_followup_keeps_its_conversation_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [Row("user", "Apa kewajiban bank umum terkait laporan TI?"), Row("assistant", "Bank wajib melapor [1].")]
    retrieval = FakeRetrieval(retrieval_result(True))
    rag, persisted, _ = build(monkeypatch, fallback=False, sufficient=True, llm=ScriptedLLM(answers=[["Denda [1]."]]),
                              retrieval=retrieval, history_rows=rows, conversation_domain="finance")
    events = await run(rag, "bagaimana dengan sanksinya?", domain=None, conversation_id=uuid.uuid4())
    call = retrieval.calls[0]
    assert call["requested_domain"] == "finance" and call["history"]
    assert call["rewritten_question"].startswith("bagaimana dengan sanksinya? (konteks:")  # deterministic condense
    assert domain_events(events) == [{"requested": None, "used": "finance", "reason": "conversation"}]
    assert persisted["meta"]["domain_reason"] == "conversation"
    # a domain the user picks wins over the conversation's
    retrieval.calls.clear()
    events = await run(rag, "bagaimana dengan sanksinya?", domain="tax", conversation_id=uuid.uuid4())
    assert retrieval.calls[0]["requested_domain"] == "tax"
    assert domain_events(events) == [{"requested": "tax", "used": "tax", "reason": "requested"}]


async def test_a_new_topic_in_a_conversation_is_routed_by_its_words(monkeypatch: pytest.MonkeyPatch) -> None:
    # A chat about bank reporting (finance), then Q1: its words decide tax, so it is not pinned to finance.
    rows = [Row("user", "Apa kewajiban bank umum terkait laporan TI?"), Row("assistant", "Bank wajib melapor [1].")]
    retrieval = FakeRetrieval(retrieval_result(True), routed=("tax", "hints"))
    rag, persisted, _ = build(monkeypatch, fallback=False, sufficient=True, llm=ScriptedLLM(answers=[["PPh 23 [1]."]]),
                              retrieval=retrieval, history_rows=rows, conversation_domain="finance")
    events = await run(rag, VENDOR_QUESTION, domain=None, conversation_id=uuid.uuid4())
    assert retrieval.calls[0]["requested_domain"] is None
    assert domain_events(events) == [{"requested": None, "used": "tax", "reason": "hints"}]
    assert persisted["meta"]["domain"] == "tax"
    # a question without domain words (or with the conversation's own) stays
    assert rag_service._kept_domain("bagaimana dengan sanksinya?", "finance", 1) == "finance"
    assert rag_service._kept_domain("Apa sanksi OJK untuk bank?", "finance", 1) == "finance"
    assert rag_service._kept_domain(VENDOR_QUESTION, "finance", 1) is None
    assert rag_service._kept_domain(VENDOR_QUESTION, None, 1) is None


async def test_first_message_of_an_empty_conversation_is_routed(monkeypatch: pytest.MonkeyPatch) -> None:
    retrieval = FakeRetrieval(retrieval_result(True), routed=("tax", "hints"))
    rag, _, _ = build(monkeypatch, fallback=False, sufficient=True, llm=ScriptedLLM(answers=[["PPh 23 [1]."]]),
                      retrieval=retrieval, conversation_domain="finance")
    events = await run(rag, VENDOR_QUESTION, domain=None, conversation_id=uuid.uuid4())
    assert retrieval.calls[0]["requested_domain"] is None  # no earlier turn: the stored default is not a choice
    assert domain_events(events) == [{"requested": None, "used": "tax", "reason": "hints"}]


async def test_unknown_domain_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.errors import AppError

    rag, _, _ = build(monkeypatch, fallback=False, sufficient=True, llm=ScriptedLLM(answers=[]))
    with pytest.raises(AppError) as info:
        await run(rag, QUESTION, domain="crypto")
    assert info.value.code == "invalid_domain"


# -- hybrid answers, the relevance line and one-call general answers ----------------------------

Q2 = ("Misal saya jual barang ke kawasan berikat, apakah saya kena pajak? Misal juga saya jual barang komoditas "
      "tertentu seperti cangkang sawit, apakah berbeda pajaknya dengan pajak jual barang lain?")
PART_1 = "Jual barang ke kawasan berikat, apakah kena pajak?"
PART_2 = "Cangkang sawit, apakah berbeda pajaknya?"


def two_part_result(covered: dict[str, bool], *, sufficient: bool = True) -> RetrievalResult:
    """Q2 planned in two parts; ``covered`` says which parts the evidence supports."""
    result = retrieval_result(sufficient)
    result.plan = QueryPlan(
        domain="tax", standalone_question=Q2,
        parts=[PlanPart(id="p1", question=PART_1, regulations=[("PMK:131:2018", None)]),
               PlanPart(id="p2", question=PART_2, regulations=[("PMK:64:2022", "Pasal 3")])],
        clarify=["Apakah Anda sudah dikukuhkan sebagai PKP?"],
    )
    result.part_coverage = covered
    result.gaps = [part.question for part in result.plan.parts if not covered[part.id]]
    return result


def tokens(events: list) -> list[str]:
    return [event.data["text"] for event in events if event.event == "token"]


async def test_part_without_evidence_is_answered_in_the_labelled_section(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = ("### Jawaban singkat\nPenyerahan ke kawasan berikat tidak dipungut PPN [1].\n\n"
              f"{prompts.GENERAL_SECTION_HEADING}\nCangkang sawit termasuk barang hasil pertanian tertentu "
              "menurut PMK 64 Tahun 2022 [3].")
    llm = ScriptedLLM(answers=[[answer]])
    rag, persisted, _ = build(monkeypatch, fallback=True, sufficient=True, llm=llm, answer_relevance_tag=False,
                              retrieval=FakeRetrieval(two_part_result({"p1": True, "p2": False})))
    events = await run(rag, Q2)
    system, user = llm.stream_calls[0][0].content, llm.stream_calls[0][-1].content
    assert system == prompts.SYSTEM_PROMPT + prompts.GROUNDED_HYBRID_RULES + prompts.TAX_PRACTICAL_RULES
    assert f"Bagian pertanyaan (jawab semuanya):\n1. {PART_1}\n2. {PART_2}" in user
    assert f'Bagian tanpa bukti (jawab di bagian "{prompts.GENERAL_SECTION_HEADING}"):\n- {PART_2}' in user
    assert "- Apakah Anda sudah dikukuhkan sebagai PKP?" in user
    assert user.rstrip().endswith(prompts.HYBRID_FINAL_LINE)
    done = events[-1].data
    assert done["answer_mode"] == "hybrid" and len(llm.stream_calls) == 1
    assert modes(events) == []  # without a relevance line only `done` names the mode
    assert [citation["cited"] for citation in done["citations"]] == [True, False, False, False]
    # The general section is not checked against the evidence: its [3] goes, no "tidak ditemukan" warning.
    assert done["warnings"] == [] and "[3]" not in done["answer"] and "[1]" in done["answer"]
    assert done["unverified_references"] == ["PMK 64 Tahun 2022"]
    meta = persisted["meta"]
    assert meta["answer_mode"] == "hybrid" and meta["answer_mode_reason"] == "partial_evidence"
    assert meta["gaps"] == [PART_2] and meta["part_coverage"] == {"p1": True, "p2": False}
    assert meta["notice"] is None and persisted["answer_mode"] == "hybrid"


async def test_refusal_next_to_citations_is_hybrid_not_grounded(monkeypatch: pytest.MonkeyPatch) -> None:
    text = prompts.NO_EVIDENCE_ANSWER + " Namun, pemotong wajib membuat bukti potong [2]."
    rag, persisted, _ = build(monkeypatch, fallback=True, sufficient=True, llm=ScriptedLLM(answers=[[text]]))
    done = (await run(rag))[-1].data
    assert done["answer_mode"] == "hybrid" and persisted["meta"]["answer_mode_reason"] == "partial_evidence"
    # Without GENERAL_KNOWLEDGE_FALLBACK (or with ANSWER_HYBRID_MODE=false) it stays a grounded answer.
    for fallback, hybrid in ((False, True), (True, False)):
        rag, _, _ = build(monkeypatch, fallback=fallback, sufficient=True, llm=ScriptedLLM(answers=[[text]]),
                          answer_hybrid_mode=hybrid)
        assert (await run(rag))[-1].data["answer_mode"] == "grounded"


async def test_uncited_answer_in_the_general_section_is_a_general_answer_in_one_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = (f"{prompts.NO_EVIDENCE_ANSWER}\n\n{prompts.GENERAL_SECTION_HEADING}\n"
            "PPh Pasal 23 sebesar 2% dari jumlah bruto [1].")
    llm = ScriptedLLM(answers=[[text]])
    rag, persisted, _ = build(monkeypatch, fallback=True, sufficient=True, llm=llm, answer_relevance_tag=False)
    events = await run(rag, VENDOR_QUESTION)
    done = events[-1].data
    assert len(llm.stream_calls) == 1
    assert modes(events) == [{"mode": "general", "reason": "evidence_not_relevant"}]
    assert done["answer_mode"] == "general" and done["answer"].splitlines()[0] == LABEL_LINE
    assert prompts.NO_EVIDENCE_ANSWER not in done["answer"]  # the notice says it
    assert "[1]" not in done["answer"] and done["citations"] == [] and len(done["near_misses"]) == 3
    assert shown(events) == done["answer"]
    assert done["answer"].startswith(persisted["meta"]["notice"])


async def test_relevance_line_announces_hybrid_and_never_reaches_the_user(monkeypatch: pytest.MonkeyPatch) -> None:
    chunks = ["<relev", "ansi>bukti: 1 | celah: cangkang", " sawit</relevansi>", "\n", "Tidak dipungut PPN [1].\n\n",
              f"{prompts.GENERAL_SECTION_HEADING}\nBHPT memakai besaran tertentu."]
    llm = ScriptedLLM(answers=[chunks])
    rag, _, _ = build(monkeypatch, fallback=True, sufficient=True, llm=llm,
                      retrieval=FakeRetrieval(two_part_result({"p1": True, "p2": False})))
    events = await run(rag, Q2)
    names = [event.event for event in events]
    assert prompts.RELEVANCE_TAG_RULES in llm.stream_calls[0][0].content
    assert modes(events) == [{"mode": "hybrid", "reason": "partial_evidence"}]
    assert names.index("answer_mode") < names.index("token")  # announced before any text
    assert not any("relevansi" in text for text in tokens(events))
    done = events[-1].data
    assert done["answer_mode"] == "hybrid" and "relevansi" not in done["answer"]
    assert shown(events) == done["answer"] == (
        f"Tidak dipungut PPN [1].\n\n{prompts.GENERAL_SECTION_HEADING}\nBHPT memakai besaran tertentu."
    )


@pytest.mark.parametrize("line", ["<relevansi>bukti: - | celah: semua bagian</relevansi>\n\n",
                                  "<relevansi>bukti: 9 | celah: -</relevansi>\n"])  # 9: no such evidence
async def test_relevance_line_without_evidence_makes_the_same_stream_a_general_answer(
    monkeypatch: pytest.MonkeyPatch, line: str
) -> None:
    llm = ScriptedLLM(answers=[[line, f"{prompts.GENERAL_SECTION_HEADING}\n", "PPh 23 2% dari bruto [1]."]])
    rag, persisted, _ = build(monkeypatch, fallback=True, sufficient=True, llm=llm)
    events = await run(rag, VENDOR_QUESTION)
    done = events[-1].data
    assert len(llm.stream_calls) == 1  # no second call
    assert modes(events) == [{"mode": "general", "reason": "evidence_not_relevant"}]
    assert tokens(events)[0].startswith(LABEL_LINE)  # the notice comes before the text
    assert done["answer_mode"] == "general" and done["answer"].startswith(LABEL_LINE)
    assert done["citations"] == [] and len(done["near_misses"]) == 3 and "[1]" not in done["answer"]
    assert done["answer"] == shown(events).replace(" [1]", "")  # `done` carries the cleaned text
    assert persisted["meta"]["notice"] and persisted["answer_mode"] == "general"


async def test_announced_hybrid_that_cites_everything_ends_grounded(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM(answers=[["<relevansi>bukti: 1 | celah: tarif</relevansi>\n", "Tarif 2% [1]."]])
    rag, _, _ = build(monkeypatch, fallback=True, sufficient=True, llm=llm)
    events = await run(rag)
    assert modes(events) == [{"mode": "hybrid", "reason": "partial_evidence"}]
    assert events[-1].data["answer_mode"] == "grounded"  # `done` has the final word


async def test_no_supported_part_makes_one_general_call_with_anchors(monkeypatch: pytest.MonkeyPatch) -> None:
    # The gate passed, but for no part of the plan: no cited call first.
    llm = ScriptedLLM(answers=[["Jawaban umum."]])
    result = two_part_result({"p1": False, "p2": False})
    # retrieval found PMK 131/2018 in the index; PMK 64/2022 (planned for p2) is not indexed here
    result.trace["parts"] = [{"id": "p1", "planned": {"found": ["PMK:131:2018"]}}, {"id": "p2", "planned": {"found": []}}]
    rag, _, _ = build(monkeypatch, fallback=True, sufficient=True, llm=llm, retrieval=FakeRetrieval(result))
    events = await run(rag, Q2)
    assert len(llm.stream_calls) == 1 and modes(events) == [{"mode": "general", "reason": "insufficient_evidence"}]
    system, user = llm.stream_calls[0][0].content, llm.stream_calls[0][-1].content
    assert system == prompts.GENERAL_SYSTEM_PROMPT + prompts.TAX_PRACTICAL_RULES
    related = user.split("<related_regulations>\n", 1)[1].split("\n</related_regulations>", 1)[0].splitlines()
    # a planned regulation the index does not hold is never presented as an indexed one
    assert related[:2] == ["- PMK 131 Tahun 2018", "- UU 1 Tahun 2009, UU 1"]
    assert not any("PMK 64 Tahun 2022" in line for line in related)
    assert f"Bagian pertanyaan (jawab semuanya):\n1. {PART_1}" in user and "Bagian tanpa bukti" not in user


def test_answer_messages_mirror_the_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    analysis = analyze_query(Q2, domain="tax")
    kwargs = {"question": Q2, "analysis": analysis, "history": [], "summary": None, "today": TODAY}
    rag, _, _ = build(monkeypatch, fallback=True, sufficient=True, llm=ScriptedLLM(answers=[]))
    cited = rag.answer_messages(retrieval=two_part_result({"p1": True, "p2": False}), **kwargs)
    assert cited is not None and "<evidence>" in cited[-1].content
    general = rag.answer_messages(retrieval=two_part_result({"p1": False, "p2": False}, sufficient=False), **kwargs)
    assert general is not None and general[0].content.startswith(prompts.GENERAL_SYSTEM_PROMPT)
    rag, _, _ = build(monkeypatch, fallback=False, sufficient=False, llm=ScriptedLLM(answers=[]))
    assert rag.answer_messages(retrieval=retrieval_result(False), **kwargs) is None  # no LLM call at all
    # ANSWER_PRACTICAL_TEMPLATE=false: no template
    rag, _, _ = build(monkeypatch, fallback=False, sufficient=True, llm=ScriptedLLM(answers=[]),
                      answer_practical_template=False)
    assert rag.policy(analysis).practical is False and rag.policy(analysis).hybrid is False


async def test_general_answer_broken_mid_stream_is_retried_on_the_next_fallback_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    @dataclass
    class Flaky(ScriptedLLM):
        models: list[str | None] = field(default_factory=list)

        async def catalog(self) -> Catalog:
            return Catalog(default_model="openrouter:test/model-a", fallback_models=["openrouter:test/model-b"])

        async def stream_chat(self, messages, *, model=None, temperature=None, max_tokens=None):  # noqa: ANN001
            self.stream_calls.append(list(messages))
            self.models.append(model)
            if len(self.stream_calls) == 1:
                yield LlmStreamChunk(content="Sebagian ", model="test/model-a")
                raise LlmProviderError("Google Gemini stream ended before the answer was complete")
            yield LlmStreamChunk(content="Jawaban umum lengkap.", model="test/model-b")
            yield LlmStreamChunk(model="test/model-b", usage=LlmUsage(prompt_tokens=10, completion_tokens=5))

    llm = Flaky(answers=[])
    rag, persisted, failures = build(monkeypatch, fallback=True, sufficient=False, llm=llm)
    events = await run(rag)
    done = events[-1].data
    assert llm.models == ["openrouter:test/model-a", "openrouter:test/model-b"]
    assert [mode["mode"] for mode in modes(events)] == ["general", "general"]  # re-announced: discard the text
    assert done["answer_mode"] == "general" and done["model"] == "test/model-b" and failures == []
    assert done["answer"].startswith(LABEL_LINE) and done["answer"].endswith("Jawaban umum lengkap.")
    assert "Sebagian" not in done["answer"] and shown(events) == done["answer"]


# -- practical tax template -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "domain", "practical"),
    [
        (VENDOR_QUESTION, "tax", True),  # "ada pajaknya", Rp100 juta
        (Q2, "tax", True),  # "kena pajak"
        ("Kalau saya bayar sewa ruko 50 juta setahun, pajaknya bagaimana?", "tax", True),  # an amount
        ("Apa yang dimaksud dengan objek PPh Pasal 23?", "tax", False),
        (VENDOR_QUESTION, "finance", False),
    ],
)
def test_practical_tax_questions(question: str, domain: str, practical: bool) -> None:
    assert prompts.is_practical_tax_question(analyze_query(question, domain=domain, today=TODAY)) is practical


def test_practical_template_covers_the_consultant_sections() -> None:
    for heading in ("### Jawaban singkat", "### Pajak yang berlaku", "### Contoh perhitungan",
                    "### Syarat dan pengecualian", "### Kewajiban administrasi", "### Pertanyaan untuk memastikan"):
        assert heading in prompts.TAX_PRACTICAL_RULES
    text = " ".join(prompts.TAX_PRACTICAL_RULES.split())
    # adjacent taxes, the worked example with the user's amount, plain-text arithmetic
    assert "PPh Pasal 21 when the vendor is an individual" in text and "PPN charged by the vendor" in text
    assert "2% × Rp100.000.000 = Rp2.000.000" in text and "Rp98.000.000" in text
    assert "\\" not in prompts.TAX_PRACTICAL_RULES and "$" not in prompts.TAX_PRACTICAL_RULES  # no LaTeX


# -- query planner call -------------------------------------------------------------------------


@dataclass
class PlannerLLM(FakeLLM):
    delay: float = 0.0
    seen: list[dict[str, Any]] = field(default_factory=list)

    answered_by: str | None = None  # a fallback model that answered in the planner model's place

    async def complete_chat(self, messages, **kwargs: Any) -> LlmResponse:  # noqa: ANN001
        self.complete_calls.append(list(messages))
        self.seen.append(kwargs)
        await asyncio.sleep(self.delay)
        return LlmResponse(content='{"parts": []}', model=self.answered_by or kwargs["model"].split(":", 1)[1])


async def test_planner_call_uses_the_cheapest_model_json_only_and_a_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = PlannerLLM(models=["gemini-3.6-flash", "gemini-3.1-flash-lite", "claude-opus"])
    rag, _, _ = build(monkeypatch, fallback=False, sufficient=True, llm=llm, query_planner_timeout_seconds=0.2)
    timings: dict[str, float] = {}
    complete = rag.planner_complete_for("auto", timings)
    assert complete is not None
    messages = [ChatMessage(role="system", content="PLAN"), ChatMessage(role="user", content="q")]
    assert await complete(messages) == '{"parts": []}' and "planner_ms" in timings
    assert llm.seen[0] == {"model": "openrouter:gemini-3.1-flash-lite", "temperature": 0.0,
                           "max_tokens": rag_service.PLANNER_MAX_TOKENS}
    assert llm.complete_calls[0][0].content == f"PLAN\n\n{prompts.PLANNER_JSON_ONLY}"
    llm.delay = 1.0
    with pytest.raises(TimeoutError):  # the planner then keeps its heuristic plan
        await complete(messages)
    # A planner that failed is paused: no call at all, and the chat rewrites follow-ups itself meanwhile.
    calls = len(llm.complete_calls)
    assert rag.planner_paused() and rag.planner_complete_for("auto") is None
    with pytest.raises(LlmError):
        await rag.complete_plan(messages)
    assert len(llm.complete_calls) == calls
    rag._planner_paused_until = 0.0  # the cool-down is over
    llm.delay = 0.0
    assert await complete(messages) == '{"parts": []}' and not rag.planner_paused()
    # a dated name of the planner model itself (no other configured model) is no fallback
    llm.answered_by = "gemini-3.1-flash-lite-001"
    assert await complete(messages) == '{"parts": []}' and not rag.planner_paused()
    # the router answered from a fallback (answer) model: its answer is used, and the planner pauses
    llm.answered_by = "gemini-3.6-flash"
    assert await complete(messages) == '{"parts": []}' and rag.planner_paused()
    llm.answered_by = None
    # QUERY_PLANNER_MODEL wins over the cheapest model
    llm.delay = 0.0
    rag, _, _ = build(monkeypatch, fallback=False, sufficient=True, llm=llm, query_planner_model="claude-opus")
    await rag.complete_plan(messages)
    assert llm.seen[-1]["model"] == "openrouter:claude-opus"
    # no planner call without an LLM, or in the modes that plan heuristically
    assert rag.planner_complete_for("heuristic") is None and rag.planner_complete_for("off") is None
    llm.configured = False
    assert rag.planner_complete_for("always") is None


def test_cheapest_model() -> None:
    options = [ModelOption(f"gemini:{name}", name, "gemini", "Gemini")
               for name in ("gemini-3.6-pro", "gemini-3.6-flash", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite")]
    assert rag_service.cheapest_model(options, {}) == "gemini:gemini-3.1-flash-lite"  # catalog order in a tier
    pricing = {"gemini-3.5-flash-lite": {"input": 0.05, "output": 0.2}, "gemini-3.1-flash-lite": {"input": 0.1, "output": 0.4}}
    assert rag_service.cheapest_model(options, pricing) == "gemini:gemini-3.5-flash-lite"
    assert rag_service.cheapest_model(options[:1], {}) == "gemini:gemini-3.6-pro"
    assert rag_service.cheapest_model([], {}) is None
    # "mini" is a word of the name, not the "mini" in "gemini": Pro is never taken for a small model
    assert rag_service.cheapest_model(options[:2], {}) == "gemini:gemini-3.6-flash"
    pro_first = [options[0], ModelOption("anthropic:claude-haiku-4-5", "claude-haiku-4-5", "anthropic", "Anthropic")]
    assert rag_service.cheapest_model(pro_first, {}) == "anthropic:claude-haiku-4-5"
    gpt = [ModelOption("openai:gpt-5", "gpt-5", "openai", "OpenAI"), ModelOption("openai:gpt-5-mini", "gpt-5-mini", "openai", "OpenAI")]
    assert rag_service.cheapest_model(gpt, {"gpt-5": {"input": 1.0, "output": 8.0}}) == "openai:gpt-5-mini"
    assert rag_service.quota_free_mode("auto") == "heuristic" == rag_service.quota_free_mode("always")
    assert rag_service.quota_free_mode("off") == "off"


async def test_planner_is_passed_to_retrieval_and_replaces_the_rewrite_call(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [Row("user", "Apa kewajiban bank umum terkait laporan TI?"), Row("assistant", "Bank wajib melapor [1].")]
    llm = FakeLLM(answer_chunks=["Denda [1]."])
    retrieval = FakeRetrieval(retrieval_result(True))
    rag, _, _ = build(monkeypatch, fallback=False, sufficient=True, llm=llm, retrieval=retrieval,
                      history_rows=rows, conversation_domain="finance")
    await run(rag, "bagaimana dengan sanksinya?", domain=None, conversation_id=uuid.uuid4())
    call = retrieval.calls[0]
    assert call["planner_mode"] == "auto" and call["planner_complete"] is not None
    # One LLM call plans and rewrites: no separate rewrite call; the deterministic rewrite routes meanwhile.
    assert llm.complete_calls == []
    assert call["rewritten_question"].startswith("bagaimana dengan sanksinya? (konteks:")
    # Heuristic planning: no planner call, so the rewrite call runs as before.
    retrieval.calls.clear()
    rag, _, _ = build(monkeypatch, fallback=False, sufficient=True, llm=llm, retrieval=retrieval,
                      history_rows=rows, conversation_domain="finance", query_planner_mode="heuristic")
    await run(rag, "bagaimana dengan sanksinya?", domain=None, conversation_id=uuid.uuid4())
    call = retrieval.calls[0]
    assert call["planner_mode"] == "heuristic" and call["planner_complete"] is None
    assert len(llm.complete_calls) == 1 and call["rewritten_question"] == "pertanyaan mandiri"
