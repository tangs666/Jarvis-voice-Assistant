"""Windows OS control, GPU telemetry, fuzzy Start Menu app launcher, and action guard."""

from jarvis.os_control.guard import ActionGuard, PendingAction, RiskLevel
from jarvis.os_control.windows import (
    AppLauncher,
    GPUStats,
    control_media_or_volume,
    get_clipboard_text,
    get_gpu_stats,
    get_top_processes,
    lock_workstation,
    set_clipboard_text,
    terminate_process,
)

__all__ = [
    "ActionGuard",
    "AppLauncher",
    "GPUStats",
    "PendingAction",
    "RiskLevel",
    "control_media_or_volume",
    "get_clipboard_text",
    "get_gpu_stats",
    "get_top_processes",
    "lock_workstation",
    "set_clipboard_text",
    "terminate_process",
]
