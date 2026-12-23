"""Stark cockpit telemetry panel with glowing circular Arc Gauges (CPU/RAM/GPU), Keenable & Protocols."""

from __future__ import annotations

import datetime
from typing import Any

import psutil
from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from jarvis.memory.personas import list_personas
from jarvis.os_control.windows import get_gpu_stats
from jarvis.ui.theme import ACCENT_CYAN, ACCENT_EMERALD, ACCENT_GOLD, TEXT_SECONDARY
from jarvis.vision.screen import get_active_window_context


class ArcGaugeWidget(QWidget):
    """Custom QPainter 270-degree glowing circular telemetry ring gauge."""

    def __init__(self, label: str, accent: str = "#00e5ff", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._label = label
        self._accent = QColor(accent)
        self._value = 0.0
        self._sub = ""
        self.setFixedSize(74, 84)

    def set_value(self, percent: float, sub: str = "") -> None:
        self._value = max(0.0, min(100.0, float(percent)))
        self._sub = sub
        self.update()

    def paintEvent(self, event: object) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        size = min(self.width(), 64)
        rect = QRectF((self.width() - size) / 2.0, 4, size, size).adjusted(6, 6, -6, -6)

        # Dark track arc
        track = QPen(QColor(255, 255, 255, 28), 5.0)
        track.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(track)
        p.drawArc(rect, 225 * 16, -270 * 16)

        # Active glowing arc
        span = int(-270 * (self._value / 100.0) * 16)
        glow_col = QColor(self._accent)
        glow_col.setAlpha(65)
        glow_pen = QPen(glow_col, 9.0)
        glow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(glow_pen)
        p.drawArc(rect, 225 * 16, span)

        active_pen = QPen(self._accent, 4.5)
        active_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(active_pen)
        p.drawArc(rect, 225 * 16, span)

        # Center percentage
        p.setPen(QColor(240, 248, 255, 245))
        p.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{self._value:.0f}%")

        # Bottom label
        p.setPen(self._accent)
        p.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
        lbl = f"{self._label} {self._sub}".strip()
        p.drawText(0, int(size + 2), self.width(), 16, Qt.AlignmentFlag.AlignCenter, lbl)


class TelemetryPanel(QFrame):
    """Slim glassmorphic left HUD rail with circular Arc Gauges, Keenable live card & Protocols."""

    persona_selected = pyqtSignal(str)
    protocol_requested = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None, *, interval_ms: int = 1200) -> None:
        super().__init__(parent)
        self.setObjectName("HudPanel")
        self.setFixedWidth(252)
        self._max_logs = 250
        self._gpu_tick = 0
        self._build_ui()

        self._last_net = psutil.net_io_counters()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh_metrics)
        self._timer.start(interval_ms)
        self._refresh_metrics()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        hdr = QLabel("STARK TELEMETRY")
        hdr.setObjectName("SectionTitle")
        hdr.setStyleSheet("background: transparent;")
        layout.addWidget(hdr)

        # 3 circular arc gauges row
        g_row = QHBoxLayout()
        g_row.setSpacing(4)
        self.cpu_gauge = ArcGaugeWidget("CPU", "#00e5ff")
        self.ram_gauge = ArcGaugeWidget("RAM", "#f5b041")
        self.gpu_gauge = ArcGaugeWidget("GPU", "#00ff9d")
        g_row.addWidget(self.cpu_gauge)
        g_row.addWidget(self.ram_gauge)
        g_row.addWidget(self.gpu_gauge)
        layout.addLayout(g_row)

        self.net_label = QLabel("NET  ↓ 0 KB/s   ↑ 0 KB/s")
        self.net_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.net_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-family: 'Consolas', monospace; font-size: 10px; background: transparent;")
        layout.addWidget(self.net_label)

        self.win_label = QLabel("WIN: --")
        self.win_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10px; background: transparent;")
        layout.addWidget(self.win_label)

        # Keenable Status Card
        k_card = QFrame()
        k_card.setObjectName("HudSubCard")
        k_lay = QVBoxLayout(k_card)
        k_lay.setContentsMargins(10, 8, 10, 8)
        k_lay.setSpacing(3)

        k_hdr = QLabel("KEENABLE AI BROWSER")
        k_hdr.setObjectName("SectionTitle")
        k_hdr.setStyleSheet("background: transparent;")
        k_lay.addWidget(k_hdr)

        self.keenable_mode_label = QLabel("模式: 初始化...")
        self.keenable_mode_label.setStyleSheet(f"color: {ACCENT_EMERALD}; font-size: 11px; font-weight: bold; background: transparent;")
        k_lay.addWidget(self.keenable_mode_label)

        self.keenable_balance_label = QLabel("可用余额: --")
        self.keenable_balance_label.setStyleSheet(f"color: {ACCENT_GOLD}; font-family: 'Consolas', monospace; font-size: 12px; font-weight: bold; background: transparent;")
        k_lay.addWidget(self.keenable_balance_label)

        self.keenable_stats_label = QLabel("请求: 0  |  延迟: -- ms")
        self.keenable_stats_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-family: 'Consolas', monospace; font-size: 10px; background: transparent;")
        k_lay.addWidget(self.keenable_stats_label)
        layout.addWidget(k_card)

        # Quick Stark Protocols
        pr_hdr = QLabel("STARK PROTOCOLS")
        pr_hdr.setObjectName("SectionTitle")
        pr_hdr.setStyleSheet("background: transparent;")
        layout.addWidget(pr_hdr)

        grid = QGridLayout()
        grid.setSpacing(5)
        for idx, (label, cmd) in enumerate([
            ("☀ 早间简报", "/briefing"),
            ("👁 屏幕视觉", "/vision"),
            ("⚡ 系统体检", "/gpu"),
            ("🎯 深度聚焦", "focus"),
        ]):
            btn = QPushButton(label)
            btn.setStyleSheet("font-size: 11px; padding: 5px 4px;")
            btn.clicked.connect(lambda _c=False, c=cmd: self.protocol_requested.emit(c))
            grid.addWidget(btn, idx // 2, idx % 2)
        layout.addLayout(grid)

        # Persona & LLM Route
        self.persona_combo = QComboBox()
        for p in list_personas():
            self.persona_combo.addItem(f"{p.name} · {p.badge}", p.id)
        self.persona_combo.currentIndexChanged.connect(self._on_persona_changed)
        layout.addWidget(self.persona_combo)

        self.llm_label = QLabel("ROUTE: 探测中...")
        self.llm_label.setStyleSheet(f"color: {ACCENT_CYAN}; font-family: 'Consolas', monospace; font-size: 10px; background: transparent;")
        layout.addWidget(self.llm_label)

        # Event Console
        log_hdr = QLabel("TACTICAL LOG")
        log_hdr.setObjectName("SectionTitle")
        log_hdr.setStyleSheet("background: transparent;")
        layout.addWidget(log_hdr)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(self._max_logs)
        self.log_view.setFont(QFont("Consolas", 8))
        self.log_view.setStyleSheet(
            "background-color: rgba(4, 9, 17, 0.80); border: 1px solid rgba(245,176,65,0.18); color: #7dd3fc; font-size: 10px;"
        )
        layout.addWidget(self.log_view, 1)

    def _on_persona_changed(self) -> None:
        pid = self.persona_combo.currentData()
        if pid:
            self.persona_selected.emit(str(pid))

    def set_persona(self, persona_id: str) -> None:
        self.persona_combo.blockSignals(True)
        for i in range(self.persona_combo.count()):
            if self.persona_combo.itemData(i) == persona_id:
                self.persona_combo.setCurrentIndex(i)
                break
        self.persona_combo.blockSignals(False)

    def update_llm_info(self, provider: str, model: str) -> None:
        self.llm_label.setText(f"ROUTE: {provider}/{model}")

    def update_keenable_stats(self, stats: dict[str, Any]) -> None:
        mode = stats.get("mode", "Public Keyless")
        org = stats.get("org_name")
        auth = bool(stats.get("authenticated", False))
        self.keenable_mode_label.setText(f"{'🟢' if auth else '🔵'} {org or mode}")
        bal = stats.get("balance_usd")
        rem = stats.get("credits_remaining")
        if bal is not None:
            self.keenable_balance_label.setText(f"余额: ${bal:,.2f} USD")
        elif rem is not None:
            self.keenable_balance_label.setText(f"剩余: {rem:,.0f} cr")
        else:
            self.keenable_balance_label.setText("Public 免费层" if not auth else "额度读取中...")
        self.keenable_stats_label.setText(f"请求: {stats.get('total_requests', 0)}  |  延迟: {stats.get('last_latency_ms', 0.0):.0f} ms")

    def append_log(self, message: str, level: str = "INFO") -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        tag = {"ERROR": "ERR", "WARN": "WRN", "INFO": "INF"}.get(level.upper(), "INF")
        self.log_view.appendPlainText(f"[{ts} {tag}] {message}")

    def _refresh_metrics(self) -> None:
        try:
            cpu = psutil.cpu_percent(interval=None)
            mem = psutil.virtual_memory()
            self.cpu_gauge.set_value(cpu)
            self.ram_gauge.set_value(mem.percent, f"{mem.used / (1024**3):.0f}G")

            cur_net = psutil.net_io_counters()
            if self._last_net is not None:
                dt = max(0.5, self._timer.interval() / 1000.0)
                dk = max(0.0, (cur_net.bytes_recv - self._last_net.bytes_recv) / 1024.0 / dt)
                uk = max(0.0, (cur_net.bytes_sent - self._last_net.bytes_sent) / 1024.0 / dt)
                self.net_label.setText(f"NET  ↓ {dk:.0f} KB/s   ↑ {uk:.0f} KB/s")
            self._last_net = cur_net

            self._gpu_tick += 1
            if self._gpu_tick % 4 == 1:
                gpu = get_gpu_stats()
                if gpu:
                    self.gpu_gauge.set_value(gpu.utilization_percent, f"{gpu.temperature_c:.0f}°")
                else:
                    self.gpu_gauge.set_value(0, "N/A")
                win = get_active_window_context()
                self.win_label.setText(f"WIN: {win.process_name or '--'} {win.title[:22]}")
        except Exception:
            pass

    def stop(self) -> None:
        self._timer.stop()
