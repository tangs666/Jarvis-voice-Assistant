"""Batch 9 unit tests: orb stability/CSS guards, memory write dedup & sentinel filter, and 3D brain auto-growth."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

import pytest

from jarvis.memory.store import MemoryStore
from jarvis.sentinel import extract_candidate_facts

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "jarvis" / "web_ui" / "static"


def test_brain_growth_node_smoke() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    smoke_js = REPO_ROOT / "tests" / "js" / "brain_growth_smoke.js"
    res = subprocess.run([node, str(smoke_js)], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, f"node growth smoke failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}"
    assert "brain_growth smoke ok" in res.stdout


def test_memory_dedupe_keeps_distinct_and_refreshes_duplicate() -> None:
    store = MemoryStore(":memory:", embed_enabled=False)
    try:
        r1 = store.remember_fact("我喜欢喝拿铁", category="preference")
        assert r1.deduped is False

        time.sleep(0.015)
        r2 = store.remember_fact("我喜欢喝拿铁", category="preference")
        assert r2.id == r1.id
        assert r2.deduped is True
        assert r2.updated_at >= r1.updated_at
        assert len(store.list_facts(limit=50)) == 1

        # Whitespace / punctuation / case variants collapse to the same fact
        v1 = store.remember_fact("  User 喜欢 WebGL2 全息界面！", category="preference")
        v2 = store.remember_fact("user喜欢webgl2全息界面", category="preference")
        assert v1.deduped is False
        assert v2.deduped is True
        assert v2.id == v1.id

        # Distinct facts are NEVER merged or forgotten
        c1 = store.remember_fact("我喜欢猫", category="preference")
        c2 = store.remember_fact("我喜欢狗", category="preference")
        c3 = store.remember_fact("我喜欢猫粮", category="preference")
        assert len({c1.id, c2.id, c3.id}) == 3
        assert len(store.list_facts(limit=50)) == 5

        # Re-writing an older fact refreshes its updated_at to the top of list_facts()
        time.sleep(0.015)
        r3 = store.remember_fact("我喜欢喝拿铁", category="preference", source="user")
        assert r3.id == r1.id
        assert r3.deduped is True
        top = store.list_facts(limit=50)
        assert len(top) == 5
        assert top[0].id == r1.id
    finally:
        store.close()


def test_extract_candidate_facts_rejects_call_you() -> None:
    assert extract_candidate_facts("我叫你通过浏览器查询啊") == []
    hits = extract_candidate_facts("我叫托尼，我喜欢用Python写代码")
    assert len(hits) >= 1
    assert any("托尼" in content for _cat, content in hits)


def test_orb_and_css_stability_guards() -> None:
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert "backdrop-filter" not in css

    orb_js = (STATIC_DIR / "orb_webgl.js").read_text(encoding="utf-8")
    assert "WebGL2 GLSL" in orb_js
    assert "setPaused(flag)" in orb_js
    assert "webglcontextlost" in orb_js
    assert "webglcontextrestored" in orb_js
    assert "1280 / Math.max(w, h)" in orb_js
    assert "this.uCore" in orb_js
    assert "this.uPart" in orb_js

    loop_pos = orb_js.rfind("_loop(now)")
    assert loop_pos != -1
    loop_body = orb_js[loop_pos:]
    assert "getUniformLocation" not in loop_body
    raf_pos = loop_body.index("requestAnimationFrame(this._loop);")
    pause_pos = loop_body.index("if (this.paused ||")
    assert raf_pos < pause_pos

    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "orb.setPaused(" in app_js
    assert "visibilitychange" in app_js


def test_version_bumps_and_growth_wiring() -> None:
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for token in (
        "/static/style.css?v=72",
        "/static/orb_webgl.js?v=72",
        "/static/brain_math.js?v=73",
        "/static/brain_graph.js?v=73",
        "/static/app.js?v=72",
    ):
        assert token in index_html, f"missing {token} in index.html"

    brain_js = (STATIC_DIR / "brain_graph.js").read_text(encoding="utf-8")
    assert "growthTargets" in brain_js
    assert "_applyGrowth(" in brain_js
    assert "this._applyGrowth(list.length)" in brain_js

    server_py = (REPO_ROOT / "src" / "jarvis" / "web_ui" / "server.py").read_text(encoding="utf-8")
    assert "list_facts(limit=500)" in server_py
    assert "list_facts(limit=80)" not in server_py
