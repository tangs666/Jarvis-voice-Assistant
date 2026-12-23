"""Pluggable TTS engines: Sherpa local neural TTS (30-60ms!), Edge TTS, OpenAI TTS, pyttsx3, Null."""

from __future__ import annotations

import asyncio
import io
import os
import queue
import re
import tempfile
import threading
import wave
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

import httpx
import numpy as np

from jarvis.config import PROJECT_ROOT, TTSConfig
from jarvis.core.cancellation import CancellationToken

# Verified AISHELL-3 speaker IDs (measured F0 & RMS):
#   10  -> deep male  (131 Hz, RMS 0.031, crisp pace)  [Jarvis]
#  100  -> calm male  (133 Hz, RMS 0.028)              [Architect / Yunyang]
#   45  -> bright fem (262 Hz, RMS 0.031, crisp pace)  [Candy / Xiaoxiao]
#   30  -> warm fem   (200 Hz, RMS 0.030)              [Researcher / Xiaoyi]
_VOICE_TO_AISHELL3_SID: dict[str, int] = {
    "zh-CN-YunxiNeural": 10,
    "jarvis": 10,
    "zh-CN-YunyangNeural": 100,
    "architect": 100,
    "en-US-GuyNeural": 100,
    "zh-CN-XiaoxiaoNeural": 45,
    "candy": 45,
    "zh-CN-XiaoyiNeural": 30,
    "researcher": 30,
}

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?(?:```|$)", re.MULTILINE)
_TOOL_CALL_RE = re.compile(r"<tool_call>[\s\S]*?(?:</tool_call>|$)", re.IGNORECASE)
_JSON_OBJ_RE = re.compile(r'\{[^{}]*"name"[^{}]*\}')
_RAW_URL_RE = re.compile(r"https?://\S+")
_HYPHEN_NUM_RE = re.compile(r"([A-Za-z\u4e00-\u9fff])\s*[-–—]\s*(\d)")
_OOV_STRIP_RE = re.compile(r'[A-Za-z{}_\[\]"`~|\\<>@#$%^&*+=]+')
_HAS_SPEAKABLE_RE = re.compile(r"[\u4e00-\u9fff0-9]")

_TECH_TOKEN_SUBS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"J\.A\.R\.V\.I\.S\.?", re.IGNORECASE), "贾维斯"),
    (re.compile(r"\bJarvis\b", re.IGNORECASE), "贾维斯"),
    (re.compile(r"\bKeenable\b", re.IGNORECASE), "基纳宝"),
    (re.compile(r"\bOpen\s*AI\b", re.IGNORECASE), "欧朋人工智能"),
    (re.compile(r"\bChat\s*GPT\b", re.IGNORECASE), "查特吉皮提"),
    (re.compile(r"\bGPT\b", re.IGNORECASE), "吉皮提"),
    (re.compile(r"\bClaude\b", re.IGNORECASE), "克劳德"),
    (re.compile(r"\bDeepSeek\b", re.IGNORECASE), "深度求索"),
    (re.compile(r"\bGemini\b", re.IGNORECASE), "杰米奈"),
    (re.compile(r"\bTurbo\b", re.IGNORECASE), "特博"),
    (re.compile(r"\bLlama\b", re.IGNORECASE), "拉玛"),
    (re.compile(r"\bQwen\b", re.IGNORECASE), "千问"),
    (re.compile(r"\bOllama\b", re.IGNORECASE), "奥拉玛"),
    (re.compile(r"\bWhisper\b", re.IGNORECASE), "维斯帕"),
    (re.compile(r"\bPython\b", re.IGNORECASE), "派森"),
    (re.compile(r"\bWindows\b", re.IGNORECASE), "温豆丝"),
    (re.compile(r"\bPro\b", re.IGNORECASE), "专业版"),
    (re.compile(r"\bUltra\b", re.IGNORECASE), "旗舰版"),
    (re.compile(r"\bMini\b", re.IGNORECASE), "迷你版"),
    (re.compile(r"\bAI\b", re.IGNORECASE), "人工智能"),
    (re.compile(r"\bGPU\b", re.IGNORECASE), "显卡"),
    (re.compile(r"\bCPU\b", re.IGNORECASE), "处理器"),
    (re.compile(r"\bRAM\b", re.IGNORECASE), "内存"),
    (re.compile(r"\bPDF\b", re.IGNORECASE), "文档"),
    (re.compile(r"\bAPI\b", re.IGNORECASE), "接口"),
    (re.compile(r"\bUSD\b", re.IGNORECASE), "美元"),
]


