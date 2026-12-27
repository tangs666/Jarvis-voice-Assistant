"""Local intelligence archive: file extraction, overlapping chunking, deduplicated import, and /archive CLI."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
from pathlib import Path
from typing import Any

from jarvis.memory.store import MemoryStore

logger = logging.getLogger(__name__)

SUPPORTED_EXTS = frozenset({".txt", ".md", ".markdown", ".csv", ".json", ".log", ".docx", ".pdf"})
_TEXT_EXTS = frozenset({".txt", ".md", ".markdown", ".csv", ".json", ".log"})
_SKIP_DIRS = frozenset({".git", ".venv", "__pycache__", "node_modules", "旧版糖果"})
_MAX_TEXT_FILE_BYTES = 5 * 1024 * 1024
_MAX_PDF_PAGES = 500
_MAX_CHUNKS_PER_FILE = 1500
_MAX_EMBED_CHUNKS_PER_IMPORT = 500
_SENTENCE_END_CHARS = frozenset("。！？；.!?\n")


def extract_text_from_file(path: Path) -> str:
    """Extract plain text from supported text/markdown/docx/pdf files."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in SUPPORTED_EXTS:
        raise ValueError(f"不支持的文件类型：{ext or '无后缀'}")

    if ext in _TEXT_EXTS:
        size = p.stat().st_size
        if size > _MAX_TEXT_FILE_BYTES:
            raise ValueError("文件超过 5MB 上限")
        raw = p.read_bytes()
        for enc in ("utf-8-sig", "utf-8", "gbk"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="ignore")

    if ext == ".docx":
        from docx import Document

        doc = Document(str(p))
        parts: list[str] = []
        for para in doc.paragraphs:
            t = para.text.strip()
            if t:
                parts.append(t)
        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                line = " | ".join(c for c in cells if c)
                if line:
                    parts.append(line)
        return "\n".join(parts)

    if ext == ".pdf":
        import fitz

        doc = fitz.open(str(p))
        pages: list[str] = []
        try:
            page_limit = min(len(doc), _MAX_PDF_PAGES)
            for idx in range(page_limit):
                txt = (doc[idx].get_text() or "").strip()
                if txt:
                    pages.append(txt)
        finally:
            doc.close()
        return "\n".join(pages)

    raise ValueError(f"不支持的文件类型：{ext}")


def chunk_text(text: str, target_size: int = 450, overlap: int = 60) -> list[str]:
    """Split text into overlapping chunks preferring paragraph/sentence boundaries."""
    cleaned = re.sub(r"\r\n?", "\n", text or "")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if not cleaned:
        return []

    target = max(50, int(target_size))
    ov = max(0, min(int(overlap), target // 2))
    n = len(cleaned)
    chunks: list[str] = []
    start = 0

    while start < n and len(chunks) < _MAX_CHUNKS_PER_FILE:
        if start + target >= n:
            end = n
        else:
            max_end = min(n, start + target)
            min_break = start + max(1, int(target * 0.55))
            end = max_end

            # 1. Prefer paragraph break (\n\n) near target_size
            para_pos = cleaned.rfind("\n\n", min_break, max_end)
            if para_pos != -1:
                end = para_pos + 2
            else:
                # 2. Prefer single newline
                nl_pos = cleaned.rfind("\n", min_break, max_end)
                if nl_pos != -1:
                    end = nl_pos + 1
                else:
                    # 3. Prefer sentence-ending punctuation
                    best_punct = -1
                    for pos in range(max_end - 1, min_break - 1, -1):
                        if cleaned[pos] in _SENTENCE_END_CHARS:
                            best_punct = pos + 1
                            break
                    if best_punct != -1:
                        end = best_punct

        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)

        if end >= n:
            break
        start = max(start + 1, end - ov)

    if start < n:
        logger.warning("archive chunk_text truncated at %d chunks (remaining chars=%d)", _MAX_CHUNKS_PER_FILE, n - start)
    return chunks


def _collect_files(target: Path, *, max_files: int) -> tuple[list[Path], bool]:
    if target.is_file():
        return [target], True
    files: list[Path] = []
    for root, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for fname in sorted(filenames):
            files.append(Path(root) / fname)
            if len(files) >= max_files:
                return files, False
    return files, False


def import_path(store: MemoryStore, path: str | Path, *, max_files: int = 200) -> dict[str, Any]:
    """Import a file or directory recursively into MemoryStore archive tables with SHA256 dedup."""
    target = Path(path)
    if not target.exists():
        return {"imported_docs": 0, "chunks": 0, "skipped": 0, "errors": [f"路径不存在：{target}"]}

    candidates, single_file = _collect_files(target, max_files=max(1, int(max_files)))
    imported_docs = 0
    total_chunks = 0
    skipped = 0
    errors: list[str] = []
    chunks_to_embed: list[tuple[int, str]] = []

    for fpath in candidates:
        ext = fpath.suffix.lower()
        if ext not in SUPPORTED_EXTS:
            skipped += 1
            if single_file:
                errors.append(f"{fpath.name}: 不支持的文件类型：{ext or '无后缀'}")
            continue
        try:
            raw_bytes = fpath.read_bytes()
            content_hash = hashlib.sha256(raw_bytes).hexdigest()
            text = extract_text_from_file(fpath)
            pieces = chunk_text(text)
            if not pieces:
                skipped += 1
                continue
            doc_id, created = store.add_document(
                path=str(fpath.resolve()),
                title=fpath.name,
                kind=ext.lstrip("."),
                content_hash=content_hash,
                size_bytes=len(raw_bytes),
            )
            if not created or doc_id <= 0:
                skipped += 1
                continue
            imported_docs += 1
            for idx, piece in enumerate(pieces):
                cid = store.add_doc_chunk(doc_id, idx, piece)
                total_chunks += 1
                if len(chunks_to_embed) < _MAX_EMBED_CHUNKS_PER_IMPORT:
                    chunks_to_embed.append((cid, piece))
        except Exception as exc:
            errors.append(f"{fpath.name}: {exc}")

    # Best-effort embedding calculation for newly imported chunks (never fail import)
    if chunks_to_embed and store.embed_enabled and store.embedder is not None:
        try:
            for start in range(0, len(chunks_to_embed), 16):
                batch = chunks_to_embed[start : start + 16]
                vecs, model = store._call_embedder([txt for _cid, txt in batch])
                if not vecs or len(vecs) != len(batch):
                    break
                for (cid, _txt), vec in zip(batch, vecs):
                    store.add_chunk_embedding(cid, vec, model)
        except Exception:
            pass

    return {
        "imported_docs": imported_docs,
        "chunks": total_chunks,
        "skipped": skipped,
        "errors": errors,
    }


def build_archive_answer_snippets(results: list[dict[str, Any]], max_chars: int = 140) -> str:
    """Format archive search results into citation-tagged lines."""
    lines: list[str] = []
    limit = max(20, int(max_chars))
    for item in results:
        title = str(item.get("title") or "未知文档")
        chunk_idx = int(item.get("chunk_index", 0) or 0)
        body = re.sub(r"\s+", " ", str(item.get("content") or "")).strip()
        if len(body) > limit:
            body = body[:limit] + "…"
        lines.append(f"【来源：《{title}》 片段#{chunk_idx}】{body}")
    return "\n".join(lines)


def _strip_outer_quotes(raw: str) -> str:
    s = (raw or "").strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1].strip()
    return s


