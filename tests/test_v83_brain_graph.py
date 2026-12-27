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
    math_pos = index_html.find("/static/brain_math.js?v=73")
    graph_pos = index_html.find("/static/brain_graph.js?v=73")
    assert math_pos != -1, "brain_math.js?v=73 missing from index.html"
    assert graph_pos != -1, "brain_graph.js?v=73 missing from index.html"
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


def test_memory_recalled_event_and_frontend_hook() -> None:
    from types import SimpleNamespace

    from jarvis.core.events import EventType
    from jarvis.core.orchestrator import JarvisOrchestrator

    assert EventType.MEMORY_RECALLED.value == "MEMORY_RECALLED"

    recorded: list[tuple[EventType, dict | None, int | None]] = []

    class _FakeBus:
        def emit(self, event_type: EventType, payload: dict | None = None, *, turn_id: int | None = None) -> None:
            recorded.append((event_type, payload, turn_id))

    fake_self = SimpleNamespace(events=_FakeBus())
    JarvisOrchestrator._emit_memory_recalled(
        fake_self,  # type: ignore[arg-type]
        [SimpleNamespace(id=3), SimpleNamespace(id=5)],
        7,
    )
    assert len(recorded) == 1
    assert recorded[0][0] == EventType.MEMORY_RECALLED
    assert recorded[0][1] == {"fact_ids": [3, 5]}
    assert recorded[0][2] == 7

    # Empty or None facts emit nothing
    recorded.clear()
    JarvisOrchestrator._emit_memory_recalled(fake_self, [], 8)  # type: ignore[arg-type]
    JarvisOrchestrator._emit_memory_recalled(fake_self, None, 9)  # type: ignore[arg-type]
    assert recorded == []

    # Frontend app.js handles MEMORY_RECALLED -> brain.pulseRecall
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert 'case "MEMORY_RECALLED":' in app_js
    assert "brain.pulseRecall" in app_js

    # Bloom pipeline present in brain_graph.js
    brain_js = (STATIC_DIR / "brain_graph.js").read_text(encoding="utf-8")
    assert "progComposite" in brain_js
    assert "segmentBezierOnPaths" in brain_js


def test_brain_v84_visual_modes_and_shaders() -> None:
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'data-brain-mode="fiber"' in index_html
    assert 'data-brain-mode="neuron"' in index_html

    brain_js = (STATIC_DIR / "brain_graph.js").read_text(encoding="utf-8")
    assert "setVisualMode(" in brain_js
    assert "getVisualMode(" in brain_js
    assert "buildFiberSpecs" in brain_js
    assert "20.0" in brain_js
    assert "1.0, 90.0" not in brain_js
    assert "28.0" in brain_js
    assert "0.85" in brain_js
    assert "gl.uniform1f(this.uCore.radius, 1.35)" not in brain_js
    assert "gl.uniform1f(this.uCore.radius, 0.16)" in brain_js
