"""Local & deterministic offline text embeddings for long-term memory and archive search."""

from __future__ import annotations

import hashlib
import re
from typing import Any

import httpx
import numpy as np


def l2_normalize(arr: Any) -> np.ndarray:
    """Convert to 1-D float32 array and L2-normalize (zero vector returned unchanged)."""
    vec = np.asarray(arr, dtype=np.float32).reshape(-1)
    if vec.size == 0:
        return vec
    norm = float(np.linalg.norm(vec))
    if not np.isfinite(norm) or norm <= 1e-12:
        return vec.copy()
    return (vec / norm).astype(np.float32)


def cosine_similarity(a: Any, b: Any) -> float:
    """Cosine similarity between two 1-D vectors; returns 0.0 on shape mismatch or zero norm."""
    va = l2_normalize(a)
    vb = l2_normalize(b)
    if va.size == 0 or va.shape != vb.shape:
        return 0.0
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na <= 1e-12 or nb <= 1e-12:
        return 0.0
    return float(np.dot(va, vb))


_GRAM_CHAR_RE = re.compile(r"[\w\u4e00-\u9fff]", re.UNICODE)


class HashEmbedder:
    """Offline deterministic 256-dim character 1~3-gram MD5 hash embedder."""

    dim: int = 256
    model_name: str = "hash256"

    def _encode_one(self, text: str) -> np.ndarray:
        norm = re.sub(r"\s+", "", (text or "").lower())
        chars = "".join(_GRAM_CHAR_RE.findall(norm))
        vec = np.zeros(self.dim, dtype=np.float32)
        if not chars:
            return vec
        n = len(chars)
        for gram_len, weight in ((1, 0.5), (2, 1.0), (3, 1.0)):
            if n < gram_len:
                continue
            for i in range(n - gram_len + 1):
                gram = chars[i : i + gram_len]
                digest = hashlib.md5(gram.encode("utf-8")).digest()
                bucket = int.from_bytes(digest[:4], "little") % self.dim
                vec[bucket] += weight
        return l2_normalize(vec)

    def embed(self, texts: list[str]) -> tuple[list[np.ndarray] | None, str]:
        if not texts:
            return [], self.model_name
        return [self._encode_one(t) for t in texts], self.model_name

    def embed_texts(self, texts: list[str]) -> list[np.ndarray] | None:
        vecs, _ = self.embed(texts)
        return vecs


class LocalEmbedder:
    """Ollama local embedding client (/api/embed with /api/embeddings fallback) + optional HashEmbedder fallback."""

    _BATCH_SIZE: int = 16

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "nomic-embed-text",
        timeout_s: float = 2.5,
        fallback_hash: bool = True,
    ) -> None:
        self.base_url = (base_url or "http://localhost:11434").rstrip("/")
        self.model = (model or "nomic-embed-text").strip()
        self.timeout_s = max(0.1, float(timeout_s))
        self.fallback_hash = bool(fallback_hash)
        self._hash = HashEmbedder()

    @property
    def model_name(self) -> str:
        return self.model

    def _remote_embed_batch(self, client: httpx.Client, batch: list[str]) -> list[np.ndarray] | None:
        # 1. Try modern Ollama batch endpoint: POST /api/embed
        try:
            resp = client.post(
                f"{self.base_url}/api/embed",
                json={"model": self.model, "input": batch},
            )
            if resp.status_code == 200:
                payload = resp.json()
                raw_vecs = payload.get("embeddings") if isinstance(payload, dict) else None
                if (
                    isinstance(raw_vecs, list)
                    and len(raw_vecs) == len(batch)
                    and all(isinstance(v, (list, tuple)) and len(v) > 0 for v in raw_vecs)
                ):
                    return [l2_normalize(v) for v in raw_vecs]
        except Exception:
            pass

        # 2. Fallback to legacy single-item endpoint: POST /api/embeddings
        out: list[np.ndarray] = []
        try:
            for item in batch:
                resp = client.post(
                    f"{self.base_url}/api/embeddings",
                    json={"model": self.model, "prompt": item},
                )
                if resp.status_code != 200:
                    return None
                payload = resp.json()
                raw_vec = payload.get("embedding") if isinstance(payload, dict) else None
                if not isinstance(raw_vec, (list, tuple)) or len(raw_vec) == 0:
                    return None
                out.append(l2_normalize(raw_vec))
            return out
        except Exception:
            return None

    def embed(self, texts: list[str]) -> tuple[list[np.ndarray] | None, str]:
        if not texts:
            return [], self.model
        non_empty = [t if (t and t.strip()) else " " for t in texts]
        all_vecs: list[np.ndarray] = []
        remote_ok = True
        try:
            with httpx.Client(timeout=self.timeout_s) as client:
                for start in range(0, len(non_empty), self._BATCH_SIZE):
                    batch = non_empty[start : start + self._BATCH_SIZE]
                    batch_vecs = self._remote_embed_batch(client, batch)
                    if batch_vecs is None:
                        remote_ok = False
                        break
                    all_vecs.extend(batch_vecs)
        except Exception:
            remote_ok = False

        if remote_ok and len(all_vecs) == len(texts):
            return all_vecs, self.model

        if self.fallback_hash:
            return self._hash.embed(texts)
        return None, self.model

    def embed_texts(self, texts: list[str]) -> list[np.ndarray] | None:
        vecs, _ = self.embed(texts)
        return vecs
