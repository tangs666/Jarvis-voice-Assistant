"""Download the local SenseVoice/Silero files used by the full-duplex benchmark."""

from __future__ import annotations

import argparse
import time
import urllib.request
from pathlib import Path

from jarvis.config import PROJECT_ROOT

SENSE_DIR = PROJECT_ROOT / "models" / "sense-voice" / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
SENSE_BASE = "https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main"
FILES = (
    (f"{SENSE_BASE}/model.int8.onnx", SENSE_DIR / "model.int8.onnx", 200_000_000),
    (f"{SENSE_BASE}/tokens.txt", SENSE_DIR / "tokens.txt", 100_000),
    (f"{SENSE_BASE}/test_wavs/zh.wav", SENSE_DIR / "test-zh.wav", 10_000),
    (
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
        PROJECT_ROOT / "models" / "vad" / "silero_vad.onnx",
        500_000,
    ),
)


def download(url: str, destination: Path, minimum_size: int) -> None:
    if destination.is_file() and destination.stat().st_size >= minimum_size:
        print(f"OK (existing): {destination}")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Jarvis-FullDuplex-Setup/1.0"})
            with urllib.request.urlopen(request, timeout=90) as response, temporary.open("wb") as output:
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
            if temporary.stat().st_size < minimum_size:
                raise RuntimeError(f"downloaded file is unexpectedly small: {temporary.stat().st_size} bytes")
            temporary.replace(destination)
            print(f"OK ({destination.stat().st_size / 1024 / 1024:.1f} MiB): {destination}")
            return
        except Exception as exc:
            last_error = exc
            temporary.unlink(missing_ok=True)
            if attempt < 3:
                time.sleep(attempt)
    raise RuntimeError(f"failed to download {url}: {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    for url, destination, minimum_size in FILES:
        download(url, destination, minimum_size)
    print("\nNext: python scripts/benchmark_full_duplex.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
