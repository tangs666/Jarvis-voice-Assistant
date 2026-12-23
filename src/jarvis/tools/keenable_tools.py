"""Keenable AI Browser agent tools: search, fetch, deep research, and Time Machine."""

from __future__ import annotations

from typing import Any

from jarvis.core.cancellation import CancellationToken
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec
from jarvis.web.researcher import KeenableResearcher


def register_keenable_tools(registry: ToolRegistry, researcher: KeenableResearcher) -> None:
    """Register all Keenable AI Browser capabilities into the agent ToolRegistry."""

    async def _web_search(args: dict[str, Any], token: CancellationToken | None) -> ToolResult:
        query = str(args.get("query", "")).strip()
        if not query:
            return ToolResult(name="web_search", ok=False, summary="缺少 query 参数。")
        mode = str(args.get("mode", "realtime"))
        max_results = int(args.get("max_results", 5))
        site = args.get("site")
        published_after = args.get("published_after")
        resp = await researcher.quick_search(
            query,
            mode=mode,
            max_results=max_results,
            site=str(site) if site else None,
            published_after=str(published_after) if published_after else None,
            token=token,
        )
        sources = [
            {
                "title": r.title or r.url,
                "url": r.url,
                "snippet": r.best_snippet[:260],
                "published_at": r.published_at,
                "fetched": False,
            }
            for r in resp.results
        ]
        if not resp.results:
            return ToolResult(
                name="web_search",
                ok=True,
                summary=f"Keenable 搜索「{query}」未找到相关结果。",
                sources=[],
                latency_ms=resp.latency_ms,
            )
        lines = [f"Keenable 搜索结果（{resp.mode}{' / Public' if resp.used_public_fallback else ''}）："]
        for i, r in enumerate(resp.results, start=1):
            pub = f" [{r.published_at[:10]}]" if r.published_at else ""
            lines.append(f"[{i}] {r.title or r.url}{pub}\nURL: {r.url}\n{r.best_snippet}")
        credits = float(resp.usage.credits) if resp.usage else 0.0
        return ToolResult(
            name="web_search",
            ok=True,
            summary="\n\n".join(lines),
            data=resp.model_dump(),
            sources=sources,
            credits=credits,
            latency_ms=resp.latency_ms,
        )

    async def _web_fetch(args: dict[str, Any], token: CancellationToken | None) -> ToolResult:
        raw_urls = args.get("urls") or ([] if not args.get("url") else [args["url"]])
        urls = [str(u) for u in raw_urls if str(u).strip()]
        if not urls:
            return ToolResult(name="web_fetch", ok=False, summary="缺少 urls 参数。")
        question = args.get("prompt") or args.get("question")
        live = bool(args.get("live", False))
        resp = await researcher.read_pages(
            urls,
            question=str(question) if question else None,
            live=live,
            token=token,
        )
        lines: list[str] = []
        sources: list[dict[str, Any]] = []
        credits = 0.0
        for p in resp.results:
            if p.usage:
                credits += float(p.usage.credits or 0.0)
            if p.status == "ok":
                sources.append(
                    {
                        "title": p.title or p.url,
                        "url": p.url,
                        "snippet": p.content[:220],
                        "published_at": str(p.published_at) if p.published_at else None,
                        "fetched": True,
                    }
                )
                lines.append(f"### {p.title or p.url}\nURL: {p.url}\n\n{p.content[:5000]}")
            else:
                err_msg = p.error.message if p.error else p.status
                lines.append(f"### 读取失败: {p.url}\n原因: {err_msg}")
        return ToolResult(
            name="web_fetch",
            ok=any(p.status == "ok" for p in resp.results),
            summary="\n\n---\n\n".join(lines),
            data=resp.model_dump(),
            sources=sources,
            credits=credits,
            latency_ms=resp.latency_ms,
        )

    async def _web_research(args: dict[str, Any], token: CancellationToken | None) -> ToolResult:
        query = str(args.get("query", "")).strip()
        if not query:
            return ToolResult(name="web_research", ok=False, summary="缺少 query 参数。")
        top_k = int(args.get("top_k", 3))
        site = args.get("site")
        published_after = args.get("published_after")
        live = bool(args.get("live", False))
        report = await researcher.deep_research(
            query,
            top_k=max(1, min(top_k, 6)),
            published_after=str(published_after) if published_after else None,
            site=str(site) if site else None,
            live=live,
            token=token,
        )
        return ToolResult(
            name="web_research",
            ok=bool(report.sources),
            summary=report.extracted_context or f"深度调研「{query}」未检索到有效内容。",
            data=report.to_dict(),
            sources=[s.to_dict() for s in report.sources],
            credits=report.total_credits,
            latency_ms=report.latency_ms,
        )

    async def _web_time_machine(args: dict[str, Any], token: CancellationToken | None) -> ToolResult:
        as_of = str(args.get("as_of", "")).strip() or None
        url = str(args.get("url", "")).strip()
        query = str(args.get("query", "")).strip()
        if url:
            resp = await researcher.client.time_machine_fetch([url], as_of=as_of, token=token)
            page = resp.results[0] if resp.results else None
            if page and page.status == "ok":
                return ToolResult(
                    name="web_time_machine",
                    ok=True,
                    summary=f"历史快照 ({as_of or 'latest'}) — {page.title or page.url}\n\n{page.content[:5000]}",
                    sources=[{"title": page.title or page.url, "url": page.url, "snippet": page.content[:220], "fetched": True}],
                    latency_ms=resp.latency_ms,
                )
            return ToolResult(name="web_time_machine", ok=False, summary=f"未找到 {url} 的历史快照。", latency_ms=resp.latency_ms)
        if not query:
            return ToolResult(name="web_time_machine", ok=False, summary="请提供 query 或 url。")
        resp = await researcher.client.time_machine_search(query, as_of=as_of, max_results=5, token=token)
        sources = [
            {"title": r.title or r.url, "url": r.url, "snippet": r.best_snippet[:240], "published_at": r.published_at, "fetched": False}
            for r in resp.results
        ]
        summary = "\n\n".join(f"[{i}] {r.title}\nURL: {r.url}\n{r.best_snippet}" for i, r in enumerate(resp.results, 1))
        return ToolResult(
            name="web_time_machine",
            ok=True,
            summary=summary or "该时间点未检索到匹配快照。",
            sources=sources,
            latency_ms=resp.latency_ms,
        )

    registry.register(
        ToolSpec(
            name="web_search",
            description="使用 Keenable AI 浏览器实时搜索全网最新信息、新闻、文档或事实。",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词或自然语言问题"},
                    "mode": {"type": "string", "enum": ["realtime", "pro"], "description": "realtime 快速，pro 高质量"},
                    "site": {"type": "string", "description": "可选：限定域名，如 github.com"},
                    "published_after": {"type": "string", "description": "可选：发布时间过滤，如 7d 或 2026-01-01"},
                    "max_results": {"type": "integer", "description": "返回条数 1-10"},
                },
                "required": ["query"],
            },
            handler=_web_search,
            is_research=True,
        )
    )

    registry.register(
        ToolSpec(
            name="web_fetch",
            description="使用 Keenable AI 浏览器读取一个或多个网页的干净 Markdown 正文或定向提取答案。",
            parameters={
                "type": "object",
                "properties": {
                    "urls": {"type": "array", "items": {"type": "string"}, "description": "待读取的 http/https URL 列表"},
                    "prompt": {"type": "string", "description": "可选：针对网页的定向提取指令"},
                    "live": {"type": "boolean", "description": "是否强制实时抓取最新页面"},
                },
                "required": ["urls"],
            },
            handler=_web_fetch,
            is_research=True,
        )
    )

    registry.register(
        ToolSpec(
            name="web_research",
            description="使用 Keenable 执行深度联网调研（Pro 搜索 + 批量正文提取），适合复杂问题与对比分析。",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "需要深度调研的主题"},
                    "top_k": {"type": "integer", "description": "精读网页数量，默认 3"},
                    "site": {"type": "string", "description": "可选：限定站点"},
                    "published_after": {"type": "string", "description": "可选：时间过滤，如 30d"},
                    "live": {"type": "boolean", "description": "是否强制实时读取"},
                },
                "required": ["query"],
            },
            handler=_web_research,
            timeout_seconds=45.0,
            is_research=True,
        )
    )

    registry.register(
        ToolSpec(
            name="web_time_machine",
            description="使用 Keenable Time Machine 查询或读取某个历史时间点的网页快照（需要 API Key）。",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索词（与 url 二选一）"},
                    "url": {"type": "string", "description": "要回溯的网页 URL（与 query 二选一）"},
                    "as_of": {"type": "string", "description": "目标日期或 RFC3339 时间，如 2025-01-01"},
                },
            },
            handler=_web_time_machine,
            is_research=True,
        )
    )
