"""HTTP API tests through ``httpx.AsyncClient(ASGITransport(app))`` on the test database."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from backend.auth import service as auth_service
from backend.config.settings import get_settings
from backend.core.app import create_app
from backend.core.container import build_container
from backend.tests import samples
from backend.tests.conftest import drain_background, make_settings
from backend.tests.helpers import build_processor, ingest

pytestmark = pytest.mark.integration

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "AdminPass123"
USER_EMAIL = "analyst@example.com"
USER_PASSWORD = "AnalystPass123"


class Api:
    def __init__(self, app: Any, container: Any, started_jobs: list) -> None:
        self.app = app
        self.container = container
        self.started_jobs = started_jobs

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")

    async def login(self, client: httpx.AsyncClient, email: str = ADMIN_EMAIL, password: str = ADMIN_PASSWORD) -> None:
        response = await client.post("/api/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200, response.text


async def _build_api(tmp_path, database, fake_llm, *, override_settings: bool = True,  # noqa: ANN001
                     **overrides: Any) -> AsyncIterator[Api]:
    settings = make_settings(tmp_path, auth_enabled=True, bootstrap_admin_email=ADMIN_EMAIL,
                             bootstrap_admin_password=ADMIN_PASSWORD, **overrides)
    container = build_container(settings, database=database, llm=fake_llm)
    started: list = []
    container.ingestion.start_in_background = started.append  # never run background ingestion in tests
    app = create_app(settings, container=container)
    if override_settings:
        app.dependency_overrides[get_settings] = lambda: settings
    async with app.router.lifespan_context(app):  # runs startup: sources, bootstrap admin, vector index
        async with database.session() as session:
            await auth_service.create_user(session, email=USER_EMAIL, password=USER_PASSWORD, role="user")
            await session.commit()
        yield Api(app, container, started)
        await drain_background(container.rag)


@pytest.fixture
async def api(tmp_path, database, fake_llm) -> AsyncIterator[Api]:  # noqa: ANN001
    async for value in _build_api(tmp_path, database, fake_llm):
        yield value


@pytest.fixture
async def admin(api: Api) -> AsyncIterator[httpx.AsyncClient]:
    async with api.client() as client:
        await api.login(client)
        yield client


@pytest.fixture
async def analyst(api: Api) -> AsyncIterator[httpx.AsyncClient]:
    async with api.client() as client:
        await api.login(client, USER_EMAIL, USER_PASSWORD)
        yield client


@pytest.fixture
async def corpus(api: Api) -> dict:
    return await ingest_corpus(api)


async def ingest_corpus(api: Api) -> dict:
    """The OJK, SIKePO and DJP sample documents, indexed; their document ids by key."""
    settings, database = api.container.settings, api.container.database
    from backend.ingestion import repository

    async with database.session() as session:
        sources = await repository.sync_sources(session, settings)
    processor = build_processor(settings, database)
    ids = {}
    for key, source, content, number, title, filename in (
        ("ojk", "ojk_regulasi", samples.pojk_html(), "POJK 30 Tahun 2026",
         "Penerapan Manajemen Risiko Teknologi Informasi bagi Bank Umum", "regulation.html"),
        ("sikepo", "sikepo", samples.POJK_TEXT.encode(), "POJK 30 Tahun 2026",
         "Penerapan Manajemen Risiko Teknologi Informasi bagi Bank Umum", "pojk.txt"),
        ("tax", "djp_peraturan", samples.PMK_TEXT.encode(), "PMK 77 Tahun 2026", "PPN atas Jasa Digital", "pmk.txt"),
    ):
        document_id, outcome, _ = await ingest(
            settings, database, sources, source_key=source, external_id=f"ext-{key}", title=title,
            content=content, filename=filename, kind_hint="html" if filename.endswith(".html") else None,
            processor=processor, document_number=number, status="active",
        )
        assert outcome.outcome == "new_version"
        ids[key] = str(document_id)
    return ids


def error_code(response: httpx.Response) -> str:
    return response.json()["error"]["code"]


# -- public endpoints -----------------------------------------------------------------------


async def test_config_and_health(api: Api) -> None:
    async with api.client() as client:
        config = await client.get("/api/config")
        assert config.status_code == 200
        data = config.json()
        assert data["auth_enabled"] is True and data["environment"] == "test"
        assert [d["key"] for d in data["domains"]] == ["finance", "tax"]
        assert data["models"] == ["openrouter:test/model-a", "openrouter:test/model-b"]
        assert data["default_model"] == "openrouter:test/model-a"
        assert data["model_options"][1] == {
            "id": "openrouter:test/model-b", "model": "test/model-b", "provider": "openrouter",
            "provider_label": "OpenRouter",
        }
        assert data["llm_configured"] is True and data["embedding_model"] == "hashing:feature-hashing-v1:256"
        assert data["general_knowledge_fallback"] is False
        assert data["reranker"] and data["ocr_available"] is False
        assert "txt" in data["allowed_upload_extensions"]

        health = await client.get("/health")
        assert health.status_code == 200 and health.json()["status"] == "ok"
        assert health.headers["x-content-type-options"] == "nosniff" and "x-request-id" in health.headers
        ready = await client.get("/api/health/ready")
        assert ready.json() == {"status": "ready", "database": "ok"}


# -- auth -------------------------------------------------------------------------------------


async def test_login_cookie_me_logout(api: Api) -> None:
    async with api.client() as client:
        anonymous = await client.get("/api/auth/me")
        assert anonymous.status_code == 401 and error_code(anonymous) == "not_authenticated"

        wrong = await client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": "nope"})
        assert wrong.status_code == 401 and error_code(wrong) == "invalid_credentials"
        unknown = await client.post("/api/auth/login", json={"email": "ghost@example.com", "password": "x"})
        assert unknown.status_code == 401 and error_code(unknown) == "invalid_credentials"
        invalid = await client.post("/api/auth/login", json={"email": "not-an-email", "password": "x"})
        assert invalid.status_code == 422 and error_code(invalid) == "validation_error"

        login = await client.post("/api/auth/login", json={"email": ADMIN_EMAIL.upper(), "password": ADMIN_PASSWORD})
        assert login.status_code == 200 and login.json()["role"] == "admin"
        cookie = login.headers["set-cookie"]
        assert cookie.startswith("rf_session=") and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
        token = client.cookies.get("rf_session")

        me = await client.get("/api/auth/me")
        assert me.status_code == 200 and me.json()["email"] == ADMIN_EMAIL

        logout = await client.post("/api/auth/logout")
        assert logout.status_code == 204
        assert (await client.get("/api/auth/me")).status_code == 401

    async with api.client() as bearer:
        response = await bearer.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        tampered = await bearer.get("/api/auth/me", headers={"Authorization": f"Bearer {token[:-2]}xx"})
        assert tampered.status_code == 401 and error_code(tampered) == "session_expired"


async def test_protected_routes_require_login(api: Api) -> None:
    async with api.client() as client:
        for method, path in (("GET", "/api/resources"), ("GET", "/api/search?q=bank"),
                             ("GET", "/api/conversations"), ("POST", "/api/ingestion/update"),
                             ("GET", "/api/admin/stats")):
            response = await client.request(method, path, json={} if method == "POST" else None)
            assert response.status_code == 401, path


async def test_admin_only_routes(api: Api, admin: httpx.AsyncClient, analyst: httpx.AsyncClient) -> None:
    denied = await analyst.post("/api/ingestion/update", json={})
    assert denied.status_code == 403 and error_code(denied) == "forbidden"
    assert (await analyst.get("/api/ingestion/jobs")).status_code == 403
    assert (await analyst.get("/api/admin/logs")).status_code == 403
    assert api.started_jobs == []

    accepted = await admin.post("/api/ingestion/update", json={"sources": ["sikepo"]})
    assert accepted.status_code == 202, accepted.text
    job = accepted.json()
    assert job["job_type"] == "update" and job["status"] == "pending" and job["params"] == {"sources": ["sikepo"]}
    assert [str(job_id) for job_id in api.started_jobs] == [job["id"]]
    conflict = await admin.post("/api/ingestion/update", json={})
    assert conflict.status_code == 409 and error_code(conflict) == "conflict"
    jobs = await admin.get("/api/ingestion/jobs")
    assert [j["id"] for j in jobs.json()] == [job["id"]]
    status = await admin.get(f"/api/ingestion/status/{job['id']}")
    assert status.status_code == 200 and status.json()["errors"] == []
    cancel = await admin.post(f"/api/ingestion/jobs/{job['id']}/cancel")
    assert cancel.json()["cancel_requested"] is True


@pytest.mark.xfail(
    strict=True,
    reason="BUG auth/dependencies.py:31 - get_current_user reads Depends(get_settings) (global env "
    "settings) instead of the app/container settings passed to create_app(settings, container=...); "
    "a session signed with the container's SECRET_KEY is verified with the environment's key, "
    "so authenticated requests of such an app return 401 whenever the environment's SECRET_KEY / AUTH_ENABLED differ (e.g. tests, scripts, multi-app setups).",
)
async def test_create_app_with_explicit_settings_authenticates(tmp_path, database, fake_llm,  # noqa: ANN001
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    # The process environment (e.g. a production .env) differs from the settings given to create_app.
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("SECRET_KEY", "environment-secret-" + "e" * 32)
    get_settings.cache_clear()
    try:
        async for api in _build_api(tmp_path, database, fake_llm, override_settings=False):
            async with api.client() as client:
                await api.login(client)
                assert (await client.get("/api/auth/me")).status_code == 200
    finally:
        get_settings.cache_clear()


# -- resources & search -----------------------------------------------------------------------


async def test_resources_pagination_filters_and_detail(admin: httpx.AsyncClient, corpus: dict) -> None:
    page1 = await admin.get("/api/resources", params={"page_size": 2, "sort": "title"})
    assert page1.status_code == 200
    body = page1.json()
    assert body["total"] == 3 and len(body["items"]) == 2 and body["page"] == 1
    page2 = (await admin.get("/api/resources", params={"page_size": 2, "page": 2, "sort": "title"})).json()
    assert len(page2["items"]) == 1
    all_ids = {item["id"] for item in body["items"] + page2["items"]}
    assert all_ids == set(corpus.values())

    tax = (await admin.get("/api/resources", params={"domain": "tax"})).json()
    assert tax["total"] == 1 and tax["items"][0]["regulation_key"] == "PMK:77:2026"
    assert tax["items"][0]["status_label"] == "Berlaku"
    by_source = (await admin.get("/api/resources", params=[("source", "sikepo"), ("source", "djp_peraturan")])).json()
    assert by_source["total"] == 2
    by_text = (await admin.get("/api/resources", params={"q": "PMK 77"})).json()
    assert [item["id"] for item in by_text["items"]] == [corpus["tax"]]
    by_type = (await admin.get("/api/resources", params={"document_type": "POJK", "year_from": 2026})).json()
    assert by_type["total"] == 2
    assert (await admin.get("/api/resources", params={"page_size": 500})).status_code == 422
    assert (await admin.get("/api/resources", params={"year_from": 1800})).status_code == 422

    facets = (await admin.get("/api/resources/facets")).json()
    assert {f["value"]: f["count"] for f in facets["domains"]} == {"finance": 2, "tax": 1}

    detail = await admin.get(f"/api/resources/{corpus['ojk']}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["versions"][0]["is_latest"] is True and detail_body["chunk_count"] > 0
    assert any(rel["relation_type"] == "revokes" for rel in detail_body["relations"])
    chunks = (await admin.get(f"/api/resources/{corpus['ojk']}/chunks", params={"page_size": 2})).json()
    assert chunks["total"] == detail_body["chunk_count"] and len(chunks["items"]) == 2
    missing = await admin.get(f"/api/resources/{uuid.uuid4()}")
    assert missing.status_code == 404

    stored = await admin.get(f"/api/resources/{corpus['tax']}/file")
    assert stored.status_code == 200 and b"PAJAK PERTAMBAHAN NILAI" in stored.content
    assert stored.headers["content-type"].startswith("text/plain")
    assert stored.headers["content-disposition"].startswith("inline")
    # Stored third-party HTML never renders on the API origin (it could script the session).
    html = await admin.get(f"/api/resources/{corpus['ojk']}/file")
    assert html.status_code == 200 and html.headers["content-disposition"].startswith("attachment")
    assert html.headers["content-security-policy"].startswith("sandbox")
    sources = (await admin.get("/api/sources")).json()
    assert {s["key"]: s["indexed_count"] for s in sources}["djp_peraturan"] == 1


async def test_search_groups_sources_and_respects_domain(admin: httpx.AsyncClient, corpus: dict) -> None:
    response = await admin.get("/api/search", params={
        "q": "kewajiban laporan penggunaan teknologi informasi bank", "domain": "finance"})
    assert response.status_code == 200
    data = response.json()
    assert data["results"] and data["total_candidates"] > 0
    keys = [r["document_number"] for r in data["results"]]
    assert keys.count("POJK 30 Tahun 2026") == 1  # the OJK and SIKePO copies are shown once
    assert all(r["source"] in {"ojk_regulasi", "sikepo"} for r in data["results"])
    assert 1 <= len(data["results"][0]["hits"]) <= 3
    assert data["analysis"]["domain"] == "finance"

    tax = (await admin.get("/api/search", params={"q": "kewajiban laporan teknologi informasi bank",
                                                  "domain": "tax"})).json()
    assert all(r["document_id"] == corpus["tax"] for r in tax["results"])

    # without a domain the query's words choose it (the response names it)
    auto = (await admin.get("/api/search", params={"q": "PPN atas jasa digital"})).json()
    assert auto["domain"] == "tax" and auto["results"]
    assert all(r["document_id"] == corpus["tax"] for r in auto["results"])

    assert (await admin.get("/api/search", params={"q": "x", "domain": "crypto"})).status_code == 422
    assert (await admin.get("/api/search", params={"q": ""})).status_code == 422


async def test_debug_retrieve_routes_like_the_chat(api: Api, admin: httpx.AsyncClient, corpus: dict) -> None:
    query = "Apa isi Pasal 1 PMK 77 Tahun 2026 tentang PPN?"
    routed = await admin.post("/api/admin/debug/retrieve", json={"query": query, "include_prompt": True})
    assert routed.status_code == 200, routed.text
    data = routed.json()
    assert data["is_sufficient"] is True and data["trace"]["filters"]["domain"] == "tax"
    assert data["trace"]["domain"]["used"] == "tax" and data["trace"]["domain"]["reason"] == "hints"
    assert data["trace"]["plan"]["source"] == "heuristic"  # without use_planner the LLM planner is never called
    assert api.container.llm.complete_calls == []
    # the prompt the chat would send first for this retrieval
    assert data["prompt"].startswith("[system]\n") and "<evidence>" in data["prompt"] and query in data["prompt"]
    planned = await admin.post("/api/admin/debug/retrieve", json={"query": query, "use_planner": True})
    assert planned.status_code == 200 and planned.json()["trace"]["plan"]["source"] in {"heuristic", "llm"}
    kept = (await admin.post("/api/admin/debug/retrieve", json={"query": "kewajiban laporan teknologi informasi bank",
                                                                "domain": "finance"})).json()["trace"]["domain"]
    assert (kept["requested"], kept["used"], kept["reason"]) == ("finance", "finance", "requested")
    bad = await admin.post("/api/admin/debug/retrieve", json={"query": "x", "domain": "crypto"})
    assert bad.status_code == 422 and error_code(bad) == "invalid_domain"


# -- conversations, chat & feedback ------------------------------------------------------------


async def test_conversation_crud(admin: httpx.AsyncClient, analyst: httpx.AsyncClient) -> None:
    created = await admin.post("/api/conversations", json={"title": "Riset PPN", "domain": "tax"})
    assert created.status_code == 201
    conversation = created.json()
    assert conversation["message_count"] == 0 and conversation["domain"] == "tax"
    cid = conversation["id"]

    assert [c["id"] for c in (await admin.get("/api/conversations")).json()] == [cid]
    assert (await analyst.get("/api/conversations")).json() == []  # scoped to the owner
    assert (await analyst.get(f"/api/conversations/{cid}")).status_code == 404

    patched = await admin.patch(f"/api/conversations/{cid}", json={"title": "  Riset PPN digital  ",
                                                                     "domain": "finance"})
    assert patched.status_code == 200 and patched.json()["title"] == "Riset PPN digital"
    assert patched.json()["domain"] == "finance"
    bad = await admin.patch(f"/api/conversations/{cid}", json={"domain": "crypto"})
    assert bad.status_code == 422 and error_code(bad) == "invalid_domain"
    assert (await admin.post("/api/conversations", json={"domain": "crypto"})).status_code == 422

    detail = (await admin.get(f"/api/conversations/{cid}")).json()
    assert detail["messages"] == [] and detail["title"] == "Riset PPN digital"

    assert (await analyst.delete(f"/api/conversations/{cid}")).status_code == 404
    assert (await admin.delete(f"/api/conversations/{cid}")).status_code == 204
    assert (await admin.get(f"/api/conversations/{cid}")).status_code == 404


async def test_chat_stream_chat_and_feedback(api: Api, admin: httpx.AsyncClient, analyst: httpx.AsyncClient,
                                             corpus: dict) -> None:
    question = "Kapan bank wajib menyampaikan laporan penggunaan teknologi informasi kepada OJK?"
    async with admin.stream("POST", "/api/chat/stream", json={"message": question, "domain": "finance"}) as stream:
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        body = "".join([chunk async for chunk in stream.aiter_text()])
    events = [line.removeprefix("event: ") for line in body.splitlines() if line.startswith("event: ")]
    assert events[0] == "conversation" and events[-1] == "done"
    assert {"status", "domain", "analysis", "sources", "token"} <= set(events)
    assert '"requested": "finance", "used": "finance", "reason": "requested"' in body

    # no domain: the question's words ("OJK") choose finance
    answer = await admin.post("/api/chat", json={"message": question})
    assert answer.status_code == 200, answer.text
    data = answer.json()
    assert data["is_sufficient"] is True and data["citations"] and "[1]" in data["answer"]
    assert data["answer_mode"] == "grounded" and data["domain"] == "finance"
    await drain_background(api.container.rag)

    message_id = data["message_id"]
    feedback = await admin.post(f"/api/messages/{message_id}/feedback", json={"rating": 1, "comment": "Tepat"})
    assert feedback.status_code == 200
    assert feedback.json()["feedback_rating"] == 1 and feedback.json()["feedback_comment"] == "Tepat"
    assert (await admin.post(f"/api/messages/{message_id}/feedback", json={"rating": 5})).status_code == 422
    assert (await analyst.post(f"/api/messages/{message_id}/feedback", json={"rating": -1})).status_code == 404

    conversation = (await admin.get(f"/api/conversations/{data['conversation_id']}")).json()
    user_message = next(m for m in conversation["messages"] if m["role"] == "user")
    assert (await admin.post(f"/api/messages/{user_message['id']}/feedback", json={"rating": 1})).status_code == 404

    assert (await admin.post("/api/chat", json={"message": "", "domain": "finance"})).status_code == 422
    unknown_model = await admin.post("/api/chat", json={"message": "x", "domain": "finance", "model": "evil/m"})
    assert unknown_model.status_code == 400 and error_code(unknown_model) == "model_not_allowed"
    assert (await admin.post("/api/chat", json={"message": "x", "domain": "crypto"})).status_code == 422

    logs = (await admin.get("/api/admin/logs")).json()
    assert logs["total"] == 2 and logs["items"][0]["status"] == "success"


async def test_hybrid_answer_through_the_api(tmp_path, database, fake_llm) -> None:  # noqa: ANN001
    # GENERAL_KNOWLEDGE_FALLBACK with the default ANSWER_HYBRID_MODE / ANSWER_RELEVANCE_TAG.
    fake_llm.answer_chunks = [
        "<relevansi>bukti: 1 | celah: sanksi</relevansi>\n",
        "Bank wajib menyampaikan laporan [1].\n\n### Pengetahuan umum (belum diverifikasi)\nSanksi administratif.",
    ]
    async for api in _build_api(tmp_path, database, fake_llm, general_knowledge_fallback=True):
        async with api.client() as admin:
            await api.login(admin)
            await ingest_corpus(api)
            question = "Kapan bank wajib menyampaikan laporan penggunaan teknologi informasi kepada OJK?"
            answer = await admin.post("/api/chat", json={"message": question, "domain": "finance"})
            assert answer.status_code == 200, answer.text
            data = answer.json()
            assert data["answer_mode"] == "hybrid" and "relevansi" not in data["answer"]
            assert data["answer"].startswith("Bank wajib menyampaikan laporan [1].") and data["citations"][0]["cited"]
            assert data["warnings"] == []
            await drain_background(api.container.rag)
            conversation = (await admin.get(f"/api/conversations/{data['conversation_id']}")).json()
            meta = conversation["messages"][-1]["meta"]
            assert meta["answer_mode"] == "hybrid" and meta["answer_mode_reason"] == "partial_evidence"
            logs = (await admin.get("/api/admin/logs")).json()
            assert logs["items"][0]["status"] == "hybrid"


# -- upload -----------------------------------------------------------------------------------


async def test_upload_validation_and_job_creation(api: Api, admin: httpx.AsyncClient,
                                                  analyst: httpx.AsyncClient) -> None:
    def form(**extra: str) -> dict:
        return {"domain": "tax", **extra}

    exe = await admin.post("/api/documents/upload", data=form(),
                           files={"file": ("setup.exe", b"MZ\x90\x00payload", "application/octet-stream")})
    assert exe.status_code == 422 and error_code(exe) in {"unsafe_file", "unsupported_extension"}
    script = await admin.post("/api/documents/upload", data=form(),
                              files={"file": ("run.sh", b"echo hello", "text/x-sh")})
    assert script.status_code == 422 and error_code(script) == "unsupported_extension"

    disguised = await admin.post("/api/documents/upload", data=form(),
                                 files={"file": ("setup.pdf", b"MZ\x90\x00payload", "application/pdf")})
    assert disguised.status_code == 422 and error_code(disguised) == "unsafe_file"

    mismatch = await admin.post("/api/documents/upload", data=form(),
                                files={"file": ("regulation.pdf", b"plain text, not a PDF", "application/pdf")})
    assert mismatch.status_code == 422 and error_code(mismatch) == "content_mismatch"

    bad_domain = await admin.post("/api/documents/upload", data={"domain": "crypto"},
                                  files={"file": ("a.txt", b"Pasal 1", "text/plain")})
    assert bad_domain.status_code == 422 and error_code(bad_domain) == "invalid_domain"
    bad_url = await admin.post("/api/documents/upload", data=form(official_url="javascript:alert(1)"),
                               files={"file": ("a.txt", b"Pasal 1", "text/plain")})
    assert bad_url.status_code == 422 and error_code(bad_url) == "invalid_url"

    forbidden = await analyst.post("/api/documents/upload", data=form(),
                                   files={"file": ("a.txt", b"Pasal 1", "text/plain")})
    assert forbidden.status_code == 403
    assert api.started_jobs == []

    accepted = await admin.post(
        "/api/documents/upload",
        data=form(document_number="77 Tahun 2026", document_type="Peraturan Menteri Keuangan",
                  status="active", is_official_copy="true"),
        files={"file": ("../../etc/PMK 77 (2026).txt", samples.PMK_TEXT.encode(), "text/plain")},
    )
    assert accepted.status_code == 202, accepted.text
    body = accepted.json()
    assert body["duplicate"] is False and body["job_id"]
    assert [str(job_id) for job_id in api.started_jobs] == [body["job_id"]]

    detail = (await admin.get(f"/api/resources/{body['document_id']}")).json()
    assert detail["source"] == "upload_tax" and detail["domain"] == "tax"
    assert detail["regulation_key"] == "PMK:77:2026" and detail["document_type"] == "PMK"
    assert detail["status"] == "active" and detail["status_basis"] == "Ditetapkan oleh pengunggah (administrator)"
    assert detail["tags"]["uploaded_by"] == ADMIN_EMAIL
    assert detail["crawl_status"] == "pending"
    upload_meta = detail["source_metadata"]["upload"]
    assert upload_meta["kind"] == "txt" and "/" not in upload_meta["filename"]
    assert detail["source_metadata"]["authority"] == 0.85
    # Other users see neither the uploader's email nor the raw metadata (storage paths).
    seen = (await analyst.get(f"/api/resources/{body['document_id']}")).json()
    assert seen["source_metadata"] == {} and "uploaded_by" not in seen["tags"]
    assert seen["tags"]["official_copy"] is True
    listed = (await analyst.get("/api/resources", params={"source": "upload_tax"})).json()
    assert ADMIN_EMAIL not in str(listed)

    duplicate = await admin.post("/api/documents/upload", data=form(),
                                 files={"file": ("copy.txt", samples.PMK_TEXT.encode(), "text/plain")})
    assert duplicate.status_code == 202
    assert duplicate.json() == {**duplicate.json(), "duplicate": True, "job_id": None,
                                "document_id": body["document_id"]}



async def _upload_and_run_job(api: Api, admin: httpx.AsyncClient) -> tuple[dict, dict]:
    accepted = await admin.post("/api/documents/upload", data={"domain": "tax"},
                                files={"file": ("pmk.txt", samples.PMK_TEXT.encode(), "text/plain")})
    assert accepted.status_code == 202, accepted.text
    body = accepted.json()
    # run the queued upload job in-process: it processes the stored file without any network access
    await api.container.ingestion.run_job(uuid.UUID(body["job_id"]))
    job = (await admin.get(f"/api/ingestion/status/{body['job_id']}")).json()
    return body, job


async def test_upload_job_processes_the_stored_file(api: Api, admin: httpx.AsyncClient) -> None:
    api.container.settings.ingestion_concurrency = 1  # concurrency > 1: see the test below
    body, job = await _upload_and_run_job(api, admin)
    assert job["status"] == "completed", job
    assert job["progress"]["new_versions"] == 1 and job["progress"]["chunks_created"] > 0
    processed = (await admin.get(f"/api/resources/{body['document_id']}")).json()
    assert processed["crawl_status"] == "completed" and processed["chunk_count"] > 0
    assert processed["effective_date"] == "2026-01-06" and processed["regulation_key"] == "PMK:77:2026"


async def test_upload_job_with_default_concurrency_completes(api: Api, admin: httpx.AsyncClient) -> None:
    # Regression: with more workers than queued documents, a worker that found the queue
    # non-empty before its awaits must not raise asyncio.QueueEmpty (the job ended 'failed').
    assert api.container.settings.ingestion_concurrency == 3
    body, job = await _upload_and_run_job(api, admin)
    assert job["status"] == "completed", job


async def test_upload_size_limit(tmp_path, database, fake_llm) -> None:  # noqa: ANN001
    async for api in _build_api(tmp_path, database, fake_llm):
        api.container.settings.max_upload_mb = 1
        async with api.client() as client:
            await api.login(client)
            response = await client.post("/api/documents/upload", data={"domain": "finance"},
                                         files={"file": ("big.txt", b"a" * (1024 * 1024 + 10), "text/plain")})
            assert response.status_code == 422 and error_code(response) == "file_too_large"
