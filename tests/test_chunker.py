"""Tests for streaming SentenceChunker and Markdown speech sanitizer."""

from __future__ import annotations

from jarvis.audio.chunker import SentenceChunker, sanitize_for_speech


def test_sanitize_for_speech() -> None:
    raw = "## 标题\n请看 [Keenable官网](https://keenable.ai) 或 https://example.com **重点** `code` [1]\n```python\nprint(1)\n```"
    clean = sanitize_for_speech(raw)
    assert "https://" not in clean
    assert "**" not in clean
    assert "`" not in clean
    assert "[1]" not in clean
    assert "Keenable官网" in clean
    assert "print(1)" not in clean


def test_sentence_chunker_chinese_and_english() -> None:
    chunker = SentenceChunker(min_chars=6, max_chars=80)
    out: list[str] = []
    for piece in ["你好，我是", "贾维斯。", "今天天气", "非常好！", "Dr. Smith is ", "coming home. ", "Ready"]:
        out.extend(chunker.push(piece))
    tail = chunker.flush()
    if tail:
        out.append(tail)

    assert "你好，我是贾维斯。" in out[0]
    assert any("今天天气非常好！" in s for s in out)
    assert any("Dr. Smith is coming home." in s for s in out)
    assert out[-1] == "Ready"


def test_sentence_chunker_numbering_safe() -> None:
    chunker = SentenceChunker(min_chars=3, max_chars=120)
    out = chunker.push("1. 第一条内容非常重要。")
    assert len(out) == 1
    assert "第一条内容非常重要。" in out[0]


def test_sentence_chunker_long_sentence_soft_split() -> None:
    chunker = SentenceChunker(min_chars=8, max_chars=30)
    long_text = "这是一段非常非常非常长的中文输出内容，用来测试流式语音分句器是否能够在超长时自动切分以降低首音延迟。"
    out = chunker.push(long_text)
    tail = chunker.flush()
    if tail:
        out.append(tail)
    assert len(out) >= 2
