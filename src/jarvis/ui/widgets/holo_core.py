"""60 FPS interactive 3D holographic Fibonacci particle neural core (Iron-Man J.A.R.V.I.S. style)."""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QConicalGradient, QFont, QMouseEvent, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import QWidget

from jarvis.core.state import JarvisState
from jarvis.ui.theme import STATE_COLORS, get_theme


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    return QColor(
        int(_lerp(c1.red(), c2.red(), t)),
        int(_lerp(c1.green(), c2.green(), t)),
        int(_lerp(c1.blue(), c2.blue(), t)),
        int(_lerp(c1.alpha(), c2.alpha(), t)),
    )


def _fibonacci_sphere(n: int) -> list[tuple[float, float, float]]:
    pts: list[tuple[float, float, float]] = []
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(n):
        y = 1.0 - (i / max(1, n - 1)) * 2.0
        radius = math.sqrt(max(0.0, 1.0 - y * y))
        theta = golden * i
        pts.append((math.cos(theta) * radius, y, math.sin(theta) * radius))
    return pts


class HoloCoreWidget(QWidget):
    """Interactive 3D projected particle sphere + radar sweep + dual-tone Stark HUD rings + 64-band FFT."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        compact: bool = False,
        theme_id: str = "stark_gold",
        num_bars: int = 48,
    ) -> None:
        super().__init__(parent)
        self.compact = compact
        self.theme = get_theme(theme_id)
        self.num_bars = num_bars if not compact else 32
        self.state = JarvisState.IDLE
        self.detail = ""

        self._nodes = _fibonacci_sphere(42 if compact else 88)
        self._edges: list[tuple[int, int]] = []
        # Precompute nearest neighbor synaptic connections
        for i, a in enumerate(self._nodes):
            dists: list[tuple[float, int]] = []
            for j, b in enumerate(self._nodes):
                if j <= i:
                    continue
                d2 = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2
                if d2 < (0.48 if compact else 0.30):
                    dists.append((d2, j))
            dists.sort()
            for _, j in dists[:3]:
                self._edges.append((i, j))

        self._cur_color = QColor(self.theme.core_primary)
        self._sec_color = QColor(self.theme.core_secondary)
        self._target_color = QColor(self.theme.core_primary)
        self._yaw = 0.0
        self._pitch = 0.28
        self._vel_yaw = 0.008
        self._vel_pitch = 0.0
        self._dragging = False
        self._last_pos: QPointF | None = None
        self._ring_angle = 0.0
        self._pulse = 0.0
        self._level = 0.0
        self._target_level = 0.0
        self._spectrum = [0.0] * self.num_bars
        self._target_spectrum = [0.0] * self.num_bars

        self.setMinimumSize(180 if compact else 300, 180 if compact else 300)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)

    def set_theme(self, theme_id: str) -> None:
        self.theme = get_theme(theme_id)
        self._sec_color = QColor(self.theme.core_secondary)
        if self.state == JarvisState.IDLE:
            self._target_color = QColor(self.theme.core_primary)

    def set_state(self, state: JarvisState, detail: str = "") -> None:
        self.state = state
        self.detail = detail
        if state == JarvisState.IDLE:
            self._target_color = QColor(self.theme.core_primary)
        else:
            self._target_color = QColor(STATE_COLORS.get(state, self.theme.core_primary))

    def set_audio_metrics(self, level: float, spectrum: list[float] | None = None) -> None:
        self._target_level = max(0.0, min(1.0, float(level)))
        if spectrum:
            n = self.num_bars
            m = len(spectrum)
            self._target_spectrum = [max(0.0, min(1.0, float(spectrum[int(i * m / n) % m]))) for i in range(n)]

    def stop_animation(self) -> None:
        self._timer.stop()

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if not self.compact and event and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._last_pos = event.position()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        if self._dragging and event and self._last_pos is not None:
            dx = event.position().x() - self._last_pos.x()
            dy = event.position().y() - self._last_pos.y()
            self._yaw += dx * 0.012
            self._pitch = max(-1.2, min(1.2, self._pitch + dy * 0.012))
            self._vel_yaw = dx * 0.0025
            self._vel_pitch = dy * 0.0018
            self._last_pos = event.position()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        self._dragging = False
        self._last_pos = None
        super().mouseReleaseEvent(event)

    def _tick(self) -> None:
        speed = {
            JarvisState.IDLE: 0.45,
            JarvisState.LISTENING: 1.0,
            JarvisState.THINKING: 1.8,
            JarvisState.RESEARCHING: 2.3,
            JarvisState.SPEAKING: 1.35,
            JarvisState.INTERRUPTED: 0.15,
            JarvisState.ERROR: 0.15,
        }.get(self.state, 0.45)

        if not self._dragging:
            self._yaw += self._vel_yaw + 0.004 * speed
            self._pitch = max(-1.1, min(1.1, self._pitch + self._vel_pitch))
            self._vel_yaw *= 0.94
            self._vel_pitch *= 0.92

        self._ring_angle = (self._ring_angle + speed * 0.75) % 360.0
        self._pulse += 0.045 + self._level * 0.07
        self._cur_color = _lerp_color(self._cur_color, self._target_color, 0.10)
        self._level = _lerp(self._level, self._target_level, 0.25)
        self._target_level *= 0.91

        for i in range(self.num_bars):
            tgt = self._target_spectrum[i]
            cur = self._spectrum[i]
            self._spectrum[i] = _lerp(cur, tgt, 0.38 if tgt > cur else 0.15)
            self._target_spectrum[i] *= 0.90

        self.update()

    def _project(self, x: float, y: float, z: float, r: float, cx: float, cy: float) -> tuple[float, float, float]:
        # Rotate Y (yaw)
        cyw, syw = math.cos(self._yaw), math.sin(self._yaw)
        x1 = x * cyw + z * syw
        z1 = -x * syw + z * cyw
        # Rotate X (pitch)
        cpt, spt = math.cos(self._pitch), math.sin(self._pitch)
        y2 = y * cpt - z1 * spt
        z2 = y * spt + z1 * cpt
        persp = 2.8 / (2.8 - z2 * 0.85)
        return cx + x1 * r * persp, cy + y2 * r * persp, z2

    def paintEvent(self, event: object) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        base_r = min(w, h) * (0.43 if self.compact else 0.38)
        col = self._cur_color
        sec = self._sec_color

        # 1. Volumetric radial aura
        halo_r = base_r * (1.28 + 0.08 * math.sin(self._pulse) + self._level * 0.14)
        halo = QRadialGradient(cx, cy, halo_r)
        halo.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), int(68 + self._level * 65)))
        halo.setColorAt(0.45, QColor(sec.red(), sec.green(), sec.blue(), 22))
        halo.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(halo))
        p.drawEllipse(int(cx - halo_r), int(cy - halo_r), int(halo_r * 2), int(halo_r * 2))

        # 2. Radar conical sweep sector
        sweep_r = base_r * 1.05
        sweep = QConicalGradient(cx, cy, -self._ring_angle * 1.6)
        sweep.setColorAt(0.0, QColor(sec.red(), sec.green(), sec.blue(), 65))
        sweep.setColorAt(0.14, QColor(sec.red(), sec.green(), sec.blue(), 0))
        sweep.setColorAt(1.0, QColor(sec.red(), sec.green(), sec.blue(), 0))
        p.setBrush(QBrush(sweep))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(int(cx - sweep_r), int(cy - sweep_r), int(sweep_r * 2), int(sweep_r * 2))

        # 3. Outer precision tick ring
        p.save()
        p.translate(cx, cy)
        p.rotate(self._ring_angle * 0.35)
        for i in range(72):
            ang = math.radians(i * 5)
            major = i % 6 == 0
            r1 = base_r * (0.97 if major else 1.00)
            r2 = base_r * 1.06
            c = col if major else sec
            p.setPen(QPen(QColor(c.red(), c.green(), c.blue(), 195 if major else 65), 1.8 if major else 1.0))
            p.drawLine(int(math.cos(ang) * r1), int(math.sin(ang) * r1), int(math.cos(ang) * r2), int(math.sin(ang) * r2))
        p.restore()

        # 4. Audio-reactive radial spectrum bars
        spec_r = base_r * 0.77
        spec_len = base_r * 0.21
        for i in range(self.num_bars):
            ang = (2.0 * math.pi / self.num_bars) * i - math.pi / 2.0
            idle = 0.06 + 0.05 * math.sin(self._pulse * 1.4 + i * 0.35)
            if self.state in (JarvisState.THINKING, JarvisState.RESEARCHING):
                idle = 0.16 + 0.16 * abs(math.sin(self._pulse * 2.2 + i * 0.45))
            amp = max(self._spectrum[i], idle)
            c = sec if i % 2 == 0 else col
            pen = QPen(QColor(c.red(), c.green(), c.blue(), int(95 + amp * 155)), 2.5 if not self.compact else 1.9)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(
                int(cx + math.cos(ang) * spec_r),
                int(cy + math.sin(ang) * spec_r),
                int(cx + math.cos(ang) * (spec_r + amp * spec_len)),
                int(cy + math.sin(ang) * (spec_r + amp * spec_len)),
            )

        # 5. Counter-rotating dual-tone segmented Stark arcs
        p.save()
        p.translate(cx, cy)
        p.rotate(-self._ring_angle * 1.15)
        ar = base_r * 0.70
        p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 220), 2.8 if not self.compact else 2.0))
        for start in (0, 120, 240):
            p.drawArc(int(-ar), int(-ar), int(ar * 2), int(ar * 2), start * 16, 78 * 16)
        p.restore()

        p.save()
        p.translate(cx, cy)
        p.rotate(self._ring_angle * 1.75)
        ar2 = base_r * 0.62
        p.setPen(QPen(QColor(sec.red(), sec.green(), sec.blue(), 145), 1.4, Qt.PenStyle.DashLine))
        p.drawEllipse(int(-ar2), int(-ar2), int(ar2 * 2), int(ar2 * 2))
        p.restore()

        # 6. 3D Projected Fibonacci Neural Particle Sphere
        sphere_r = base_r * (0.52 + self._level * 0.09 + 0.02 * math.sin(self._pulse * 2.0))
        projected = [self._project(x, y, z, sphere_r, cx, cy) for (x, y, z) in self._nodes]

        # Synaptic edges
        for i, j in self._edges:
            x1, y1, z1 = projected[i]
            x2, y2, z2 = projected[j]
            depth = (z1 + z2) * 0.5
            alpha = int(max(18, min(145, 58 + depth * 62 + self._level * 45)))
            ec = col if (i + j) % 3 == 0 else sec
            p.setPen(QPen(QColor(ec.red(), ec.green(), ec.blue(), alpha), 0.9))
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        # Depth-sorted glowing nodes
        order = sorted(range(len(projected)), key=lambda idx: projected[idx][2])
        for idx in order:
            px, py, pz = projected[idx]
            depth_norm = (pz + 1.0) * 0.5
            size = (1.6 if self.compact else 2.2) + depth_norm * (2.6 if not self.compact else 1.8) + self._level * 1.4
            alpha = int(65 + depth_norm * 190)
            nc = col if idx % 4 == 0 else sec
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(nc.red(), nc.green(), nc.blue(), alpha)))
            p.drawEllipse(QPointF(px, py), size, size)

        # 7. Crisp inner core text badge
        badge_r = base_r * 0.27
        core_bg = QRadialGradient(cx, cy, badge_r)
        core_bg.setColorAt(0.0, QColor(5, 10, 18, 220))
        core_bg.setColorAt(1.0, QColor(5, 10, 18, 40))
        p.setBrush(QBrush(core_bg))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), badge_r, badge_r)

        p.setPen(QColor(255, 250, 240, 245))
        font = QFont("Consolas", 8 if self.compact else 10, QFont.Weight.Bold)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.8)
        p.setFont(font)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.state.label)

        # 8. Tactical callout labels (full HUD only)
        if not self.compact:
            tf = QFont("Consolas", 8)
            p.setFont(tf)
            p.setPen(QColor(col.red(), col.green(), col.blue(), 175))
            p.drawText(10, 22, f"NEURAL MATRIX // {len(self._nodes)}N {len(self._edges)}E")
            p.setPen(QColor(sec.red(), sec.green(), sec.blue(), 175))
            p.drawText(10, h - 12, f"DRAG TO ORBIT · YAW {math.degrees(self._yaw) % 360:05.1f}°")
            if self.detail:
                df = QFont("Microsoft YaHei UI", 10)
                p.setFont(df)
                p.setPen(QColor(col.red(), col.green(), col.blue(), 225))
                p.drawText(0, int(cy + base_r + 18), w, 28, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, self.detail[:42])


# Seamless compatibility alias
ArcReactorWidget = HoloCoreWidget