def _prepare_zh_tts_text(text: str) -> str:
    """Sanitize code/JSON/URLs and transliterate English tech terms for clean Chinese-only neural TTS."""
    out = _TOOL_CALL_RE.sub("", text or "")
    out = _CODE_BLOCK_RE.sub("", out)
    out = _JSON_OBJ_RE.sub("", out)
    out = _RAW_URL_RE.sub("", out)
    for pat, repl in _TECH_TOKEN_SUBS:
        out = pat.sub(repl, out)
    # Prevent "GPT-4" / "吉皮提-4" from being read as negative four ("负四")
    out = _HYPHEN_NUM_RE.sub(r"\1\2", out)
    out = _OOV_STRIP_RE.sub("", out)
    # Remove spaces inside Chinese sentences: matcha-icefall-zh-baker emits OOV noise on bare spaces!
    out = re.sub(r"\s+", "", out).strip(",，、:：;；.-")
    if not _HAS_SPEAKABLE_RE.search(out):
        return ""
    return out


# Backward-compatible alias
_preprocess_for_zh_vits = _prepare_zh_tts_text


def _is_matcha_dir(folder: Path) -> bool:
    has_vocos = any(folder.glob("vocos*.onnx"))
    has_acoustic = (folder / "acoustic_model.onnx").is_file() or any(folder.glob("model-steps-*.onnx"))
    return has_vocos and has_acoustic and (folder / "tokens.txt").is_file() and (folder / "lexicon.txt").is_file()


def _is_vits_dir(folder: Path) -> bool:
    has_model = (folder / "model.onnx").is_file() or (folder / "model.int8.onnx").is_file()
    return has_model and (folder / "tokens.txt").is_file() and (folder / "lexicon.txt").is_file()


