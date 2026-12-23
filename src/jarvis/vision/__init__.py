"""Multimodal perception package: screen vision, active window context, and local documents."""

from jarvis.vision.documents import DocumentContext, read_local_document
from jarvis.vision.screen import ScreenCapture, WindowContext, capture_screen, get_active_window_context

__all__ = [
    "DocumentContext",
    "ScreenCapture",
    "WindowContext",
    "capture_screen",
    "get_active_window_context",
    "read_local_document",
]
