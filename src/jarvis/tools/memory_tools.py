"""Long-term SQLite memory and local archive tools for the agent."""

from __future__ import annotations

import asyncio
from typing import Any

from jarvis.core.cancellation import CancellationToken
from jarvis.memory.archive import build_archive_answer_snippets
from jarvis.memory.store import MemoryStore
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec


def register_memory_tools(registry: ToolRegistry, store: MemoryStore) -> None:
    """Register persistent memory and local archive tools backed by SQLite FTS5."""

    async def _remember_fact(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        content = str(args.get("content", "")).strip()
        category = str(args.get("category", "preference")).strip() or "general"
        if not content:
            return ToolResult(name="remember_fact", ok=False, summary="记忆内容不能为空。")
        fact = store.remember_fact(content, category=category, source="agent")
        return ToolResult(
            name="remember_fact",
            ok=True,
            summary=f"已写入长期记忆 [#{fact.id}/{fact.category}]：{fact.content}",
        )

    async def _recall_memory(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        query = str(args.get("query", "")).strip()
        limit = int(args.get("limit", 5))
        facts = store.recall_facts(query, limit=max(1, min(limit, 15)))
        if not facts:
            return ToolResult(name="recall_memory", ok=True, summary="未检索到相关长期记忆。")
        lines = [f"- [#{f.id}/{f.category}] {f.content}" for f in facts]
        return ToolResult(name="recall_memory", ok=True, summary="\n".join(lines))

    async def _search_archive(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        query = str(args.get("query", "")).strip()
        if not query:
            return ToolResult(name="search_archive", ok=False, summary="检索词不能为空。")
        limit = max(1, min(int(args.get("limit", 5) or 5), 15))
        results = await asyncio.to_thread(store.search_archive_chunks, query, limit=limit)
        if not results:
            return ToolResult(name="search_archive", ok=True, summary="未在档案库中检索到相关内容。")
        return ToolResult(
            name="search_archive",
            ok=True,
            summary=build_archive_answer_snippets(results),
        )

    registry.register(
        ToolSpec(
            name="remember_fact",
            description="将用户的重要偏好、背景信息或长期指令保存到 SQLite 长期记忆。",
            parameters={
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "要记住的事实内容"},
                    "category": {"type": "string", "description": "分类，如 preference / project / profile"},
                },
                "required": ["content"],
            },
            handler=_remember_fact,
        )
    )
    registry.register(
        ToolSpec(
            name="recall_memory",
            description="从长期记忆库中搜索与当前问题相关的历史偏好或事实。",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索关键词"},
                    "limit": {"type": "integer", "description": "最多返回条数"},
                },
                "required": ["query"],
            },
            handler=_recall_memory,
        )
    )
    registry.register(
        ToolSpec(
            name="search_archive",
            description="检索用户本地导入的档案/笔记资料库，返回带来源标题和片段号的原文片段，回答时须标注来源。",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要检索的内容"},
                    "limit": {"type": "integer", "description": "最多返回条数，默认5"},
                },
                "required": ["query"],
            },
            handler=_search_archive,
        )
    )
