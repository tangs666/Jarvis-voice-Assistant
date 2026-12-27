"""Batch 4A unit tests: 3D Brain Graph math smoke (Node) and static asset wiring."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "jarvis" / "web_ui" / "static"


def test_brain_math_node_smoke() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    smoke_js = REPO_ROOT / "tests" / "js" / "brain_math_smoke.js"
    res = subprocess.run([node, str(smoke_js)], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, f"node smoke failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}"
    assert "brain_math smoke ok" in res.stdout


def test_static_assets_wired() -> None:
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    math_pos = index_html.find("/static/brain_math.js?v=71")
    graph_pos = index_html.find("/static/brain_graph.js?v=71")
    assert math_pos != -1, "brain_math.js?v=71 missing from index.html"
    assert graph_pos != -1, "brain_graph.js?v=71 missing from index.html"
    assert math_pos < graph_pos, "brain_math.js must be loaded before brain_graph.js"
    assert 'id="brain-label-canvas"' in index_html
    assert 'id="brain-stage"' in index_html
    assert 'id="brain-hud"' in index_html

    brain_js = (STATIC_DIR / "brain_graph.js").read_text(encoding="utf-8")
    assert "class BrainGraph2D" in brain_js
    assert "class BrainGraph3D" in brain_js
    assert "window.BrainGraph = BrainGraph" in brain_js

    # Confirm orb_webgl.js was not tampered with
    orb_js = (STATIC_DIR / "orb_webgl.js").read_text(encoding="utf-8")
    assert "WebGL2 GLSL" in orb_js
