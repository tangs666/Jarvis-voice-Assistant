"""Pluggable ASR engines: SenseVoiceSmall (sherpa-onnx, #1 Chinese), Faster-Whisper, Vosk, SR."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np

from jarvis.config import PROJECT_ROOT, ASRConfig

_SV_TAG_RE = re.compile(r"<\|[^|]+\|>")
_JARVIS_HOMOPHONE_RE = re.compile(
    r"[交教脚角焦浇娇叫价假佳加家夹甲嘉贾][微维威伟为位卫韦][斯丝思诗师私司]"
)
_JARVIS_WEISHANG_RE = re.compile(r"[价加家假佳贾]位上")
_HOTWORD_REPLACEMENTS: list[tuple[str, str]] = [
    ("堂果", "糖果"),
    ("唐果", "糖果"),
    ("掐的GPT", "ChatGPT"),
    ("掐GPT", "ChatGPT"),
    ("恰GPT", "ChatGPT"),
    ("open airI", "OpenAI"),
    ("open air", "OpenAI"),
    ("open AI", "OpenAI"),
    ("Open AI", "OpenAI"),
    ("可乐宝", "Keenable"),
    ("基纳宝", "Keenable"),
    ("基内宝", "Keenable"),
    ("开那宝", "Keenable"),
]

_JP_KR_RE = re.compile(r"[\u3040-\u30ff\uac00-\ud7af]")
_ZH_OR_ALNUM_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")
_REPEAT_ASCII_NOISE_RE = re.compile(r"^([a-z]{1,2})\1{2,}$", re.IGNORECASE)


def is_noise_hallucination(text: str, language: str = "zh") -> bool:
    """Filter out SenseVoice room-noise hallucinations (kana/hangul fragments, 'cecece', etc.)."""
    stripped = text.strip().strip("。！？，,.!?、；;·…—- \t\r\n")
    if not stripped:
        return True
    if _REPEAT_ASCII_NOISE_RE.match(stripped.replace(" ", "")):
        return True
    if (language or "zh").lower().startswith("zh"):
        has_zh = bool(re.search(r"[\u4e00-\u9fff]", stripped))
        has_jp_kr = bool(_JP_KR_RE.search(stripped))
        if has_jp_kr and not has_zh:
            return True
        if has_jp_kr and len(re.findall(r"[\u4e00-\u9fff]", stripped)) <= 1 and len(stripped) <= 3:
            return True
    if not _ZH_OR_ALNUM_RE.search(stripped):
        return True
    return False


def normalize_jarvis_hotwords(text: str) -> str:
    """Fix frequent Chinese homophone misrecognitions for J.A.R.V.I.S. and Keenable."""
    out = _SV_TAG_RE.sub("", text).strip()
    out = _JARVIS_HOMOPHONE_RE.sub("贾维斯", out)
    out = _JARVIS_WEISHANG_RE.sub("贾维斯", out)
    for wrong, right in _HOTWORD_REPLACEMENTS:
        if wrong in out:
            out = out.replace(wrong, right)
    return out


def _find_sense_voice_files(configured_path: str = "") -> tuple[Path, Path] | None:
    candidates: list[Path] = []
    if configured_path.strip():
        candidates.append(Path(configured_path.strip()))
    env_path = os.environ.get("SENSE_VOICE_MODEL_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path))
    base = PROJECT_ROOT / "models" / "sense-voice"
    candidates.append(base)
    if base.is_dir():
        for child in base.iterdir():
            if child.is_dir():
                candidates.append(child)

    for folder in candidates:
        if not folder.is_dir():
            continue
        tokens = folder / "tokens.txt"
        if not tokens.is_file():
            continue
        for model_name in ("model.int8.onnx", "model.onnx"):
            model_file = folder / model_name
            if model_file.is_file():
                return model_file, tokens
    return None


def _find_vosk_model(configured_path: str) -> Path | None:
    candidates: list[Path] = []
    if configured_path.strip():
        candidates.append(Path(configured_path.strip()))
    env_path = os.environ.get("VOSK_MODEL_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path))
    candidates.extend(
        [
            PROJECT_ROOT / "model",
            PROJECT_ROOT / "models" / "vosk-model-small-cn-0.22",
            PROJECT_ROOT / "models" / "model",
        ]
    )
    for p in candidates:
        if p.is_dir() and (p / "am").exists():
            return p
    return None


def detect_available_asr_engines(vosk_model_path: str = "", sense_voice_path: str = "") -> list[str]:
    available: list[str] = []
    try:
        import sherpa_onnx  # noqa: F401

        if _find_sense_voice_files(sense_voice_path) is not None:
            available.append("sense_voice")
    except ImportError:
        pass
    try:
        import faster_whisper  # noqa: F401

        available.append("faster_whisper")
    except ImportError:
        pass
    try:
        import vosk  # noqa: F401

        if _find_vosk_model(vosk_model_path) is not None:
            available.append("vosk")
    except ImportError:
        pass
    try:
        import speech_recognition  # noqa: F401

        available.append("speech_recognition")
    except ImportError:
        pass
    return available


class ASREngine(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        """Engine identifier."""

    @property
    def supports_streaming_partial(self) -> bool:
        return False

    @property
    def last_partial_stable(self) -> bool:
        return False

    @property
    def last_decode_ms(self) -> float:
        return 0.0

    @abstractmethod
    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        """Transcribe mono float32 audio array into text."""

    def feed_partial(self, audio: np.ndarray, sample_rate: int = 16000, *, channel: str = "utt") -> str:
        return ""

    def reset_stream(self, channel: str = "utt") -> None:
        return None


class SenseVoiceASR(ASREngine):
    """Alibaba DAMO SenseVoiceSmall via sherpa-onnx (~70ms latency, top Mandarin+English accuracy)."""

    def __init__(
        self,
        model_path: Path,
        tokens_path: Path,
        *,
        language: str = "zh",
        num_threads: int = 4,
    ) -> None:
        import sherpa_onnx

        self._language = (language or "zh").strip().lower()
        self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model_path),
            tokens=str(tokens_path),
            num_threads=num_threads,
            language=self._language,
            use_itn=True,
            debug=False,
        )
        self.last_emotion: str = ""
        self._init_partial_state()

    def _init_partial_state(self) -> None:
        self._last_partial_text: str = ""
        self._probe_partial_text: str = ""
        self._partial_stable: bool = False
        self._utt_buf: np.ndarray = np.empty(0, dtype=np.float32)
        self._probe_buf: np.ndarray = np.empty(0, dtype=np.float32)
        self._last_decode_ts: float = 0.0
        self._probe_last_decode_ts: float = 0.0
        self._interval: float = 0.30
        self._min_partial_seconds: float = 1.2
        self._last_decode_ms: float = 0.0
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return "sense_voice"

    @property
    def supports_streaming_partial(self) -> bool:
        return True

    @property
    def last_partial_stable(self) -> bool:
        return self._partial_stable

    @property
    def last_decode_ms(self) -> float:
        return self._last_decode_ms

    def _decode(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        stream = self._recognizer.create_stream()
        stream.accept_waveform(sample_rate, pcm)
        self._recognizer.decode_stream(stream)
        raw = str(getattr(stream.result, "text", "") or "")
        emo = str(getattr(stream.result, "emotion", "") or "").strip("<|>").upper()
        if emo:
            self.last_emotion = emo
        return normalize_jarvis_hotwords(raw)

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        pcm = np.asarray(audio, dtype=np.float32)
        if pcm.size == 0:
            return ""
        # Blocking lock guarantees final transcription always takes priority over partial.
        with self._lock:
            return self._decode(pcm, sample_rate)

    def feed_partial(self, audio: np.ndarray, sample_rate: int = 16000, *, channel: str = "utt") -> str:
        chunk = np.asarray(audio, dtype=np.float32).reshape(-1)
        is_probe = channel == "probe"
        if chunk.size > 0:
            max_samples = int(sample_rate * (8.0 if is_probe else 25.0))
            buf = self._probe_buf if is_probe else self._utt_buf
            buf = chunk.copy() if buf.size == 0 else np.concatenate([buf, chunk])
            if buf.size > max_samples:
                buf = buf[-max_samples:].copy()
            if is_probe:
                self._probe_buf = buf
            else:
                self._utt_buf = buf
        else:
            buf = self._probe_buf if is_probe else self._utt_buf

        prev_text = self._probe_partial_text if is_probe else self._last_partial_text
        if sample_rate <= 0 or (buf.size / float(sample_rate)) < self._min_partial_seconds:
            return prev_text

        now = time.perf_counter()
        last_ts = self._probe_last_decode_ts if is_probe else self._last_decode_ts
        if last_ts > 0.0 and (now - last_ts) < self._interval:
            return prev_text

        if not self._lock.acquire(blocking=False):
            return prev_text
        try:
            t0 = time.perf_counter()
            raw_text = self._decode(buf, sample_rate)
            dt = time.perf_counter() - t0
            self._last_decode_ms = round(dt * 1000.0, 1)
            if is_probe:
                self._probe_last_decode_ts = now
            else:
                self._last_decode_ts = now
            self._interval = 0.45 if dt > 0.20 else 0.30

            text = (raw_text or "").strip()
            cleaned = text.strip("。！？，,.!?、；;·…—- \t\r\n")
            if len(cleaned) < 2 or is_noise_hallucination(text, self._language):
                return prev_text

            if is_probe:
                self._probe_partial_text = text
                return text

            prev_clean = prev_text.strip().rstrip("。！？，,.!?、；;·…—- \t\r\n")
            curr_clean = text.strip().rstrip("。！？，,.!?、；;·…—- \t\r\n")
            self._partial_stable = bool(
                prev_clean and (curr_clean.startswith(prev_clean) or prev_clean.startswith(curr_clean))
            )
            self._last_partial_text = text
            return text
        finally:
            self._lock.release()

    def reset_stream(self, channel: str = "utt") -> None:
        if channel in ("utt", "all"):
            self._utt_buf = np.empty(0, dtype=np.float32)
            self._last_partial_text = ""
            self._partial_stable = False
            self._last_decode_ts = 0.0
        if channel in ("probe", "all"):
            self._probe_buf = np.empty(0, dtype=np.float32)
            self._probe_partial_text = ""
            self._probe_last_decode_ts = 0.0


class FasterWhisperASR(ASREngine):
    """Fast local CPU int8 Whisper ASR tuned for Mandarin + English mixed speech."""

    def __init__(self, model_size: str = "base", language: str = "zh") -> None:
        from faster_whisper import WhisperModel

        self._model = WhisperModel(model_size, device="cpu", compute_type="int8")
        self._language = language or None

    @property
    def name(self) -> str:
        return "faster_whisper"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        pcm = audio.astype(np.float32, copy=False)
        segments, _ = self._model.transcribe(
            pcm,
            language=self._language,
            beam_size=1,
            vad_filter=False,
            initial_prompt="以下是普通话或中英文混合对话，常见词汇包括：贾维斯、Keenable、人工智能。",
        )
        raw = "".join(seg.text for seg in segments).strip()
        return normalize_jarvis_hotwords(raw)


class VoskASR(ASREngine):
    def __init__(self, model_path: Path, sample_rate: int = 16000) -> None:
        from vosk import KaldiRecognizer, Model

        self._model = Model(str(model_path))
        self._sample_rate = sample_rate
        self._rec = KaldiRecognizer(self._model, sample_rate)
        self._barge_rec = KaldiRecognizer(self._model, sample_rate)

    @property
    def name(self) -> str:
        return "vosk"

    @property
    def supports_streaming_partial(self) -> bool:
        return True

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        from vosk import KaldiRecognizer

        rec = KaldiRecognizer(self._model, sample_rate)
        pcm16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16).tobytes()
        rec.AcceptWaveform(pcm16)
        res = json.loads(rec.FinalResult())
        return normalize_jarvis_hotwords(str(res.get("text", "")).replace(" ", ""))

    def feed_partial(self, audio: np.ndarray, sample_rate: int = 16000, *, channel: str = "utt") -> str:
        pcm16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16).tobytes()
        rec = self._barge_rec if channel == "probe" else self._rec
        rec.AcceptWaveform(pcm16)
        partial = json.loads(rec.PartialResult()).get("partial", "")
        return str(partial).replace(" ", "").strip()

    def reset_stream(self, channel: str = "utt") -> None:
        try:
            if channel in ("probe", "all"):
                self._barge_rec.Reset()
            if channel in ("utt", "all"):
                self._rec.Reset()
        except Exception:
            pass


class SpeechRecognitionASR(ASREngine):
    def __init__(self, language: str = "zh-CN") -> None:
        import speech_recognition as sr

        self._sr = sr
        self._recognizer = sr.Recognizer()
        self._language = "zh-CN" if language.startswith("zh") else language

    @property
    def name(self) -> str:
        return "speech_recognition"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        pcm16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16).tobytes()
        audio_data = self._sr.AudioData(pcm16, sample_rate, 2)
        try:
            return normalize_jarvis_hotwords(str(self._recognizer.recognize_google(audio_data, language=self._language)))
        except Exception:
            return ""


class NullASR(ASREngine):
    @property
    def name(self) -> str:
        return "disabled"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        return ""


def create_asr_engine(config: ASRConfig, sample_rate: int = 16000) -> ASREngine:
    def _thread_count() -> int:
        if config.num_threads > 0:
            return config.num_threads
        try:
            available = len(os.sched_getaffinity(0))
        except (AttributeError, OSError):
            available = os.cpu_count() or 2
        return max(1, min(4, available))

    engine = config.engine
    if engine == "disabled":
        return NullASR()

    order = (
        ["sense_voice", "faster_whisper", "vosk", "speech_recognition"]
        if engine == "auto"
        else [engine]
    )
    for name in order:
        try:
            if name == "sense_voice":
                found = _find_sense_voice_files(getattr(config, "sense_voice_model_path", ""))
                if found is not None:
                    return SenseVoiceASR(
                        found[0], found[1], language=config.language or "zh", num_threads=_thread_count()
                    )
            if name == "faster_whisper":
                return FasterWhisperASR(config.whisper_model_size, config.language)
            if name == "vosk":
                mp = _find_vosk_model(config.vosk_model_path)
                if mp is not None:
                    return VoskASR(mp, sample_rate=sample_rate)
            if name == "speech_recognition":
                return SpeechRecognitionASR(config.language)
        except Exception:
            continue
    return NullASR()
