"""Tests for KeenableClient (OpenAPI v0.1.88) and KeenableResearcher using httpx.MockTransport."""

from __future__ import annotations

import json

import httpx
import pytest

from jarvis.config import KeenableConfig
from jarvis.web.keenable_client import KeenableClient, KeenableError, normalize_rfc3339
from jarvis.web.researcher import KeenableResearcher


def test_normalize_rfc3339() -> None:
    assert normalize_rfc3339("2025-05-01") == "2025-05-01T00:00:00Z"
    assert normalize_rfc3339("2025-05-01T12:30") == "2025-05-01T12:30:00Z"
    assert normalize_rfc3339("2025-05-01T12:30:00Z") == "2025-05-01T12:30:00Z"
    assert normalize_rfc3339(None) is None


async def test_authenticated_search_and_cache() -> None:
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert req.url.path == "/v1/search"
        assert req.headers.get("X-API-Key") == "keen_test_key"
        body = json.loads(req.content)
        assert body["query"] == "quantum computing"
        assert body["mode"] == "realtime"
        return httpx.Response(
            200,
            json={
                "id": "srh_test",
                "query": "quantum computing",
                "mode": "realtime",
                "results": [
                    {
                        "id": "srh_test.1",
                        "title": "Quantum 101",
                        "url": "https://example.com/q",
                        "description": "",
                        "snippet": "Latest breakthroughs.",
                        "published_at": "2026-10-01T00:00:00Z",
                    }
                ],
                "usage": {"sku": "search.realtime", "amount": 1, "credits": 1.0, "paid": False, "credits_remaining": 9999},
            },
        )

    cfg = KeenableConfig(api_key="keen_test_key", cache_ttl_seconds=60)
    async with KeenableClient(cfg, transport=httpx.MockTransport(handler)) as client:
        r1 = await client.search("quantum computing", mode="realtime")
        r2 = await client.search("quantum computing", mode="realtime")
        assert calls == 1  # second call served from TTL cache
        assert r1.results[0].title == "Quantum 101"
        assert r2.results[0].best_snippet == "Latest breakthroughs."
        assert client.stats["credits_remaining"] == 9999.0
        assert client.stats["total_credits"] == 1.0


async def test_keyless_public_fallback_search_and_fetch() -> None:
    paths: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        paths.append(req.url.path)
        assert req.headers.get("X-Keenable-Title") == "Jarvis-Voice-Assistant"
        assert "X-API-Key" not in req.headers
        if req.url.path == "/v1/search/public":
            return httpx.Response(
                200,
                json={"id": "srh_pub", "query": "python", "mode": "pro", "results": [{"id": "srh_pub.1", "title": "Python", "url": "https://python.org", "description": "", "snippet": "Python lang"}]},
            )
        body = json.loads(req.content)
        assert len(body["urls"]) <= 10
        assert "prompt" not in body["content"]
        return httpx.Response(
            200,
            json={
                "id": "fch_pub",
                "status": "ok",
                "results": [{"id": "fch_pub.1", "url": "https://python.org", "status": "ok", "title": "Python", "content": "# Python", "description": "", "truncated": False, "total_chars": 8, "image": None, "favicon": None}],
            },
        )

    cfg = KeenableConfig(api_key="", allow_keyless_fallback=True)
    async with KeenableClient(cfg, transport=httpx.MockTransport(handler)) as client:
        s = await client.search("python")
        f = await client.fetch(["https://python.org", "https://python.org"], prompt="ignored in public")
        assert s.used_public_fallback is True
        assert f.used_public_fallback is True
        assert len(f.results) == 1  # deduplicated
        assert paths == ["/v1/search/public", "/v1/fetch/public"]


async def test_batch_fetch_partial_and_live_cache_bypass() -> None:
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = json.loads(req.content)
        assert body["retrieval"]["max_age_hours"] == 0
        assert body["content"]["prompt"] == "summarize"
        return httpx.Response(
            200,
            json={
                "id": "fch_1",
                "status": "partial",
                "results": [
                    {"id": "fch_1.1", "url": "https://a.com", "status": "ok", "title": "A", "content": "Summary A", "description": "", "truncated": False, "total_chars": 9, "image": None, "favicon": None},
                    {"id": "fch_1.2", "url": "https://b.com", "status": "no_content", "error": {"error": "Blocked", "code": "target_blocked", "message": "blocked", "retryable": False}},
                ],
            },
        )

    cfg = KeenableConfig(api_key="keen_key")
    async with KeenableClient(cfg, transport=httpx.MockTransport(handler)) as client:
        r1 = await client.fetch(["https://a.com", "https://b.com"], prompt="summarize", max_age_hours=0)
        r2 = await client.fetch(["https://a.com", "https://b.com"], prompt="summarize", max_age_hours=0)
        assert calls == 2  # live fetch bypasses cache
        assert r1.status == "partial"
        assert r1.results[0].content == "Summary A"
        assert r1.results[1].status == "no_content"
        assert r2.results[1].error is not None and r2.results[1].error.code == "target_blocked"


