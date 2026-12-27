"""Low-latency streaming audio player with real-time FFT feedback and instant barge-in stop."""

from __future__ import annotations

import io
import queue
import threading
import time
import wave
from collections import deque
from collections.abc import Callable

import numpy as np

from jarvis.audio.tts import AudioClip
from jarvis.audio.vad import AudioAnalyzer, AudioFrameMetrics


def decode_audio_clip(clip: AudioClip) -> tuple[np.ndarray, int]:
    """Decode MP3 or WAV AudioClip bytes into mono float32 PCM samples + sample rate."""
    fmt = clip.format.lower()
    if fmt == "mp3":
        import miniaudio

        decoded = miniaudio.decode(
            clip.data,
            output_format=miniaudio.SampleFormat.FLOAT32,
            nchannels=1,
            sample_rate=24000,
        )
        samples = np.frombuffer(decoded.samples, dtype=np.float32).copy()
        return samples, int(decoded.sample_rate)

    if fmt == "wav":
        with wave.open(io.BytesIO(clip.data), "rb") as wf:
            sr = wf.getframerate()
            channels = wf.getnchannels()
            sw = wf.getsampwidth()
            raw = wf.readframes(wf.getnframes())
        if sw == 2:
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif sw == 4:
            arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        else:
            arr = np.frombuffer(raw, dtype=np.uint8).astype(np.float32) / 128.0 - 1.0
        if channels > 1:
            arr = arr.reshape(-1, channels).mean(axis=1)
        return arr, int(sr)

    raise ValueError(f"Unsupported audio format: {clip.format}")


