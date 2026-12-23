"""Local document intelligence: PDF (PyMuPDF), DOCX (python-docx), code/text, and images."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path

_TEXT_SUFFIXES = {
    ".txt", ".md", ".markdown", ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".csv", ".log", ".html", ".css", ".sql", ".sh", ".ps1", ".rs",
    ".go", ".java", ".c", ".cpp", ".h", ".hpp", ".xml",
}
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


@dataclass(frozen=True)
class DocumentContext:
    path: str
    filename: str
    kind: str  # "pdf" | "docx" | "text" | "image"
    text: str = ""
    page_count: int = 0
    image_b64: str | None = None
    truncated: bool = False


def read_local_document(path: str | Path, *, max_chars: int = 16000) -> DocumentContext:
    """Extract clean readable text or image payload from a local file."""
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在: {p}")

    ext = p.suffix.lower()
    if ext == ".pdf":
        import fitz

        doc = fitz.open(str(p))
        pages = [page.get_text("text") for page in doc]
        full = "\n\n".join(pages).strip()
        truncated = len(full) > max_chars
        return DocumentContext(
            path=str(p),
            filename=p.name,
            kind="pdf",
            text=full[:max_chars],
            page_count=len(doc),
            truncated=truncated,
        )

    if ext == ".docx":
        from docx import Document

        doc = Document(str(p))
        parts = [para.text for para in doc.paragraphs if para.text.strip()]
        full = "\n".join(parts).strip()
        truncated = len(full) > max_chars
        return DocumentContext(
            path=str(p),
            filename=p.name,
            kind="docx",
            text=full[:max_chars],
            page_count=max(1, len(parts) // 30),
            truncated=truncated,
        )

    if ext in _IMAGE_SUFFIXES:
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        return DocumentContext(
            path=str(p),
            filename=p.name,
            kind="image",
            text=f"[图像附件: {p.name}]",
            image_b64=b64,
        )

    if ext in _TEXT_SUFFIXES or ext == "":
        raw = p.read_text(encoding="utf-8", errors="ignore")
        truncated = len(raw) > max_chars
        return DocumentContext(
            path=str(p),
            filename=p.name,
            kind="text",
            text=raw[:max_chars],
            truncated=truncated,
        )

    raise ValueError(f"暂不支持解析的文件类型: {ext}")
