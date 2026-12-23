"""Real-time audio RMS/FFT analyzer and adaptive Voice Activity Detector (VAD)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class AudioFrameMetrics:
    rms: float
    level: float  # normalized 0.0..1.0
    spectrum: list[float]  # 32 bands, normalized 0.0..1.0


class AudioAnalyzer:
    """Computes RMS amplitude and 32-band logarithmic FFT spectrum for HUD visualizers."""

    def __init__(self, sample_rate: int = 16000, num_bands: int = 32) -> None:
        self.sample_rate = sample_rate
        self.num_bands = num_bands
        self._last_spectrum = [0.0] * num_bands

    def analyze(self, samples: np.ndarray) -> AudioFrameMetrics:
        if samples.size == 0:
            return AudioFrameMetrics(rms=0.0, level=0.0, spectrum=[0.0] * self.num_bands)

        if samples.dtype == np.int16:
            x = samples.astype(np.float32) / 32768.0
        else:
            x = samples.astype(np.float32, copy=False)
        if x.ndim > 1:
            x = x.mean(axis=1)

        rms = float(np.sqrt(np.mean(x * x)))
        level = min(1.0, rms * 6.5)

        n = max(128, min(1024, 1 << (int(x.size - 1).bit_length() if x.size > 1 else 7)))
        if x.size < n:
            padded = np.zeros(n, dtype=np.float32)
            padded[: x.size] = x
            frame = padded
        else:
            frame = x[-n:]

        windowed = frame * np.hanning(n).astype(np.float32)
        mag = np.abs(np.fft.rfft(windowed))
        freqs = np.fft.rfftfreq(n, d=1.0 / self.sample_rate)

        f_min = 80.0
        f_max = min(6500.0, self.sample_rate * 0.48)
        edges = np.geomspace(f_min, f_max, self.num_bands + 1)

        bands: list[float] = []
        for i in range(self.num_bands):
            mask = (freqs >= edges[i]) & (freqs < edges[i + 1])
            if np.any(mask):
                val = float(np.mean(mag[mask]))
            else:
                idx = int(np.searchsorted(freqs, edges[i]))
                idx = min(max(idx, 0), mag.size - 1)
                val = float(mag[idx])
            norm = min(1.0, (val / (n * 0.08)) ** 0.65)
            prev = self._last_spectrum[i]
            smoothed = norm if norm > prev else prev * 0.72 + norm * 0.28
            bands.append(round(smoothed, 4))

        self._last_spectrum = bands
        return AudioFrameMetrics(rms=rms, level=level, spectrum=bands)


class AdaptiveVAD:
    """Adaptive noise-floor + RMS + ZCR VAD with pre-roll ring buffer and hangover."""

    def __init__(
        self,
        sample_rate: int = 16000,
        block_ms: int = 30,
        silence_ms: int = 420,
        preroll_ms: int = 300,
        min_speech_ms: int = 100,
        energy_multiplier: float = 2.1,
        min_threshold: float = 0.010,
    ) -> None:
        self.sample_rate = sample_rate
        self.block_ms = max(10, block_ms)
        self.silence_frames = max(1, silence_ms // self.block_ms)
        self.preroll_frames = max(0, preroll_ms // self.block_ms)
        self.min_speech_frames = max(1, min_speech_ms // self.block_ms)
        self.energy_multiplier = energy_multiplier
        self.min_threshold = min_threshold

        self._noise_floor = min_threshold * 0.4
        self._preroll: deque[np.ndarray] = deque(maxlen=max(1, self.preroll_frames))
        self._speech_buffer: list[np.ndarray] = []
        self._in_speech = False
        self._speech_frame_count = 0
        self._silence_frame_count = 0

    @property
    def is_speaking(self) -> bool:
        return self._in_speech

    @property
    def threshold(self) -> float:
        return max(self.min_threshold, self._noise_floor * self.energy_multiplier)

    def reset(self) -> None:
        self._preroll.clear()
        self._speech_buffer.clear()
        self._in_speech = False
        self._speech_frame_count = 0
        self._silence_frame_count = 0

    def seed_speech(self, frames: list[np.ndarray]) -> None:
        """Seed pre-roll and interrupting frames so barge-in speech flows directly into ASR."""
        self.reset()
        cleaned: list[np.ndarray] = []
        for frame in frames:
            x = np.asarray(frame, dtype=np.float32).copy()
            if x.ndim > 1:
                x = x.mean(axis=1)
            if x.size > 0:
                cleaned.append(x)
        if not cleaned:
            return
        self._in_speech = True
        self._speech_buffer = cleaned
        self._speech_frame_count = max(1, len(cleaned))
        self._silence_frame_count = 0

    def _is_speech_frame(self, frame: np.ndarray) -> tuple[bool, float]:
        rms = float(np.sqrt(np.mean(frame * frame)))
        if frame.size > 1:
            zcr = float(np.mean(np.abs(np.diff(np.signbit(frame).astype(np.float32)))))
        else:
            zcr = 0.0
        # Relaxed ZCR window preserves crisp short Chinese syllables (e.g. "糖果", "停")
        is_voiced = rms >= self.threshold and 0.005 <= zcr <= 0.72
        return is_voiced, rms

    def process_frame(self, frame: np.ndarray) -> np.ndarray | None:
        """Feed one float32 mono audio frame. Returns complete utterance when speech ends."""
        x = frame.astype(np.float32, copy=True)
        if x.ndim > 1:
            x = x.mean(axis=1)

        is_voiced, rms = self._is_speech_frame(x)

        if not self._in_speech:
            if is_voiced:
                self._in_speech = True
                self._speech_buffer = list(self._preroll)
                self._speech_buffer.append(x)
                self._preroll.clear()
                self._speech_frame_count = 1
                self._silence_frame_count = 0
            else:
                # Slowly adapt noise floor downward/upward during quiet frames
                alpha = 0.05 if rms > self._noise_floor else 0.12
                self._noise_floor = (1.0 - alpha) * self._noise_floor + alpha * min(rms, self.min_threshold * 1.5)
                if self.preroll_frames > 0:
                    self._preroll.append(x)
            return None

        self._speech_buffer.append(x)
        if is_voiced:
            self._speech_frame_count += 1
            self._silence_frame_count = 0
        else:
            self._silence_frame_count += 1
            if self._silence_frame_count >= self.silence_frames:
                frames = list(self._speech_buffer)
                valid = self._speech_frame_count >= self.min_speech_frames
                self.reset()
                if valid and frames:
                    return np.concatenate(frames)
                return None

        # Safety cap: flush utterance after ~25 seconds
        max_frames = int(25000 / self.block_ms)
        if len(self._speech_buffer) >= max_frames:
            frames = list(self._speech_buffer)
            self.reset()
            return np.concatenate(frames)
        return None


def _find_silero_vad_model(configured_path: str = "") -> str | None:
    import os
    from pathlib import Path

    from jarvis.config import PROJECT_ROOT

    candidates: list[Path] = []
    if configured_path.strip():
        candidates.append(Path(configured_path.strip()))
    env_p = os.environ.get("SILERO_VAD_MODEL_PATH", "").strip()
    if env_p:
        candidates.append(Path(env_p))
    candidates.append(PROJECT_ROOT / "models" / "vad" / "silero_vad.onnx")
    for p in candidates:
        if p.is_file():
            return str(p)
    return None


class SileroVAD:
    """Neural Silero VAD via sherpa-onnx: rejects room/fan/TV noise while preserving complete sentences."""

    WINDOW_SIZE = 512

    def __init__(
        self,
        model_path: str,
        *,
        sample_rate: int = 16000,
        block_ms: int = 30,
        threshold: float = 0.52,
        silence_ms: int = 850,
        preroll_ms: int = 300,
        min_speech_ms: int = 220,
    ) -> None:
        import os
        from pathlib import Path

        import sherpa_onnx

        self.sample_rate = sample_rate
        self.block_ms = max(10, block_ms)
        self.silence_frames = max(1, silence_ms // self.block_ms)
        self.preroll_frames = max(0, preroll_ms // self.block_ms)
        self.min_speech_frames = max(1, min_speech_ms // self.block_ms)
        self.threshold = float(threshold)
        self.energy_multiplier = 2.6
        self.min_threshold = 0.016

        mp = Path(model_path)
        prev_cwd = os.getcwd()
        try:
            os.chdir(mp.parent)
            vad_cfg = sherpa_onnx.VadModelConfig(
                silero_vad=sherpa_onnx.SileroVadModelConfig(
                    model=mp.name,
                    threshold=self.threshold,
                    min_silence_duration=max(0.15, silence_ms / 1000.0),
                    min_speech_duration=max(0.08, min_speech_ms / 1000.0),
                    window_size=self.WINDOW_SIZE,
                ),
                sample_rate=sample_rate,
                num_threads=1,
                provider="cpu",
            )
            self._vad = sherpa_onnx.VoiceActivityDetector(vad_cfg, buffer_size_in_seconds=30)
        finally:
            os.chdir(prev_cwd)

        self._pending = np.empty(0, dtype=np.float32)
        self._seeded_frames: list[np.ndarray] = []
        self._in_speech = False

    @property
    def is_speaking(self) -> bool:
        return self._in_speech or bool(self._vad.is_speech_detected())

    def reset(self) -> None:
        self._vad.reset()
        self._pending = np.empty(0, dtype=np.float32)
        self._seeded_frames.clear()
        self._in_speech = False

    def seed_speech(self, frames: list[np.ndarray]) -> None:
        self.reset()
        cleaned: list[np.ndarray] = []
        for frame in frames:
            x = np.asarray(frame, dtype=np.float32).copy()
            if x.ndim > 1:
                x = x.mean(axis=1)
            if x.size > 0:
                cleaned.append(x)
        if not cleaned:
            return
        self._seeded_frames = cleaned
        self._in_speech = True
        # Also prime Silero's internal buffer with the carry-over samples
        self._feed_samples(np.concatenate(cleaned))

    def _feed_samples(self, samples: np.ndarray) -> None:
        if samples.size == 0:
            return
        buf = samples if self._pending.size == 0 else np.concatenate([self._pending, samples])
        pos = 0
        ws = self.WINDOW_SIZE
        while pos + ws <= buf.size:
            self._vad.accept_waveform(buf[pos : pos + ws])
            pos += ws
        self._pending = buf[pos:].copy()

    def process_frame(self, frame: np.ndarray) -> np.ndarray | None:
        x = np.asarray(frame, dtype=np.float32).copy()
        if x.ndim > 1:
            x = x.mean(axis=1)
        if x.size == 0:
            return None

        self._feed_samples(x)
        if self._vad.is_speech_detected():
            self._in_speech = True

        if not self._vad.empty():
            seg = np.asarray(self._vad.front.samples, dtype=np.float32).copy()
            self._vad.pop()
            self._in_speech = bool(self._vad.is_speech_detected())
            if self._seeded_frames:
                prefix = np.concatenate(self._seeded_frames)
                self._seeded_frames.clear()
                # Avoid duplicating exact overlap when Silero emitted a short tail
                if seg.size < prefix.size // 2:
                    seg = np.concatenate([prefix, seg])
            return seg if seg.size > 0 else None

        return None