_ARCHIVE_USAGE = (
    "用法：\n"
    "- `/archive import <文件或目录路径>` — 导入本地 txt/md/docx/pdf 等资料\n"
    "- `/archive list` — 查看已导入的档案列表\n"
    "- `/archive search <查询词>` — 带出处检索档案片段\n"
    "- `/archive forget <文档ID>` — 删除指定档案及其全部片段"
)


async def run_archive_command(store: MemoryStore, raw_args: str) -> str:
    """Async command handler for `/archive <import|list|search|forget>`."""
    cleaned = (raw_args or "").strip()
    if not cleaned:
        return _ARCHIVE_USAGE

    parts = cleaned.split(maxsplit=1)
    sub = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""

    if sub == "import":
        target_str = _strip_outer_quotes(rest)
        if not target_str or not Path(target_str).exists():
            return "路径不存在，请给文件或文件夹的完整路径。"
        stats = await asyncio.to_thread(import_path, store, target_str)
        msg = (
            f"档案导入完成：新增 {stats['imported_docs']} 个文档、"
            f"{stats['chunks']} 个片段，跳过 {stats['skipped']} 个重复/不支持文件。"
        )
        errs = stats.get("errors") or []
        if errs:
            preview = "；".join(str(e) for e in errs[:2])
            msg += f"\n注意：{preview}"
        return msg

    if sub == "list":
        docs = await asyncio.to_thread(store.list_documents, 20)
        if not docs:
            return "档案库还是空的，可以用 /archive import <文件或目录路径> 导入资料。"
        lines = [
            f"- #{d['id']} {d['title']}（{d['kind']}，{d['chunk_count']} 个片段）{d['path']}"
            for d in docs
        ]
        return "\n".join(lines)

    if sub == "search":
        query = rest.strip()
        if not query:
            return "用法：`/archive search <查询词>`"
        results = await asyncio.to_thread(store.search_archive_chunks, query, limit=5)
        if not results:
            return "档案库里没有找到相关内容。"
        return build_archive_answer_snippets(results)

    if sub == "forget":
        id_str = rest.strip().lstrip("#")
        if not id_str or not id_str.isdigit():
            return "请提供有效的整数文档 ID，例如：`/archive forget 1`"
        doc_id = int(id_str)
        deleted = await asyncio.to_thread(store.delete_document, doc_id)
        if deleted:
            return f"已删除档案 #{doc_id} 及其全部片段。"
        return f"未找到档案 #{doc_id}。"

    return _ARCHIVE_USAGE
