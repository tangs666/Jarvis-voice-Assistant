"""SQLite WAL memory store with FTS5 long-term fact recall and session export."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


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


_FTS_TOKEN_RE = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)


def _sanitize_fts_query(query: str) -> str:
    tokens = _FTS_TOKEN_RE.findall(query.strip())
    if not tokens:
        return ""
    return " OR ".join(f'"{tok}"' for tok in tokens[:12])


class MemoryStore:
    """Thread-safe SQLite storage with WAL mode and FTS5 long-term memory search."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._fts_enabled = False
        self._init_schema()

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
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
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

    # ---------- Long-term Facts (FTS5) ----------
    def remember_fact(self, content: str, category: str = "general", source: str = "user") -> FactRecord:
        text = content.strip()
        cat = category.strip() or "general"
        now = time.time()
        with self._lock:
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
        return FactRecord(id=fact_id, category=cat, content=text, source=source, created_at=now, updated_at=now)

    def recall_facts(self, query: str, limit: int = 5) -> list[FactRecord]:
        if limit <= 0:
            return []
        q = query.strip()
        if not q:
            return self.list_facts(limit=limit)

        with self._lock:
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
                            (fts_q, limit),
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
                params.append(limit)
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
            self._conn.execute("DELETE FROM facts WHERE id = ?", (fact_id,))
            self._conn.commit()
            return True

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
