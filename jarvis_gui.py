"""Backward-compatible entrypoint for J.A.R.V.I.S. v3.0.

Original prototypes are preserved in `legacy/jarvis_gui_v1.py` and `legacy/jarvis_gui_v2.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parent / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from jarvis.app import main  # noqa: E402
from jarvis.gui_agent.sensing.screen_sensor import enable_dpi_awareness  # noqa: E402

if __name__ == "__main__":
    enable_dpi_awareness()
    raise SystemExit(main())
