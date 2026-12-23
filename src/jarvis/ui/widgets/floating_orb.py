"""Frameless translucent always-on-top 3D Mini Floating Orb companion."""

from __future__ import annotations

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from jarvis.core.state import JarvisState
from jarvis.ui.widgets.holo_core import HoloCoreWidget


class FloatingOrbWidget(QWidget):
    """Draggable desktop 3D Mini Orb embedding the compact holographic neural core."""

    restore_hud_requested = pyqtSignal()
    toggle_mic_requested = pyqtSignal()
    interrupt_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None, *, always_on_top: bool = True, theme_id: str = "stark_gold") -> None:
        super().__init__(parent)
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.resize(230, 260)
        self._drag_pos: QPoint | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        self.reactor = HoloCoreWidget(compact=True, theme_id=theme_id)
        layout.addWidget(self.reactor, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self.mic_btn = QPushButton("🎤")
        self.mic_btn.setFixedSize(36, 28)
        self.mic_btn.clicked.connect(self.toggle_mic_requested.emit)

        self.stop_btn = QPushButton("⏹")
        self.stop_btn.setObjectName("DangerBtn")
        self.stop_btn.setFixedSize(36, 28)
        self.stop_btn.clicked.connect(self.interrupt_requested.emit)

        self.expand_btn = QPushButton("HUD")
        self.expand_btn.setFixedSize(52, 28)
        self.expand_btn.clicked.connect(self.restore_hud_requested.emit)

        btn_row.addStretch()
        btn_row.addWidget(self.mic_btn)
        btn_row.addWidget(self.stop_btn)
        btn_row.addWidget(self.expand_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

    def set_theme(self, theme_id: str) -> None:
        self.reactor.set_theme(theme_id)

    def set_state(self, state: JarvisState, detail: str = "") -> None:
        self.reactor.set_state(state, detail)

    def set_audio_metrics(self, level: float, spectrum: list[float] | None = None) -> None:
        self.reactor.set_audio_metrics(level, spectrum)

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event and event.key() == Qt.Key.Key_Space:
            self.interrupt_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event and event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        if event and self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        self._drag_pos = None

    def mouseDoubleClickEvent(self, event: QMouseEvent | None) -> None:
        self.restore_hud_requested.emit()
