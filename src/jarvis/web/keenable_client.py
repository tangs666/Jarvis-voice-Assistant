"""Spec-accurate async client for the full-stack Keenable AI Browser API (OpenAPI v0.1.88)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field

from jarvis.config import KeenableConfig
from jarvis.core.cancellation import CancellationToken, CancelledError

_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_NO_TZ_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$")


def normalize_rfc3339(value: str | None) -> str | None:
    """Normalize YYYY-MM-DD or naive ISO timestamp to RFC 3339 UTC timestamp."""
    if value is None:
        return None
    s = value.strip()
    if not s:
        return None
    if _DATE_ONLY_RE.match(s):
        return f"{s}T00:00:00Z"
    if _ISO_NO_TZ_RE.match(s):
        if s.count(":") == 1:
            s = f"{s}:00"
        return f"{s}Z"
    if s.endswith("Z"):
        return s
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except ValueError:
        return s


def _validate_and_dedupe_urls(urls: list[str], *, max_count: int) -> list[str]:
    seen: set[str] = set()
    clean: list[str] = []
    for raw in urls:
        u = raw.strip()
        if not u:
            continue
        parsed = urlparse(u)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise KeenableError(
                status_code=400,
                code="invalid_url",
                error_type="invalid_request_error",
                message=f"URL 必须为合法的 http/https 绝对地址: {u}",
                retryable=False,
            )
        if u not in seen:
            seen.add(u)
            clean.append(u)
        if len(clean) >= max_count:
            break
    if not clean:
        raise KeenableError(
            status_code=400,
            code="missing_parameter",
            error_type="invalid_request_error",
            message="请至少提供一个合法的 http/https URL。",
            retryable=False,
        )
    return clean


class KeenableUsage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    sku: str = ""
    amount: int = 0
    credits: float = 0.0
    paid: bool = False
    credits_remaining: float | None = None
    cost: Any = None
    balance: Any = None


class KeenableSearchResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    title: str = ""
    url: str
    description: str = ""
    snippet: str = ""
    published_at: str | None = None
    acquired_at: str | None = None

    @property
    def best_snippet(self) -> str:
        return (self.snippet or self.description or "").strip()


class KeenableSearchResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    query: str = ""
    mode: str = "pro"
    results: list[KeenableSearchResult] = Field(default_factory=list)
    warning: str | None = None
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    usage: KeenableUsage | None = None
    used_public_fallback: bool = False
    latency_ms: float = 0.0


class KeenablePageError(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str = ""
    type: str = ""
    message: str = ""
    retryable: bool = False


class KeenableFetchedPage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    url: str
    status: Literal["ok", "invalid_url", "no_content", "failed"] = "ok"
    title: str | None = None
    content: str = ""
    description: str = ""
    truncated: bool = False
    total_chars: int = 0
    author: str | None = None
    published_at: str | int | None = None
    image: str | None = None
    favicon: str | None = None
    links: list[Any] | None = None
    images: list[Any] | None = None
    structured: Any = None
    answer_error: dict[str, Any] | None = None
    stale: bool | None = None
    error: KeenablePageError | None = None
    usage: KeenableUsage | None = None


class KeenableFetchResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    status: Literal["ok", "partial", "failed"] = "ok"
    results: list[KeenableFetchedPage] = Field(default_factory=list)
    used_public_fallback: bool = False
    latency_ms: float = 0.0


class KeenableIdentity(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user_id: str
    email: str | None = None
    display_name: str | None = None
    org_id: str
    org_name: str | None = None


class KeenableMonitor(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    name: str = ""
    status: str = "active"
    schedule: Any = None
    search: dict[str, Any] = Field(default_factory=dict)
    min_importance: str = "regular"
    last_delivery_at: str | None = None
    next_delivery_at: str | None = None
    created_at: str | None = None

    @property
    def query(self) -> str:
        return str(self.search.get("query") or self.name or "")


class KeenableMonitorResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    url: str = ""
    title: str = ""
    snippet: str = ""
    published_at: str | None = None
    matched_at: str | None = None
    importance: str = "regular"


class KeenableMonitorDelivery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    delivered_at: str | None = None
    results: list[KeenableMonitorResult] = Field(default_factory=list)


class KeenableVersionSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    captured_at: str = ""
    title: str | None = None
    url: str = ""
    content_length: int | None = None


class KeenableError(Exception):
    """Structured error matching Keenable ApiError schema."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        error_type: str = "",
        code: str = "",
        retryable: bool = False,
        retry_after_seconds: float | None = None,
        docs_url: str = "",
        request_id: str = "",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_type = error_type
        self.code = code
        self.retryable = retryable
        self.retry_after_seconds = retry_after_seconds
        self.docs_url = docs_url
        self.request_id = request_id

    def __str__(self) -> str:
        prefix = f"Keenable API Error ({self.status_code}"
        if self.code:
            prefix += f"/{self.code}"
        prefix += ")"
        return f"{prefix}: {self.message}"


