"""Synthesized Stark sci-fi sound effects (zero external audio asset files needed)."""

from __future__ import annotations

import threading

import numpy as np


def _envelope(n: int, attack: float = 0.05, release: float = 0.25) -> np.ndarray:
    env = np.ones(n, dtype=np.float32)
    a = max(1, int(n * attack))
    r = max(1, int(n * release))
    env[:a] = np.linspace(0.0, 1.0, a, dtype=np.float32)
    env[-r:] = np.linspace(1.0, 0.0, r, dtype=np.float32)
    return env


def synthesize_cue(name: str, sample_rate: int = 24000) -> np.ndarray:
    """Generate mono float32 PCM waveform for a named sci-fi cue."""
    sr = sample_rate
    if name == "boot_chime":
        t = np.linspace(0, 0.65, int(sr * 0.65), endpoint=False, dtype=np.float32)
        wave = (
            0.14 * np.sin(2 * np.pi * (220 + 440 * t) * t)
            + 0.09 * np.sin(2 * np.pi * 660 * t)
            + 0.06 * np.sin(2 * np.pi * 990 * t)
        )
        return wave * _envelope(wave.size, 0.08, 0.45)

    if name == "wake_ping":
        t = np.linspace(0, 0.16, int(sr * 0.16), endpoint=False, dtype=np.float32)
        wave = 0.16 * np.sin(2 * np.pi * (680 + 520 * (t / 0.16)) * t)
        return wave * _envelope(wave.size, 0.05, 0.4)

    if name == "research_sweep":
        t = np.linspace(0, 0.24, int(sr * 0.24), endpoint=False, dtype=np.float32)
        wave = 0.10 * np.sin(2 * np.pi * (420 + 260 * np.sin(2 * np.pi * 6 * t)) * t)
        return wave * _envelope(wave.size, 0.1, 0.35)

    if name == "confirm_beep":
        t = np.linspace(0, 0.14, int(sr * 0.14), endpoint=False, dtype=np.float32)
        wave = 0.14 * (np.sin(2 * np.pi * 587 * t) + 0.5 * np.sin(2 * np.pi * 880 * t))
        return wave * _envelope(wave.size, 0.05, 0.45)

    if name == "alert_tone":
        t = np.linspace(0, 0.28, int(sr * 0.28), endpoint=False, dtype=np.float32)
        pulse = (np.sin(2 * np.pi * 8 * t) > 0).astype(np.float32)
        wave = 0.15 * np.sin(2 * np.pi * 920 * t) * (0.4 + 0.6 * pulse)
        return wave * _envelope(wave.size, 0.05, 0.2)

    # interrupt_cut or default
    t = np.linspace(0, 0.09, int(sr * 0.09), endpoint=False, dtype=np.float32)
    wave = 0.14 * np.sin(2 * np.pi * (520 - 380 * (t / 0.09)) * t)
    return wave * _envelope(wave.size, 0.05, 0.5)


class StarkSFX:
    """Non-blocking sci-fi cue player."""

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled

    def play(self, name: str) -> None:
        if not self.enabled:
            return

        def _worker() -> None:
            try:
                import sounddevice as sd

                pcm = synthesize_cue(name, sample_rate=24000)
                sd.play(pcm, samplerate=24000, blocking=False)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True, name=f"JarvisSFX-{name}").start()
