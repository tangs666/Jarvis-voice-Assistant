"""Configuration hierarchy with deterministic YAML + .env + env loading."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel, Field, field_validator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "default_config.yaml"
ROOT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"
USER_CONFIG_PATH = PROJECT_ROOT / "data" / "config.yaml"
ENV_FILE_PATH = PROJECT_ROOT / ".env"

_PLACEHOLDER_SECRET_RE = re.compile(r"^YOUR_.*_HERE$", re.IGNORECASE)

STRONG_INTERRUPT_KEYWORDS: tuple[str, ...] = (
    "停",
    "停止",
    "暂停",
    "停一下",
    "先停一下",
    "停下来",
    "别说了",
    "不要说了",
    "别念了",
    "闭嘴",
    "我打断一下",
    "stop",
)
LEGACY_NOISY_INTERRUPT_KEYWORDS = frozenset({"听一听", "停一停", "算了", "够了", "安静", "打住"})
_STRONG_INTERRUPT_LOWER = frozenset(k.lower() for k in STRONG_INTERRUPT_KEYWORDS)


def filter_interrupt_keywords(keywords: list[str] | tuple[str, ...] | None) -> list[str]:
    """Filter out noisy legacy words and keep strong stop keywords."""
    if not keywords:
        return list(STRONG_INTERRUPT_KEYWORDS)
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in keywords:
        kw = str(raw or "").strip()
        low = kw.lower()
        if not kw or low in LEGACY_NOISY_INTERRUPT_KEYWORDS or low not in _STRONG_INTERRUPT_LOWER:
            continue
        if low not in seen:
            cleaned.append(kw)
            seen.add(low)
    return cleaned or list(STRONG_INTERRUPT_KEYWORDS)


class LLMConfig(BaseModel):
    provider: Literal["auto", "ollama", "openai_compatible", "pollinations"] = "auto"
    ollama_base_url: str = "http://localhost:11434"
    base_url: str = ""
    model: str = "qwen2.5:7b"
    vision_model: str = ""
    api_key: str = ""
    enable_pollinations_fallback: bool = True
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    top_p: float = Field(default=0.9, ge=0.0, le=1.0)
    timeout_seconds: float = Field(default=90.0, gt=0.0)
    max_tool_rounds: int = Field(default=5, ge=0, le=12)
    auto_web_routing: bool = True
    context_messages: int = Field(default=18, ge=2, le=100)

    def effective_base_url(self) -> str:
        url = self.base_url.strip() or self.ollama_base_url.strip()
        return url.rstrip("/")


class KeenableConfig(BaseModel):
    api_key: str = ""
    base_url: str = "https://api.keenable.ai"
    default_mode: Literal["realtime", "pro"] = "pro"
    default_max_results: int = Field(default=6, ge=1, le=50)
    fetch_max_chars: int = Field(default=14000, ge=500, le=100000)
    timeout_seconds: float = Field(default=30.0, gt=0.0)
    allow_keyless_fallback: bool = True
    app_title: str = "Jarvis-Voice-Assistant"
    cache_ttl_seconds: int = Field(default=300, ge=0, le=3600)
    max_retries: int = Field(default=2, ge=0, le=5)

    def has_api_key(self) -> bool:
        return bool(self.api_key.strip())


class AudioConfig(BaseModel):
    sample_rate: int = Field(default=16000, ge=8000, le=48000)
    channels: int = Field(default=1, ge=1, le=2)
    block_ms: int = Field(default=30, ge=10, le=100)
    vad_silence_ms: int = Field(default=850, ge=150, le=3000)
    vad_endpoint_ms: int = Field(default=300, ge=150, le=1000)
    vad_max_wait_ms: int = Field(default=850, ge=300, le=2000)
    vad_preroll_ms: int = Field(default=300, ge=0, le=1000)
    vad_min_speech_ms: int = Field(default=220, ge=40, le=2000)
    vad_energy_multiplier: float = Field(default=2.6, ge=1.2, le=10.0)
    vad_min_threshold: float = Field(default=0.016, ge=0.001, le=0.2)
    barge_in_threshold: float = Field(default=0.028, ge=0.005, le=0.5)
    barge_in_frames: int = Field(default=4, ge=2, le=30)
    echo_suppression_enabled: bool = True
    echo_similarity_threshold: float = Field(default=0.80, ge=0.5, le=1.0)
    barge_in_min_chars: int = Field(default=4, ge=1, le=8)
    use_silero_vad: bool = True
    silero_vad_threshold: float = Field(default=0.52, ge=0.1, le=0.95)
    voiceprint_enabled: bool = False
    voiceprint_threshold: float = Field(default=0.52, ge=0.2, le=0.95)
    voiceprint_model_path: str = ""
    voiceprint_profile_path: str = "data/voiceprint.npy"
    continuous_listening: bool = False
    wake_words: list[str] = Field(default_factory=lambda: ["糖果", "candy", "贾维斯", "jarvis"])
    interrupt_keywords: list[str] = Field(default_factory=lambda: list(STRONG_INTERRUPT_KEYWORDS))

    @field_validator("interrupt_keywords", mode="after")
    @classmethod
    def _validate_interrupt_keywords(cls, value: list[str]) -> list[str]:
        return filter_interrupt_keywords(value)


class ASRConfig(BaseModel):
    engine: Literal["auto", "sense_voice", "faster_whisper", "vosk", "speech_recognition", "disabled"] = "auto"
    vosk_model_path: str = ""
    sense_voice_model_path: str = ""
    whisper_model_size: str = "base"
    language: str = "zh"
    num_threads: int = Field(default=0, ge=0, le=32)


class TTSConfig(BaseModel):
    engine: Literal["auto", "sherpa_tts", "edge_tts", "openai_tts", "pyttsx3", "disabled"] = "auto"
    muted: bool = False
    sherpa_model_path: str = ""
    sherpa_speed: float = Field(default=1.08, ge=0.5, le=2.0)
    voice: str = "zh-CN-XiaoxiaoNeural"
    rate: str = "+6%"
    pitch: str = "-2Hz"
    volume: str = "+0%"
    openai_base_url: str = ""
    openai_api_key: str = ""
    openai_model: str = "tts-1"
    openai_voice: str = "alloy"


class UIConfig(BaseModel):
    start_mode: Literal["hud", "orb", "helmet"] = "hud"
    always_on_top_orb: bool = True
    theme: Literal["stark_gold", "arc_cyan", "combat_red"] = "stark_gold"
    boot_animation: bool = True
    global_hotkey: str = "Ctrl+Shift+J"
    orb_position: list[int] | None = None
    disable_system_notifications: bool = True
    show_latency: bool = False
    max_log_lines: int = Field(default=250, ge=50, le=2000)
    telemetry_interval_ms: int = Field(default=1200, ge=500, le=10000)


class SentinelConfig(BaseModel):
    enabled: bool = True
    battery_alert_percent: int = Field(default=20, ge=5, le=80)
    ram_alert_percent: int = Field(default=92, ge=60, le=99)
    monitor_poll_seconds: int = Field(default=180, ge=30, le=3600)
    auto_extract_memory: bool = True
    sfx_enabled: bool = True


class MemoryConfig(BaseModel):
    db_path: str = "data/jarvis.db"
    max_history_per_session: int = Field(default=200, ge=10, le=1000)
    recall_fact_limit: int = Field(default=6, ge=0, le=20)
    embed_enabled: bool = True
    embed_model: str = "nomic-embed-text"
    embed_base_url: str = ""
    embed_timeout_s: float = Field(default=2.5, ge=0.1, le=30.0)
    embed_fallback_hash: bool = True
    vector_candidate_limit: int = Field(default=30, ge=5, le=200)
    hybrid_rrf_k: int = Field(default=60, ge=10, le=200)

    def resolved_db_path(self, base_dir: Path | None = None) -> Path:
        p = Path(self.db_path)
        if p.is_absolute():
            return p
        return (base_dir or PROJECT_ROOT) / p


class GUIAgentConfig(BaseModel):
    startup_mode: Literal["manual", "listen", "resident"] = "manual"
    browser_mode: Literal["daily", "managed"] = "daily"
    emergency_stop_hotkey: str = "Ctrl+Alt+Q"
    toggle_ui_hotkey: str = "Ctrl+Alt+H"
    demo_test_mode: bool = False
    orb_avoid_margin_px: int = Field(default=120, ge=40, le=400)
    coexist_overlay_mode: bool = True
    known_conflict_overlays: list[str] = Field(
        default_factory=lambda: [
            "fly-island.exe",
            "focusd-island.exe",
            "AntigravityAura.exe",
            "NVIDIA Overlay.exe",
        ]
    )
    mouse_takeover_enabled: bool = True
    mouse_takeover_threshold_px: int = Field(default=80, ge=8, le=300)
    mouse_takeover_sustained_polls: int = Field(default=4, ge=2, le=20)
    confirm_before_send: bool = True
    allow_public_llm_screen_summary: bool = False
    max_retries_per_step: int = Field(default=2, ge=0, le=5)
    max_task_queue: int = Field(default=3, ge=1, le=10)
    slow_progress_seconds: float = Field(default=8.0, ge=2.0, le=30.0)
    speculative_enabled: bool = False
    speculative_min_chars: int = Field(default=6, ge=3, le=30)
    speculative_max_per_utterance: int = Field(default=3, ge=1, le=10)
    speculative_growth_chars: int = Field(default=4, ge=1, le=20)
    continuous_screen: bool = False
    screen_fps: int = Field(default=2, ge=1, le=10)
    screen_min_interval_ms: int = Field(default=100, ge=50, le=1000)
    screen_max_interval_ms: int = Field(default=800, ge=100, le=5000)
    log_dir: str = "data/gui_logs"
    screenshot_dir: str = "data/gui_screenshots"
    app_paths: dict[str, str] = Field(default_factory=dict)
    known_contacts: list[str] = Field(default_factory=list)
    ocr_backends: list[str] = Field(default_factory=lambda: ["uia", "clipboard", "winrt", "paddleocr"])
    allowed_apps: list[str] = Field(
        default_factory=lambda: [
            "edge",
            "chrome",
            "浏览器",
            "qq",
            "微信",
            "钉钉",
            "飞书",
            "企业微信",
            "抖音",
            "快手",
            "b站",
            "哔哩哔哩",
            "资源管理器",
            "访达",
            "记事本",
            "计算器",
        ]
    )


class AppConfig(BaseModel):
    persona: str = "candy"
    llm: LLMConfig = Field(default_factory=LLMConfig)
    keenable: KeenableConfig = Field(default_factory=KeenableConfig)
    audio: AudioConfig = Field(default_factory=AudioConfig)
    asr: ASRConfig = Field(default_factory=ASRConfig)
    tts: TTSConfig = Field(default_factory=TTSConfig)
    ui: UIConfig = Field(default_factory=UIConfig)
    sentinel: SentinelConfig = Field(default_factory=SentinelConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    gui_agent: GUIAgentConfig = Field(default_factory=GUIAgentConfig)

    def masked_dump(self) -> dict[str, Any]:
        """Return config dict with secrets masked for safe logging/UI display."""
        data = self.model_dump()
        data["llm"]["api_key"] = mask_secret(data["llm"]["api_key"])
        data["keenable"]["api_key"] = mask_secret(data["keenable"]["api_key"])
        data["tts"]["openai_api_key"] = mask_secret(data["tts"]["openai_api_key"])
        return data


def mask_secret(value: str) -> str:
    if not value:
        return ""
    v = value.strip()
    if len(v) <= 8:
        return "*" * len(v)
    return f"{v[:5]}...{v[-4:]}"


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = v
    return result


def _load_yaml_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _apply_env_overrides(data: dict[str, Any], env: dict[str, str]) -> dict[str, Any]:
    merged = _deep_merge({}, data)

    def _set(section: str | None, key: str, value: str) -> None:
        if section is None:
            merged[key] = value
        else:
            merged.setdefault(section, {})
            if isinstance(merged[section], dict):
                merged[section][key] = value

    env_map: list[tuple[str, str | None, str]] = [
        ("KEENABLE_API_KEY", "keenable", "api_key"),
        ("KEENABLE_BASE_URL", "keenable", "base_url"),
        ("KEENABLE_MODE", "keenable", "default_mode"),
        ("LLM_PROVIDER", "llm", "provider"),
        ("LLM_BASE_URL", "llm", "base_url"),
        ("OLLAMA_BASE_URL", "llm", "ollama_base_url"),
        ("LLM_MODEL", "llm", "model"),
        ("LLM_VISION_MODEL", "llm", "vision_model"),
        ("LLM_API_KEY", "llm", "api_key"),
        ("JARVIS_VOICE", "tts", "voice"),
        ("JARVIS_ASR_ENGINE", "asr", "engine"),
        ("VOSK_MODEL_PATH", "asr", "vosk_model_path"),
        ("JARVIS_PERSONA", None, "persona"),
        ("JARVIS_THEME", "ui", "theme"),
        ("JARVIS_STARTUP_MODE", "gui_agent", "startup_mode"),
        ("JARVIS_EMERGENCY_HOTKEY", "gui_agent", "emergency_stop_hotkey"),
        ("JARVIS_BROWSER_MODE", "gui_agent", "browser_mode"),
    ]
    for env_key, section, field in env_map:
        val = env.get(env_key)
        if val is not None and val.strip() != "":
            _set(section, field, val.strip())
    return merged


def _strip_placeholder_secrets(data: dict[str, Any]) -> dict[str, Any]:
    """Convert template placeholder values like YOUR_LLM_API_KEY_HERE to empty strings."""
    cleaned: dict[str, Any] = {}
    for k, v in data.items():
        if isinstance(v, dict):
            cleaned[k] = _strip_placeholder_secrets(v)
        elif isinstance(v, str) and _PLACEHOLDER_SECRET_RE.match(v.strip()):
            cleaned[k] = ""
        else:
            cleaned[k] = v
    return cleaned


def load_config(
    default_path: Path | None = None,
    user_path: Path | None = None,
    env_path: Path | None = None,
    environ: dict[str, str] | None = None,
    *,
    root_path: Path | None = None,
) -> AppConfig:
    """Load configuration: default YAML -> root config.yaml -> user YAML -> .env -> process env."""
    d_path = default_path or DEFAULT_CONFIG_PATH
    u_path = user_path or USER_CONFIG_PATH
    e_path = env_path or ENV_FILE_PATH

    merged = _load_yaml_file(d_path)
    effective_root = root_path if root_path is not None else (ROOT_CONFIG_PATH if (default_path is None and user_path is None) else None)
    if effective_root is not None:
        root_data = _load_yaml_file(effective_root)
        if root_data:
            merged = _deep_merge(merged, root_data)
    user_data = _load_yaml_file(u_path)
    if user_data:
        merged = _deep_merge(merged, user_data)

    merged = _strip_placeholder_secrets(merged)
    audio_cfg = merged.get("audio")
    if isinstance(audio_cfg, dict) and "interrupt_keywords" in audio_cfg:
        audio_cfg["interrupt_keywords"] = filter_interrupt_keywords(audio_cfg.get("interrupt_keywords"))

    env_values: dict[str, str] = {}
    if e_path.is_file():
        for k, v in dotenv_values(e_path).items():
            if v is not None:
                env_values[k] = v

    source_env = environ if environ is not None else dict(os.environ)
    for k, v in source_env.items():
        if v is not None:
            env_values[k] = v

    merged = _apply_env_overrides(merged, env_values)
    return AppConfig.model_validate(merged)


def save_user_config(config: AppConfig, path: Path | None = None) -> Path:
    """Atomically write user configuration YAML."""
    target = path or USER_CONFIG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = yaml.safe_dump(
        config.model_dump(mode="json"),
        allow_unicode=True,
        sort_keys=False,
    )
    fd, tmp_name = tempfile.mkstemp(
        prefix=".jarvis_cfg_",
        suffix=".yaml",
        dir=str(target.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return target
