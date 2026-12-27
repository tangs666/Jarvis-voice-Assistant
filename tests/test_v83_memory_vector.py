"""Batch 2 unit tests: vector embeddings, HashEmbedder, LocalEmbedder fallback, and RRF hybrid fact recall."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest

from jarvis.config import AppConfig, MemoryConfig
from jarvis.memory.embeddings import HashEmbedder, LocalEmbedder, cosine_similarity, l2_normalize
from jarvis.memory.store import FactRecord, MemoryStore


class StubEmbedder:
    """Deterministic stub embedder for unit tests (zero network)."""

    def __init__(self, mapping: dict[str, list[float]] | None = None, *, fail: bool = False, model: str = "stub") -> None:
        self.mapping = dict(mapping or {})
        self.fail = fail
        self.model_name = model
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> tuple[list[np.ndarray] | None, str]:
        self.calls.append(list(texts))
        if self.fail:
            raise RuntimeError("simulated embedder outage")
        out: list[np.ndarray] = []
        for t in texts:
            raw = self.mapping.get(t)
            if raw is None:
                return None, self.model_name
            out.append(l2_normalize(raw))
        return out, self.model_name


def test_legacy_schema_upgrade_auto_creates_fact_embeddings(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_jarvis.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL DEFAULT 'general',
            content TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'user',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE VIRTUAL TABLE facts_fts USING fts5(
            content, category, content='facts', content_rowid='id', tokenize='unicode61'
        )
        """
    )
    now = time.time()
    cur = conn.execute(
        "INSERT INTO facts (category, content, source, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        ("preference", "用户喜欢喝手冲咖啡", "user", now, now),
    )
    fid = int(cur.lastrowid or 0)
    conn.execute(
        "INSERT INTO facts_fts (rowid, content, category) VALUES (?, ?, ?)",
        (fid, "用户喜欢喝手冲咖啡", "preference"),
    )
    conn.commit()
    conn.close()

    store = MemoryStore(db_path, embed_enabled=False)
    try:
        listed = store.list_facts()
        assert len(listed) == 1
        assert listed[0].content == "用户喜欢喝手冲咖啡"

        recalled = store.recall_facts("手冲咖啡", limit=5)
        assert len(recalled) == 1
        assert recalled[0].id == fid

        # fact_embeddings table must have been auto-created
        tbl = store._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='fact_embeddings'"
        ).fetchone()
        assert tbl is not None
    finally:
        store.close()


def test_hash_embedder_determinism_norm_dim_and_similarity() -> None:
    emb = HashEmbedder()
    v1_list, model1 = emb.embed(["我的苹果手机"])
    v2_list, model2 = emb.embed(["我的苹果手机"])
    assert model1 == "hash256" and model2 == "hash256"
    assert v1_list is not None and v2_list is not None
    v1, v2 = v1_list[0], v2_list[0]
    assert v1.shape == (256,)
    assert np.allclose(v1, v2)
    assert abs(float(np.linalg.norm(v1)) - 1.0) < 1e-5

    related = emb.embed_texts(["苹果手机充电很慢"])[0]  # type: ignore[index]
    unrelated = emb.embed_texts(["量子力学波函数坍缩"])[0]  # type: ignore[index]
    assert cosine_similarity(v1, related) > cosine_similarity(v1, unrelated)

    # Mismatched dims return 0.0 safely
    assert cosine_similarity(np.ones(4, dtype=np.float32), np.ones(8, dtype=np.float32)) == 0.0


def test_hybrid_rrf_recall_recovers_semantic_fact_missed_by_keywords(tmp_path: Path) -> None:
    db_path = tmp_path / "rrf.db"
    # Fact A shares ZERO characters with query "咖啡饮品偏好" so FTS/LIKE cannot hit it
    fact_a_text = "用户早晨钟爱热美式"
    fact_b_text = "今天天气很冷记得穿外套"
    query_text = "咖啡饮品偏好"

    stub = StubEmbedder(
        {
            fact_a_text: [1.0, 0.0, 0.0, 0.0],
            fact_b_text: [0.0, 1.0, 0.0, 0.0],
            query_text: [0.99, 0.01, 0.0, 0.0],
        }
    )
    store = MemoryStore(db_path, embedder=stub, embed_enabled=False)
    try:
        fa = store.remember_fact(fact_a_text, category="habit")
        fb = store.remember_fact(fact_b_text, category="weather")
        store.embed_enabled = True
        assert store._embed_and_store(fa.id, fa.content) is True
        assert store._embed_and_store(fb.id, fb.content) is True
        assert store.get_facts_missing_embedding() == []

        # Direct query_vec injection (zero keyword overlap with fact A)
        hits = store.recall_facts(query_text, limit=2, query_vec=[1.0, 0.0, 0.0, 0.0])
        assert len(hits) >= 1
        assert all(isinstance(h, FactRecord) for h in hits)
        assert hits[0].id == fa.id
        assert hits[0].content == fact_a_text
    finally:
        store.close()


