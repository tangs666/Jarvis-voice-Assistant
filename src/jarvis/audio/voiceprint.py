"""Speaker voiceprint enrollment and verification via sherpa-onnx WeSpeaker ResNet34."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

import numpy as np

from jarvis.config import PROJECT_ROOT


def _find_voiceprint_model(configured_path: str = "") -> Path | None:
    candidates: list[Path] = []
    if configured_path.strip():
        candidates.append(Path(configured_path.strip()))
    env_path = os.environ.get("VOICEPRINT_MODEL_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path))
    base = PROJECT_ROOT / "models" / "speaker"
    candidates.extend(
        [
            base / "wespeaker_zh_cnceleb_resnet34.onnx",
            base / "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
        ]
    )
    if base.is_dir():
        for p in sorted(base.glob("*.onnx")):
            candidates.append(p)
    for p in candidates:
        if p.is_file():
            return p
    return None


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm < 1e-8:
        return arr
    return arr / norm


class VoiceprintVerifier:
    """Manages local speaker embedding extraction, 3-sample enrollment, and cosine verification."""

    def __init__(
        self,
        *,
        model_path: str = "",
        profile_path: str | Path = "data/voiceprint.npy",
        num_threads: int = 2,
    ) -> None:
        self._model_path = _find_voiceprint_model(model_path)
        p = Path(profile_path)
        self._profile_path = p if p.is_absolute() else (PROJECT_ROOT / p)
        self._num_threads = num_threads
        self._extractor: object | None = None
        self._lock = threading.Lock()
        self._profile: np.ndarray | None = None
        self._enrolling = False
        self._enroll_target = 3
        self._enroll_samples: list[np.ndarray] = []
        self._load_profile()

    @property
    def is_available(self) -> bool:
        if self._model_path is None:
            return False
        try:
            import sherpa_onnx  # noqa: F401
        except ImportError:
            return False
        return hasattr(__import__("sherpa_onnx"), "SpeakerEmbeddingExtractor")

    @property
    def is_enrolled(self) -> bool:
        return self._profile is not None and self._profile.size > 0

    @property
    def is_enrolling(self) -> bool:
        return self._enrolling

    def _load_profile(self) -> None:
        if not self._profile_path.is_file():
            self._profile = None
            return
        try:
            arr = np.load(str(self._profile_path))
            if arr.size > 0:
                self._profile = _l2_normalize(arr)
        except Exception:
            self._profile = None

    def _save_profile(self, vec: np.ndarray) -> None:
        self._profile_path.parent.mkdir(parents=True, exist_ok=True)
        np.save(str(self._profile_path), _l2_normalize(vec))

    def _ensure_extractor(self) -> object | None:
        if self._extractor is not None:
            return self._extractor
        if self._model_path is None:
            return None
        with self._lock:
            if self._extractor is not None:
                return self._extractor
            import sherpa_onnx

            prev_cwd = os.getcwd()
            try:
                os.chdir(self._model_path.parent)
                cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=self._model_path.name,
                    num_threads=self._num_threads,
                    provider="cpu",
                )
                self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
            finally:
                os.chdir(prev_cwd)
            return self._extractor

    def extract(self, audio: np.ndarray, sample_rate: int = 16000) -> np.ndarray | None:
        pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
        if pcm.size < int(sample_rate * 0.35):
            return None
        ext = self._ensure_extractor()
        if ext is None:
            return None
        stream = ext.create_stream()  # type: ignore[attr-defined]
        stream.accept_waveform(sample_rate, pcm)
        stream.input_finished()
        if not ext.is_ready(stream):  # type: ignore[attr-defined]
            return None
        raw = ext.compute(stream)  # type: ignore[attr-defined]
        emb = _l2_normalize(np.asarray(raw, dtype=np.float32))
        return emb if emb.size > 0 else None

    def start_enrollment(self, target_samples: int = 3) -> None:
        with self._lock:
            self._enrolling = True
            self._enroll_target = max(1, target_samples)
            self._enroll_samples = []

    def cancel_enrollment(self) -> None:
        with self._lock:
            self._enrolling = False
            self._enroll_samples = []

    def add_enrollment_sample(self, audio: np.ndarray, sample_rate: int = 16000) -> tuple[int, int, bool]:
        """Add one utterance during enrollment. Returns (count, target, done)."""
        emb = self.extract(audio, sample_rate)
        with self._lock:
            if emb is None:
                return len(self._enroll_samples), self._enroll_target, False
            self._enroll_samples.append(emb)
            count = len(self._enroll_samples)
            target = self._enroll_target
            if count >= target:
                avg = _l2_normalize(np.mean(np.stack(self._enroll_samples, axis=0), axis=0))
                self._profile = avg
                self._save_profile(avg)
                self._enrolling = False
                self._enroll_samples = []
                return count, target, True
            return count, target, False

    def verify(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
        threshold: float = 0.52,
    ) -> tuple[bool, float]:
        """Return (passed, cosine_similarity). Short/unavailable clips fall back to False/True safely."""
        if self._profile is None:
            return True, 1.0
        emb = self.extract(audio, sample_rate)
        if emb is None:
            return False, 0.0
        if emb.shape != self._profile.shape:
            return True, 1.0
        sim = float(np.dot(emb, self._profile))
        return sim >= threshold, sim

    def clear(self) -> None:
        with self._lock:
            self._profile = None
            self._enrolling = False
            self._enroll_samples = []
            if self._profile_path.is_file():
                self._profile_path.unlink(missing_ok=True)

    def status(self) -> dict[str, Any]:
        return {
            "available": self.is_available,
            "enrolled": self.is_enrolled,
            "enrolling": self._enrolling,
            "enroll_progress": len(self._enroll_samples),
            "enroll_target": self._enroll_target,
        }
