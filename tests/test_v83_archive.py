"""Batch 3 unit tests: local archive extraction, chunking, deduplicated import, /archive CLI, and search_archive tool."""

from __future__ import annotations

from pathlib import Path

import fitz
import pytest
from docx import Document

from jarvis.memory.archive import (
    build_archive_answer_snippets,
    chunk_text,
    extract_text_from_file,
    import_path,
    run_archive_command,
)
from jarvis.memory.store import MemoryStore
from jarvis.tools.memory_tools import register_memory_tools
from jarvis.tools.registry import ToolRegistry


def test_chunk_text_overlap_bounds_and_empty() -> None:
    assert chunk_text("") == []
    assert chunk_text("   \n\n  ") == []

    # Build a long structured text (> 1000 chars)
    sentences = [f"第{i:02d}段：这是用于验证档案库切块与滑动重叠逻辑的测试句子内容。" for i in range(1, 50)]
    long_text = "\n".join(sentences)
    chunks = chunk_text(long_text, target_size=300, overlap=50)
    assert len(chunks) >= 3
    for ch in chunks:
        assert ch.strip() != ""
        assert len(ch) <= 320

    # Verify overlap: tail snippet of chunk 0 appears at start of chunk 1
    tail_probe = chunks[0][-25:].strip()
    assert tail_probe
    assert tail_probe in chunks[1][:100]


def test_import_utf8_and_gbk_dedup_and_search(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "archive.db", embed_enabled=False)
    try:
        utf8_file = tmp_path / "notes_utf8.md"
        utf8_file.write_text("# 架构备忘\n\n贾维斯全双工档案库支持本地离线检索与精确出处标注。", encoding="utf-8")

        gbk_file = tmp_path / "notes_gbk.txt"
        gbk_file.write_bytes("老式编码文件：支持中文 GBK 编码解析不乱码，包含火星探测计划关键数据。".encode("gbk"))

        res1 = import_path(store, utf8_file)
        assert res1["imported_docs"] == 1
        assert res1["chunks"] > 0
        assert res1["errors"] == []

        # Duplicate import must skip without doubling chunks
        res_dup = import_path(store, utf8_file)
        assert res_dup["imported_docs"] == 0
        assert res_dup["skipped"] >= 1
        docs = store.list_documents()
        assert len(docs) == 1
        assert docs[0]["chunk_count"] == res1["chunks"]

        # GBK file decodes cleanly and is searchable
        res_gbk = import_path(store, gbk_file)
        assert res_gbk["imported_docs"] == 1
        assert res_gbk["errors"] == []

        hits_u = store.search_archive_chunks("离线检索", limit=5)
        assert len(hits_u) >= 1
        assert hits_u[0]["title"] == "notes_utf8.md"
        assert "chunk_index" in hits_u[0] and "score" in hits_u[0]

        hits_g = store.search_archive_chunks("火星探测计划", limit=5)
        assert len(hits_g) >= 1
        assert hits_g[0]["title"] == "notes_gbk.txt"
        assert "不乱码" in hits_g[0]["content"]
    finally:
        store.close()