def resample_pcm(samples: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """Fast vectorized linear resampling for mono float32 PCM."""
    if src_sr == dst_sr or samples.size == 0:
        return samples.astype(np.float32, copy=False)
    dst_len = max(1, int(round(samples.size * float(dst_sr) / float(src_sr))))
    x_old = np.linspace(0.0, 1.0, num=samples.size, endpoint=False, dtype=np.float64)
    x_new = np.linspace(0.0, 1.0, num=dst_len, endpoint=False, dtype=np.float64)
    return np.interp(x_new, x_old, samples).astype(np.float32)


class AudioPlayer:
    """Persistent low-latency streaming playback queue with <20ms stop() and live FFT callbacks."""

    OUTPUT_SR = 24000

    def __init__(
        self,
        on_level: Callable[[AudioFrameMetrics], None] | None = None,
        on_idle: Callable[[], None] | None = None,
        on_first_audio: Callable[[], None] | None = None,
    ) -> None:
        self._on_level = on_level
        self._on_idle = on_idle
        self._on_first_audio = on_first_audio
        self._queue: queue.Queue[AudioClip | None] = queue.Queue()
        self._stop_event = threading.Event()
        self._playing = False
        self._current_rms = 0.0
        self._current_text = ""
        self._recent_texts: deque[str] = deque(maxlen=4)
        self._recent_segments: deque[tuple[float, str]] = deque(maxlen=6)
        self._lock = threading.Lock()
        self._stream_lock = threading.Lock()
        self._stream: object | None = None
        self._stream_sr = self.OUTPUT_SR
        self._worker: threading.Thread | None = None
        self._available = self._check_output_available()
        self._running = True

    @property
    def is_available(self) -> bool:
        return self._available

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._playing

    @property
    def current_rms(self) -> float:
        with self._lock:
            return self._current_rms

    def _record_segment_locked(self, text: str, *, ts: float | None = None) -> None:
        cleaned = (text or "").strip()
        if not cleaned:
            return
        now = time.monotonic() if ts is None else ts
        # Refresh timestamp if the same text is already the latest segment
        if self._recent_segments and self._recent_segments[-1][1] == cleaned:
            self._recent_segments[-1] = (now, cleaned)
        else:
            self._recent_segments.append((now, cleaned))
        if not self._recent_texts or self._recent_texts[-1] != cleaned:
            self._recent_texts.append(cleaned)

    def register_text(self, text: str) -> None:
        """Register upcoming/narrator TTS text immediately so echo guard covers queued speech."""
        cleaned = (text or "").strip()
        if not cleaned:
            return
        with self._lock:
            self._record_segment_locked(cleaned)

    @property
    def recent_playback_texts(self) -> list[str]:
        """Return deduplicated current & recent spoken segments (retained >=0.8s after playback)."""
        now = time.monotonic()
        with self._lock:
            playing = self._playing
            cur = self._current_text.strip()
            segs = list(self._recent_segments)
        out: list[str] = []

        def _add(val: str) -> None:
            v = (val or "").strip()
            if v and v not in out:
                out.append(v)

        if playing:
            for _ts, txt in segs[-4:]:
                _add(txt)
            _add(cur)
            return out

        # Retain segments for 1.0s (>= 0.8s requirement) after playback ends; always include
        # the last 2 segments while within the post-playback retention window.
        active = [(ts, txt) for ts, txt in segs if (now - ts) <= 1.0]
        if active:
            for _ts, txt in segs[-2:]:
                _add(txt)
            for _ts, txt in active:
                _add(txt)
        return out

    @property
    def playback_text(self) -> str:
        """Current and immediately preceding spoken text for microphone echo checks."""
        parts = self.recent_playback_texts
        if parts:
            return "。".join(parts)
        with self._lock:
            fallback = [*self._recent_texts, self._current_text]
        return "。".join(p for p in fallback if p)

    @staticmethod
    def _check_output_available() -> bool:
        try:
            import sounddevice as sd

            devices = sd.query_devices()
            return any(d.get("max_output_channels", 0) > 0 for d in devices)
        except Exception:
            return False

    def start(self) -> None:
        with self._lock:
            self._running = True
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._loop, daemon=True, name="JarvisAudioPlayer")
                self._worker.start()

    def enqueue(self, clip: AudioClip) -> None:
        if not self._available:
            return
        if clip.text:
            self.register_text(clip.text)
        self._stop_event.clear()
        self.start()
        self._queue.put(clip)

    def _ensure_stream(self):
        import sounddevice as sd

        with self._stream_lock:
            if self._stream is not None:
                return self._stream
            for sr, lat in ((self.OUTPUT_SR, "low"), (self.OUTPUT_SR, None)):
                try:
                    kwargs = {"samplerate": sr, "channels": 1, "dtype": "float32"}
                    if lat is not None:
                        kwargs["latency"] = lat
                    stream = sd.OutputStream(**kwargs)
                    stream.start()
                    self._stream = stream
                    self._stream_sr = sr
                    return stream
                except Exception:
                    continue
            # Last-resort fallback to device default sample rate
            dev = sd.query_devices(kind="output")
            sr = int(round(float(dev.get("default_samplerate", self.OUTPUT_SR))))
            stream = sd.OutputStream(samplerate=sr, channels=1, dtype="float32")
            stream.start()
            self._stream = stream
            self._stream_sr = sr
            return stream

    def _abort_stream(self) -> None:
        with self._stream_lock:
            stream = self._stream
            self._stream = None
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def stop(self) -> None:
        """Abort current playback and drain queued clips immediately (<20ms)."""
        self._stop_event.set()
        while True:
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                break
        self._abort_stream()
        with self._lock:
            self._playing = False
            self._current_rms = 0.0
            if self._current_text:
                self._record_segment_locked(self._current_text)
            self._current_text = ""
        if self._on_level:
            self._on_level(AudioFrameMetrics(rms=0.0, level=0.0, spectrum=[0.0] * 32))

    def shutdown(self) -> None:
        self._running = False
        self.stop()
        self._queue.put(None)

    def _loop(self) -> None:
        while self._running:
            try:
                clip = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if clip is None:
                self._queue.task_done()
                break
            if self._stop_event.is_set():
                self._queue.task_done()
                continue

            try:
                self._play_clip(clip)
            except Exception:
                pass
            finally:
                self._queue.task_done()
                if self._queue.empty() and not self._stop_event.is_set():
                    with self._lock:
                        self._playing = False
                        self._current_rms = 0.0
                        if self._current_text:
                            self._record_segment_locked(self._current_text)
                        self._current_text = ""
                    if self._on_level:
                        self._on_level(AudioFrameMetrics(rms=0.0, level=0.0, spectrum=[0.0] * 32))
                    if self._on_idle:
                        self._on_idle()

    def _play_clip(self, clip: AudioClip) -> None:
        samples, sample_rate = decode_audio_clip(clip)
        if samples.size == 0 or self._stop_event.is_set():
            return

        stream = self._ensure_stream()
        target_sr = self._stream_sr
        if sample_rate != target_sr:
            samples = resample_pcm(samples, sample_rate, target_sr)
            sample_rate = target_sr

        analyzer = AudioAnalyzer(sample_rate=sample_rate, num_bands=32)
        chunk_size = max(256, int(sample_rate * 0.02))  # 20ms chunks for instant cut + smooth FFT

        with self._lock:
            self._playing = True
            if self._current_text:
                self._record_segment_locked(self._current_text)
            self._current_text = clip.text
            self._record_segment_locked(clip.text)

        pos = 0
        total = samples.size
        while pos < total and self._running:
            if self._stop_event.is_set():
                return
            if pos == 0 and self._on_first_audio:
                try:
                    self._on_first_audio()
                except Exception:
                    pass
            end = min(total, pos + chunk_size)
            chunk = samples[pos:end]
            metrics = analyzer.analyze(chunk)
            with self._lock:
                self._current_rms = metrics.rms
            if self._on_level:
                self._on_level(metrics)
            try:
                stream.write(chunk.reshape(-1, 1))
            except Exception:
                self._abort_stream()
                return
            pos = end
