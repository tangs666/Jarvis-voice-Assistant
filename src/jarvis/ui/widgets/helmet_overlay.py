"""Full-screen translucent Iron-Man Helmet HUD overlay mode."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QKeyEvent, QPainter, QPen
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from jarvis.core.state import JarvisState
from jarvis.ui.theme import get_theme
from jarvis.ui.widgets.holo_core import HoloCoreWidget


class HelmetOverlayWindow(QWidget):
    """Translucent Iron-Man visor HUD with tactical corner brackets, 3D core, and live captions."""

    exit_helmet_requested = pyqtSignal()
    toggle_mic_requested = pyqtSignal()
    vision_requested = pyqtSignal()
    interrupt_requested = pyqtSignal()

    def __init__(self, theme_id: str = "stark_gold", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.theme = get_theme(theme_id)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.resize(1100, 700)

        root = QVBoxLayout(self)
        root.setContentsMargins(42, 34, 42, 34)

        top = QHBoxLayout()
        self.top_status = QLabel("◈ MARK LXXXV VISOR // ONLINE")
        self.top_status.setFont(QFont("Consolas", 12, QFont.Weight.Bold))
        self.top_status.setStyleSheet(f"color: {self.theme.primary}; letter-spacing: 2px;")
        top.addWidget(self.top_status)
        top.addStretch()
        exit_btn = QPushButton("退出头盔模式 (Esc)")
        exit_btn.clicked.connect(self.exit_helmet_requested.emit)
        top.addWidget(exit_btn)
        root.addLayout(top)

        root.addStretch(1)
        center = QHBoxLayout()
        center.addStretch(1)
        self.core = HoloCoreWidget(compact=False, theme_id=theme_id)
        self.core.setFixedSize(320, 320)
        center.addWidget(self.core)
        center.addStretch(1)
        root.addLayout(center)

        self.caption = QLabel("等待指令...")
        self.caption.setWordWrap(True)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption.setStyleSheet(
            f"color: {self.theme.text_primary}; background: rgba(5,10,18,175); "
            f"border: 1px solid {self.theme.border_subtle}; border-radius: 10px; padding: 10px 18px; font-size: 14px;"
        )
        root.addWidget(self.caption)
        root.addStretch(1)

        controls = QHBoxLayout()
        controls.addStretch()
        mic_btn = QPushButton("🎤 语音")
        mic_btn.clicked.connect(self.toggle_mic_requested.emit)
        vis_btn = QPushButton("👁 屏幕视觉")
        vis_btn.clicked.connect(self.vision_requested.emit)
        stop_btn = QPushButton("⏹ 打断 (Space)")
        stop_btn.setObjectName("DangerBtn")
        stop_btn.clicked.connect(self.interrupt_requested.emit)
        controls.addWidget(mic_btn)
        controls.addWidget(vis_btn)
        controls.addWidget(stop_btn)
        controls.addStretch()
        root.addLayout(controls)

    def set_theme(self, theme_id: str) -> None:
        self.theme = get_theme(theme_id)
        self.core.set_theme(theme_id)
        self.top_status.setStyleSheet(f"color: {self.theme.primary}; letter-spacing: 2px;")
        self.update()

    def set_state(self, state: JarvisState, detail: str = "") -> None:
        self.core.set_state(state, detail)
        self.top_status.setText(f"◈ MARK LXXXV VISOR // {state.label}")

    def set_audio_metrics(self, level: float, spectrum: list[float] | None = None) -> None:
        self.core.set_audio_metrics(level, spectrum)

    def set_caption(self, text: str) -> None:
        if text:
            self.caption.setText(text[-240:])

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event:
            if event.key() == Qt.Key.Key_Escape:
                self.exit_helmet_requested.emit()
                return
            if event.key() == Qt.Key.Key_Space:
                self.interrupt_requested.emit()
                return
        super().keyPressEvent(event)

    def paintEvent(self, event: object) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor(4, 10, 18, 95))

        c = self.theme.core_primary
        s = self.theme.core_secondary
        pen = QPen(QColor(c.red(), c.green(), c.blue(), 190), 3)
        p.setPen(pen)
        L = 56
        # Tactical corner brackets
        p.drawLine(18, 18, 18 + L, 18)
        p.drawLine(18, 18, 18, 18 + L)
        p.drawLine(w - 18, 18, w - 18 - L, 18)
        p.drawLine(w - 18, 18, w - 18, 18 + L)
        p.drawLine(18, h - 18, 18 + L, h - 18)
        p.drawLine(18, h - 18, 18, h - 18 - L)
        p.drawLine(w - 18, h - 18, w - 18 - L, h - 18)
        p.drawLine(w - 18, h - 18, w - 18, h - 18 - L)

        # Subtle visor horizon arcs
        p.setPen(QPen(QColor(s.red(), s.green(), s.blue(), 90), 1.5, Qt.PenStyle.DashLine))
        p.drawArc(int(w * 0.12), -int(h * 0.2), int(w * 0.76), int(h * 0.35), 200 * 16, 140 * 16)
        p.drawArc(int(w * 0.12), int(h * 0.85), int(w * 0.76), int(h * 0.35), 20 * 16, 140 * 16)
