"""Execution layer: unified execute(action) entrypoint + browser/chat/video/file adapters."""

from jarvis.gui_agent.executor.action_executor import ActionExecutor, ExecutionContext
from jarvis.gui_agent.executor.browser_adapter import BrowserAdapter, parse_top_titles_from_text
from jarvis.gui_agent.executor.chat_adapter import CHAT_APP_SPECS, ActiveDraft, ChatAdapter
from jarvis.gui_agent.executor.file_adapter import FileDesktopAdapter
from jarvis.gui_agent.executor.video_adapter import VideoAdapter

__all__ = [
    "ActionExecutor",
    "ActiveDraft",
    "BrowserAdapter",
    "CHAT_APP_SPECS",
    "ChatAdapter",
    "ExecutionContext",
    "FileDesktopAdapter",
    "VideoAdapter",
    "parse_top_titles_from_text",
]
