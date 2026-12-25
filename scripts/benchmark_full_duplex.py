"""Hardware-free real-model benchmark: PCM frames -> Silero VAD -> ASR queue -> text.

This validates computation and orchestration, not a physical microphone/speaker.
Run from the project root with the project's virtualenv Python.
"""

from __future__ import annotations

import argparse
import json
import time
import wave
from pathlib import Path

import numpy as np

from jarvis.audio.asr import create_asr_engine
from jarvis.audio.recorder import AudioRecorder
from jarvis.config import ASRConfig, AudioConfig, PROJECT_ROOT
from jarvis.core.latency import LatencyLedger

DEFAULT_MODEL = PROJECT_ROOT / "models" / "sense-voice" / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
DEFAULT_VAD = PROJECT_ROOT / "models" / "vad" / "silero_vad.onnx"


def _read_pcm16_mono(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        rate = wf.getframerate()
        channels = wf.getnchannels()
        width = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if width != 2:
        raise ValueError(f"Only PCM16 WAV is supported, got sample width={width}")
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return audio, rate


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audio", type=Path, default=DEFAULT_MODEL / "test-zh.wav")
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--vad-model", type=Path, default=DEFAULT_VAD)
    parser.add_argument("--expect", default="", help="Optional exact transcript assertion")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--partial", action="store_true", help="Stream frames in realtime cadence and report rolling partial stats")
    args = parser.parse_args()

    for path in (args.audio, args.model_dir / "model.int8.onnx", args.model_dir / "tokens.txt", args.vad_model):
        if not path.is_file():
            parser.error(f"missing file: {path}")

    audio, rate = _read_pcm16_mono(args.audio)
    if rate != 16000:
        parser.error(f"This benchmark expects 16 kHz input, got {rate}")

    # SileroVAD resolves through this environment variable in the original project.
    import os

    os.environ["SILERO_VAD_MODEL_PATH"] = str(args.vad_model)
    t0 = time.perf_counter()
    asr = create_asr_engine(ASRConfig(engine="sense_voice", sense_voice_model_path=str(args.model_dir)))
    if asr.name != "sense_voice":
        raise RuntimeError("SenseVoice initialization failed; inspect sherpa-onnx installation and model files")
    load_ms = (time.perf_counter() - t0) * 1000

    direct_runs = []
    for _ in range(max(1, args.repeat)):
        t0 = time.perf_counter()
        text = asr.transcribe(audio, rate)
        direct_runs.append({"ms": round((time.perf_counter() - t0) * 1000, 1), "text": text})

    transcripts: list[str] = []
    partials: list[dict[str, float | str | bool]] = []
    events: list[dict[str, float | str]] = []
    ledger = LatencyLedger()
    pipeline_started = time.perf_counter()

    def _stamp(name: str) -> None:
        events.append({"event": name, "ms": round((time.perf_counter() - pipeline_started) * 1000, 1)})

    def _on_partial(text: str, stable: bool) -> None:
        partials.append(
            {
                "text": text,
                "stable": stable,
                "ms": round((time.perf_counter() - pipeline_started) * 1000, 1),
            }
        )

    rec = AudioRecorder(
        AudioConfig(
            sample_rate=rate,
            block_ms=30,
            use_silero_vad=True,
            vad_endpoint_ms=300,
            vad_max_wait_ms=850,
            vad_min_speech_ms=120,
            vad_preroll_ms=300,
        ),
        asr,
        on_transcript=lambda text: (transcripts.append(text), _stamp("transcript")),
        on_partial=_on_partial if args.partial else None,
        on_speech_start=lambda: _stamp("speech_start"),
        on_speech_end=lambda: _stamp("speech_end"),
        is_speaking_fn=lambda: False,
        is_task_active_fn=lambda: True,
        latency_ledger=ledger,
    )
    # Feed through the same production VAD/queue/worker path without opening a mic.
    rec._ensure_transcription_worker()
    block = rate * 30 // 1000
    next_tick = time.perf_counter()
    for pos in range(0, len(audio), block):
        rec._process_frame_once(audio[pos : pos + block])
        if args.partial:
            next_tick += 0.03
            rem = next_tick - time.perf_counter()
            if rem > 0:
                time.sleep(rem)
    for _ in range(45):
        rec._process_frame_once(np.zeros(block, dtype=np.float32))
        if args.partial:
            next_tick += 0.03
            rem = next_tick - time.perf_counter()
            if rem > 0:
                time.sleep(rem)

    deadline = time.monotonic() + 10
    while not transcripts and time.monotonic() < deadline:
        if rec._pending and not rec._vad.is_speaking and time.monotonic() >= rec._pending_deadline:
            rec._flush_pending(None)
        time.sleep(0.01)
    rec.stop()

    partial_intervals = [
        round(float(partials[i]["ms"]) - float(partials[i - 1]["ms"]), 1)
        for i in range(1, len(partials))
    ]
    partial_avg_interval_ms = (
        round(sum(partial_intervals) / len(partial_intervals), 1) if partial_intervals else None
    )
    final_avg_ms = round(sum(float(r["ms"]) for r in direct_runs) / len(direct_runs), 1)

    result = {
        "model_load_ms": round(load_ms, 1),
        "audio_seconds": round(len(audio) / rate, 3),
        "direct_runs": direct_runs,
        "final_avg_ms": final_avg_ms,
        "pipeline_events": events,
        "pipeline_transcripts": transcripts,
        "dropped_transcriptions": rec.dropped_transcriptions,
        "latency_ledger": ledger.format_log_payload(turn=1),
        "scope": "real ONNX computation and in-process PCM pipeline; no physical audio device",
    }
    if args.partial:
        result["partials"] = partials
        result["partial_count"] = len(partials)
        result["partial_avg_interval_ms"] = partial_avg_interval_ms
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not transcripts:
        raise RuntimeError("pipeline produced no transcript")
    if args.expect and transcripts != [args.expect]:
        raise AssertionError(f"expected {[args.expect]}, got {transcripts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