def test_ollama_unreachable_silent_degradation_and_legacy_endpoint_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. LocalEmbedder catches ConnectError quickly without raising
    class _FailClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> "_FailClient":
            return self

        def __exit__(self, *args: Any) -> bool:
            return False

        def post(self, *args: Any, **kwargs: Any) -> Any:
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr("jarvis.memory.embeddings.httpx.Client", _FailClient)
    emb_with_fallback = LocalEmbedder("http://127.0.0.1:19999", timeout_s=0.5, fallback_hash=True)
    vecs, model = emb_with_fallback.embed(["测试文本"])
    assert vecs is not None and len(vecs) == 1 and vecs[0].shape == (256,)
    assert model == "hash256"

    emb_no_fallback = LocalEmbedder("http://127.0.0.1:19999", timeout_s=0.5, fallback_hash=False)
    vecs_none, _ = emb_no_fallback.embed(["测试文本"])
    assert vecs_none is None

    # 2. /api/embed 404 -> falls back to legacy /api/embeddings
    class _Resp:
        def __init__(self, status_code: int, body: dict[str, Any]) -> None:
            self.status_code = status_code
            self._body = body

        def json(self) -> dict[str, Any]:
            return self._body

    seen_urls: list[str] = []

    class _LegacyFallbackClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> "_LegacyFallbackClient":
            return self

        def __exit__(self, *args: Any) -> bool:
            return False

        def post(self, url: str, json: dict[str, Any]) -> _Resp:
            seen_urls.append(url)
            if url.endswith("/api/embed"):
                return _Resp(404, {})
            return _Resp(200, {"embedding": [3.0, 4.0]})

    monkeypatch.setattr("jarvis.memory.embeddings.httpx.Client", _LegacyFallbackClient)
    emb_legacy = LocalEmbedder("http://127.0.0.1:11434", fallback_hash=False)
    vecs_ok, model_ok = emb_legacy.embed(["hello"])
    assert model_ok == "nomic-embed-text"
    assert vecs_ok is not None and len(vecs_ok) == 1
    assert np.allclose(vecs_ok[0], np.array([0.6, 0.8], dtype=np.float32))
    assert any(u.endswith("/api/embed") for u in seen_urls)
    assert any(u.endswith("/api/embeddings") for u in seen_urls)

    # 3. MemoryStore silently falls back to keyword recall when embedder raises
    db_path = tmp_path / "degrade.db"
    failing_stub = StubEmbedder(fail=True)
    store = MemoryStore(db_path, embedder=failing_stub, embed_enabled=True)
    try:
        f = store.remember_fact("用户非常喜欢喝拿铁咖啡", category="preference")
        hits = store.recall_facts("拿铁咖啡", limit=5)
        assert any(h.id == f.id for h in hits)
    finally:
        store.close()


def test_delete_fact_cleans_fact_embeddings(tmp_path: Path) -> None:
    db_path = tmp_path / "delete.db"
    store = MemoryStore(db_path, embed_enabled=False)
    try:
        f = store.remember_fact("临时记忆条目", category="temp")
        store.upsert_fact_embedding(f.id, [1.0, 2.0, 3.0], "test-model")
        cnt_before = store._conn.execute(
            "SELECT COUNT(*) FROM fact_embeddings WHERE fact_id = ?", (f.id,)
        ).fetchone()[0]
        assert cnt_before == 1

        assert store.delete_fact(f.id) is True
        cnt_after = store._conn.execute(
            "SELECT COUNT(*) FROM fact_embeddings WHERE fact_id = ?", (f.id,)
        ).fetchone()[0]
        assert cnt_after == 0
    finally:
        store.close()


def test_memory_config_defaults_and_backward_compat() -> None:
    cfg = AppConfig()
    mc = cfg.memory
    assert isinstance(mc, MemoryConfig)
    assert mc.embed_enabled is True
    assert mc.embed_model == "nomic-embed-text"
    assert mc.embed_base_url == ""
    assert mc.embed_timeout_s == 2.5
    assert mc.embed_fallback_hash is True
    assert mc.vector_candidate_limit == 30
    assert mc.hybrid_rrf_k == 60
