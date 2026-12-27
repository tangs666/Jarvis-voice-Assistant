"""SQLite WAL memory store with FTS5 long-term fact recall and session export."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from jarvis.memory.embeddings import HashEmbedder, LocalEmbedder, l2_normalize


@dataclass
class SessionRecord:
    id: str
    title: str
    persona_id: str
    created_at: float
    updated_at: float


@dataclass
class MessageRecord:
    id: int
    session_id: str
    role: str
    content: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    latency_ms: float = 0.0
    created_at: float = 0.0


@dataclass
class FactRecord:
    id: int
    category: str
    content: str
    source: str
    created_at: float
    updated_at: float
    deduped: bool = False


_FTS_TOKEN_RE = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)


def _sanitize_fts_query(query: str) -> str:
    tokens = _FTS_TOKEN_RE.findall(query.strip())
    if not tokens:
        return ""
    return " OR ".join(f'"{tok}"' for tok in tokens[:12])


_FACT_KEY_SPACE_RE = re.compile(r"[\s\u3000]+")
_FACT_KEY_PUNCT_RE = re.compile(r"[，。！？、；：,.!?;:\"'“”‘’（）()\[\]【】{}<>《》\-—_~·…]+")


def _normalize_fact_key(text: str) -> str:
    s = unicodedata.normalize("NFKC", str(text or "")).strip().lower()
    s = _FACT_KEY_SPACE_RE.sub("", s)
    s = _FACT_KEY_PUNCT_RE.sub("", s)
    return s


class MemoryStore:
    """Thread-safe SQLite storage with WAL mode and FTS5 long-term memory search."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        embedder: Any | None = None,
        embed_enabled: bool = True,
        embed_base_url: str = "",
        embed_model: str = "nomic-embed-text",
        embed_timeout_s: float = 2.5,
        embed_fallback_hash: bool = True,
        vector_candidate_limit: int = 30,
        hybrid_rrf_k: int = 60,
    ) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._fts_enabled = False
        self._doc_fts_enabled = False
        self.embed_enabled = bool(embed_enabled)
        self._embedder: Any | None = embedder
        self._embed_base_url = (embed_base_url or "").strip()
        self._embed_model = (embed_model or "nomic-embed-text").strip()
        self._embed_timeout_s = float(embed_timeout_s)
        self._embed_fallback_hash = bool(embed_fallback_hash)
        self._vector_candidate_limit = max(5, int(vector_candidate_limit))
        self._hybrid_rrf_k = max(10, int(hybrid_rrf_k))
        self._init_schema()

    @property
    def embedder(self) -> Any | None:
        if not self.embed_enabled:
            return None
        if self._embedder is None:
            if str(self.db_path) == ":memory:" and not self._embed_base_url:
                self._embedder = HashEmbedder()
            else:
                self._embedder = LocalEmbedder(
                    base_url=self._embed_base_url or "http://localhost:11434",
                    model=self._embed_model,
                    timeout_s=self._embed_timeout_s,
                    fallback_hash=self._embed_fallback_hash,
                )
        return self._embedder

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    persona_id TEXT NOT NULL DEFAULT 'jarvis',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tool_calls_json TEXT NOT NULL DEFAULT '[]',
                    sources_json TEXT NOT NULL DEFAULT '[]',
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    created_at REAL NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_session_id ON messages(session_id, id)"
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'general',
                    content TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'user',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS fact_embeddings (
                    fact_id INTEGER PRIMARY KEY,
                    model TEXT NOT NULL,
                    dim INTEGER NOT NULL,
                    vec BLOB NOT NULL,
                    updated_at REAL NOT NULL,
                    FOREIGN KEY (fact_id) REFERENCES facts(id) ON DELETE CASCADE
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS usage_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    provider TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    credits REAL NOT NULL DEFAULT 0.0,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                )
                """
            )
            try:
                cur.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
                        content,
                        category,
                        content='facts',
                        content_rowid='id',
                        tokenize='unicode61'
                    )
                    """
                )
                self._fts_enabled = True
            except sqlite3.OperationalError:
                self._fts_enabled = False

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT NOT NULL,
                    title TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    content_hash TEXT NOT NULL UNIQUE,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS doc_chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id INTEGER NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    FOREIGN KEY (doc_id) REFERENCES documents(id) ON DELETE CASCADE
                )
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_doc_chunks_doc_id ON doc_chunks(doc_id, chunk_index)"
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS chunk_embeddings (
                    chunk_id INTEGER PRIMARY KEY,
                    model TEXT NOT NULL,
                    dim INTEGER NOT NULL,
                    vec BLOB NOT NULL,
                    updated_at REAL NOT NULL,
                    FOREIGN KEY (chunk_id) REFERENCES doc_chunks(id) ON DELETE CASCADE
                )
                """
            )
            try:
                cur.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS doc_chunks_fts USING fts5(
                        content,
                        content='doc_chunks',
                        content_rowid='id',
                        tokenize='unicode61'
                    )
                    """
                )
                self._doc_fts_enabled = True
            except sqlite3.OperationalError:
                self._doc_fts_enabled = False
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._conn.close()

    # ---------- Sessions ----------
    def create_session(self, title: str = "新对话", persona_id: str = "jarvis") -> SessionRecord:
        now = time.time()
        sid = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions (id, title, persona_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (sid, title, persona_id, now, now),
            )
            self._conn.commit()
        return SessionRecord(id=sid, title=title, persona_id=persona_id, created_at=now, updated_at=now)

    def ensure_latest_session(self, persona_id: str = "jarvis") -> SessionRecord:
        sessions = self.list_sessions(limit=1)
        if sessions:
            return sessions[0]
        return self.create_session(title="默认会话", persona_id=persona_id)

    def list_sessions(self, limit: int = 20) -> list[SessionRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, persona_id, created_at, updated_at FROM sessions ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            SessionRecord(
                id=r["id"],
                title=r["title"],
                persona_id=r["persona_id"],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
            )
            for r in rows
        ]

    def clear_session(self, session_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            self._conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (time.time(), session_id))
            self._conn.commit()

    # ---------- Messages ----------
    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        tool_calls: list[dict[str, Any]] | None = None,
        sources: list[dict[str, Any]] | None = None,
        latency_ms: float = 0.0,
    ) -> MessageRecord:
        now = time.time()
        tc_json = json.dumps(tool_calls or [], ensure_ascii=False)
        src_json = json.dumps(sources or [], ensure_ascii=False)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO messages (session_id, role, content, tool_calls_json, sources_json, latency_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, role, content, tc_json, src_json, float(latency_ms), now),
            )
            self._conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
            self._conn.commit()
            msg_id = int(cur.lastrowid or 0)
        return MessageRecord(
            id=msg_id,
            session_id=session_id,
            role=role,
            content=content,
            tool_calls=list(tool_calls or []),
            sources=list(sources or []),
            latency_ms=float(latency_ms),
            created_at=now,
        )

    def get_recent_messages(self, session_id: str, limit: int = 20) -> list[MessageRecord]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, session_id, role, content, tool_calls_json, sources_json, latency_ms, created_at
                FROM (
                    SELECT * FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?
                ) sub
                ORDER BY id ASC
                """,
                (session_id, limit),
            ).fetchall()
        result: list[MessageRecord] = []
        for r in rows:
            try:
                tc = json.loads(r["tool_calls_json"])
            except Exception:
                tc = []
            try:
                srcs = json.loads(r["sources_json"])
            except Exception:
                srcs = []
            result.append(
                MessageRecord(
                    id=r["id"],
                    session_id=r["session_id"],
                    role=r["role"],
                    content=r["content"],
                    tool_calls=tc if isinstance(tc, list) else [],
                    sources=srcs if isinstance(srcs, list) else [],
                    latency_ms=float(r["latency_ms"]),
                    created_at=float(r["created_at"]),
                )
            )
        return result

    # ---------- Long-term Facts (FTS5 + Vector Hybrid Recall) ----------
    def _call_embedder(self, texts: list[str]) -> tuple[list[np.ndarray] | None, str]:
        emb = self.embedder
        if emb is None or not texts:
            return None, ""
        default_model = str(getattr(emb, "model_name", "") or self._embed_model or "embed")
        try:
            if hasattr(emb, "embed"):
                res = emb.embed(texts)
                if isinstance(res, tuple) and len(res) == 2:
                    vecs, model = res
                else:
                    vecs, model = res, default_model
            elif hasattr(emb, "embed_texts"):
                vecs = emb.embed_texts(texts)
                model = default_model
            else:
                return None, ""
            if vecs is None or len(vecs) != len(texts):
                return None, str(model or default_model)
            normed = [l2_normalize(v) for v in vecs]
            if any(v.size == 0 for v in normed):
                return None, str(model or default_model)
            return normed, str(model or default_model)
        except Exception:
            return None, default_model

    def upsert_fact_embedding(self, fact_id: int, vec: Any, model: str) -> None:
        arr = l2_normalize(vec)
        if arr.size == 0:
            return
        blob = arr.astype(np.float32).tobytes()
        now = time.time()
        with self._lock:
            if self._closed:
                return
            self._conn.execute(
                """
                INSERT INTO fact_embeddings (fact_id, model, dim, vec, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(fact_id) DO UPDATE SET
                    model = excluded.model,
                    dim = excluded.dim,
                    vec = excluded.vec,
                    updated_at = excluded.updated_at
                """,
                (int(fact_id), str(model or "unknown"), int(arr.size), blob, now),
            )
            self._conn.commit()

    def get_facts_missing_embedding(self, limit: int = 20) -> list[tuple[int, str]]:
        if limit <= 0:
            return []
        with self._lock:
            if self._closed:
                return []
            rows = self._conn.execute(
                """
                SELECT f.id, f.content
                FROM facts f
                LEFT JOIN fact_embeddings e ON e.fact_id = f.id
                WHERE e.fact_id IS NULL
                ORDER BY f.updated_at DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [(int(r["id"]), str(r["content"])) for r in rows]

    def _embed_and_store(self, fact_id: int, content: str) -> bool:
        try:
            if self._closed or not self.embed_enabled:
                return False
            vecs, model = self._call_embedder([content])
            if not vecs:
                return False
            self.upsert_fact_embedding(fact_id, vecs[0], model)
            return True
        except Exception:
            return False

    def _backfill_missing_fact_embeddings(self, limit: int = 20) -> bool:
        missing = self.get_facts_missing_embedding(limit=limit)
        if not missing:
            return True
        texts = [content for _fid, content in missing]
        vecs, model = self._call_embedder(texts)
        if not vecs or len(vecs) != len(missing):
            return False
        for (fid, _content), vec in zip(missing, vecs):
            try:
                self.upsert_fact_embedding(fid, vec, model)
            except Exception:
                return False
        return True

    def remember_fact(self, content: str, category: str = "general", source: str = "user") -> FactRecord:
        text = content.strip()
        cat = category.strip() or "general"
        now = time.time()
        key = _normalize_fact_key(text)
        with self._lock:
            existing = None
            if key:
                rows = self._conn.execute(
                    "SELECT id, category, content, source, created_at, updated_at FROM facts ORDER BY id ASC"
                ).fetchall()
                for r in rows:
                    if _normalize_fact_key(r["content"]) == key:
                        existing = r
                        break
            if existing is not None:
                new_source = str(existing["source"])
                if new_source == "auto" and str(source) in ("user", "ui", "agent"):
                    new_source = str(source)
                self._conn.execute(
                    "UPDATE facts SET updated_at = ?, source = ? WHERE id = ?",
                    (now, new_source, int(existing["id"])),
                )
                self._conn.commit()
                return FactRecord(
                    id=int(existing["id"]),
                    category=str(existing["category"]),
                    content=str(existing["content"]),
                    source=new_source,
                    created_at=float(existing["created_at"]),
                    updated_at=now,
                    deduped=True,
                )

            cur = self._conn.execute(
                "INSERT INTO facts (category, content, source, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (cat, text, source, now, now),
            )
            fact_id = int(cur.lastrowid or 0)
            if self._fts_enabled:
                self._conn.execute(
                    "INSERT INTO facts_fts (rowid, content, category) VALUES (?, ?, ?)",
                    (fact_id, text, cat),
                )
            self._conn.commit()
        if self.embed_enabled and self.embedder is not None and not self._closed:
            t = threading.Thread(
                target=self._embed_and_store,
                args=(fact_id, text),
                daemon=True,
                name=f"jarvis-embed-fact-{fact_id}",
            )
            t.start()
        return FactRecord(
            id=fact_id,
            category=cat,
            content=text,
            source=source,
            created_at=now,
            updated_at=now,
            deduped=False,
        )

    def _keyword_recall_fact_rows(self, q: str, kw_limit: int) -> list[sqlite3.Row]:
        rows: list[sqlite3.Row] = []
        if self._fts_enabled:
            fts_q = _sanitize_fts_query(q)
            if fts_q:
                try:
                    rows = self._conn.execute(
                        """
                        SELECT f.id, f.category, f.content, f.source, f.created_at, f.updated_at
                        FROM facts_fts
                        JOIN facts f ON f.id = facts_fts.rowid
                        WHERE facts_fts MATCH ?
                        ORDER BY bm25(facts_fts)
                        LIMIT ?
                        """,
                        (fts_q, kw_limit),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []

        if not rows:
            # Fallback LIKE search (also catches CJK substrings not tokenized by unicode61)
            terms = [t for t in _FTS_TOKEN_RE.findall(q) if len(t) >= 2]
            if not terms:
                terms = [q[:20]]
            clauses = " OR ".join("content LIKE ? OR category LIKE ?" for _ in terms[:6])
            params: list[Any] = []
            for t in terms[:6]:
                like_t = f"%{t}%"
                params.extend([like_t, like_t])
            params.append(kw_limit)
            rows = self._conn.execute(
                f"""
                SELECT id, category, content, source, created_at, updated_at
                FROM facts
                WHERE {clauses}
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return rows

    def _vector_recall_fact_ids(self, q: str, *, query_vec: Any | None = None) -> list[int]:
        q_vec: np.ndarray | None = None
        if query_vec is not None:
            q_vec = l2_normalize(query_vec)
        elif self.embed_enabled and self.embedder is not None:
            if not self._backfill_missing_fact_embeddings(limit=20):
                return []
            vecs, _model = self._call_embedder([q])
            if not vecs:
                return []
            q_vec = vecs[0]
        else:
            return []

        if q_vec is None or q_vec.size == 0 or float(np.linalg.norm(q_vec)) <= 1e-12:
            return []

        with self._lock:
            if self._closed:
                return []
            emb_rows = self._conn.execute(
                "SELECT fact_id, dim, vec FROM fact_embeddings WHERE dim = ?",
                (int(q_vec.size),),
            ).fetchall()
        if not emb_rows:
            return []

        ids: list[int] = []
        vecs_list: list[np.ndarray] = []
        for r in emb_rows:
            arr = np.frombuffer(r["vec"], dtype=np.float32).copy()
            if arr.size != q_vec.size:
                continue
            ids.append(int(r["fact_id"]))
            vecs_list.append(arr)
        if not vecs_list:
            return []

        mat = np.vstack(vecs_list)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        valid = norms[:, 0] > 1e-12
        if not np.any(valid):
            return []
        mat = mat[valid] / norms[valid]
        valid_ids = [fid for fid, ok in zip(ids, valid) if ok]
        scores = mat @ q_vec
        order = np.argsort(-scores)
        out: list[int] = []
        for idx in order[: self._vector_candidate_limit]:
            if float(scores[int(idx)]) > 1e-6:
                out.append(valid_ids[int(idx)])
        return out

    def recall_facts(self, query: str, limit: int = 5, *, query_vec: Any | None = None) -> list[FactRecord]:
        if limit <= 0:
            return []
        q = query.strip()
        if not q:
            return self.list_facts(limit=limit)

        kw_limit = max(limit * 4, 20)
        with self._lock:
            kw_rows = self._keyword_recall_fact_rows(q, kw_limit)

        kw_ids = [int(r["id"]) for r in kw_rows]
        vec_ids = self._vector_recall_fact_ids(q, query_vec=query_vec)

        if not vec_ids:
            return [
                FactRecord(
                    id=r["id"],
                    category=r["category"],
                    content=r["content"],
                    source=r["source"],
                    created_at=float(r["created_at"]),
                    updated_at=float(r["updated_at"]),
                )
                for r in kw_rows[:limit]
            ]

        rrf_k = self._hybrid_rrf_k
        scores: dict[int, float] = {}
        kw_rank_map: dict[int, int] = {}
        vec_rank_map: dict[int, int] = {}
        for rank, fid in enumerate(kw_ids, start=1):
            scores[fid] = scores.get(fid, 0.0) + 1.0 / (rrf_k + rank)
            kw_rank_map[fid] = rank
        for rank, fid in enumerate(vec_ids, start=1):
            scores[fid] = scores.get(fid, 0.0) + 1.0 / (rrf_k + rank)
            vec_rank_map[fid] = rank

        inf = 10**9
        ranked_ids = sorted(
            scores.keys(),
            key=lambda fid: (-scores[fid], kw_rank_map.get(fid, inf), vec_rank_map.get(fid, inf)),
        )[:limit]
        if not ranked_ids:
            return []

        placeholders = ",".join("?" for _ in ranked_ids)
        with self._lock:
            fetched = self._conn.execute(
                f"SELECT id, category, content, source, created_at, updated_at FROM facts WHERE id IN ({placeholders})",
                ranked_ids,
            ).fetchall()
        by_id = {
            int(r["id"]): FactRecord(
                id=r["id"],
                category=r["category"],
                content=r["content"],
                source=r["source"],
                created_at=float(r["created_at"]),
                updated_at=float(r["updated_at"]),
            )
            for r in fetched
        }
        return [by_id[fid] for fid in ranked_ids if fid in by_id]

    def list_facts(self, limit: int = 50) -> list[FactRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, category, content, source, created_at, updated_at FROM facts ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            FactRecord(
                id=r["id"],
                category=r["category"],
                content=r["content"],
                source=r["source"],
                created_at=float(r["created_at"]),
                updated_at=float(r["updated_at"]),
            )
            for r in rows
        ]

    def delete_fact(self, fact_id: int) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT content, category FROM facts WHERE id = ?",
                (fact_id,),
            ).fetchone()
            if row is None:
                return False
            if self._fts_enabled:
                self._conn.execute(
                    "INSERT INTO facts_fts(facts_fts, rowid, content, category) VALUES('delete', ?, ?, ?)",
                    (fact_id, row["content"], row["category"]),
                )
            self._conn.execute("DELETE FROM fact_embeddings WHERE fact_id = ?", (fact_id,))
            self._conn.execute("DELETE FROM facts WHERE id = ?", (fact_id,))
            self._conn.commit()
            return True

    # ---------- Local Intelligence Archive (Documents & Chunks) ----------
    def add_document(
        self,
        path: str,
        title: str,
        kind: str,
        content_hash: str,
        size_bytes: int = 0,
    ) -> tuple[int, bool]:
        """Insert a document if content_hash is new. Returns (doc_id, created)."""
        now = time.time()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM documents WHERE content_hash = ?",
                (content_hash,),
            ).fetchone()
            if existing is not None:
                return int(existing["id"]), False
            try:
                cur = self._conn.execute(
                    """
                    INSERT INTO documents (path, title, kind, content_hash, size_bytes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (str(path), str(title), str(kind), str(content_hash), int(size_bytes), now, now),
                )
                self._conn.commit()
                return int(cur.lastrowid or 0), True
            except sqlite3.IntegrityError:
                existing = self._conn.execute(
                    "SELECT id FROM documents WHERE content_hash = ?",
                    (content_hash,),
                ).fetchone()
                return (int(existing["id"]), False) if existing is not None else (-1, False)

    def add_doc_chunk(
        self,
        doc_id: int,
        chunk_index: int,
        content: str,
        created_at: float | None = None,
    ) -> int:
        now = float(created_at) if created_at is not None else time.time()
        text = str(content or "")
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO doc_chunks (doc_id, chunk_index, content, created_at) VALUES (?, ?, ?, ?)",
                (int(doc_id), int(chunk_index), text, now),
            )
            chunk_id = int(cur.lastrowid or 0)
            if self._doc_fts_enabled:
                self._conn.execute(
                    "INSERT INTO doc_chunks_fts (rowid, content) VALUES (?, ?)",
                    (chunk_id, text),
                )
            self._conn.commit()
            return chunk_id

    def add_chunk_embedding(self, chunk_id: int, vec: Any, model: str) -> None:
        arr = l2_normalize(vec)
        if arr.size == 0:
            return
        blob = arr.astype(np.float32).tobytes()
        now = time.time()
        with self._lock:
            if self._closed:
                return
            self._conn.execute(
                """
                INSERT INTO chunk_embeddings (chunk_id, model, dim, vec, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(chunk_id) DO UPDATE SET
                    model = excluded.model,
                    dim = excluded.dim,
                    vec = excluded.vec,
                    updated_at = excluded.updated_at
                """,
                (int(chunk_id), str(model or "unknown"), int(arr.size), blob, now),
            )
            self._conn.commit()

    def list_documents(self, limit: int = 20) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT d.id, d.title, d.path, d.kind, d.size_bytes, d.created_at,
                       (SELECT COUNT(*) FROM doc_chunks c WHERE c.doc_id = d.id) AS chunk_count
                FROM documents d
                ORDER BY d.created_at DESC, d.id DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "title": str(r["title"]),
                "path": str(r["path"]),
                "kind": str(r["kind"]),
                "size_bytes": int(r["size_bytes"]),
                "created_at": float(r["created_at"]),
                "chunk_count": int(r["chunk_count"]),
            }
            for r in rows
        ]

    def get_document_chunks_count(self, doc_id: int) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM doc_chunks WHERE doc_id = ?",
                (int(doc_id),),
            ).fetchone()
        return int(row["cnt"]) if row is not None else 0

    def delete_document(self, doc_id: int) -> bool:
        with self._lock:
            doc = self._conn.execute("SELECT id FROM documents WHERE id = ?", (int(doc_id),)).fetchone()
            if doc is None:
                return False
            chunks = self._conn.execute(
                "SELECT id, content FROM doc_chunks WHERE doc_id = ?",
                (int(doc_id),),
            ).fetchall()
            self._conn.execute(
                "DELETE FROM chunk_embeddings WHERE chunk_id IN (SELECT id FROM doc_chunks WHERE doc_id = ?)",
                (int(doc_id),),
            )
            if self._doc_fts_enabled:
                for ch in chunks:
                    self._conn.execute(
                        "INSERT INTO doc_chunks_fts(doc_chunks_fts, rowid, content) VALUES('delete', ?, ?)",
                        (int(ch["id"]), str(ch["content"])),
                    )
            self._conn.execute("DELETE FROM doc_chunks WHERE doc_id = ?", (int(doc_id),))
            self._conn.execute("DELETE FROM documents WHERE id = ?", (int(doc_id),))
            self._conn.commit()
            return True

    def get_chunks_missing_embeddings(self, limit: int = 50) -> list[tuple[int, str]]:
        if limit <= 0:
            return []
        with self._lock:
            if self._closed:
                return []
            rows = self._conn.execute(
                """
                SELECT c.id, c.content
                FROM doc_chunks c
                LEFT JOIN chunk_embeddings e ON e.chunk_id = c.id
                WHERE e.chunk_id IS NULL
                ORDER BY c.id ASC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [(int(r["id"]), str(r["content"])) for r in rows]

    @staticmethod
    def _build_archive_like_terms(q: str) -> list[str]:
        terms: list[str] = []
        seen: set[str] = set()

        def _add(tok: str) -> None:
            t = tok.strip()
            if len(t) >= 2 and t not in seen:
                seen.add(t)
                terms.append(t)

        for tok in _FTS_TOKEN_RE.findall(q):
            _add(tok)
            # Extract 2~4 char sliding windows for long CJK phrases (unicode61 treats them as one token)
            cjk = "".join(ch for ch in tok if "\u4e00" <= ch <= "\u9fff")
            if len(cjk) >= 4:
                for win in (2, 3, 4):
                    if len(cjk) < win:
                        continue
                    step = max(1, (len(cjk) - win) // 2) if len(cjk) > win + 2 else 1
                    for idx in range(0, len(cjk) - win + 1, step):
                        _add(cjk[idx : idx + win])
                        if len(terms) >= 12:
                            break
                    if len(terms) >= 12:
                        break
        if not terms:
            stripped = q.strip()[:20]
            if stripped:
                terms.append(stripped)
        return terms[:8]

    def _keyword_search_archive_rows(self, q: str, kw_limit: int) -> list[sqlite3.Row]:
        rows: list[sqlite3.Row] = []
        if self._doc_fts_enabled:
            fts_q = _sanitize_fts_query(q)
            if fts_q:
                try:
                    rows = self._conn.execute(
                        """
                        SELECT c.id AS chunk_id, c.doc_id, d.title, d.path, c.chunk_index, c.content
                        FROM doc_chunks_fts
                        JOIN doc_chunks c ON c.id = doc_chunks_fts.rowid
                        JOIN documents d ON d.id = c.doc_id
                        WHERE doc_chunks_fts MATCH ?
                        ORDER BY bm25(doc_chunks_fts)
                        LIMIT ?
                        """,
                        (fts_q, kw_limit),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
        if not rows:
            terms = self._build_archive_like_terms(q)
            if terms:
                clauses = " OR ".join("c.content LIKE ? OR d.title LIKE ?" for _ in terms)
                params: list[Any] = []
                for t in terms:
                    like_t = f"%{t}%"
                    params.extend([like_t, like_t])
                params.append(kw_limit)
                rows = self._conn.execute(
                    f"""
                    SELECT c.id AS chunk_id, c.doc_id, d.title, d.path, c.chunk_index, c.content
                    FROM doc_chunks c
                    JOIN documents d ON d.id = c.doc_id
                    WHERE {clauses}
                    ORDER BY c.id DESC
                    LIMIT ?
                    """,
                    params,
                ).fetchall()
        return rows

    def _vector_search_archive_ids(self, q: str, vec_limit: int, *, query_vec: Any | None = None) -> list[int]:
        q_vec: np.ndarray | None = None
        if query_vec is not None:
            q_vec = l2_normalize(query_vec)
        elif self.embed_enabled and self.embedder is not None:
            vecs, _model = self._call_embedder([q])
            if not vecs:
                return []
            q_vec = vecs[0]
        else:
            return []

        if q_vec is None or q_vec.size == 0 or float(np.linalg.norm(q_vec)) <= 1e-12:
            return []

        with self._lock:
            if self._closed:
                return []
            emb_rows = self._conn.execute(
                "SELECT chunk_id, dim, vec FROM chunk_embeddings WHERE dim = ?",
                (int(q_vec.size),),
            ).fetchall()
        if not emb_rows:
            return []

        ids: list[int] = []
        vecs_list: list[np.ndarray] = []
        for r in emb_rows:
            arr = np.frombuffer(r["vec"], dtype=np.float32).copy()
            if arr.size != q_vec.size:
                continue
            ids.append(int(r["chunk_id"]))
            vecs_list.append(arr)
        if not vecs_list:
            return []

        mat = np.vstack(vecs_list)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        valid = norms[:, 0] > 1e-12
        if not np.any(valid):
            return []
        mat = mat[valid] / norms[valid]
        valid_ids = [cid for cid, ok in zip(ids, valid) if ok]
        scores = mat @ q_vec
        order = np.argsort(-scores)
        out: list[int] = []
        for idx in order[:vec_limit]:
            if float(scores[int(idx)]) > 1e-6:
                out.append(valid_ids[int(idx)])
        return out

    def search_archive_chunks(
        self,
        query: str,
        limit: int = 5,
        *,
        query_vec: Any | None = None,
    ) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        q = (query or "").strip()
        if not q:
            return []

        kw_limit = max(limit * 4, 20)
        vec_limit = max(limit * 3, 15)
        with self._lock:
            kw_rows = self._keyword_search_archive_rows(q, kw_limit)

        kw_ids = [int(r["chunk_id"]) for r in kw_rows]
        vec_ids = self._vector_search_archive_ids(q, vec_limit, query_vec=query_vec)

        rrf_k = self._hybrid_rrf_k
        if not vec_ids:
            return [
                {
                    "chunk_id": int(r["chunk_id"]),
                    "doc_id": int(r["doc_id"]),
                    "title": str(r["title"]),
                    "path": str(r["path"]),
                    "chunk_index": int(r["chunk_index"]),
                    "content": str(r["content"]),
                    "score": round(1.0 / (rrf_k + rank), 6),
                }
                for rank, r in enumerate(kw_rows[:limit], start=1)
            ]

        scores: dict[int, float] = {}
        kw_rank_map: dict[int, int] = {}
        vec_rank_map: dict[int, int] = {}
        for rank, cid in enumerate(kw_ids, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (rrf_k + rank)
            kw_rank_map[cid] = rank
        for rank, cid in enumerate(vec_ids, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (rrf_k + rank)
            vec_rank_map[cid] = rank

        inf = 10**9
        ranked_ids = sorted(
            scores.keys(),
            key=lambda cid: (-scores[cid], kw_rank_map.get(cid, inf), vec_rank_map.get(cid, inf)),
        )[:limit]
        if not ranked_ids:
            return []

        placeholders = ",".join("?" for _ in ranked_ids)
        with self._lock:
            fetched = self._conn.execute(
                f"""
                SELECT c.id AS chunk_id, c.doc_id, d.title, d.path, c.chunk_index, c.content
                FROM doc_chunks c
                JOIN documents d ON d.id = c.doc_id
                WHERE c.id IN ({placeholders})
                """,
                ranked_ids,
            ).fetchall()
        by_id = {int(r["chunk_id"]): r for r in fetched}
        return [
            {
                "chunk_id": int(by_id[cid]["chunk_id"]),
                "doc_id": int(by_id[cid]["doc_id"]),
                "title": str(by_id[cid]["title"]),
                "path": str(by_id[cid]["path"]),
                "chunk_index": int(by_id[cid]["chunk_index"]),
                "content": str(by_id[cid]["content"]),
                "score": round(float(scores[cid]), 6),
            }
            for cid in ranked_ids
            if cid in by_id
        ]

    # ---------- Usage Logs ----------
    def log_usage(
        self,
        provider: str,
        operation: str,
        *,
        credits: float = 0.0,
        latency_ms: float = 0.0,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO usage_logs (provider, operation, credits, latency_ms, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    provider,
                    operation,
                    float(credits),
                    float(latency_ms),
                    json.dumps(metadata or {}, ensure_ascii=False),
                    time.time(),
                ),
            )
            self._conn.commit()

    def get_usage_summary(self, provider: str | None = None) -> dict[str, Any]:
        with self._lock:
            if provider:
                row = self._conn.execute(
                    """
                    SELECT COUNT(*) AS cnt, COALESCE(SUM(credits), 0) AS total_credits,
                           COALESCE(AVG(latency_ms), 0) AS avg_latency
                    FROM usage_logs WHERE provider = ?
                    """,
                    (provider,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    """
                    SELECT COUNT(*) AS cnt, COALESCE(SUM(credits), 0) AS total_credits,
                           COALESCE(AVG(latency_ms), 0) AS avg_latency
                    FROM usage_logs
                    """
                ).fetchone()
        return {
            "requests": int(row["cnt"]),
            "total_credits": round(float(row["total_credits"]), 4),
            "avg_latency_ms": round(float(row["avg_latency"]), 1),
        }

    # ---------- Export ----------
    def export_session_markdown(self, session_id: str) -> str:
        messages = self.get_recent_messages(session_id, limit=1000)
        lines = [f"# J.A.R.V.I.S. 对话导出 (`{session_id}`)", ""]
        for m in messages:
            role_title = {"user": "用户", "assistant": "J.A.R.V.I.S.", "system": "系统"}.get(m.role, m.role)
            lines.append(f"## {role_title}")
            lines.append("")
            lines.append(m.content)
            if m.sources:
                lines.append("")
                lines.append("**参考来源 (Keenable):**")
                for idx, s in enumerate(m.sources, start=1):
                    lines.append(f"- [{idx}] [{s.get('title') or s.get('url')}]({s.get('url')})")
            lines.append("")
        return "\n".join(lines)

    def export_session_json(self, session_id: str) -> str:
        messages = self.get_recent_messages(session_id, limit=1000)
        payload = {
            "session_id": session_id,
            "messages": [
                {
                    "id": m.id,
                    "role": m.role,
                    "content": m.content,
                    "tool_calls": m.tool_calls,
                    "sources": m.sources,
                    "latency_ms": m.latency_ms,
                    "created_at": m.created_at,
                }
                for m in messages
            ],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)
