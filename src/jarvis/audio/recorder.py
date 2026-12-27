"""Non-blocking microphone recorder with AdaptiveVAD, live speech status & energy/keyword barge-in."""

from __future__ import annotations

import difflib
import queue
import re
import threading
import time
import unicodedata
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from jarvis.audio.asr import ASREngine, is_noise_hallucination
from jarvis.audio.endpointing import is_complete
from jarvis.audio.vad import AdaptiveVAD, AudioAnalyzer, AudioFrameMetrics, SileroVAD, _find_silero_vad_model
from jarvis.audio.voiceprint import VoiceprintVerifier
from jarvis.config import AudioConfig
from jarvis.core.latency import LatencyLedger

_ECHO_FILLERS = frozenset(
    {"吧", "啊", "嗯", "哦", "呢", "的", "了", "呵", "哈", "唔", "额", "好", "好的", "ok", "okay", "hi", "hithere", "host"}
)
_ALWAYS_BYPASS_ECHO_STOP = frozenset({"停", "暂停", "停一下", "停止", "取消", "stop", "wait", "pause", "cancel"})
_REPEATED_STOP_RE = re.compile(
    r"^(?:停|停一下|先停一下|停下来|别说了?|不要说了?|别念了?|闭嘴|暂停|停止|stop)+[啊呀吧啦了]*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _UtteranceJob:
    audio: np.ndarray
    generation: int
    from_ptt: bool = False
    during_playback: bool = False
    barge_in_confirmed: bool = False


def is_interrupt_only_command(text: str, interrupt_keywords: list[str]) -> bool:
    """Return True if utterance is purely a strong stop/interrupt command rather than a new query."""
    cleaned = text.strip().strip("。！？，,.!?、；; \t\r\n").lower()
    if not cleaned or len(cleaned) > 10:
        return False
    if _REPEATED_STOP_RE.fullmatch(cleaned):
        return True
    for raw_kw in interrupt_keywords:
        kw = raw_kw.strip().lower()
        if kw and cleaned == kw:
            return True
    return False


def _common_suffix_len(a: str, b: str) -> int:
    n = 0
    for ca, cb in zip(reversed(a), reversed(b)):
        if ca != cb:
            break
        n += 1
    return n


def _normalize_echo_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(ch for ch in normalized if ch.isalnum())


def _echo_overlap_score(partial: str, playback_text: str) -> float:
    """Return fraction of normalized partial chars covered by playback text (1.0 if substring)."""
    p = _normalize_echo_text(partial)
    if not p:
        return 1.0
    ref = _normalize_echo_text(playback_text)
    if not ref:
        return 0.0
    if p in ref:
        return 1.0
    overlap = sum((Counter(p) & Counter(ref)).values())
    return overlap / len(p)


def is_tts_echo(
    text: str,
    reference: str,
    *,
    threshold: float = 0.80,
    interrupt_keywords: list[str] | None = None,
) -> bool:
    """Conservative transcript gate inspired by AnyDive's SpeechTurn echo check."""
    value = _normalize_echo_text(text)
    if not value:
        return True
    if value in _ALWAYS_BYPASS_ECHO_STOP:
        return False
    if interrupt_keywords and is_interrupt_only_command(text, interrupt_keywords):
        return False
    reply = _normalize_echo_text(reference)
    if not reply:
        return False
    if value in reply:
        return True
    if len(value) <= 2:
        return True
    if _echo_overlap_score(text, reference) >= threshold:
        return True
    if len(value) < 5:
        return value in _ECHO_FILLERS
    matches = sum(value[i - 1 : i + 1] in reply for i in range(1, len(value)))
    return matches >= (len(value) - 1) * threshold


class AudioRecorder:
    """Captures mic audio via sounddevice, runs VAD, and dispatches transcribed utterances."""

    def __init__(
        self,
        config: AudioConfig,
        asr: ASREngine,
        *,
        on_level: Callable[[AudioFrameMetrics], None] | None = None,
        on_transcript: Callable[[str], None] | None = None,
        on_partial: Callable[[str, bool], None] | None = None,
        on_barge_in: Callable[[str], None] | None = None,
        on_speech_start: Callable[[], None] | None = None,
        on_speech_end: Callable[[], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_log: Callable[[str, str], None] | None = None,
        is_speaking_fn: Callable[[], bool] | None = None,
        playback_rms_fn: Callable[[], float] | None = None,
        playback_text_fn: Callable[[], str] | None = None,
        playback_texts_fn: Callable[[], list[str]] | None = None,
        has_pending_confirm_fn: Callable[[], bool] | None = None,
        enable_energy_barge_in: bool = True,
        voiceprint: VoiceprintVerifier | None = None,
        on_voiceprint_event: Callable[[dict], None] | None = None,
        language: str = "zh",
        wake_word_required: bool = False,
        wake_window_seconds: float = 8.0,
        on_wake: Callable[[], None] | None = None,
        is_task_active_fn: Callable[[], bool] | None = None,
        latency_ledger: LatencyLedger | None = None,
    ) -> None:
        self.config = config
        self.asr = asr
        self._on_level = on_level
        self._on_transcript = on_transcript
        self._on_partial = on_partial
        self._on_barge_in = on_barge_in
        self._on_speech_start = on_speech_start
        self._on_speech_end = on_speech_end
        self._on_status = on_status
        self._on_log = on_log
        self._is_speaking_fn = is_speaking_fn
        self._playback_rms_fn = playback_rms_fn
        self._playback_text_fn = playback_text_fn
        self._playback_texts_fn = playback_texts_fn
        self._has_pending_confirm_fn = has_pending_confirm_fn
        self._enable_energy_barge_in = enable_energy_barge_in
        self._voiceprint = voiceprint
        self._on_voiceprint_event = on_voiceprint_event
        self._language = language
        self.wake_word_required = bool(wake_word_required)
        self.wake_window_seconds = max(0.0, float(wake_window_seconds))
        self._on_wake = on_wake
        self._awake_until: float = 0.0
        self._is_task_active_fn = is_task_active_fn
        self._latency = latency_ledger

        self._analyzer = AudioAnalyzer(sample_rate=config.sample_rate, num_bands=32)
        self._vad_kind = "adaptive"
        self._vad: AdaptiveVAD | SileroVAD = self._build_vad(config)
        preroll_len = max(1, config.vad_preroll_ms // max(10, config.block_ms))
        self._barge_preroll: deque[np.ndarray] = deque(maxlen=preroll_len)
        self._utt_preroll: deque[np.ndarray] = deque(maxlen=preroll_len)
        self._barge_loud_buffer: list[np.ndarray] = []
        self._frame_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)
        self._running = False
        self._listening = False
        self._was_in_speech = False
        self._was_speaking = False
        self._playback_capture_active = False
        self._playback_barge_confirmed = False
        self._task_speech_active = False
        self._last_speaking_end_ts = 0.0
        self._echo_protect_until = 0.0
        self._last_barge_in_ts = 0.0
        self._last_emitted_partial = ""
        self._pending: list[np.ndarray] = []
        self._pending_deadline = 0.0
        self._speaking_mic_floor = 0.012
        self._barge_loud_frames = 0
        self._probe_non_echo_streak = 0
        self._probe_last_non_echo_norm = ""
        self._last_rms = 0.0
        self._last_submitted_norm = ""
        self._last_submitted_ts = 0.0
        self._bargein_diag_log_state: dict[str, tuple[float, str]] = {}
        self._ptt_active = False
        self._ptt_frames: list[np.ndarray] = []
        self._ptt_started_stream = False
        self._ptt_lock = threading.Lock()
        self._stream = None
        self._worker: threading.Thread | None = None
        # ASR runs outside the audio callback/consumer. A bounded queue keeps a slow
        # recognizer from building an ever-growing backlog of stale voice commands.
        self._generation = 0
        self._utterance_queue: queue.Queue[_UtteranceJob] = queue.Queue(maxsize=8)
        self._utterance_worker: threading.Thread | None = None
        self._utterance_dropped = 0

    @staticmethod
    def _effective_endpoint_ms(config: AudioConfig) -> int:
        if "vad_endpoint_ms" in config.model_fields_set:
            return int(config.vad_endpoint_ms)
        if "vad_silence_ms" in config.model_fields_set and config.vad_silence_ms < config.vad_endpoint_ms:
            return int(config.vad_silence_ms)
        return int(getattr(config, "vad_endpoint_ms", config.vad_silence_ms))

    def _asr_feed_partial(self, frame: np.ndarray, *, channel: str) -> str:
        try:
            return self.asr.feed_partial(frame, self.config.sample_rate, channel=channel)
        except TypeError:
            return self.asr.feed_partial(frame, self.config.sample_rate)

    def _asr_reset_stream(self, channel: str = "utt") -> None:
        try:
            self.asr.reset_stream(channel=channel)
        except TypeError:
            self.asr.reset_stream()

    def notify_playback_ended(self) -> None:
        now = time.monotonic()
        self._last_speaking_end_ts = now
        self._echo_protect_until = now + 0.85

    def _build_vad(self, config: AudioConfig) -> AdaptiveVAD | SileroVAD:
        endpoint_ms = self._effective_endpoint_ms(config)
        if getattr(config, "use_silero_vad", True) and config.sample_rate == 16000:
            silero_path = _find_silero_vad_model()
            if silero_path is not None:
                try:
                    vad = SileroVAD(
                        silero_path,
                        sample_rate=config.sample_rate,
                        block_ms=config.block_ms,
                        threshold=getattr(config, "silero_vad_threshold", 0.52),
                        silence_ms=endpoint_ms,
                        preroll_ms=config.vad_preroll_ms,
                        min_speech_ms=config.vad_min_speech_ms,
                    )
                    self._vad_kind = "silero_vad"
                    return vad
                except Exception:
                    pass
        self._vad_kind = "adaptive"
        return AdaptiveVAD(
            sample_rate=config.sample_rate,
            block_ms=config.block_ms,
            silence_ms=endpoint_ms,
            preroll_ms=config.vad_preroll_ms,
            min_speech_ms=config.vad_min_speech_ms,
            energy_multiplier=config.vad_energy_multiplier,
            min_threshold=config.vad_min_threshold,
        )

    @property
    def vad_kind(self) -> str:
        return self._vad_kind

    @property
    def is_listening(self) -> bool:
        return self._listening

    @property
    def is_ptt_active(self) -> bool:
        with self._ptt_lock:
            return self._ptt_active

    def extend_awake_window(self, seconds: float | None = None) -> None:
        dur = self.wake_window_seconds if seconds is None else max(0.0, float(seconds))
        self._awake_until = time.monotonic() + dur

    def start_ptt(self) -> bool:
        """Start Push-to-Talk capture (bypass VAD pause cut-off until stop_ptt is called)."""
        if self.asr.name == "disabled":
            if self._on_log:
                self._on_log("语音识别引擎尚未加载完成，请稍候重试。", "WARN")
            return False
        if not self.has_input_device():
            if self._on_log:
                self._on_log("未检测到麦克风输入设备。", "WARN")
            return False

        self._vad.reset()
        started_here = False
        if not self._running:
            if not self.start():
                return False
            started_here = True
            # Keep continuous listening badge off when stream was opened purely for PTT
            self._listening = False

        with self._ptt_lock:
            self._ptt_frames.clear()
            self._ptt_active = True
            if started_here:
                self._ptt_started_stream = True
        self._vad.reset()
        self._was_in_speech = True
        if self._on_status:
            self._on_status("🎙️ 按住空格说话中…（松开立即发送）")
        if self._on_log:
            self._on_log("🎙️ 空格按住说话已启动", "INFO")
        return True

    def stop_ptt(self, *, submit: bool = True) -> bool:
        """Finish Push-to-Talk capture and immediately transcribe + submit in background."""
        with self._ptt_lock:
            if not self._ptt_active:
                return False
            self._ptt_active = False
            frames = list(self._ptt_frames)
            self._ptt_frames.clear()
            started_stream = self._ptt_started_stream
            self._ptt_started_stream = False

        # Drain any trailing unread audio frames before stop() discards _frame_queue
        while True:
            try:
                tail = self._frame_queue.get_nowait()
                if tail.size > 0:
                    frames.append(tail.copy())
            except queue.Empty:
                break

        self._was_in_speech = False
        if started_stream:
            self.stop()
        self._vad.reset()

        if submit and frames:
            if self._on_log:
                self._on_log("⚡ 空格松开，正在识别...", "INFO")
            utterance = np.concatenate(frames)
            self._dispatch_utterance(utterance, from_ptt=True)
        elif self._on_status:
            self._on_status("待命聆听中...")
        return True

    @staticmethod
    def has_input_device() -> bool:
        try:
            import sounddevice as sd

            devices = sd.query_devices()
            return any(d.get("max_input_channels", 0) > 0 for d in devices)
        except Exception:
            return False

    def set_asr(self, asr: ASREngine) -> None:
        self.asr = asr

    @property
    def pending_transcriptions(self) -> int:
        return self._utterance_queue.qsize()

    @property
    def dropped_transcriptions(self) -> int:
        return self._utterance_dropped

    def _ensure_transcription_worker(self) -> None:
        if self._utterance_worker is not None and self._utterance_worker.is_alive():
            return
        self._utterance_worker = threading.Thread(
            target=self._transcription_loop,
            daemon=True,
            name="JarvisASRWorker",
        )
        self._utterance_worker.start()

    def _transcription_loop(self) -> None:
        while True:
            job = self._utterance_queue.get()
            try:
                if job.generation == self._generation:
                    self._finish_utterance(
                        job.audio,
                        from_ptt=job.from_ptt,
                        during_playback=job.during_playback,
                        generation=job.generation,
                        barge_in_confirmed=job.barge_in_confirmed,
                    )
            except Exception as exc:
                if self._on_log:
                    self._on_log(f"语音识别后台任务错误: {exc}", "WARN")
            finally:
                self._utterance_queue.task_done()

    def _dispatch_utterance(
        self,
        utterance: np.ndarray,
        *,
        from_ptt: bool,
        during_playback: bool = False,
        barge_in_confirmed: bool = False,
    ) -> None:
        # Direct frame injection in unit tests remains deterministic. Real capture
        # always starts the worker in start(), so ASR never blocks mic consumption.
        if not from_ptt and (self._utterance_worker is None or not self._utterance_worker.is_alive()):
            self._finish_utterance(
                utterance,
                from_ptt=False,
                during_playback=during_playback,
                barge_in_confirmed=barge_in_confirmed,
            )
            return

        self._ensure_transcription_worker()
        job = _UtteranceJob(
            audio=utterance,
            generation=self._generation,
            from_ptt=from_ptt,
            during_playback=during_playback,
            barge_in_confirmed=barge_in_confirmed,
        )
        try:
            self._utterance_queue.put_nowait(job)
        except queue.Full:
            try:
                self._utterance_queue.get_nowait()
                self._utterance_queue.task_done()
                self._utterance_dropped += 1
            except queue.Empty:
                pass
            self._utterance_queue.put_nowait(job)
            if self._on_log:
                self._on_log("识别速度落后于说话速度，已丢弃最旧的语音片段。", "WARN")

    def start(self) -> bool:
        if self._running:
            self._listening = True
            return True
        if self.asr.name == "disabled":
            if self._on_log:
                self._on_log("语音识别引擎尚未加载完成，请稍候重试。", "WARN")
            return False
        if not self.has_input_device():
            if self._on_log:
                self._on_log("未检测到麦克风输入设备。", "WARN")
            return False

        try:
            import sounddevice as sd

            blocksize = max(160, int(self.config.sample_rate * self.config.block_ms / 1000))

            def _callback(indata: np.ndarray, frames: int, time_info: object, status: object) -> None:
                if not self._running:
                    return
                frame = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
                try:
                    self._frame_queue.put_nowait(frame)
                except queue.Full:
                    pass

            self._running = True
            self._listening = True
            self._was_in_speech = False
            self._barge_loud_frames = 0
            self._barge_preroll.clear()
            self._utt_preroll.clear()
            self._barge_loud_buffer.clear()
            self._vad.reset()
            self._stream = sd.InputStream(
                samplerate=self.config.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=blocksize,
                callback=_callback,
            )
            self._stream.start()
            self._generation += 1
            self._ensure_transcription_worker()
            self._worker = threading.Thread(target=self._loop, daemon=True, name="JarvisAudioRecorder")
            self._worker.start()
            if self._on_log:
                vad_label = "SileroVAD" if self._vad_kind == "silero_vad" else "AdaptiveVAD"
                self._on_log(f"全双工实时语音已开启（ASR: {self.asr.name} · {vad_label} · 支持瞬时打断续说）。", "INFO")
            return True
        except Exception as exc:
            self._running = False
            self._listening = False
            if self._on_log:
                self._on_log(f"无法启动麦克风: {exc}", "ERROR")
            return False

    def stop(self) -> None:
        self._listening = False
        self._running = False
        self._generation += 1
        self._finish_task_speech()
        self._clear_playback_capture()
        self._pending.clear()
        self._pending_deadline = 0.0
        self._last_emitted_partial = ""
        self._utt_preroll.clear()
        self._asr_reset_stream(channel="all")
        self._vad.reset()
        while True:
            try:
                self._utterance_queue.get_nowait()
                self._utterance_queue.task_done()
            except queue.Empty:
                break
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        while not self._frame_queue.empty():
            try:
                self._frame_queue.get_nowait()
            except queue.Empty:
                break
        if self._on_level:
            self._on_level(AudioFrameMetrics(rms=0.0, level=0.0, spectrum=[0.0] * 32))

    def update_config(self, config: AudioConfig) -> None:
        old_silence = self.config.vad_silence_ms
        old_endpoint = getattr(self.config, "vad_endpoint_ms", old_silence)
        old_max_wait = getattr(self.config, "vad_max_wait_ms", old_silence)
        old_eff_endpoint = self._effective_endpoint_ms(self.config)
        old_min_speech = self.config.vad_min_speech_ms
        old_silero = getattr(self.config, "silero_vad_threshold", 0.52)
        old_use = getattr(self.config, "use_silero_vad", True)
        self.config = config
        new_endpoint = getattr(config, "vad_endpoint_ms", config.vad_silence_ms)
        new_max_wait = getattr(config, "vad_max_wait_ms", config.vad_silence_ms)
        new_eff_endpoint = self._effective_endpoint_ms(config)
        if (
            old_silence != config.vad_silence_ms
            or old_endpoint != new_endpoint
            or old_max_wait != new_max_wait
            or old_eff_endpoint != new_eff_endpoint
            or old_min_speech != config.vad_min_speech_ms
            or old_silero != getattr(config, "silero_vad_threshold", 0.52)
            or old_use != getattr(config, "use_silero_vad", True)
        ):
            self._vad = self._build_vad(config)
        elif isinstance(self._vad, AdaptiveVAD):
            self._vad.silence_frames = max(1, new_eff_endpoint // max(10, config.block_ms))
            self._vad.preroll_frames = max(0, config.vad_preroll_ms // max(10, config.block_ms))
            self._vad.min_speech_frames = max(1, config.vad_min_speech_ms // max(10, config.block_ms))
            self._vad.energy_multiplier = config.vad_energy_multiplier
            self._vad.min_threshold = config.vad_min_threshold
        preroll_len = max(1, config.vad_preroll_ms // max(10, config.block_ms))
        self._barge_preroll = deque(self._barge_preroll, maxlen=preroll_len)
        self._utt_preroll = deque(self._utt_preroll, maxlen=preroll_len)

    def _playback_text(self) -> str:
        if self._playback_text_fn is None:
            return ""
        try:
            return self._playback_text_fn()
        except Exception:
            return ""

    def _playback_segments(self) -> list[str]:
        segs: list[str] = []

        def _add(val: str) -> None:
            v = (val or "").strip()
            if v and v not in segs:
                segs.append(v)

        if self._playback_texts_fn is not None:
            try:
                for item in (self._playback_texts_fn() or []):
                    _add(str(item))
            except Exception:
                pass
        raw_single = self._playback_text()
        if raw_single:
            _add(raw_single)
            for part in raw_single.split("。"):
                _add(part)
        return segs

    def _playback_ref_candidates(self) -> list[str]:
        segs = self._playback_segments()
        if not segs:
            return []
        cands = list(segs)
        if len(segs) >= 2:
            combined_last2 = "。".join(segs[-2:])
            if combined_last2 not in cands:
                cands.append(combined_last2)
            combined_all = "。".join(segs)
            if combined_all not in cands:
                cands.append(combined_all)
        return cands

    def _playback_ref_summary(self) -> str:
        segs = self._playback_segments()
        if not segs:
            return ""
        return " | ".join(s[:22] for s in segs[-2:])

    def _is_playback_echo(self, text: str) -> bool:
        cands = self._playback_ref_candidates()
        if not cands:
            return False
        thr = getattr(self.config, "echo_similarity_threshold", 0.80)
        return any(
            is_tts_echo(
                text,
                ref,
                threshold=thr,
                interrupt_keywords=self.config.interrupt_keywords,
            )
            for ref in cands
        )

    def _confirm_playback_barge(self, reason: str = "voice_barge_in") -> None:
        if self._playback_barge_confirmed:
            return
        self._playback_barge_confirmed = True
        self._last_barge_in_ts = time.monotonic()
        self._asr_reset_stream(channel="probe")
        if self._on_barge_in:
            self._on_barge_in(reason)
        if self._on_status:
            self._on_status("⚡ 已打断，继续聆听...")

    def _clear_playback_capture(self) -> None:
        self._playback_capture_active = False
        self._playback_barge_confirmed = False
        self._barge_loud_frames = 0
        self._probe_non_echo_streak = 0
        self._probe_last_non_echo_norm = ""
        self._barge_loud_buffer.clear()
        self._barge_preroll.clear()

    def _is_strong_probe_stop(self, text: str) -> bool:
        norm = _normalize_echo_text(text)
        if not norm:
            return False
        if norm in _ALWAYS_BYPASS_ECHO_STOP:
            return True
        return is_interrupt_only_command(text, self.config.interrupt_keywords)

    def _is_probe_stop_echo(self, text: str) -> bool:
        """Return True when a probe stop keyword is likely echoing any recent TTS segment."""
        if not getattr(self.config, "echo_suppression_enabled", True):
            return False
        cands = self._playback_ref_candidates()
        if not cands:
            return False
        thr = float(getattr(self.config, "echo_similarity_threshold", 0.80))
        return any(_echo_overlap_score(text, ref) >= thr for ref in cands)

    def _should_drop_final_transcript(self, text: str, *, now: float | None = None) -> tuple[bool, str]:
        """Filter single-char noise and trailing ASR duplicate/suffix fragments within 3s."""
        from jarvis.gui_agent.task_manager import is_confirm_whitelist_utterance

        ts = time.monotonic() if now is None else now
        norm = _normalize_echo_text(text)
        is_whitelist = is_confirm_whitelist_utterance(text)
        if len(norm) <= 1 and not is_whitelist:
            return True, f"忽略单字/标点语音碎片: text={text!r}"

        if self._last_submitted_norm and (ts - self._last_submitted_ts) <= 3.0:
            prev = self._last_submitted_norm
            pending_confirm = bool(self._has_pending_confirm_fn and self._has_pending_confirm_fn())
            # Allow explicit confirmation replies (e.g. "发送"/"好") right after a draft command.
            if not (pending_confirm and is_whitelist and norm != prev):
                if norm in prev or (len(norm) <= 2 and _common_suffix_len(norm, prev) >= 2):
                    return True, f"忽略重复语音残片: text={text!r} prev={prev!r}"

        self._last_submitted_norm = norm
        self._last_submitted_ts = ts
        return False, ""

    def _evaluate_probe_partial(self, partial: str, *, rms: float = 0.0, dynamic_thr: float = 0.0) -> str | None:
        """Return confirmed interrupt reason ('voice_keyword:...' or 'voice_barge_in') or None."""
        cleaned = (partial or "").strip()
        if not cleaned:
            return None
        if self._is_strong_probe_stop(cleaned):
            if not self._playback_capture_active and self._is_probe_stop_echo(cleaned):
                if self._on_log:
                    self._on_log(
                        f"忽略播报期强词回声: text={cleaned[:16]} rms={rms:.4f} thr={dynamic_thr:.4f} "
                        f"ref={self._playback_ref_summary()}",
                        "INFO",
                    )
                return None
            if self._on_log:
                self._on_log(
                    f"打断确认（强词）: text={cleaned[:16]} rms={rms:.4f} thr={dynamic_thr:.4f}",
                    "INFO",
                )
            return f"voice_keyword:{cleaned}"

        normalized = _normalize_echo_text(cleaned)
        min_chars = max(2, int(getattr(self.config, "barge_in_min_chars", 4)))
        if len(normalized) < min_chars:
            self._probe_non_echo_streak = 0
            self._probe_last_non_echo_norm = ""
            return None

        if self._is_playback_echo(cleaned):
            self._probe_non_echo_streak = 0
            self._probe_last_non_echo_norm = ""
            self._emit_bargein_diag_log(
                "echo_candidate",
                f"忽略回声候选: partial={cleaned[:20]} rms={rms:.4f} thr={dynamic_thr:.4f} ref={self._playback_ref_summary()}",
                cleaned,
            )
            return None

        # Confirm barge-in requires ALL THREE: energy above threshold + non-echo + non-single-char.
        energy_ok = (not self._enable_energy_barge_in) or self._playback_capture_active or (rms >= dynamic_thr)
        if not energy_ok:
            self._probe_non_echo_streak = 0
            self._probe_last_non_echo_norm = ""
            self._emit_bargein_diag_log(
                "energy_below_thr",
                f"播报期能量未过阈（不打断）: partial={cleaned[:20]} rms={rms:.4f} thr={dynamic_thr:.4f} ref={self._playback_ref_summary()}",
                cleaned,
            )
            return None

        if self._probe_last_non_echo_norm and (
            normalized == self._probe_last_non_echo_norm
            or normalized.startswith(self._probe_last_non_echo_norm)
            or self._probe_last_non_echo_norm.startswith(normalized)
        ):
            self._probe_non_echo_streak += 1
        else:
            self._probe_non_echo_streak = 1
        self._probe_last_non_echo_norm = normalized

        if self._probe_non_echo_streak >= 2:
            if self._on_log:
                self._on_log(
                    f"打断确认（稳定非回声）: partial={cleaned[:20]} streak={self._probe_non_echo_streak} "
                    f"rms={rms:.4f} thr={dynamic_thr:.4f} ref={self._playback_ref_summary()}",
                    "INFO",
                )
            return "voice_barge_in"
        return None

    def _emit_bargein_diag_log(self, kind: str, msg: str, partial_text: str) -> None:
        """Throttle noisy per-frame playback echo / low-energy partial diagnostic logs (>=2s & non-similar)."""
        if not self._on_log:
            return
        now = time.monotonic()
        norm = _normalize_echo_text(partial_text)
        last_ts, last_norm = self._bargein_diag_log_state.get(kind, (0.0, ""))
        if last_ts > 0.0:
            if (now - last_ts) < 2.0:
                return
            if norm == last_norm:
                return
            if last_norm and norm:
                if norm.startswith(last_norm) or last_norm.startswith(norm):
                    return
                if difflib.SequenceMatcher(None, norm, last_norm).ratio() >= 0.75:
                    return
        self._bargein_diag_log_state[kind] = (now, norm)
        self._on_log(msg, "INFO")

    def _finish_task_speech(self) -> None:
        if self._task_speech_active:
            self._task_speech_active = False
            if self._on_speech_end:
                self._on_speech_end()

    def _flush_pending(
        self,
        tail: np.ndarray | None,
        *,
        during_playback: bool = False,
        barge_in_confirmed: bool = False,
    ) -> None:
        parts = list(self._pending)
        if tail is not None and tail.size > 0:
            parts.append(tail)
        self._pending.clear()
        self._pending_deadline = 0.0
        self._last_emitted_partial = ""
        self._asr_reset_stream(channel="utt")
        if not self._vad.is_speaking:
            self._finish_task_speech()
        self._clear_playback_capture()
        if not parts:
            return
        audio = parts[0] if len(parts) == 1 else np.concatenate(parts)
        if self._latency is not None:
            self._latency.mark("speech_endpoint")
        self._dispatch_utterance(
            audio,
            from_ptt=False,
            during_playback=during_playback,
            barge_in_confirmed=barge_in_confirmed,
        )

    def _handle_speaking_frame(self, frame: np.ndarray) -> bool:
        """Collect a possible interruption without treating speaker echo as a command."""
        rms = float(np.sqrt(np.mean(frame * frame)))
        self._last_rms = rms
        dynamic_thr = min(0.060, max(self.config.barge_in_threshold, self._speaking_mic_floor * 1.85 + 0.010))
        # Always adapt mic-side floor during playback (slower upward attack so a 3-4 frame
        # human onset never chokes its own threshold, while sustained echo still adapts upward).
        if rms >= dynamic_thr:
            self._speaking_mic_floor = min(0.045, self._speaking_mic_floor * 0.98 + rms * 0.02)
        else:
            self._speaking_mic_floor = min(0.038, self._speaking_mic_floor * 0.88 + rms * 0.12)

        partial = ""
        echo_guard = getattr(self.config, "echo_suppression_enabled", True)
        if self.asr.supports_streaming_partial:
            partial = self._asr_feed_partial(frame, channel="probe")
            if self._is_strong_probe_stop(partial):
                if not echo_guard or not self._is_probe_stop_echo(partial):
                    self._playback_capture_active = True
                    self._confirm_playback_barge(f"voice_keyword:{partial}")
                    return True
                if self._on_log:
                    self._on_log(
                        f"播报期强词命中回声（等待能量确认）: text={partial[:16]} rms={rms:.4f} "
                        f"thr={dynamic_thr:.4f} ref={self._playback_text()[:24]}",
                        "INFO",
                    )
            elif echo_guard and partial:
                probe_reason = self._evaluate_probe_partial(partial, rms=rms, dynamic_thr=dynamic_thr)
                if probe_reason is not None:
                    carry = list(self._barge_preroll) + list(self._barge_loud_buffer) + [frame.copy()]
                    self._barge_loud_frames = 0
                    self._barge_loud_buffer.clear()
                    self._barge_preroll.clear()
                    if probe_reason == "voice_barge_in" and carry:
                        self._vad.seed_speech(carry)
                        self._was_in_speech = True
                    self._playback_capture_active = True
                    self._confirm_playback_barge(probe_reason)
                    return True

        if self._enable_energy_barge_in:
            if rms >= dynamic_thr:
                self._barge_loud_frames += 1
                self._barge_loud_buffer.append(frame.copy())
                if self._barge_loud_frames >= self.config.barge_in_frames:
                    carry = list(self._barge_preroll) + list(self._barge_loud_buffer)
                    self._barge_loud_frames = 0
                    self._barge_loud_buffer.clear()
                    self._barge_preroll.clear()
                    self._vad.seed_speech(carry)
                    self._was_in_speech = True
                    self._playback_capture_active = True

                    if echo_guard:
                        if partial and self._is_strong_probe_stop(partial):
                            self._confirm_playback_barge(f"voice_keyword:{partial}")
                        elif self._on_log:
                            # Energy creates a silent candidate only; never show "正在确认你的插话..." or
                            # invoke on_barge_in until probe text passes non-echo + stability checks.
                            playback_ref = self._playback_text()
                            self._on_log(
                                f"播报期能量候选（静默等待确认）: rms={rms:.4f} thr={dynamic_thr:.4f} "
                                f"partial={partial[:16]} ref={playback_ref[:24]}",
                                "INFO",
                            )
                    else:
                        self._confirm_playback_barge("voice_barge_in")
                    return True
                return False

            if self._barge_loud_buffer:
                for prev in self._barge_loud_buffer:
                    self._barge_preroll.append(prev)
                self._barge_loud_buffer.clear()
            self._barge_loud_frames = 0

        self._barge_preroll.append(frame.copy())
        return False

    def _finish_utterance(
        self,
        utterance: np.ndarray,
        *,
        from_ptt: bool = False,
        during_playback: bool = False,
        generation: int | None = None,
        barge_in_confirmed: bool = False,
    ) -> None:
        if utterance.size == 0:
            return
        if generation is not None and generation != self._generation:
            return
        # Voiceprint enrollment workflow (captures 3 real sentences, skips LLM)
        if not from_ptt and self._voiceprint is not None and self._voiceprint.is_enrolling:
            min_samples = int(self.config.sample_rate * 0.7)
            if utterance.size < min_samples:
                if self._on_status:
                    self._on_status("🎙️ 说话太短，请说一句完整的话录入声纹...")
                return
            count, target, done = self._voiceprint.add_enrollment_sample(utterance, self.config.sample_rate)
            st = self._voiceprint.status()
            if self._on_voiceprint_event:
                self._on_voiceprint_event(st)
            if done:
                if self._on_status:
                    self._on_status("✅ 声纹录入完成，已开启声纹锁定！")
                if self._on_log:
                    self._on_log("声纹录入完成（3/3），已自动启用声纹锁定。", "INFO")
            else:
                if self._on_status:
                    self._on_status(f"🎙️ 声纹录入 ({count}/{target})... 请继续说一句话")
            return

        if self._on_status:
            self._on_status(f"⚡ {self.asr.name} 极速识别中...")
        t0 = time.perf_counter()
        try:
            text = self.asr.transcribe(utterance, self.config.sample_rate).strip()
        except Exception as exc:
            if self._on_log:
                self._on_log(f"语音识别错误: {exc}", "WARN")
            text = ""
        asr_ms = round((time.perf_counter() - t0) * 1000.0)
        if self._latency is not None:
            self._latency.mark("asr_final")
        if generation is not None and generation != self._generation:
            return

        if text and is_noise_hallucination(text, self._language):
            if self._on_status:
                self._on_status("待命聆听中...")
            return

        interrupt_only = bool(text and is_interrupt_only_command(text, self.config.interrupt_keywords))
        task_active = bool(self._is_task_active_fn and self._is_task_active_fn())
        in_echo_protect = (
            not from_ptt
            and self._echo_protect_until > 0.0
            and time.monotonic() <= self._echo_protect_until
        )
        if (during_playback or in_echo_protect) and text:
            norm_text = _normalize_echo_text(text)
            is_short_non_stop = len(norm_text) <= 2 and norm_text not in _ALWAYS_BYPASS_ECHO_STOP
            if (
                getattr(self.config, "echo_suppression_enabled", True)
                and not interrupt_only
                and (is_short_non_stop or self._is_playback_echo(text))
            ):
                if self._on_log:
                    self._on_log(
                        f"已忽略回声/短片断: text={text[:24]} rms={self._last_rms:.4f} ref={self._playback_text()[:24]}",
                        "INFO",
                    )
                if self._on_status:
                    self._on_status("已忽略扬声器回声，继续播报...")
                return
            if during_playback and not barge_in_confirmed and not interrupt_only:
                self._last_barge_in_ts = time.monotonic()
                if self._on_log:
                    self._on_log(
                        f"打断确认（终态非回声）: text={text[:24]} rms={self._last_rms:.4f} ref={self._playback_text()[:24]}",
                        "INFO",
                    )
                if self._on_barge_in:
                    self._on_barge_in(f"voice_confirmed:{text[:24]}")
                if self._on_status:
                    self._on_status("⚡ 已确认你的插话，停止播报...")

        if not from_ptt:
            now = time.monotonic()
            if (
                text
                and self._last_speaking_end_ts > 0.0
                and (now - self._last_speaking_end_ts) < 0.8
                and (now - self._last_barge_in_ts) > 1.0
            ):
                stripped = text.strip("。！？，,.!? ")
                if not stripped or (len(stripped) <= 1 and stripped in _ECHO_FILLERS):
                    if self._on_status:
                        self._on_status("待命聆听中...")
                    return

        if interrupt_only:
            if during_playback or in_echo_protect or task_active:
                if self._on_log:
                    self._on_log(
                        f"触发语音强词打断: word={text} rms={self._last_rms:.4f} "
                        f"playback={during_playback} task_active={task_active}",
                        "INFO",
                    )
                if self._on_barge_in:
                    self._on_barge_in(f"voice_stop:{text}")
                if self._on_status:
                    self._on_status("⏹ 已按你的要求停止播报")
            elif self._on_log:
                self._on_log(
                    f"忽略待命期强词（非播报且无任务）: word={text} rms={self._last_rms:.4f}",
                    "INFO",
                )
            return

        # Speaker voiceprint lock verification (skipped when physically holding Spacebar PTT)
        if (
            not from_ptt
            and text
            and self._voiceprint is not None
            and self.config.voiceprint_enabled
            and self._voiceprint.is_enrolled
        ):
            passed, sim = self._voiceprint.verify(
                utterance,
                self.config.sample_rate,
                threshold=self.config.voiceprint_threshold,
            )
            if not passed:
                if self._on_status:
                    self._on_status(f"🔒 非本人声纹已忽略 (相似度 {sim:.2f})")
                if self._on_log:
                    self._on_log(f"声纹锁定拦截了非本人语音（相似度 {sim:.2f}）: {text[:24]}", "INFO")
                return

        # Listen-mode wake-word gate (bypassed during PTT, active GUI tasks, and awake window)
        if text and self.wake_word_required and not from_ptt:
            task_active = bool(self._is_task_active_fn and self._is_task_active_fn())
            now_m = time.monotonic()
            in_awake_window = now_m < self._awake_until
            if not task_active:
                low_txt = text.lower()
                matched_ww = next((w for w in self.config.wake_words if w.strip() and w.strip().lower() in low_txt), None)
                if matched_ww is not None:
                    self.extend_awake_window()
                    if self._on_wake is not None:
                        try:
                            self._on_wake()
                        except Exception:
                            pass
                    # Strip leading wake word prefix cleanly
                    idx = low_txt.find(matched_ww.strip().lower())
                    remainder = text[idx + len(matched_ww.strip()) :].strip(" ，,、。！!？?")
                    if not remainder:
                        if self._on_status:
                            self._on_status("我在，请说任务目标")
                        return
                    text = remainder
                elif in_awake_window:
                    # Keep conversation flowing smoothly for follow-up utterances inside awake window
                    self.extend_awake_window()
                else:
                    if self._on_status:
                        self._on_status("待命中（请说唤醒词“贾维斯/糖果”）...")
                    return

        if self._on_status:
            self._on_status(f"⚡ 识别完成 ({asr_ms}ms): {text[:24]}" if text else "待命聆听中...")
        if text and self._on_transcript:
            drop, drop_log = self._should_drop_final_transcript(text)
            if drop:
                if self._on_log:
                    self._on_log(drop_log, "INFO")
                if self._on_status:
                    self._on_status("待命聆听中...")
                return
            self._on_transcript(text)

    def _process_frame_once(self, frame: np.ndarray) -> None:
        if self._ptt_active:
            metrics = self._analyzer.analyze(frame)
            if self._on_level:
                self._on_level(metrics)
            max_frames = int(30000 / max(10, self.config.block_ms))
            with self._ptt_lock:
                if self._ptt_active and len(self._ptt_frames) < max_frames:
                    self._ptt_frames.append(frame.copy())
            return

        speaking_now = bool(self._is_speaking_fn and self._is_speaking_fn())
        if speaking_now and not self._playback_capture_active:
            if not self._was_speaking:
                self._speaking_mic_floor = min(self._speaking_mic_floor, 0.015)
            self._was_speaking = True
            triggered = self._handle_speaking_frame(frame)
            if not triggered:
                return
            # The candidate frames are seeded into VAD even when echo confirmation
            # is still pending and playback has not yet been stopped.
            self._was_speaking = False
            return

        if self._playback_capture_active and not self._playback_barge_confirmed:
            if self.asr.supports_streaming_partial:
                rms = float(np.sqrt(np.mean(frame * frame)))
                self._last_rms = rms
                dynamic_thr = min(0.060, max(self.config.barge_in_threshold, self._speaking_mic_floor * 1.85 + 0.010))
                partial = self._asr_feed_partial(frame, channel="probe")
                probe_reason = self._evaluate_probe_partial(partial, rms=rms, dynamic_thr=dynamic_thr)
                if probe_reason is not None:
                    self._confirm_playback_barge(probe_reason)

        if self._was_speaking:
            self._was_speaking = False
            self.notify_playback_ended()

        if not self._playback_capture_active and (
            self._barge_loud_frames or self._barge_loud_buffer or self._barge_preroll
        ):
            self._barge_loud_frames = 0
            self._barge_loud_buffer.clear()
            self._barge_preroll.clear()

        metrics = self._analyzer.analyze(frame)
        if self._on_level:
            self._on_level(metrics)

        utterance = self._vad.process_frame(frame)
        preroll_chunks: list[np.ndarray] = []
        if self._vad.is_speaking and not self._was_in_speech:
            self._was_in_speech = True
            preroll_chunks = list(self._utt_preroll)
            self._utt_preroll.clear()
            if not self._pending:
                self._asr_reset_stream(channel="utt")
                self._last_emitted_partial = ""
                if not self._playback_capture_active and self._latency is not None:
                    self._latency.begin_turn()
                    self._latency.mark("speech_start")
            if self._on_status:
                self._on_status("🎙️ 正在聆听你的说话...")
            task_active = bool(self._is_task_active_fn and self._is_task_active_fn())
            if (
                task_active
                and not speaking_now
                and not self._playback_capture_active
                and not self._task_speech_active
            ):
                self._task_speech_active = True
                if self._on_speech_start:
                    self._on_speech_start()

        if self._vad.is_speaking and not self._playback_capture_active and self.asr.supports_streaming_partial:
            partial_input = np.concatenate([*preroll_chunks, frame]) if preroll_chunks else frame
            txt = self._asr_feed_partial(partial_input, channel="utt")
            if txt and txt != self._last_emitted_partial:
                self._last_emitted_partial = txt
                if self._latency is not None:
                    self._latency.mark_once("first_partial")
                if self._on_partial:
                    self._on_partial(txt, bool(getattr(self.asr, "last_partial_stable", False)))

        if utterance is not None and utterance.size > 0:
            self._was_in_speech = False
            during_playback = self._playback_capture_active
            confirmed = self._playback_barge_confirmed
            hold = (
                not during_playback
                and bool(self._last_emitted_partial)
                and not is_complete(self._last_emitted_partial)
            )
            if hold:
                self._pending.append(utterance)
                max_wait_s = getattr(self.config, "vad_max_wait_ms", 850) / 1000.0
                self._pending_deadline = time.monotonic() + max_wait_s
            else:
                self._flush_pending(
                    utterance,
                    during_playback=during_playback,
                    barge_in_confirmed=confirmed,
                )
        elif not self._vad.is_speaking:
            self._was_in_speech = False
            if not self._playback_capture_active and not speaking_now:
                self._utt_preroll.append(frame.copy())
            if not self._pending:
                self._finish_task_speech()
            if self._playback_capture_active:
                self._clear_playback_capture()

        # Hard max-wait ceiling: flush pending utterance unconditionally once deadline expires.
        if self._pending and time.monotonic() >= self._pending_deadline:
            self._flush_pending(None)

    def _loop(self) -> None:
        while self._running:
            try:
                frame = self._frame_queue.get(timeout=0.15)
            except queue.Empty:
                if self._pending and time.monotonic() >= self._pending_deadline:
                    self._flush_pending(None)
                continue
            self._process_frame_once(frame)