class _TTLCache:
    def __init__(self, ttl_seconds: int = 300, max_items: int = 160) -> None:
        self._ttl = ttl_seconds
        self._max_items = max_items
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Any | None:
        if self._ttl <= 0:
            return None
        entry = self._data.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if time.monotonic() > expires_at:
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return value

    def set(self, key: str, value: Any) -> None:
        if self._ttl <= 0:
            return
        self._data[key] = (time.monotonic() + self._ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self._max_items:
            self._data.popitem(last=False)

    def clear(self) -> None:
        self._data.clear()


def _extract_money_usd(obj: Any) -> float | None:
    if isinstance(obj, (int, float)):
        return float(obj)
    if isinstance(obj, dict):
        if "available" in obj:
            nested = _extract_money_usd(obj["available"])
            if nested is not None:
                return nested
        if "amount_usd" in obj and isinstance(obj["amount_usd"], (int, float)):
            return float(obj["amount_usd"])
        if "usd" in obj and isinstance(obj["usd"], (int, float)):
            return float(obj["usd"])
        if "nanos" in obj and isinstance(obj["nanos"], (int, float)):
            return float(obj["nanos"]) / 1_000_000_000.0
        if "formatted" in obj and isinstance(obj["formatted"], str):
            m = re.search(r"-?\d+(?:\.\d+)?", obj["formatted"].replace(",", ""))
            if m:
                return float(m.group(0))
        if "amount" in obj and isinstance(obj["amount"], (int, float)):
            unit = str(obj.get("unit", "")).lower()
            val = float(obj["amount"])
            return val / 100.0 if unit in ("cent", "cents") else val
    return None


class KeenableClient:
    """Async Keenable AI Browser API client covering Search, Fetch, Monitors v2, Time Machine & Billing."""

    def __init__(
        self,
        config: KeenableConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self._base_url = config.base_url.rstrip("/")
        self._cache = _TTLCache(ttl_seconds=config.cache_ttl_seconds)
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._total_requests = 0
        self._total_credits = 0.0
        self._last_latency_ms = 0.0
        self._last_credits_remaining: float | None = None
        self._last_balance_usd: float | None = None
        self._last_org_name: str | None = None

    @property
    def is_authenticated(self) -> bool:
        return self.config.has_api_key()

    @property
    def stats(self) -> dict[str, Any]:
        return {
            "authenticated": self.is_authenticated,
            "mode": "API Key" if self.is_authenticated else ("Public Keyless" if self.config.allow_keyless_fallback else "Disabled"),
            "total_requests": self._total_requests,
            "total_credits": round(self._total_credits, 4),
            "credits_remaining": self._last_credits_remaining,
            "balance_usd": self._last_balance_usd,
            "org_name": self._last_org_name,
            "last_latency_ms": round(self._last_latency_ms, 1),
        }

    def update_config(self, config: KeenableConfig) -> None:
        self.config = config
        self._base_url = config.base_url.rstrip("/")
        self._cache = _TTLCache(ttl_seconds=config.cache_ttl_seconds)

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(self.config.timeout_seconds, connect=10.0),
                transport=self._transport,
                headers={"Accept": "application/json"},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> KeenableClient:
        await self._ensure_client()
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()

    def _build_headers(
        self,
        *,
        public: bool = False,
        session_id: str | None = None,
        client_model: str | None = None,
    ) -> dict[str, str]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if public:
            headers["X-Keenable-Title"] = self.config.app_title or "Jarvis-Voice-Assistant"
        else:
            api_key = self.config.api_key.strip()
            if api_key:
                headers["X-API-Key"] = api_key
        if session_id:
            headers["X-Keenable-Session-Id"] = session_id[:128]
        if client_model:
            headers["X-Keenable-Client-Model"] = client_model[:100]
        return headers

    def _cache_key(self, endpoint: str, payload: dict[str, Any], public: bool) -> str:
        raw = json.dumps({"ep": endpoint, "pub": public, "body": payload}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _parse_error(self, response: httpx.Response) -> KeenableError:
        request_id = response.headers.get("X-Request-Id", "")
        retry_after: float | None = None
        ra_header = response.headers.get("Retry-After")
        if ra_header:
            try:
                retry_after = float(ra_header)
            except ValueError:
                pass
        try:
            body = response.json()
        except Exception:
            body = {}
        if isinstance(body, dict):
            msg = str(body.get("message") or body.get("error") or response.text or f"HTTP {response.status_code}")
            if retry_after is None:
                raw_ra = body.get("retry_after_seconds", body.get("retryAfter"))
                if isinstance(raw_ra, (int, float)):
                    retry_after = float(raw_ra)
            return KeenableError(
                msg,
                status_code=response.status_code,
                error_type=str(body.get("type", "")),
                code=str(body.get("code", "")),
                retryable=bool(body.get("retryable", response.status_code in (429, 502, 503, 504))),
                retry_after_seconds=retry_after,
                docs_url=str(body.get("docs_url", "")),
                request_id=str(body.get("request_id") or request_id),
            )
        return KeenableError(
            response.text or f"HTTP {response.status_code}",
            status_code=response.status_code,
            retryable=response.status_code in (429, 502, 503, 504),
            retry_after_seconds=retry_after,
            request_id=request_id,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        public: bool = False,
        session_id: str | None = None,
        token: CancellationToken | None = None,
    ) -> tuple[dict[str, Any], float]:
        client = await self._ensure_client()
        headers = self._build_headers(public=public, session_id=session_id)
        max_retries = self.config.max_retries
        attempt = 0
        while True:
            if token is not None:
                token.raise_if_cancelled()
            t0 = time.monotonic()
            try:
                resp = await client.request(
                    method,
                    path,
                    json=json_body if method.upper() not in ("GET", "DELETE") else None,
                    params=params,
                    headers=headers,
                )
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt >= max_retries:
                    raise KeenableError(
                        f"网络请求失败: {exc}",
                        status_code=0,
                        error_type="api_error",
                        code="network_error",
                        retryable=True,
                    ) from exc
                delay = min(1.0 * (2**attempt), 8.0)
                attempt += 1
                await self._cancellable_sleep(delay, token)
                continue

            latency_ms = (time.monotonic() - t0) * 1000.0
            if 200 <= resp.status_code < 300:
                self._total_requests += 1
                self._last_latency_ms = latency_ms
                if not resp.content:
                    return {}, latency_ms
                try:
                    data = resp.json()
                except Exception as exc:
                    raise KeenableError(
                        f"响应 JSON 解析失败: {exc}",
                        status_code=resp.status_code,
                        error_type="api_error",
                    ) from exc
                return (data if isinstance(data, dict) else {"data": data}), latency_ms

            err = self._parse_error(resp)
            if err.retryable and attempt < max_retries and resp.status_code in (429, 500, 502, 503, 504):
                delay = err.retry_after_seconds if err.retry_after_seconds is not None else min(1.0 * (2**attempt), 8.0)
                delay = max(0.05, min(delay, 10.0))
                attempt += 1
                await self._cancellable_sleep(delay, token)
                continue
            raise err

    @staticmethod
    async def _cancellable_sleep(delay: float, token: CancellationToken | None) -> None:
        if token is None:
            await asyncio.sleep(delay)
            return
        cancelled = await token.wait_async(timeout=delay)
        if cancelled:
            raise CancelledError(token.reason or "cancelled")

    def _record_usage(self, usage: KeenableUsage | None) -> None:
        if usage is None:
            return
        self._total_credits += float(usage.credits or 0.0)
        if usage.credits_remaining is not None:
            self._last_credits_remaining = float(usage.credits_remaining)
        bal = _extract_money_usd(usage.balance)
        if bal is not None:
            self._last_balance_usd = bal

    def _use_public(self) -> bool:
        if self.is_authenticated:
            return False
        if self.config.allow_keyless_fallback:
            return True
        raise KeenableError(
            "未配置 KEENABLE_API_KEY 且已禁用 keyless 公共模式。",
            status_code=401,
            error_type="authentication_error",
            code="missing_api_key",
            retryable=False,
        )

    def _require_auth(self, feature: str) -> None:
        if not self.is_authenticated:
            raise KeenableError(
                f"{feature} 需要配置 KEENABLE_API_KEY。",
                status_code=401,
                error_type="authentication_error",
                code="missing_api_key",
            )

    # ---------- Search ----------
    async def search(
        self,
        query: str,
        *,
        mode: Literal["pro", "realtime"] | None = None,
        max_results: int | None = None,
        snippet_max_length: int = 600,
        site: str | None = None,
        exclude_domains: list[str] | None = None,
        published_after: str | None = None,
        published_before: str | None = None,
        acquired_after: str | None = None,
        acquired_before: str | None = None,
        query_time: str | None = None,
        objective: str | None = None,
        disable_cards: bool = False,
        session_id: str | None = None,
        use_cache: bool = True,
        token: CancellationToken | None = None,
    ) -> KeenableSearchResponse:
        q = query.strip()
        if not q:
            raise KeenableError("搜索关键词不能为空。", status_code=400, code="missing_parameter")

        public = self._use_public()
        endpoint = "/v1/search/public" if public else "/v1/search"
        chosen_mode = mode or self.config.default_mode
        limit = max(1, min(int(max_results or self.config.default_max_results), 50))
        snippet_len = max(180, min(int(snippet_max_length), 10000))

        body: dict[str, Any] = {
            "query": q,
            "max_results": limit,
            "snippet_max_length": snippet_len,
        }
        if not public:
            body["mode"] = chosen_mode
        if site:
            body["site"] = site.strip()
        if exclude_domains:
            body["exclude_domains"] = exclude_domains
        if published_after:
            body["published_after"] = published_after.strip()
        if published_before:
            body["published_before"] = published_before.strip()
        if acquired_after:
            body["acquired_after"] = acquired_after.strip()
        if acquired_before:
            body["acquired_before"] = acquired_before.strip()
        if query_time:
            body["query_time"] = query_time.strip()
        if objective and not public:
            body["objective"] = objective.strip()
        if disable_cards:
            body["disable_cards"] = True

        cache_key = self._cache_key(endpoint, body, public)
        if use_cache:
            cached = self._cache.get(cache_key)
            if isinstance(cached, KeenableSearchResponse):
                return cached

        data, latency_ms = await self._request(
            "POST",
            endpoint,
            json_body=body,
            public=public,
            session_id=session_id,
            token=token,
        )
        parsed = KeenableSearchResponse.model_validate(data)
        parsed.used_public_fallback = public
        parsed.latency_ms = latency_ms
        self._record_usage(parsed.usage)
        if use_cache:
            self._cache.set(cache_key, parsed)
        return parsed

    # ---------- Fetch & Structured Extraction ----------
    async def fetch(
        self,
        urls: list[str],
        *,
        max_chars: int | None = None,
        prompt: str | None = None,
        schema: dict[str, Any] | None = None,
        links: int | None = None,
        images: int | None = None,
        max_age_hours: float | None = None,
        session_id: str | None = None,
        use_cache: bool = True,
        token: CancellationToken | None = None,
    ) -> KeenableFetchResponse:
        public = self._use_public()
        endpoint = "/v1/fetch/public" if public else "/v1/fetch"
        max_urls = 10 if public else 20
        clean_urls = _validate_and_dedupe_urls(urls, max_count=max_urls)

        content_cfg: dict[str, Any] = {
            "max_chars": int(max_chars or self.config.fetch_max_chars),
        }
        if prompt and not public:
            content_cfg["prompt"] = prompt.strip()[:2000]
        if schema and not public:
            content_cfg["schema"] = schema
        if links is not None:
            content_cfg["links"] = max(1, min(int(links), 1000))
        if images is not None:
            content_cfg["images"] = max(0, min(int(images), 25))

        body: dict[str, Any] = {"urls": clean_urls, "content": content_cfg}
        if max_age_hours is not None and not public:
            if max_age_hours == -1 or (0 <= max_age_hours <= 720):
                body["retrieval"] = {"max_age_hours": max_age_hours}

        should_cache = use_cache and max_age_hours != 0
        cache_key = self._cache_key(endpoint, body, public)
        if should_cache:
            cached = self._cache.get(cache_key)
            if isinstance(cached, KeenableFetchResponse):
                return cached

        data, latency_ms = await self._request(
            "POST",
            endpoint,
            json_body=body,
            public=public,
            session_id=session_id,
            token=token,
        )
        parsed = KeenableFetchResponse.model_validate(data)
        parsed.used_public_fallback = public
        parsed.latency_ms = latency_ms
        for page in parsed.results:
            if page.usage is not None:
                self._record_usage(page.usage)
        if should_cache:
            self._cache.set(cache_key, parsed)
        return parsed

    async def fetch_structured(
        self,
        urls: list[str],
        schema: dict[str, Any],
        *,
        prompt: str | None = None,
        max_age_hours: float | None = None,
        token: CancellationToken | None = None,
    ) -> KeenableFetchResponse:
        self._require_auth("结构化 Schema 抽取")
        return await self.fetch(
            urls,
            prompt=prompt,
            schema=schema,
            max_age_hours=max_age_hours,
            token=token,
        )

    # ---------- Time Machine ----------
    async def time_machine_search(
        self,
        query: str,
        *,
        as_of: str | None = None,
        include_domains: list[str] | None = None,
        published_after: str | None = None,
        published_before: str | None = None,
        max_results: int = 5,
        snippet_max_length: int = 600,
        session_id: str | None = None,
        token: CancellationToken | None = None,
    ) -> KeenableSearchResponse:
        self._require_auth("Time Machine")
        body: dict[str, Any] = {
            "query": query.strip(),
            "max_results": max(1, min(int(max_results), 50)),
            "snippet_max_length": max(180, min(int(snippet_max_length), 10000)),
        }
        norm_as_of = normalize_rfc3339(as_of)
        if norm_as_of:
            body["as_of"] = norm_as_of
        if include_domains:
            body["include_domains"] = include_domains[:1]
        norm_pa = normalize_rfc3339(published_after)
        if norm_pa:
            body["published_after"] = norm_pa
        norm_pb = normalize_rfc3339(published_before)
        if norm_pb:
            body["published_before"] = norm_pb
        if session_id:
            body["session_id"] = session_id[:128]

        data, latency_ms = await self._request(
            "POST",
            "/v1/time-machine/search",
            json_body=body,
            public=False,
            session_id=session_id,
            token=token,
        )
        results: list[KeenableSearchResult] = []
        for item in data.get("results", []):
            if isinstance(item, dict) and item.get("url"):
                results.append(
                    KeenableSearchResult(
                        id=str(item.get("id", "")),
                        title=str(item.get("title", "") or item["url"]),
                        url=str(item["url"]),
                        snippet=str(item.get("snippet", "")),
                        published_at=item.get("published_at"),
                        acquired_at=item.get("captured_at") or item.get("acquired_at"),
                    )
                )
        return KeenableSearchResponse(
            id=str(data.get("id", "")),
            query=str(data.get("query", query)),
            mode=f"time_machine:{data.get('as_of', norm_as_of or 'now')}",
            results=results,
            warning=data.get("warning"),
            latency_ms=latency_ms,
        )

    async def time_machine_fetch(
        self,
        urls: list[str],
        *,
        as_of: str | None = None,
        max_chars: int | None = None,
        session_id: str | None = None,
        token: CancellationToken | None = None,
    ) -> KeenableFetchResponse:
        self._require_auth("Time Machine")
        clean_urls = _validate_and_dedupe_urls(urls, max_count=10)
        body: dict[str, Any] = {
            "urls": clean_urls,
            "content": {"max_chars": int(max_chars or self.config.fetch_max_chars)},
        }
        norm_as_of = normalize_rfc3339(as_of)
        if norm_as_of:
            body["as_of"] = norm_as_of
        if session_id:
            body["session_id"] = session_id[:128]

        data, latency_ms = await self._request(
            "POST",
            "/v1/time-machine/fetch",
            json_body=body,
            public=False,
            session_id=session_id,
            token=token,
        )
        pages: list[KeenableFetchedPage] = []
        for item in data.get("results", []):
            if not isinstance(item, dict):
                continue
            status = item.get("status", "ok")
            if status not in ("ok", "invalid_url", "no_content", "failed"):
                status = "ok" if item.get("content") else "no_content"
            pages.append(
                KeenableFetchedPage(
                    id=str(item.get("id", "")),
                    url=str(item.get("url", "")),
                    status=status,
                    title=item.get("title"),
                    content=str(item.get("content", "")),
                    truncated=bool(item.get("truncated", False)),
                    total_chars=int(item.get("total_chars", len(str(item.get("content", ""))))),
                    published_at=item.get("published_at") or item.get("captured_at"),
                )
            )
        ok_count = sum(1 for p in pages if p.status == "ok")
        overall: Literal["ok", "partial", "failed"] = (
            "ok" if ok_count == len(pages) and pages else ("partial" if ok_count > 0 else "failed")
        )
        return KeenableFetchResponse(
            id=str(data.get("id", "")),
            status=overall,
            results=pages,
            latency_ms=latency_ms,
        )

    async def time_machine_versions(
        self,
        url: str,
        *,
        limit: int = 20,
        token: CancellationToken | None = None,
    ) -> list[KeenableVersionSummary]:
        self._require_auth("Time Machine 版本列表")
        clean = _validate_and_dedupe_urls([url], max_count=1)[0]
        data, _ = await self._request(
            "POST",
            "/v1/time-machine/versions",
            json_body={"url": clean, "limit": max(1, min(int(limit), 50))},
            public=False,
            token=token,
        )
        out: list[KeenableVersionSummary] = []
        for item in data.get("versions", []):
            if isinstance(item, dict):
                out.append(
                    KeenableVersionSummary(
                        captured_at=str(item.get("captured_at") or item.get("timestamp") or ""),
                        title=item.get("title"),
                        url=str(item.get("url") or clean),
                        content_length=item.get("content_length") or item.get("size"),
                    )
                )
        return out

    # ---------- Monitors v2 ----------
    async def create_monitor(
        self,
        query: str,
        *,
        name: str | None = None,
        interval: str = "1h",
        min_importance: Literal["regular", "notable", "major"] = "notable",
        max_results: int = 10,
        token: CancellationToken | None = None,
    ) -> KeenableMonitor:
        self._require_auth("Keenable Monitors v2")
        q = query.strip()
        if not q:
            raise KeenableError("监控关键词不能为空。", status_code=400, code="missing_parameter")
        body: dict[str, Any] = {
            "name": (name or q)[:200],
            "search": {"query": q},
            "schedule": {"interval": interval},
            "min_importance": min_importance,
            "max_results": max(1, min(int(max_results), 50)),
        }
        data, _ = await self._request("POST", "/v2/monitors", json_body=body, token=token)
        return KeenableMonitor.model_validate(data)

    async def list_monitors(
        self,
        *,
        status: str = "active",
        token: CancellationToken | None = None,
    ) -> list[KeenableMonitor]:
        self._require_auth("Keenable Monitors v2")
        data, _ = await self._request(
            "GET",
            "/v2/monitors",
            params={"status": status} if status else None,
            token=token,
        )
        raw_list = data.get("monitors") or data.get("items") or data.get("data") or []
        return [KeenableMonitor.model_validate(m) for m in raw_list if isinstance(m, dict) and m.get("id")]

    async def trigger_monitor(self, monitor_id: str, *, token: CancellationToken | None = None) -> dict[str, Any]:
        self._require_auth("Keenable Monitors v2")
        data, _ = await self._request("POST", f"/v2/monitors/{monitor_id}/trigger", token=token)
        return data

    async def get_monitor_deliveries(
        self,
        monitor_id: str,
        *,
        limit: int = 10,
        token: CancellationToken | None = None,
    ) -> list[KeenableMonitorDelivery]:
        self._require_auth("Keenable Monitors v2")
        data, _ = await self._request(
            "GET",
            f"/v2/monitors/{monitor_id}/deliveries",
            params={"limit": max(1, min(int(limit), 50))},
            token=token,
        )
        raw_list = data.get("deliveries") or data.get("items") or data.get("data") or []
        deliveries: list[KeenableMonitorDelivery] = []
        for d in raw_list:
            if not isinstance(d, dict):
                continue
            results = []
            for r in d.get("results", []):
                if isinstance(r, dict):
                    results.append(KeenableMonitorResult.model_validate(r))
            deliveries.append(
                KeenableMonitorDelivery(
                    id=str(d.get("id", "")),
                    delivered_at=d.get("delivered_at") or d.get("created_at"),
                    results=results,
                )
            )
        return deliveries

    async def delete_monitor(self, monitor_id: str, *, token: CancellationToken | None = None) -> bool:
        self._require_auth("Keenable Monitors v2")
        await self._request("DELETE", f"/v2/monitors/{monitor_id}", token=token)
        return True

    # ---------- Auth, Billing & Usage ----------
    async def verify_api_key(self, token: CancellationToken | None = None) -> KeenableIdentity:
        self._require_auth("账户验证")
        data, _ = await self._request("GET", "/v1/auth/user", public=False, token=token)
        ident = KeenableIdentity.model_validate(data)
        self._last_org_name = ident.org_name or ident.org_id
        return ident

    async def get_usage(self, token: CancellationToken | None = None) -> dict[str, Any]:
        self._require_auth("用量查询")
        data, _ = await self._request("GET", "/v1/usage", public=False, token=token)
        return data

    async def get_billing(self, token: CancellationToken | None = None) -> dict[str, Any]:
        self._require_auth("账单查询")
        data, _ = await self._request("GET", "/v1/billing", public=False, token=token)
        return data

    async def get_account_overview(self, token: CancellationToken | None = None) -> dict[str, Any]:
        ident = await self.verify_api_key(token=token)
        billing: dict[str, Any] = {}
        usage: dict[str, Any] = {}
        try:
            billing = await self.get_billing(token=token)
        except Exception:
            pass
        try:
            usage = await self.get_usage(token=token)
        except Exception:
            pass

        acct = billing.get("account") if isinstance(billing, dict) else None
        bal_usd = None
        free_usd = None
        rate_limit = None
        if isinstance(acct, dict):
            bal_usd = _extract_money_usd(acct.get("balance"))
            free_usd = _extract_money_usd(acct.get("monthly_free_allowance") or acct.get("free_balance"))
            rate_limit = acct.get("rate_limit_per_second") or acct.get("rate_limit")
        if bal_usd is not None:
            self._last_balance_usd = bal_usd
        return {
            "identity": ident.model_dump(),
            "balance_usd": bal_usd,
            "monthly_free_usd": free_usd,
            "rate_limit": rate_limit,
            "billing": billing,
            "usage": usage,
        }
