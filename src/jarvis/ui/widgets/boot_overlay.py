"""Cinematic Stark OS boot sequence overlay with holographic scanlines & self-checks."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QWidget

_CHECKS = [
    "INITIALIZING STARK KERNEL MARK LXXXV",
    "CALIBRATING 3D NEURAL PARTICLE MATRIX",
    "MOUNTING KEENABLE AI BROWSER UPLINK",
    "SYNCING SQLITE FTS5 MEMORY CORTEX",
    "ARMING SENTINEL & ACTION GUARD",
    "SYSTEM ONLINE — ALL PROTOCOLS NOMINAL",
]


class BootOverlayWidget(QWidget):
    """Click-to-skip 1.8s holographic boot animation overlaid on the HUD."""

    finished = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self._step = 0
        self._scan_y = 0
        self._progress = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        if self.parentWidget():
            self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self._step = 0
        self._progress = 0
        self._timer.start(30)

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        self._progress = min(100, self._progress + 2)
        self._step = min(len(_CHECKS) - 1, int(self._progress / 100 * len(_CHECKS)))
        self._scan_y = (self._scan_y + 18) % max(1, self.height())
        self.update()
        if self._progress >= 100:
            self._timer.stop()
            QTimer.singleShot(180, self._finish)

    def _finish(self) -> None:
        self.hide()
        self.finished.emit()

    def mousePressEvent(self, event: object) -> None:
        self._timer.stop()
        self._finish()

    def paintEvent(self, event: object) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        p.fillRect(0, 0, w, h, QColor(4, 8, 15, 240))

        # Holographic grid lines
        p.setPen(QPen(QColor(0, 229, 255, 18), 1))
        for x in range(0, w, 48):
            p.drawLine(x, 0, x, h)
        for y in range(0, h, 48):
            p.drawLine(0, y, w, y)

        # Sweeping scanline
        p.setPen(QPen(QColor(245, 176, 65, 140), 2))
        p.drawLine(0, self._scan_y, w, self._scan_y)

        cx, cy = w // 2, h // 2
        p.setPen(QColor(245, 176, 65, 245))
        title_font = QFont("Consolas", 26, QFont.Weight.Bold)
        title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 6)
        p.setFont(title_font)
        p.drawText(0, cy - 88, w, 46, Qt.AlignmentFlag.AlignCenter, "J.A.R.V.I.S.")

        sub_font = QFont("Consolas", 11)
        sub_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 3)
        p.setFont(sub_font)
        p.setPen(QColor(0, 229, 255, 220))
        p.drawText(0, cy - 42, w, 26, Qt.AlignmentFlag.AlignCenter, "MARK LXXXV  //  STARK OPERATING INTERFACE")

        # Progress bar
        bw = min(460, int(w * 0.6))
        bx = (w - bw) // 2
        by = cy + 6
        p.setPen(QPen(QColor(245, 176, 65, 160), 1))
        p.setBrush(QColor(10, 20, 34, 200))
        p.drawRect(bx, by, bw, 10)
        fill_w = int(bw * (self._progress / 100.0))
        p.fillRect(bx + 1, by + 1, max(0, fill_w - 2), 8, QColor(0, 229, 255, 230))

        # Current check line
        p.setFont(QFont("Consolas", 10))
        p.setPen(QColor(0, 255, 157, 230))
        p.drawText(0, by + 24, w, 24, Qt.AlignmentFlag.AlignCenter, f"> {_CHECKS[self._step]}  [{self._progress:3d}%]")

        p.setFont(QFont("Microsoft YaHei UI", 9))
        p.setPen(QColor(154, 176, 199, 140))
        p.drawText(0, h - 38, w, 24, Qt.AlignmentFlag.AlignCenter, "点击任意位置跳过自检")
