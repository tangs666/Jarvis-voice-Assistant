"""Tests for SQLite WAL MemoryStore, FTS5 recall with CJK/punctuation, and exports."""

from __future__ import annotations

import json

from jarvis.memory.personas import detect_role_command
from jarvis.memory.store import MemoryStore


def test_persona_role_command_detection() -> None:
    assert detect_role_command("你现在是钢铁侠里的星期五") == "钢铁侠里的星期五"
    assert detect_role_command("扮演一名冷幽默的太空船长") == "一名冷幽默的太空船长"
    assert detect_role_command("你现在是AI吗？") is None
    assert detect_role_command("今天天气怎么样") is None


def test_sessions_messages_and_exports() -> None:
    store = MemoryStore(":memory:")
    s = store.create_session("测试会话", persona_id="jarvis")
    store.add_message(s.id, "user", "帮我查一下 Keenable")
    store.add_message(
        s.id,
        "assistant",
        "Keenable 是专为 AI Agent 打造的搜索引擎。",
        sources=[{"title": "Keenable", "url": "https://keenable.ai"}],
        latency_ms=120.5,
    )

    msgs = store.get_recent_messages(s.id, limit=10)
    assert len(msgs) == 2
    assert msgs[1].sources[0]["url"] == "https://keenable.ai"

    md = store.export_session_markdown(s.id)
    assert "Keenable" in md
    assert "https://keenable.ai" in md

    js = json.loads(store.export_session_json(s.id))
    assert len(js["messages"]) == 2
    store.close()


def test_facts_fts5_and_punctuation_safety() -> None:
    store = MemoryStore(":memory:")
    f1 = store.remember_fact("用户最喜欢的编程语言是 Python 和 Rust", category="preference")
    store.remember_fact("用户正在开发 Jarvis-voice-Assistant v3.0 项目", category="project")

    # Normal English search
    hits_en = store.recall_facts("Python")
    assert any(f.id == f1.id for f in hits_en)

    # Punctuation-heavy query must never crash FTS5
    hits_punct = store.recall_facts('Jarvis-voice-Assistant: "v3.0" * (test)?')
    assert len(hits_punct) >= 1

    # CJK substring fallback safety
    hits_zh = store.recall_facts("编程语言")
    assert any(f.id == f1.id for f in hits_zh)

    assert store.delete_fact(f1.id) is True
    assert store.delete_fact(f1.id) is False
    store.close()
