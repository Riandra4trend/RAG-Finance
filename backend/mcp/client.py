import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from urllib.parse import quote_plus

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from backend.config.settings import Settings, get_settings
from backend.mcp.exceptions import (
    MrscraperAuthenticationError,
    MrscraperMcpError,
    MrscraperToolError,
)
from backend.mcp.html_cleaner import extract_text_from_html, make_excerpt, normalize_text
from backend.mcp.search_parser import parse_duckduckgo_results
from backend.mcp.models import RetrievalDocument, RetrievedPage, SearchResult
from backend.utils.retry import retry_async

logger = logging.getLogger(__name__)


class MrscraperMcpClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    async def list_tools(self) -> list[str]:
        async with self._session() as session:
            tools_response = await session.list_tools()
            return [tool.name for tool in tools_response.tools]

    async def search(
        self,
        query: str,
        *,
        limit: int = 5,
        geo_code: str = "US",
    ) -> list[SearchResult]:
        normalized_query = query.strip()
        if not normalized_query:
            return []

        search_url = self._build_google_search_url(normalized_query, geo_code=geo_code)
        logger.info(
            "mrscraper_search_started",
            extra={"query": normalized_query, "limit": limit, "geo_code": geo_code},
        )

        payload = await self._call_tool_with_retry(
            "google_serp_sync",
            {
                "url": search_url,
                "raw": False,
                "timeout": int(self.settings.retrieval_timeout_seconds),
            },
        )

        results = self._parse_search_results(payload, limit=limit)
        if not results:
            logger.warning(
                "mrscraper_google_serp_empty",
                extra={"query": normalized_query, "fallback": "duckduckgo_html"},
            )
            results = await self._search_duckduckgo_html(
                normalized_query,
                limit=limit,
                geo_code=geo_code,
            )

        logger.info(
            "mrscraper_search_completed",
            extra={
                "query": normalized_query,
                "result_count": len(results),
                "urls": [str(result.url) for result in results],
            },
        )
        return results

    async def _search_duckduckgo_html(
        self,
        query: str,
        *,
        limit: int,
        geo_code: str,
    ) -> list[SearchResult]:
        search_url = self._build_duckduckgo_search_url(query)
        payload = await self._call_tool_with_retry(
            "fetch_html",
            {
                "url": search_url,
                "timeout": int(self.settings.retrieval_timeout_seconds),
                "geo_code": geo_code,
                "block_resources": True,
            },
        )
        raw_html = self._extract_html(payload)
        candidates = parse_duckduckgo_results(raw_html)

        results: list[SearchResult] = []
        for candidate in candidates:
            url = candidate.get("url")
            title = candidate.get("title")
            if not url or not title:
                continue

            try:
                results.append(
                    SearchResult(
                        title=title,
                        url=url,
                        snippet=candidate.get("snippet"),
                        rank=len(results) + 1,
                    )
                )
            except ValueError:
                continue

            if len(results) >= limit:
                break

        return results

    async def fetch_page(
        self,
        url: str,
        *,
        timeout_seconds: float | None = None,
        geo_code: str = "US",
        block_resources: bool = True,
    ) -> RetrievedPage:
        logger.info("mrscraper_fetch_started", extra={"url": url, "geo_code": geo_code})

        payload = await self._call_tool_with_retry(
            "fetch_html",
            {
                "url": url,
                "timeout": int(timeout_seconds or self.settings.retrieval_timeout_seconds),
                "geo_code": geo_code,
                "block_resources": block_resources,
            },
        )

        raw_html = self._extract_html(payload)
        text, title = extract_text_from_html(raw_html)
        if not text:
            text = normalize_text(raw_html)

        page = RetrievedPage(
            url=url,
            title=title,
            status_code=self._extract_status_code(payload),
            raw_html=raw_html,
            text=text,
            excerpt=make_excerpt(text),
        )
        logger.info(
            "mrscraper_fetch_completed",
            extra={
                "url": url,
                "status_code": page.status_code,
                "content_chars": len(page.text),
            },
        )
        return page

    async def retrieve(
        self,
        query: str,
        *,
        limit: int = 5,
        geo_code: str = "US",
    ) -> list[RetrievalDocument]:
        search_results = await self.search(query, limit=limit, geo_code=geo_code)
        documents: list[RetrievalDocument] = []

        for result in search_results:
            try:
                page = await self.fetch_page(str(result.url), geo_code=geo_code)
            except MrscraperMcpError:
                logger.exception(
                    "mrscraper_document_fetch_failed",
                    extra={"url": str(result.url), "query": query},
                )
                continue

            title = page.title or result.title or str(result.url)
            documents.append(
                RetrievalDocument(
                    title=title,
                    url=result.url,
                    content=page.text,
                    excerpt=page.excerpt or result.snippet or "",
                    rank=result.rank,
                    retrieved_at=page.retrieved_at,
                )
            )

        logger.info(
            "mrscraper_retrieve_completed",
            extra={
                "query": query,
                "search_results": len(search_results),
                "documents": len(documents),
            },
        )
        return documents

    async def _call_tool_with_retry(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        async def operation() -> dict[str, Any]:
            return await self._call_tool(tool_name, arguments)

        return await retry_async(
            operation,
            attempts=3,
            base_delay_seconds=0.75,
            operation_name=f"mrscraper.{tool_name}",
            non_retryable_exceptions=(MrscraperAuthenticationError,),
        )

    async def _call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            async with self._session() as session:
                result = await session.call_tool(
                    tool_name,
                    arguments=arguments,
                    read_timeout_seconds=timedelta(
                        seconds=self.settings.retrieval_timeout_seconds
                    ),
                )
        except BaseException as exc:
            self._raise_mcp_error(exc)

        payload = self._tool_result_to_payload(result)
        if payload.get("error"):
            raise MrscraperToolError(str(payload["error"]))
        return payload

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[ClientSession]:
        if not self.settings.mrscraper_api_token:
            raise MrscraperAuthenticationError(
                "Missing MRSCRAPER_API_TOKEN. Set it in .env before using Mrscraper MCP."
            )

        headers = {"Authorization": f"Bearer {self.settings.mrscraper_api_token.get_secret_value()}"}
        timeout = httpx.Timeout(self.settings.request_timeout_seconds)

        async with httpx.AsyncClient(headers=headers, timeout=timeout) as http_client:
            async with streamable_http_client(
                str(self.settings.mrscraper_mcp_url),
                http_client=http_client,
            ) as (read_stream, write_stream, _):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    yield session

    def _raise_mcp_error(self, exc: BaseException) -> None:
        status_error = self._find_http_status_error(exc)
        if status_error and status_error.response.status_code == 401:
            raise MrscraperAuthenticationError(
                "Mrscraper MCP returned 401 Unauthorized. "
                "Check MRSCRAPER_API_TOKEN and MCP access."
            ) from status_error
        if status_error:
            raise MrscraperToolError(
                f"Mrscraper MCP HTTP {status_error.response.status_code}: "
                f"{status_error.response.text[:500]}"
            ) from status_error
        raise MrscraperMcpError(str(exc)) from exc

    def _find_http_status_error(
        self,
        exc: BaseException,
    ) -> httpx.HTTPStatusError | None:
        if isinstance(exc, httpx.HTTPStatusError):
            return exc

        for child in getattr(exc, "exceptions", []):
            status_error = self._find_http_status_error(child)
            if status_error:
                return status_error

        return None

    def _tool_result_to_payload(self, result: Any) -> dict[str, Any]:
        structured_content = getattr(result, "structuredContent", None)
        if isinstance(structured_content, dict):
            return structured_content

        content = getattr(result, "content", None) or []
        text_parts: list[str] = []
        for item in content:
            text = getattr(item, "text", None)
            if text:
                text_parts.append(text)

        if not text_parts:
            dumped = result.model_dump() if hasattr(result, "model_dump") else {}
            return dumped if isinstance(dumped, dict) else {"data": dumped}

        text_payload = "\n".join(text_parts).strip()
        try:
            parsed = json.loads(text_payload)
            return parsed if isinstance(parsed, dict) else {"data": parsed}
        except json.JSONDecodeError:
            return {"data": text_payload}

    def _parse_search_results(
        self,
        payload: dict[str, Any],
        *,
        limit: int,
    ) -> list[SearchResult]:
        data = payload.get("data", payload)
        candidates = self._find_result_candidates(data)
        results: list[SearchResult] = []

        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue

            url = (
                candidate.get("url")
                or candidate.get("link")
                or candidate.get("href")
                or candidate.get("displayed_link")
            )
            title = candidate.get("title") or candidate.get("name") or url
            snippet = (
                candidate.get("snippet")
                or candidate.get("description")
                or candidate.get("summary")
            )
            if not url or not title:
                continue

            try:
                results.append(
                    SearchResult(
                        title=str(title),
                        url=str(url),
                        snippet=str(snippet) if snippet else None,
                        rank=len(results) + 1,
                    )
                )
            except ValueError:
                continue

            if len(results) >= limit:
                break

        return results

    def _find_result_candidates(self, data: Any) -> list[Any]:
        if isinstance(data, list):
            return data
        if not isinstance(data, dict):
            return []

        preferred_keys = (
            "organic_results",
            "organic",
            "results",
            "items",
            "serp",
            "data",
        )
        for key in preferred_keys:
            value = data.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                nested = self._find_result_candidates(value)
                if nested:
                    return nested

        for value in data.values():
            nested = self._find_result_candidates(value)
            if nested:
                return nested

        return []

    def _extract_html(self, payload: dict[str, Any]) -> str:
        data = payload.get("data", payload)
        if isinstance(data, str):
            return data
        if isinstance(data, dict):
            for key in ("html", "content", "body", "text", "response"):
                value = data.get(key)
                if isinstance(value, str):
                    return value
        raise MrscraperToolError("Mrscraper fetch_html response did not include HTML.")

    def _extract_status_code(self, payload: dict[str, Any]) -> int | None:
        value = payload.get("status_code") or payload.get("statusCode")
        if isinstance(value, int):
            return value
        data = payload.get("data")
        if isinstance(data, dict):
            nested = data.get("status_code") or data.get("statusCode")
            if isinstance(nested, int):
                return nested
        return None

    def _build_google_search_url(self, query: str, *, geo_code: str) -> str:
        return (
            "https://www.google.com/search"
            f"?q={quote_plus(query)}"
            f"&gl={quote_plus(geo_code.lower())}"
            "&hl=en"
        )

    def _build_duckduckgo_search_url(self, query: str) -> str:
        return f"https://duckduckgo.com/html/?q={quote_plus(query)}"
