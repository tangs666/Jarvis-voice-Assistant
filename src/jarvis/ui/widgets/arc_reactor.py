"""60 FPS Arc Reactor visualizer with 32-band radial FFT audio spectrum."""

from __future__ import annotations

import math

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import QWidget

from jarvis.core.state import JarvisState
from jarvis.ui.theme import STATE_COLORS


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    return QColor(
        int(_lerp(c1.red(), c2.red(), t)),
        int(_lerp(c1.green(), c2.green(), t)),
        int(_lerp(c1.blue(), c2.blue(), t)),
        int(_lerp(c1.alpha(), c2.alpha(), t)),
    )


class ArcReactorWidget(QWidget):
    """Iron-Man inspired multi-ring Arc Reactor reacting smoothly to real-time FFT audio."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        compact: bool = False,
        num_bars: int = 32,
    ) -> None:
        super().__init__(parent)
        self.compact = compact
        self.num_bars = num_bars
        self.state = JarvisState.IDLE
        self.detail = ""

        self._cur_color = QColor(STATE_COLORS[JarvisState.IDLE])
        self._target_color = QColor(STATE_COLORS[JarvisState.IDLE])
        self._angle = 0.0
        self._pulse_phase = 0.0
        self._level = 0.0
        self._target_level = 0.0
        self._spectrum = [0.0] * num_bars
        self._target_spectrum = [0.0] * num_bars

        self.setMinimumSize(180 if compact else 280, 180 if compact else 280)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)  # ~60 FPS

    def set_state(self, state: JarvisState, detail: str = "") -> None:
        self.state = state
        self.detail = detail
        self._target_color = QColor(STATE_COLORS.get(state, STATE_COLORS[JarvisState.IDLE]))

    def set_audio_metrics(self, level: float, spectrum: list[float] | None = None) -> None:
        self._target_level = max(0.0, min(1.0, float(level)))
        if spectrum:
            n = self.num_bars
            if len(spectrum) == n:
                self._target_spectrum = [max(0.0, min(1.0, float(v))) for v in spectrum]
            else:
                self._target_spectrum = [
                    max(0.0, min(1.0, float(spectrum[i % len(spectrum)]))) for i in range(n)
                ]

    def stop_animation(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        speed = {
            JarvisState.IDLE: 0.35,
            JarvisState.LISTENING: 0.85,
            JarvisState.THINKING: 1.55,
            JarvisState.RESEARCHING: 2.05,
            JarvisState.SPEAKING: 1.15,
            JarvisState.INTERRUPTED: 0.15,
            JarvisState.ERROR: 0.15,
        }.get(self.state, 0.35)

        self._angle = (self._angle + speed) % 360.0
        self._pulse_phase += 0.045 + self._level * 0.06
        self._cur_color = _lerp_color(self._cur_color, self._target_color, 0.10)
        self._level = _lerp(self._level, self._target_level, 0.25)
        self._target_level *= 0.92  # gentle decay when silent

        for i in range(self.num_bars):
            tgt = self._target_spectrum[i]
            cur = self._spectrum[i]
            self._spectrum[i] = _lerp(cur, tgt, 0.35 if tgt > cur else 0.14)
            self._target_spectrum[i] *= 0.90

        self.update()

    def paintEvent(self, event: object) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        base_r = min(w, h) * (0.43 if self.compact else 0.40)
        col = self._cur_color

        # 1. Outer ambient glow halo
        halo_r = base_r * (1.16 + 0.08 * math.sin(self._pulse_phase) + self._level * 0.10)
        halo = QRadialGradient(cx, cy, halo_r)
        halo.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), int(70 + self._level * 65)))
        halo.setColorAt(0.55, QColor(col.red(), col.green(), col.blue(), 18))
        halo.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(halo))
        p.drawEllipse(int(cx - halo_r), int(cy - halo_r), int(halo_r * 2), int(halo_r * 2))

        # 2. Outer precision tick ring
        p.save()
        p.translate(cx, cy)
        p.rotate(self._angle * 0.4)
        tick_r_out = base_r * 1.00
        for i in range(60):
            ang = math.radians(i * 6)
            is_major = i % 5 == 0
            tick_r_in = base_r * (0.91 if is_major else 0.95)
            alpha = 180 if is_major else 70
            p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), alpha), 2.0 if is_major else 1.0))
            p.drawLine(
                int(math.cos(ang) * tick_r_in),
                int(math.sin(ang) * tick_r_in),
                int(math.cos(ang) * tick_r_out),
                int(math.sin(ang) * tick_r_out),
            )
        p.restore()

        # 3. Radial 32-band FFT spectrum visualizer
        spec_inner = base_r * 0.67
        spec_max_len = base_r * 0.24
        for i in range(self.num_bars):
            ang = (2.0 * math.pi / self.num_bars) * i - math.pi / 2.0
            idle_wave = 0.08 + 0.05 * math.sin(self._pulse_phase * 1.5 + i * 0.45)
            if self.state in (JarvisState.THINKING, JarvisState.RESEARCHING):
                idle_wave = 0.20 + 0.16 * abs(math.sin(self._pulse_phase * 2.0 + i * 0.55))
            amp = max(self._spectrum[i], idle_wave)
            bar_len = amp * spec_max_len
            x1 = cx + math.cos(ang) * spec_inner
            y1 = cy + math.sin(ang) * spec_inner
            x2 = cx + math.cos(ang) * (spec_inner + bar_len)
            y2 = cy + math.sin(ang) * (spec_inner + bar_len)
            pen = QPen(QColor(col.red(), col.green(), col.blue(), int(120 + amp * 135)), 3.2 if not self.compact else 2.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(int(x1), int(y1), int(x2), int(y2))

        # 4. Counter-rotating dashed telemetry arcs
        p.save()
        p.translate(cx, cy)
        p.rotate(-self._angle * 1.25)
        arc_r = base_r * 0.60
        pen_arc = QPen(QColor(col.red(), col.green(), col.blue(), 220), 3.0 if not self.compact else 2.2)
        p.setPen(pen_arc)
        p.drawArc(int(-arc_r), int(-arc_r), int(arc_r * 2), int(arc_r * 2), 0, 85 * 16)
        p.drawArc(int(-arc_r), int(-arc_r), int(arc_r * 2), int(arc_r * 2), 120 * 16, 85 * 16)
        p.drawArc(int(-arc_r), int(-arc_r), int(arc_r * 2), int(arc_r * 2), 240 * 16, 85 * 16)
        p.restore()

        p.save()
        p.translate(cx, cy)
        p.rotate(self._angle * 1.9)
        ring2 = base_r * 0.50
        p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 130), 1.5, Qt.PenStyle.DashLine))
        p.drawEllipse(int(-ring2), int(-ring2), int(ring2 * 2), int(ring2 * 2))
        p.restore()

        # 5. Inner plasma core
        core_r = base_r * (0.40 + 0.025 * math.sin(self._pulse_phase * 2.0) + self._level * 0.04)
        core_grad = QRadialGradient(cx, cy, core_r)
        core_grad.setColorAt(0.0, QColor(255, 255, 255, 230))
        core_grad.setColorAt(0.28, QColor(col.red(), col.green(), col.blue(), 220))
        core_grad.setColorAt(0.75, QColor(col.red(), col.green(), col.blue(), 65))
        core_grad.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 15))
        p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 210), 1.8))
        p.setBrush(QBrush(core_grad))
        p.drawEllipse(int(cx - core_r), int(cy - core_r), int(core_r * 2), int(core_r * 2))

        # 6. Center status label
        p.setPen(QColor(240, 250, 255, 240))
        font = QFont("Consolas", 9 if self.compact else 11, QFont.Weight.Bold)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.5)
        p.setFont(font)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.state.label)

        # 7. Sub-detail label beneath reactor (full HUD only)
        if not self.compact and self.detail:
            sub_font = QFont("Microsoft YaHei UI", 10)
            p.setFont(sub_font)
            p.setPen(QColor(col.red(), col.green(), col.blue(), 210))
            p.drawText(
                0,
                int(cy + base_r + 12),
                w,
                28,
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                self.detail[:40],
            )
