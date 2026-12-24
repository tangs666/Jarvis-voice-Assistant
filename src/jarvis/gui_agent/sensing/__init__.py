"""Sensing layer package: multi-monitor DPI screenshots, UIA control tree, OCR cascade, and pixel diff."""

from jarvis.gui_agent.sensing.screen_sensor import (
    ScreenSensor,
    check_focused_is_password,
    compute_region_pixel_diff,
    enable_dpi_awareness,
    get_monitors,
    logical_to_physical,
    physical_to_logical,
)

__all__ = [
    "ScreenSensor",
    "check_focused_is_password",
    "compute_region_pixel_diff",
    "enable_dpi_awareness",
    "get_monitors",
    "logical_to_physical",
    "physical_to_logical",
]
