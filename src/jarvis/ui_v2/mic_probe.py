"""Standalone real-time microphone RMS & 32-band FFT probe for Stage 6 live orb reaction testing."""

from __future__ import annotations

import threading
from collections.abc import Callable

import numpy as np

from jarvis.audio.vad import AudioAnalyzer, AudioFrameMetrics


class LiveMicProbe:
    """Lightweight sounddevice input probe streaming real mic RMS/spectrum without triggering ASR."""

    def __init__(
        self,
        on_level: Callable[[AudioFrameMetrics], None],
        *,
        sample_rate: int = 16000,
        block_ms: int = 40,
    ) -> None:
        self._on_level = on_level
        self._sample_rate = max(8000, int(sample_rate))
        self._block_size = max(160, int(self._sample_rate * max(20, int(block_ms)) / 1000))
        self._analyzer = AudioAnalyzer(sample_rate=self._sample_rate, num_bands=32)
        self._lock = threading.Lock()
        self._stream: object | None = None
        self._active = False

    @property
    def is_active(self) -> bool:
        with self._lock:
            return self._active

    def start(self) -> bool:
        with self._lock:
            if self._active:
                return True
            try:
                import sounddevice as sd

                def _cb(indata, _frames, _time_info, _status) -> None:
                    try:
                        mono = np.asarray(indata[:, 0], dtype=np.float32)
                        metrics = self._analyzer.analyze(mono)
                        self._on_level(metrics)
                    except Exception:
                        pass

                stream = sd.InputStream(
                    samplerate=self._sample_rate,
                    channels=1,
                    dtype="float32",
                    blocksize=self._block_size,
                    callback=_cb,
                )
                stream.start()
                self._stream = stream
                self._active = True
                return True
            except Exception:
                self._stream = None
                self._active = False
                return False

    def stop(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
            was_active = self._active
            self._active = False
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if was_active:
            try:
                self._on_level(AudioFrameMetrics(rms=0.0, level=0.0, spectrum=[0.0] * 32))
            except Exception:
                pass
