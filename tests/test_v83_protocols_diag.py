"""Batch 5 unit tests: diagnostics Top5/advice, config redaction, /diag pack zip, and fuzzy contact resolution."""

from __future__ import annotations

import os
import sqlite3
import types
import zipfile
from pathlib import Path

import pytest

from jarvis.config import AppConfig
from jarvis.core.diag_pack import build_diagnostics_zip, redact_config_text
from jarvis.gui_agent.models import ActionType, ScreenObservation, WindowMeta
from jarvis.gui_agent.planner import ActionPlanner, fuzzy_resolve_contact
from jarvis.protocols import build_combat_diagnostics


def test_build_combat_diagnostics_top5_and_high_memory_advice(monkeypatch: pytest.MonkeyPatch) -> None:
    report = build_combat_diagnostics()
    assert "CPU 负载" in report
    assert "内存占用" in report
    assert "内存占用 Top 5 进程" in report

    # High memory (>85%) triggers read-only optimization advice
    monkeypatch.setattr(
        "jarvis.protocols.psutil.virtual_memory",
        lambda: types.SimpleNamespace(percent=91.0, used=10 * 1024**3, total=11 * 1024**3),
    )
    high_report = build_combat_diagnostics()
    assert "优化建议" in high_report
    assert "内存占用偏高" in high_report


def test_redact_config_text_secrets_only_and_preserves_indentation() -> None:
    sample = (
        "# key: keep_comment_intact\n"
        "llm:\n"
        '  api_key: "sk-secret-123"\n'
        '  model: "qwen2.5:7b"\n'
        "  token: abc123\n"
        "  my_secret: xyz\n"
        '  monkey: "banana"\n'
        "  empty_key: \n"
    )
    redacted = redact_config_text(sample)
    assert "sk-secret-123" not in redacted
    assert "abc123" not in redacted
    assert "xyz" not in redacted
    assert "  api_key: ***" in redacted
    assert "  token: ***" in redacted
    assert "  my_secret: ***" in redacted
    assert '  monkey: "banana"' in redacted
    assert '  model: "qwen2.5:7b"' in redacted
    assert "# key: keep_comment_intact" in redacted


def test_build_diagnostics_zip_safe_sqlite_backup_and_redaction(tmp_path: Path) -> None:
    root = tmp_path / "mini_repo"
    (root / "data" / "gui_logs").mkdir(parents=True)
    (root / "data" / "logs").mkdir(parents=True)
    (root / "config").mkdir(parents=True)

    # 1. Create SQLite DB with WAL data
    db_path = root / "data" / "jarvis.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE demo (msg TEXT)")
    conn.execute("INSERT INTO demo (msg) VALUES ('hello')")
    conn.commit()
    conn.close()

    # 2. Create 4 gui_logs task folders with distinct mtimes
    for idx, name in enumerate(("a", "b", "c", "d")):
        d = root / "data" / "gui_logs" / name
        d.mkdir(parents=True)
        fp = d / "steps.jsonl"
        fp.write_text(f'{{"task":"{name}"}}\n', encoding="utf-8")
        ts = 1_700_000_000 + idx * 100
        os.utime(fp, (ts, ts))

    # 3. Create runtime log
    log_file = root / "data" / "logs" / "app.log"
    log_file.write_text("line1\nline2\n", encoding="utf-8")

    # 4. Create config with secret and non-secret keys
    cfg_orig = 'llm:\n  api_key: "top-secret-999"\n  monkey: "banana"\n'
    cfg_path = root / "config" / "default_config.yaml"
    cfg_path.write_text(cfg_orig, encoding="utf-8")

    out_dir = tmp_path / "out"
    zpath = build_diagnostics_zip(root, out_dir=out_dir)
    assert zpath.is_file()

    with zipfile.ZipFile(zpath, "r") as zf:
        names = zf.namelist()
        assert "data/jarvis.db" in names
        assert "config/default_config.yaml" in names
        assert "build_info.txt" in names

        # Exactly 3 most recent steps.jsonl files (b, c, d)
        gui_steps = sorted(n for n in names if n.startswith("data/gui_logs/") and n.endswith("/steps.jsonl"))
        assert len(gui_steps) == 3
        assert "data/gui_logs/a/steps.jsonl" not in gui_steps

        # Verify SQLite backup integrity
        extracted_db = tmp_path / "extracted.db"
        extracted_db.write_bytes(zf.read("data/jarvis.db"))
        chk = sqlite3.connect(str(extracted_db))
        try:
            row = chk.execute("SELECT msg FROM demo").fetchone()
            assert row is not None and row[0] == "hello"
        finally:
            chk.close()

        # Verify config redaction inside zip
        zipped_cfg = zf.read("config/default_config.yaml").decode("utf-8")
        assert "top-secret-999" not in zipped_cfg
        assert "  api_key: ***" in zipped_cfg
        assert '  monkey: "banana"' in zipped_cfg

    # Originals must remain untouched
    assert cfg_path.read_text(encoding="utf-8") == cfg_orig


def test_fuzzy_resolve_contact_rules_and_planner_default_compat() -> None:
    # Empty or None candidates -> untouched
    assert fuzzy_resolve_contact("我的 ipad", None) == "我的 ipad"
    assert fuzzy_resolve_contact("我的 ipad", []) == "我的 ipad"

    # Normalized exact match (spacing/case/fullwidth)
    assert fuzzy_resolve_contact("我的 ipad", ["我的手机", "我的iPad"]) == "我的iPad"
    assert fuzzy_resolve_contact("我的ＩＰａｄ", ["我的手机", "我的iPad"]) == "我的iPad"

    # Symmetric tie -> do NOT guess
    assert fuzzy_resolve_contact("小Xq", ["小Xa", "小Xb"]) == "小Xq"

    # Low similarity -> untouched
    assert fuzzy_resolve_contact("zzzzzzz", ["我的手机"]) == "zzzzzzz"

    # Confident unique fuzzy match (ratio >= 0.72)
    assert fuzzy_resolve_contact("我的Pad设备", ["我的iPad设备", "文件传输助手"]) == "我的iPad设备"

    # Default config known_contacts is empty and preserves existing ActionPlanner behavior
    cfg = AppConfig()
    assert cfg.gui_agent.known_contacts == []
    planner = ActionPlanner(llm=None)
    assert planner.known_contacts == []
    obs = ScreenObservation(active_window=WindowMeta(hwnd=100, title="QQ", process="QQ.exe"))
    plan = planner.parse_fast_plan("在QQ当前聊天框输入你真帅", observation=obs)
    assert plan is not None
    assert len(plan.steps) == 1
    assert plan.steps[0].action == ActionType.CHAT_DRAFT
    assert plan.steps[0].contact == ""
    assert plan.steps[0].text == "你真帅"

    # With known_contacts configured, contact is resolved cleanly
    planner_known = ActionPlanner(llm=None, known_contacts=["我的手机", "我的iPad"])
    plan2 = planner_known.parse_fast_plan("打开QQ给我的 ipad发晚上吃饭")
    assert plan2 is not None
    assert plan2.steps[0].action == ActionType.CHAT_DRAFT
    assert plan2.steps[0].contact == "我的iPad"
