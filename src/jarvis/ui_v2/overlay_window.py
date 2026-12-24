"""L3全屏透明穿透覆盖层 + 独立非抢焦确认卡（纯 QPainter，零额外 WebEngine，零原生按钮控件）."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget


class OverlayWindow(QWidget):
    """Full-screen completely click-through overlay rendering target rings and voice caption bubbles."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._ring_rect: QRect | None = None
        self._ring_label: str = ""
        self._caption_text: str = ""
        self._fade_timer = QTimer(self)
        self._fade_timer.setSingleShot(True)
        self._fade_timer.timeout.connect(self.clear_caption)

        self._sync_virtual_geometry()

    def _sync_virtual_geometry(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.virtualGeometry())

    def set_action_point(self, x: int, y: int, w: int = 44, h: int = 44, *, label: str = "", visible: bool = True) -> None:
        if not visible:
            self._ring_rect = None
            self._ring_label = ""
        else:
            self._ring_rect = QRect(int(x), int(y), max(16, int(w)), max(16, int(h)))
            self._ring_label = str(label or "")
        self.update()

    def set_caption(self, text: str, *, visible: bool = True, duration_ms: int = 3200) -> None:
        if not visible or not (text or "").strip():
            self.clear_caption()
            return
        self._caption_text = str(text).strip()
        self._fade_timer.start(max(400, int(duration_ms)))
        self.update()

    def clear_caption(self) -> None:
        self._caption_text = ""
        self.update()

    def paintEvent(self, event: object) -> None:
        if self._ring_rect is None and not self._caption_text:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        if self._ring_rect is not None:
            rr = QRectF(self._ring_rect)
            p.setPen(QPen(QColor(124, 92, 255, 64), 8))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rr.adjusted(-3, -3, 3, 3), 12, 12)
            p.setPen(QPen(QColor("#7C5CFF"), 2))
            p.drawRoundedRect(rr, 10, 10)
            if self._ring_label:
                f = QFont("Microsoft YaHei", 10)
                p.setFont(f)
                badge_w = min(280, max(72, len(self._ring_label) * 14 + 16))
                br = QRectF(rr.left(), max(8.0, rr.top() - 26), badge_w, 22)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#7C5CFF"))
                p.drawRoundedRect(br, 6, 6)
                p.setPen(QColor("#E8EAED"))
                p.drawText(br, Qt.AlignmentFlag.AlignCenter, self._ring_label)

        if self._caption_text:
            f = QFont("Microsoft YaHei", 12)
            p.setFont(f)
            fm = p.fontMetrics()
            tw = min(int(self.width() * 0.7), fm.horizontalAdvance(self._caption_text) + 32)
            th = 40
            cx = (self.width() - tw) // 2
            cy = max(16, self.height() - 112)
            cr = QRectF(cx, cy, tw, th)
            p.setPen(QPen(QColor(255, 255, 255, 28), 1))
            p.setBrush(QColor(20, 22, 28, 225))
            p.drawRoundedRect(cr, 20, 20)
            p.setPen(QColor("#E8EAED"))
            p.drawText(cr, Qt.AlignmentFlag.AlignCenter, self._caption_text)
        p.end()


class ConfirmCardWindow(QWidget):
    """Independent interactive confirm card that NEVER steals keyboard focus."""

    def __init__(
        self,
        *,
        on_choice: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_choice = on_choice
        self._question = ""
        self._options: list[str] = ["确认", "取消"]
        self._option_rects: list[tuple[QRect, str]] = []

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.resize(340, 128)

    def show_confirm(
        self,
        question: str,
        options: list[str] | None = None,
        *,
        anchor_rect: list[int] | tuple[int, int, int, int] | None = None,
    ) -> None:
        self._question = str(question or "确认继续？")
        self._options = list(options or ["确认", "取消"])[:4]
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.geometry()
            if anchor_rect and len(anchor_rect) == 4:
                x = max(geo.left() + 12, min(int(anchor_rect[0]), geo.left() + geo.width() - self.width() - 12))
                y = max(geo.top() + 60, min(int(anchor_rect[3]) + 12, geo.top() + geo.height() - self.height() - 52))
            else:
                x = geo.left() + geo.width() - self.width() - 28
                y = geo.top() + geo.height() - self.height() - 72
            self.move(x, y)
        self.update()
        self.show()

    def paintEvent(self, event: object) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(1, 1, self.width() - 2, self.height() - 2)
        p.setPen(QPen(QColor(255, 176, 32, 115), 1))
        p.setBrush(QColor(20, 22, 28, 236))
        p.drawRoundedRect(box, 18, 18)

        # Amber dot + title text
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFB020"))
        p.drawEllipse(16, 20, 8, 8)
        p.setFont(QFont("Microsoft YaHei", 11))
        p.setPen(QColor("#E8EAED"))
        p.drawText(QRectF(32, 14, self.width() - 48, 52), Qt.TextFlag.TextWordWrap, self._question)

        # Pure QPainter option hit-test buttons (zero native Qt button widgets!)
        self._option_rects = []
        n = max(1, len(self._options))
        gap = 8
        total_w = self.width() - 32
        btn_w = max(56, (total_w - gap * (n - 1)) // n)
        y = self.height() - 46
        for i, opt in enumerate(self._options):
            r = QRect(16 + i * (btn_w + gap), y, btn_w, 30)
            self._option_rects.append((r, opt))
            is_primary = i == 0
            p.setPen(QPen(QColor("#FFB020" if is_primary else "#4B5060"), 1))
            p.setBrush(QColor(255, 176, 32, 42) if is_primary else QColor(255, 255, 255, 14))
            p.drawRoundedRect(QRectF(r), 10, 10)
            p.setPen(QColor("#FFD68A" if is_primary else "#E8EAED"))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, opt)
        p.end()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pt = event.position().toPoint()
            for rect, opt in self._option_rects:
                if rect.contains(pt):
                    self.hide()
                    if self._on_choice is not None:
                        self._on_choice(opt)
                    return