async def test_time_machine_date_normalization() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        assert body["as_of"] == "2024-01-15T00:00:00Z"
        if req.url.path == "/v1/time-machine/search":
            return httpx.Response(200, json={"id": "tmc_1", "query": "ai", "as_of": "2024-01-15T00:00:00Z", "results": [{"id": "tmc_1.1", "title": "Old AI", "url": "https://old.example", "snippet": "old news"}]})
        return httpx.Response(200, json={"id": "tmc_2", "as_of": "2024-01-15T00:00:00Z", "results": [{"id": "tmc_2.1", "url": "https://old.example", "status": "ok", "title": "Old", "content": "historical body"}]})

    cfg = KeenableConfig(api_key="keen_key")
    async with KeenableClient(cfg, transport=httpx.MockTransport(handler)) as client:
        s = await client.time_machine_search("ai", as_of="2024-01-15")
        f = await client.time_machine_fetch(["https://old.example"], as_of="2024-01-15")
        assert s.results[0].title == "Old AI"
        assert f.results[0].content == "historical body"


async def test_retry_on_429_and_fail_fast_on_401() -> None:
    attempts = 0

    def handler_429(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"error": "Rate limit", "code": "rate_limit_per_second", "message": "slow down", "retryable": True, "retry_after_seconds": 0.05})
        return httpx.Response(200, json={"id": "srh_ok", "query": "hi", "mode": "realtime", "results": []})

    cfg = KeenableConfig(api_key="keen_key", max_retries=2)
    async with KeenableClient(cfg, transport=httpx.MockTransport(handler_429)) as client:
        resp = await client.search("hi")
        assert attempts == 2
        assert resp.id == "srh_ok"

    auth_calls = 0

    def handler_401(req: httpx.Request) -> httpx.Response:
        nonlocal auth_calls
        auth_calls += 1
        return httpx.Response(401, json={"error": "Unauthorized", "type": "authentication_error", "code": "invalid_api_key", "message": "bad key", "retryable": False})

    async with KeenableClient(cfg, transport=httpx.MockTransport(handler_401)) as client:
        with pytest.raises(KeenableError) as exc_info:
            await client.verify_api_key()
        assert auth_calls == 1
        assert exc_info.value.code == "invalid_api_key"


async def test_deep_research_workflow() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/search":
            return httpx.Response(
                200,
                json={
                    "id": "srh_r",
                    "query": "rust async",
                    "mode": "pro",
                    "results": [
                        {"id": "1", "title": "Tokio", "url": "https://tokio.rs/docs", "description": "", "snippet": "Tokio runtime"},
                        {"id": "2", "title": "Tokio Blog", "url": "https://tokio.rs/blog", "description": "", "snippet": "Tokio blog"},
                        {"id": "3", "title": "Rust Book", "url": "https://doc.rust-lang.org/async", "description": "", "snippet": "Async book"},
                    ],
                    "usage": {"sku": "search.pro", "amount": 1, "credits": 2.0, "paid": False},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "fch_r",
                "status": "ok",
                "results": [
                    {"id": "1", "url": "https://tokio.rs/docs", "status": "ok", "title": "Tokio", "content": "Extracted Tokio details", "description": "", "truncated": False, "total_chars": 23, "image": None, "favicon": None, "usage": {"sku": "fetch", "amount": 1, "credits": 1.0, "paid": False}},
                    {"id": "2", "url": "https://doc.rust-lang.org/async", "status": "ok", "title": "Rust Book", "content": "Extracted Async details", "description": "", "truncated": False, "total_chars": 23, "image": None, "favicon": None, "usage": {"sku": "fetch", "amount": 1, "credits": 1.0, "paid": False}},
                ],
            },
        )

    cfg = KeenableConfig(api_key="keen_key")
    async with KeenableClient(cfg, transport=httpx.MockTransport(handler)) as client:
        researcher = KeenableResearcher(client)
        report = await researcher.deep_research("rust async", top_k=2)
        assert len(report.sources) == 3
        assert report.total_credits == 4.0
        assert "Extracted Tokio details" in report.extracted_context
        assert "Extracted Async details" in report.extracted_context
        # Distinct domains preferred: tokio.rs/docs and doc.rust-lang.org/async
        fetched_urls = [s.url for s in report.sources if s.fetched]
        assert "https://tokio.rs/docs" in fetched_urls
        assert "https://doc.rust-lang.org/async" in fetched_urls
