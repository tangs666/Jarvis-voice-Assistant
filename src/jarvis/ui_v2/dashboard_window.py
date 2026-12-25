"""Main full HUD & settings window hosting the existing JarvisWebServer WebGL2 dashboard."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QUrl
from PySide6.QtGui import QCloseEvent, QColor, QShowEvent
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QMainWindow, QWidget

from jarvis import __codename__


class DashboardWindow(QMainWindow):
    """Full control/settings dashboard sharing the single QWebEngineProfile with the floating orb.

    Mutually exclusive with OrbWindow: showing the dashboard hides the floating orb so it never
    blocks the dashboard UI; closing or minimizing the dashboard reveals the floating orb.
    """

    def __init__(
        self,
        url: str,
        *,
        profile: QWebEngineProfile,
        on_shown: Callable[[], None] | None = None,
        on_hidden: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._allow_close = False
        self._on_shown = on_shown
        self._on_hidden = on_hidden
        self._url = str(url)

        self.setWindowTitle(f"J.A.R.V.I.S. {__codename__} — 主控台与设置")
        self.resize(1360, 840)
        self.setMinimumSize(980, 620)
        self.setStyleSheet("background: #02050c;")

        self.web_view = QWebEngineView(self)
        self._page = QWebEnginePage(profile, self.web_view)
        self._page.setBackgroundColor(QColor("#02050c"))
        self.web_view.setPage(self._page)
        self.web_view.setStyleSheet("background: #02050c;")
        self.setCentralWidget(self.web_view)

        if self._url:
            self.web_view.load(QUrl(self._url))

    def load_url(self, url: str) -> None:
        self._url = str(url)
        if self._url:
            self.web_view.load(QUrl(self._url))

    def show_and_focus(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def allow_real_close(self) -> None:
        self._allow_close = True

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._on_shown is not None:
            self._on_shown()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized() and not self._allow_close:
            self.hide()
            if self._on_hidden is not None:
                self._on_hidden()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._allow_close:
            event.accept()
            return
        # Hide to the floating orb instead of killing the assistant process
        event.ignore()
        self.hide()
        if self._on_hidden is not None:
            self._on_hidden()
