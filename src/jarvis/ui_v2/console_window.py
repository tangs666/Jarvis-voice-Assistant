"""L2独立指令台窗口壳（宽 360px，共享 QWebEngineProfile，QWebChannel 驱动，不抢焦点）."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QUrl
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

CONSOLE_WIDTH = 360
CONSOLE_HEIGHT = 412
_CONSOLE_HTML_PATH = Path(__file__).resolve().parent / "web" / "console.html"


class ConsoleWindow(QWidget):
    """Independent 360px-wide frosted console window linked visually to OrbWindow."""

    def __init__(
        self,
        *,
        profile: QWebEngineProfile,
        bridge: object,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedWidth(CONSOLE_WIDTH)
        self.resize(CONSOLE_WIDTH, CONSOLE_HEIGHT)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.web_view = QWebEngineView(self)
        self._page = QWebEnginePage(profile, self.web_view)
        self._page.setBackgroundColor(Qt.GlobalColor.transparent)
        self.web_view.setPage(self._page)
        self.web_view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.web_view.setStyleSheet("background: transparent;")
        self.web_view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)

        self.channel = QWebChannel(self._page)
        self.channel.registerObject("jarvisBridge", bridge)  # type: ignore[arg-type]
        self._page.setWebChannel(self.channel)
        self.web_view.load(QUrl.fromLocalFile(str(_CONSOLE_HTML_PATH)))
        layout.addWidget(self.web_view)

    def position_beside_orb(self, orb_pos: QPoint, orb_size: int = 160) -> None:
        """Anchor console immediately left of orb (or right if orb sits on left half), staying inside screen bounds."""
        screen = QApplication.screenAt(orb_pos + QPoint(orb_size // 2, orb_size // 2)) or QApplication.primaryScreen()
        gap = 12
        if screen is None:
            self.move(orb_pos.x() - self.width() - gap, orb_pos.y())
            return
        geo = screen.availableGeometry()
        orb_cx = orb_pos.x() + orb_size // 2
        if orb_cx >= geo.left() + geo.width() // 2:
            x = orb_pos.x() - self.width() - gap
        else:
            x = orb_pos.x() + orb_size + gap
        y = orb_pos.y() + orb_size // 2 - self.height() // 2
        x = max(geo.left() + 8, min(x, geo.left() + geo.width() - self.width() - 8))
        # Reserve top 60px so we never overlap focusd-island.exe
        y = max(geo.top() + 60, min(y, geo.top() + geo.height() - self.height() - 12))
        self.move(x, y)