def _find_sherpa_tts_dir(configured_path: str = "") -> Path | None:
    candidates: list[Path] = []
    if configured_path.strip():
        candidates.append(Path(configured_path.strip()))
    env_path = os.environ.get("SHERPA_TTS_MODEL_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path))
    base = PROJECT_ROOT / "models" / "sherpa-tts"
    candidates.append(base)
    if base.is_dir():
        for child in sorted(base.iterdir()):
            if child.is_dir():
                candidates.append(child)

    # Prefer HD 22kHz Matcha-Vocos when present
    for folder in candidates:
        if folder.is_dir() and _is_matcha_dir(folder):
            return folder
    for folder in candidates:
        if folder.is_dir() and _is_vits_dir(folder):
            return folder
    return None


def _samples_to_wav_bytes(samples: list[float] | np.ndarray, sample_rate: int) -> bytes:
    arr = np.asarray(samples, dtype=np.float32).copy()
    if arr.size == 0:
        return b""
    peak = float(np.max(np.abs(arr)))
    if peak > 1e-4:
        gain = min(2.5, 0.78 / peak)
        arr = np.clip(arr * gain, -1.0, 1.0)
    # 8ms linear fade-in/out prevents inter-chunk clicks/pops
    fade_len = min(arr.size // 4, max(1, int(round(sample_rate * 0.008))))
    if fade_len > 1:
        ramp = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
        arr[:fade_len] *= ramp
        arr[-fade_len:] *= ramp[::-1]
    pcm16 = (arr * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


@dataclass(frozen=True)
class AudioClip:
    data: bytes
    format: str = "mp3"  # "mp3" | "wav"
    text: str = ""


class TTSEngine(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        """Engine identifier."""

    @abstractmethod
    async def synthesize(self, text: str, token: CancellationToken | None = None) -> AudioClip | None:
        """Synthesize text into audio bytes."""

    def warm_up(self) -> None:
        """Optional synchronous warmup hook invoked in a background thread at startup."""
        return None

    async def aclose(self) -> None:
        return None


class SherpaLocalTTSEngine(TTSEngine):
    """Offline sherpa-onnx neural TTS supporting HD 22kHz Matcha-Vocos & fast VITS."""

    def __init__(self, config: TTSConfig, model_dir: Path, *, num_threads: int = 4) -> None:
        self.config = config
        self.model_dir = model_dir
        self._num_threads = num_threads
        self._tts: object | None = None
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return "sherpa_tts"

    def warm_up(self) -> None:
        try:
            self._ensure_loaded()
        except Exception:
            pass

    def _resolve_sid(self) -> int:
        voice = (self.config.voice or "").strip()
        if voice in _VOICE_TO_AISHELL3_SID:
            return _VOICE_TO_AISHELL3_SID[voice]
        low = voice.lower()
        if any(k in low for k in ("xiao", "female", "candy", "researcher", "zf")):
            return 45
        return 10

    def _ensure_loaded(self) -> object:
        if self._tts is not None:
            return self._tts
        with self._lock:
            if self._tts is not None:
                return self._tts
            import sherpa_onnx

            fsts = [
                name
                for name in ("phone.fst", "date.fst", "number.fst", "new_heteronym.fst")
                if (self.model_dir / name).is_file()
            ]
            # kaldifst on Windows fails on non-ASCII absolute paths; chdir into model_dir during init.
            prev_cwd = os.getcwd()
            try:
                os.chdir(self.model_dir)
                if _is_matcha_dir(self.model_dir):
                    acoustic_candidates = sorted(self.model_dir.glob("model-steps-*.onnx"))
                    acoustic_name = (
                        "acoustic_model.onnx"
                        if (self.model_dir / "acoustic_model.onnx").is_file()
                        else acoustic_candidates[0].name
                    )
                    vocoder_name = sorted(self.model_dir.glob("vocos*.onnx"))[0].name
                    matcha_kwargs: dict[str, str] = {
                        "acoustic_model": acoustic_name,
                        "vocoder": vocoder_name,
                        "lexicon": "lexicon.txt",
                        "tokens": "tokens.txt",
                    }
                    if (self.model_dir / "dict").is_dir():
                        matcha_kwargs["dict_dir"] = "dict"
                    model_cfg = sherpa_onnx.OfflineTtsModelConfig(
                        matcha=sherpa_onnx.OfflineTtsMatchaModelConfig(**matcha_kwargs),
                        num_threads=self._num_threads,
                        provider="cpu",
                    )
                else:
                    model_name = "model.int8.onnx" if (self.model_dir / "model.int8.onnx").is_file() else "model.onnx"
                    vits_cfg = sherpa_onnx.OfflineTtsVitsModelConfig(
                        model=model_name,
                        lexicon="lexicon.txt",
                        tokens="tokens.txt",
                    )
                    model_cfg = sherpa_onnx.OfflineTtsModelConfig(
                        vits=vits_cfg,
                        num_threads=self._num_threads,
                        provider="cpu",
                    )
                tts_cfg = sherpa_onnx.OfflineTtsConfig(
                    model=model_cfg,
                    rule_fsts=",".join(fsts) if fsts else "",
                )
                self._tts = sherpa_onnx.OfflineTts(tts_cfg)
            finally:
                os.chdir(prev_cwd)
            return self._tts

    def _synth_sync(self, text: str) -> AudioClip | None:
        prepared = _prepare_zh_tts_text(text)
        if not prepared:
            return None
        tts = self._ensure_loaded()
        sid = self._resolve_sid()
        max_sid = int(getattr(tts, "num_speakers", 1)) - 1
        sid = max(0, min(sid, max_sid))
        speed = float(getattr(self.config, "sherpa_speed", 1.08) or 1.08)
        audio = tts.generate(prepared, sid=sid, speed=speed)  # type: ignore[attr-defined]
        wav_bytes = _samples_to_wav_bytes(audio.samples, audio.sample_rate)
        if not wav_bytes:
            return None
        return AudioClip(data=wav_bytes, format="wav", text=text)

    async def synthesize(self, text: str, token: CancellationToken | None = None) -> AudioClip | None:
        if not text.strip():
            return None
        if token is not None:
            token.raise_if_cancelled()
        clip = await asyncio.to_thread(self._synth_sync, text.strip())
        if token is not None:
            token.raise_if_cancelled()
        return clip


class EdgeTTSEngine(TTSEngine):
    """Streaming Microsoft Edge neural TTS via `edge-tts` with connection reuse."""

    def __init__(self, config: TTSConfig) -> None:
        self.config = config
        self._connector: object | None = None

    @property
    def name(self) -> str:
        return "edge_tts"

    def _get_connector(self) -> object:
        import aiohttp

        if self._connector is None or getattr(self._connector, "closed", True):
            self._connector = aiohttp.TCPConnector(limit=8, ttl_dns_cache=300)
        return self._connector

    async def synthesize(self, text: str, token: CancellationToken | None = None) -> AudioClip | None:
        if not text.strip():
            return None
        if token is not None:
            token.raise_if_cancelled()

        import edge_tts

        comm = edge_tts.Communicate(
            text=text.strip(),
            voice=self.config.voice,
            rate=self.config.rate,
            pitch=self.config.pitch,
            volume=self.config.volume,
            connector=self._get_connector(),  # type: ignore[arg-type]
        )
        buf = io.BytesIO()
        async for chunk in comm.stream():
            if token is not None:
                token.raise_if_cancelled()
            if chunk.get("type") == "audio" and chunk.get("data"):
                buf.write(chunk["data"])
        audio_bytes = buf.getvalue()
        if not audio_bytes:
            return None
        return AudioClip(data=audio_bytes, format="mp3", text=text)

    async def aclose(self) -> None:
        if self._connector is not None and not getattr(self._connector, "closed", True):
            await self._connector.close()  # type: ignore[attr-defined]
            self._connector = None


class OpenAITTSEngine(TTSEngine):
    """OpenAI-compatible `/audio/speech` TTS engine."""

    def __init__(self, config: TTSConfig) -> None:
        self.config = config
        self._client: httpx.AsyncClient | None = None

    @property
    def name(self) -> str:
        return "openai_tts"

    async def synthesize(self, text: str, token: CancellationToken | None = None) -> AudioClip | None:
        if not text.strip():
            return None
        if token is not None:
            token.raise_if_cancelled()
        base = (self.config.openai_base_url.strip() or "https://api.openai.com/v1").rstrip("/")
        if self._client is None or self._client.is_closed:
            headers = {"Content-Type": "application/json"}
            if self.config.openai_api_key.strip():
                headers["Authorization"] = f"Bearer {self.config.openai_api_key.strip()}"
            self._client = httpx.AsyncClient(base_url=base, headers=headers, timeout=30.0)
        resp = await self._client.post(
            "/audio/speech",
            json={
                "model": self.config.openai_model,
                "voice": self.config.openai_voice,
                "input": text.strip(),
                "response_format": "mp3",
            },
        )
        resp.raise_for_status()
        return AudioClip(data=resp.content, format="mp3", text=text)

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None


class Pyttsx3TTSEngine(TTSEngine):
    """Offline pyttsx3 synthesizer isolated inside a dedicated single-thread COM worker."""

    def __init__(self, config: TTSConfig) -> None:
        self.config = config
        self._req_queue: queue.Queue[tuple[str, asyncio.Future[bytes], asyncio.AbstractEventLoop] | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return "pyttsx3"

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run_worker, daemon=True, name="JarvisPyttsx3")
                self._worker.start()

    def _run_worker(self) -> None:
        try:
            import pyttsx3

            engine = pyttsx3.init()
            engine.setProperty("rate", 190)
        except Exception as exc:
            while True:
                item = self._req_queue.get()
                if item is None:
                    break
                _, fut, loop = item
                loop.call_soon_threadsafe(fut.set_exception, exc)
            return

        while True:
            item = self._req_queue.get()
            if item is None:
                break
            text, fut, loop = item
            fd, tmp_path = tempfile.mkstemp(suffix=".wav")
            os.close(fd)
            try:
                engine.save_to_file(text, tmp_path)
                engine.runAndWait()
                with open(tmp_path, "rb") as fh:
                    wav_bytes = fh.read()
                if not fut.done():
                    loop.call_soon_threadsafe(fut.set_result, wav_bytes)
            except Exception as exc:
                if not fut.done():
                    loop.call_soon_threadsafe(fut.set_exception, exc)
            finally:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    async def synthesize(self, text: str, token: CancellationToken | None = None) -> AudioClip | None:
        if not text.strip():
            return None
        if token is not None:
            token.raise_if_cancelled()
        self._ensure_worker()
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bytes] = loop.create_future()
        self._req_queue.put((text.strip(), fut, loop))
        wav_bytes = await fut
        if token is not None:
            token.raise_if_cancelled()
        if not wav_bytes:
            return None
        return AudioClip(data=wav_bytes, format="wav", text=text)

    async def aclose(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            self._req_queue.put(None)


class NullTTSEngine(TTSEngine):
    @property
    def name(self) -> str:
        return "disabled"

    async def synthesize(self, text: str, token: CancellationToken | None = None) -> AudioClip | None:
        return None


def _try_create_sherpa_tts(config: TTSConfig) -> SherpaLocalTTSEngine | None:
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return None
    model_dir = _find_sherpa_tts_dir(getattr(config, "sherpa_model_path", ""))
    if model_dir is None:
        return None
    return SherpaLocalTTSEngine(config, model_dir)


def create_tts_engine(config: TTSConfig) -> TTSEngine:
    if config.engine == "disabled":
        return NullTTSEngine()
    if config.engine == "openai_tts":
        return OpenAITTSEngine(config)
    if config.engine == "pyttsx3":
        return Pyttsx3TTSEngine(config)
    if config.engine in ("auto", "sherpa_tts"):
        sherpa = _try_create_sherpa_tts(config)
        if sherpa is not None:
            return sherpa
    try:
        import edge_tts  # noqa: F401

        return EdgeTTSEngine(config)
    except ImportError:
        return NullTTSEngine()