def test_import_docx_pdf_and_unsupported_ext(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "formats.db", embed_enabled=False)
    try:
        # Generate .docx with 2 Chinese paragraphs
        docx_path = tmp_path / "report.docx"
        doc = Document()
        doc.add_paragraph("第一段：量子通信卫星实验取得阶段性突破。")
        doc.add_paragraph("第二段：地面接收站已完成光学链路校准。")
        doc.save(str(docx_path))

        res_docx = import_path(store, docx_path)
        assert res_docx["imported_docs"] == 1
        assert res_docx["chunks"] >= 1
        hits_docx = store.search_archive_chunks("光学链路校准", limit=5)
        assert len(hits_docx) >= 1
        assert hits_docx[0]["title"] == "report.docx"

        # Generate .pdf using PyMuPDF (fitz)
        pdf_path = tmp_path / "brief.pdf"
        pdf_doc = fitz.open()
        page = pdf_doc.new_page()
        page.insert_text((72, 72), "Hello Archive 12345")
        pdf_doc.save(str(pdf_path))
        pdf_doc.close()

        res_pdf = import_path(store, pdf_path)
        assert res_pdf["imported_docs"] == 1
        assert res_pdf["chunks"] >= 1
        hits_pdf = store.search_archive_chunks("Hello Archive", limit=5)
        assert len(hits_pdf) >= 1
        assert hits_pdf[0]["title"] == "brief.pdf"
        assert "12345" in hits_pdf[0]["content"]

        # Unsupported extension handled gracefully without uncaught exception
        bad_file = tmp_path / "binary.xyz"
        bad_file.write_bytes(b"\x00\x01\x02")
        res_bad = import_path(store, bad_file)
        assert res_bad["imported_docs"] == 0
        assert res_bad["skipped"] >= 1 or len(res_bad["errors"]) >= 1
        assert any(".xyz" in e or "不支持" in e for e in res_bad["errors"])

        with pytest.raises(ValueError, match="不支持"):
            extract_text_from_file(bad_file)
    finally:
        store.close()


@pytest.mark.asyncio
async def test_run_archive_command_full_lifecycle(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "cmd.db", embed_enabled=False)
    try:
        # Empty list & usage
        assert "空的" in await run_archive_command(store, "list")
        assert "/archive import" in await run_archive_command(store, "")
        assert "路径不存在" in await run_archive_command(store, f'import "{tmp_path / "missing.txt"}"')

        note = tmp_path / "project_plan.txt"
        note.write_text("项目代号：苍穹计划。核心指标是端到端延迟低于 300 毫秒。", encoding="utf-8")

        imp_reply = await run_archive_command(store, f'import "{note}"')
        assert "新增 1 个文档" in imp_reply

        list_reply = await run_archive_command(store, "list")
        assert "project_plan.txt" in list_reply

        search_reply = await run_archive_command(store, "search 苍穹计划")
        assert "【来源：《project_plan.txt》 片段#0】" in search_reply
        assert "300 毫秒" in search_reply

        # Invalid forget id
        bad_forget = await run_archive_command(store, "forget abc")
        assert "整数" in bad_forget

        # Valid forget removes document & chunks
        doc_id = store.list_documents()[0]["id"]
        forget_reply = await run_archive_command(store, f"forget {doc_id}")
        assert f"已删除档案 #{doc_id}" in forget_reply

        assert store.list_documents() == []
        assert "没有找到" in await run_archive_command(store, "search 苍穹计划")
    finally:
        store.close()


@pytest.mark.asyncio
async def test_search_archive_tool_registration_and_vector_hybrid(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "tool.db", embed_enabled=False)
    try:
        doc_id, created = store.add_document(str(tmp_path / "memo.md"), "memo.md", "md", "hash_memo_1", 128)
        assert created is True
        cid = store.add_doc_chunk(doc_id, 0, "太阳帆飞船计划于明年秋季发射升空。")
        store.add_chunk_embedding(cid, [1.0, 0.0, 0.0, 0.0], "stub")

        # Vector query_vec finds chunk even with zero keyword overlap
        vec_hits = store.search_archive_chunks("航天器启程日期", limit=3, query_vec=[1.0, 0.0, 0.0, 0.0])
        assert len(vec_hits) == 1
        assert vec_hits[0]["chunk_id"] == cid
        assert "【来源：《memo.md》 片段#0】" in build_archive_answer_snippets(vec_hits)

        registry = ToolRegistry()
        register_memory_tools(registry, store)
        spec = registry.get("search_archive")
        assert spec is not None
        assert spec.parameters.get("required") == ["query"]

        bad_res = await spec.handler({"query": "   "}, None)
        assert bad_res.ok is False

        ok_res = await spec.handler({"query": "太阳帆飞船"}, None)
        assert ok_res.ok is True
        assert "【来源：《memo.md》 片段#0】" in ok_res.summary
    finally:
        store.close()
