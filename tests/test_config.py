"""Tests for YAML + .env + env config hierarchy, secret masking, and atomic save."""

from __future__ import annotations

from pathlib import Path

from jarvis.config import AppConfig, load_config, mask_secret, save_user_config


def test_mask_secret() -> None:
    assert mask_secret("") == ""
    assert mask_secret("short") == "*****"
    assert mask_secret("keen_1234567890abcd") == "keen_...abcd"


def test_config_precedence(tmp_path: Path) -> None:
    default_yaml = tmp_path / "default.yaml"
    user_yaml = tmp_path / "user.yaml"
    env_file = tmp_path / ".env"

    default_yaml.write_text("persona: jarvis\nllm:\n  model: qwen2.5:1.5b\n  temperature: 0.7\n", encoding="utf-8")
    user_yaml.write_text("llm:\n  model: qwen2.5:7b\nkeenable:\n  default_mode: pro\n", encoding="utf-8")
    env_file.write_text("KEENABLE_API_KEY=keen_from_dotenv\nLLM_MODEL=deepseek-chat\n", encoding="utf-8")

    cfg = load_config(
        default_path=default_yaml,
        user_path=user_yaml,
        env_path=env_file,
        environ={"LLM_MODEL": "override-from-proc"},
    )
    assert cfg.persona == "jarvis"
    assert cfg.llm.model == "override-from-proc"
    assert cfg.keenable.default_mode == "pro"
    assert cfg.keenable.api_key == "keen_from_dotenv"
    assert cfg.masked_dump()["keenable"]["api_key"] == "keen_...tenv"


def test_atomic_save_and_reload(tmp_path: Path) -> None:
    cfg = AppConfig()
    cfg.keenable.api_key = "keen_secret_987654"
    cfg.persona = "candy"
    target = tmp_path / "sub" / "config.yaml"

    saved = save_user_config(cfg, target)
    assert saved == target
    reloaded = load_config(default_path=target, user_path=tmp_path / "none.yaml", env_path=tmp_path / "none.env", environ={})
    assert reloaded.persona == "candy"
    assert reloaded.keenable.api_key == "keen_secret_987654"
