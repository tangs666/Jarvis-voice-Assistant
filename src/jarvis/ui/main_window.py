"""Frameless Hollywood Iron-Man Cockpit HUD window with holographic blueprint background."""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import QPoint, Qt, QTimer
from PyQt6.QtGui import QAction, QColor, QIcon, QKeyEvent, QMouseEvent, QPainter, QPen, QPixmap, QRadialGradient
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizeGrip,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from jarvis import __codename__, __version__
from jarvis.core.events import Event, EventType
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.core.state import JarvisState
from jarvis.os_control.hotkey import GlobalHotkeyManager
from jarvis.ui.bridge import QtEventBridge
from jarvis.ui.theme import THEMES, build_qss, get_theme
from jarvis.ui.widgets.boot_overlay import BootOverlayWidget
from jarvis.ui.widgets.browser_drawer import KeenableBrowserDrawer
from jarvis.ui.widgets.chat_stream import ChatStreamWidget
from jarvis.ui.widgets.floating_orb import FloatingOrbWidget
from jarvis.ui.widgets.helmet_overlay import HelmetOverlayWindow
from jarvis.ui.widgets.holo_core import HoloCoreWidget
from jarvis.ui.widgets.settings_dialog import SettingsDialog
from jarvis.ui.widgets.telemetry import TelemetryPanel


def _create_app_icon() -> QPixmap:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(245, 176, 65, 230))
    p.setPen(QColor(0, 229, 255))
    p.drawEllipse(6, 6, 52, 52)
    p.setBrush(QColor(5, 10, 18))
    p.drawEllipse(18, 18, 28, 28)
    p.setBrush(QColor(0, 229, 255))
    p.drawEllipse(26, 26, 12, 12)
    p.end()
    return pm


class _CommandInput(QLineEdit):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._history: list[str] = []
        self._idx = -1

    def record(self, text: str) -> None:
        if text and (not self._history or self._history[-1] != text):
            self._history.append(text)
        self._idx = len(self._history)

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event is not None:
            if event.key() == Qt.Key.Key_Up and self._history:
                self._idx = max(0, self._idx - 1)
                self.setText(self._history[self._idx])
                return
            if event.key() == Qt.Key.Key_Down and self._history:
                self._idx = min(len(self._history), self._idx + 1)
                self.setText(self._history[self._idx] if self._idx < len(self._history) else "")
                return
        super().keyPressEvent(event)


class _HoloCanvas(QWidget):
    """Paints the deep Stark radial nebula, blueprint grid, and corner brackets."""

    def __init__(self, theme_id: str = "stark_gold", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.theme = get_theme(theme_id)

    def set_theme(self, theme_id: str) -> None:
        self.theme = get_theme(theme_id)
        self.update()

    def paintEvent(self, event: object) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        p.fillRect(0, 0, w, h, QColor(self.theme.bg_base))

        # Radial nebula center glow behind the 3D HoloCore
        cx, cy = w * 0.40, h * 0.46
        g1 = QRadialGradient(cx, cy, max(w, h) * 0.55)
        sec = self.theme.core_secondary
        pri = self.theme.core_primary
        g1.setColorAt(0.0, QColor(sec.red(), sec.green(), sec.blue(), 34))
        g1.setColorAt(0.45, QColor(pri.red(), pri.green(), pri.blue(), 12))
        g1.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(0, 0, w, h, g1)

        # Ultra-subtle blueprint grid
        p.setPen(QPen(QColor(sec.red(), sec.green(), sec.blue(), 13), 1))
        for x in range(0, w, 44):
            p.drawLine(x, 0, x, h)
        for y in range(0, h, 44):
            p.drawLine(0, y, w, y)

        # Outer tactical frame + corner brackets
        p.setPen(QPen(QColor(pri.red(), pri.green(), pri.blue(), 85), 1))
        p.drawRect(0, 0, w - 1, h - 1)
        p.setPen(QPen(QColor(pri.red(), pri.green(), pri.blue(), 220), 2.5))
        L = 22
        p.drawLine(1, 1, L, 1)
        p.drawLine(1, 1, 1, L)
        p.drawLine(w - 2, 1, w - L - 1, 1)
        p.drawLine(w - 2, 1, w - 2, L)
        p.drawLine(1, h - 2, L, h - 2)
        p.drawLine(1, h - 2, 1, h - L - 1)
        p.drawLine(w - 2, h - 2, w - L - 1, h - 2)
        p.drawLine(w - 2, h - 2, w - 2, h - L - 1)


class JarvisHUDWindow(QMainWindow):
    """Frameless Stark Mark LXXXV Cockpit HUD with 3D HoloCore, circular gauges & voice-first dock."""

    def __init__(self, orchestrator: JarvisOrchestrator, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.orchestrator = orchestrator
        self.bridge = QtEventBridge(orchestrator.events, parent=self)
        self.bridge.event_received.connect(self._on_event)

        self._theme_id = orchestrator.config.ui.theme
        self._drag_pos: QPoint | None = None
        self._space_down = False
        self._ptt_active = False
        self._space_hold_timer = QTimer(self)
        self._space_hold_timer.setSingleShot(True)
        self._space_hold_timer.setInterval(500)
        self._space_hold_timer.timeout.connect(self._begin_space_ptt)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setWindowTitle(f"糖果 (Candy) · 贾维斯式 {__codename__} (v{__version__}) // STARK TACTICAL HUD")
        self.resize(1360, 820)
        self.setMinimumSize(1020, 650)

        self._build_ui()

        saved_orb_pos = None
        if orchestrator.config.ui.orb_position and len(orchestrator.config.ui.orb_position) == 2:
            saved_orb_pos = (
                int(orchestrator.config.ui.orb_position[0]),
                int(orchestrator.config.ui.orb_position[1]),
            )
        self._saved_vis: tuple[bool, bool, bool] | None = None
        self.orb = FloatingOrbWidget(
            always_on_top=orchestrator.config.ui.always_on_top_orb,
            theme_id=self._theme_id,
            coexist_mode=orchestrator.config.gui_agent.coexist_overlay_mode,
            known_conflict_overlays=list(orchestrator.config.gui_agent.known_conflict_overlays),
            saved_pos=saved_orb_pos,
        )
        self.orb.restore_hud_requested.connect(self.show_hud)
        self.orb.toggle_mic_requested.connect(self._toggle_mic)
        self.orb.interrupt_requested.connect(self._interrupt)

        self.helmet = HelmetOverlayWindow(theme_id=self._theme_id)
        self.helmet.exit_helmet_requested.connect(self.show_hud)
        self.helmet.toggle_mic_requested.connect(self._toggle_mic)
        self.helmet.vision_requested.connect(self._capture_vision)
        self.helmet.interrupt_requested.connect(self._interrupt)

        self.boot_overlay = BootOverlayWidget(parent=self.centralWidget())
        self.hotkey = GlobalHotkeyManager(orchestrator.config.ui.global_hotkey, parent=self)
        self.hotkey.triggered.connect(self._toggle_summon)
        self.hotkey.register()

        self._setup_tray()
        self._sync_initial_state()

    def _build_ui(self) -> None:
        self._canvas = _HoloCanvas(theme_id=self._theme_id)
        self.setCentralWidget(self._canvas)
        root = QVBoxLayout(self._canvas)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(0)

        # ---- Custom Frameless Stark Header Bar ----
        self.topbar = QFrame()
        self.topbar.setObjectName("HudTopBar")
        self.topbar.setFixedHeight(48)
        self.topbar.mousePressEvent = self._topbar_press  # type: ignore[method-assign]
        self.topbar.mouseMoveEvent = self._topbar_move  # type: ignore[method-assign]
        self.topbar.mouseReleaseEvent = self._topbar_release  # type: ignore[method-assign]

        tb = QHBoxLayout(self.topbar)
        tb.setContentsMargins(16, 0, 10, 0)
        tb.setSpacing(8)

        brand = QLabel(f"◈ 糖果 (Candy) · {__codename__}")
        brand.setObjectName("BrandTitle")
        tb.addWidget(brand)

        self.state_pill = QLabel("STANDBY")
        self.state_pill.setObjectName("StatusPill")
        tb.addWidget(self.state_pill)

        self.keenable_pill = QLabel("KEENABLE: ...")
        self.keenable_pill.setObjectName("StatusPillOk")
        tb.addWidget(self.keenable_pill)

        tb.addStretch(1)

        self.theme_combo = QComboBox()
        self.theme_combo.setFixedWidth(106)
        for tid, pal in THEMES.items():
            self.theme_combo.addItem(pal.name.split(" ", 1)[0], tid)
        t_idx = self.theme_combo.findData(self._theme_id)
        if t_idx >= 0:
            self.theme_combo.setCurrentIndex(t_idx)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_picked)
        tb.addWidget(self.theme_combo)

        self.drawer_btn = QPushButton("🌐 AI浏览器")
        self.drawer_btn.setCheckable(True)
        self.drawer_btn.setChecked(False)  # Hero-first: collapsed by default!
        self.drawer_btn.toggled.connect(self._toggle_drawer)
        tb.addWidget(self.drawer_btn)

        helmet_btn = QPushButton("头盔HUD")
        helmet_btn.clicked.connect(self.show_helmet)
        tb.addWidget(helmet_btn)

        orb_btn = QPushButton("悬浮球")
        orb_btn.clicked.connect(self.show_orb)
        tb.addWidget(orb_btn)

        settings_btn = QPushButton("设置")
        settings_btn.setObjectName("PrimaryBtn")
        settings_btn.clicked.connect(self._open_settings)
        tb.addWidget(settings_btn)

        # Frameless window controls
        for sym, slot, hover_css in [
            ("─", self.showMinimized, "rgba(255,255,255,0.12)"),
            ("□", self._toggle_max, "rgba(255,255,255,0.12)"),
            ("✕", self.close, "rgba(239,68,68,0.85)"),
        ]:
            wb = QPushButton(sym)
            wb.setFixedSize(30, 28)
            wb.setStyleSheet(
                f"QPushButton {{ border: none; background: transparent; color: #9ab0c7; font-size: 13px; padding: 0; }}"
                f"QPushButton:hover {{ background: {hover_css}; color: #ffffff; }}"
            )
            wb.clicked.connect(slot)
            tb.addWidget(wb)

        root.addWidget(self.topbar)

        # ---- Spacious Hero-First 3-Zone Tactical Body ----
        body = QHBoxLayout()
        body.setContentsMargins(12, 12, 12, 10)
        body.setSpacing(12)

        self.telemetry = TelemetryPanel(interval_ms=self.orchestrator.config.ui.telemetry_interval_ms)
        self.telemetry.persona_selected.connect(self.orchestrator.set_persona)
        self.telemetry.protocol_requested.connect(self._run_protocol)
        body.addWidget(self.telemetry)

        # Dramatic Center 3D HoloCore column
        center_frame = QFrame()
        center_frame.setObjectName("HudPanel")
        center_frame.setMinimumWidth(340)
        center_frame.setMaximumWidth(440)
        c_lay = QVBoxLayout(center_frame)
        c_lay.setContentsMargins(10, 12, 10, 12)
        c_hdr = QLabel("3D NEURAL MATRIX  //  HOLO CORE")
        c_hdr.setObjectName("SectionTitle")
        c_hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        c_hdr.setStyleSheet("background: transparent;")
        c_lay.addWidget(c_hdr)

        self.reactor = HoloCoreWidget(compact=False, theme_id=self._theme_id)
        c_lay.addWidget(self.reactor, 1)

        self.voice_status_pill = QLabel("🎙️ 就绪 · 点击下方「开始实时语音」或直接打字")
        self.voice_status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.voice_status_pill.setWordWrap(True)
        self.voice_status_pill.setStyleSheet(
            "color: #a5d8ff; background: rgba(0, 229, 255, 0.08); "
            "border: 1px solid rgba(0, 229, 255, 0.25); border-radius: 12px; padding: 6px 10px; font-size: 11px;"
        )
        c_lay.addWidget(self.voice_status_pill)
        body.addWidget(center_frame)

        self.chat = ChatStreamWidget()
        self.chat.file_dropped.connect(self._on_file_dropped)
        self.chat.action_decided.connect(self.orchestrator.guard.resolve)
        body.addWidget(self.chat, 1)

        self.drawer = KeenableBrowserDrawer(self.orchestrator)
        self.drawer.setVisible(False)
        body.addWidget(self.drawer)
        root.addLayout(body, 1)

        # ---- Voice-First Bottom Command Dock ----
        dock = QFrame()
        dock.setObjectName("DockBar")
        dock.setFixedHeight(66)
        d_lay = QHBoxLayout(dock)
        d_lay.setContentsMargins(14, 10, 10, 10)
        d_lay.setSpacing(8)

        self.mic_btn = QPushButton("🎤 开始实时语音")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setMinimumWidth(124)
        self.mic_btn.setFixedHeight(38)
        self.mic_btn.clicked.connect(self._toggle_mic)
        d_lay.addWidget(self.mic_btn)

        self.tts_mute_btn = QPushButton("🔊 播报")
        self.tts_mute_btn.setCheckable(True)
        self.tts_mute_btn.setFixedHeight(38)
        self.tts_mute_btn.setToolTip("开启/关闭语音播报")
        self.tts_mute_btn.clicked.connect(self._toggle_tts_mute)
        d_lay.addWidget(self.tts_mute_btn)

        self.mic_meter = QProgressBar()
        self.mic_meter.setRange(0, 100)
        self.mic_meter.setValue(0)
        self.mic_meter.setTextVisible(False)
        self.mic_meter.setFixedSize(46, 8)
        d_lay.addWidget(self.mic_meter)

        vis_btn = QPushButton("👁 识屏")
        vis_btn.setFixedHeight(36)
        vis_btn.clicked.connect(self._capture_vision)
        d_lay.addWidget(vis_btn)

        file_btn = QPushButton("📎 文档")
        file_btn.setFixedHeight(36)
        file_btn.clicked.connect(self._pick_document)
        d_lay.addWidget(file_btn)

        self.interrupt_btn = QPushButton("⏹ 打断")
        self.interrupt_btn.setObjectName("DangerBtn")
        self.interrupt_btn.setFixedHeight(36)
        self.interrupt_btn.clicked.connect(self._interrupt)
        d_lay.addWidget(self.interrupt_btn)

        self.input_box = _CommandInput()
        self.input_box.setFixedHeight(38)
        self.input_box.setPlaceholderText("直接说话或输入指令、拖入文件、粘贴 URL，或 /briefing /dossier /search /help ...")
        self.input_box.returnPressed.connect(self._send_input)
        d_lay.addWidget(self.input_box, 1)

        dossier_btn = QPushButton("📑 情报档案")
        dossier_btn.setFixedHeight(36)
        dossier_btn.clicked.connect(self._quick_dossier)
        d_lay.addWidget(dossier_btn)

        send_btn = QPushButton("发送")
        send_btn.setObjectName("PrimaryBtn")
        send_btn.setFixedHeight(38)
        send_btn.setMinimumWidth(68)
        send_btn.clicked.connect(self._send_input)
        d_lay.addWidget(send_btn)

        grip = QSizeGrip(self)
        grip.setFixedSize(16, 16)
        d_lay.addWidget(grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        root.addWidget(dock)

    # ---- Frameless Dragging & Resize ----
    def _topbar_press(self, event: QMouseEvent | None) -> None:
        if event and event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def _topbar_move(self, event: QMouseEvent | None) -> None:
        if event and self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton and not self.isMaximized():
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def _topbar_release(self, event: QMouseEvent | None) -> None:
        self._drag_pos = None

    def _toggle_max(self) -> None:
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def _setup_tray(self) -> None:
        self._tray = QSystemTrayIcon(QIcon(_create_app_icon()), self)
        menu = QMenu()
        for label, slot in [
            ("主控制台", self.show_hud),
            ("头盔HUD模式", self.show_helmet),
            ("3D 迷你悬浮球", self.show_orb),
            ("系统设置", self._open_settings),
        ]:
            act = QAction(label, self)
            act.triggered.connect(slot)
            menu.addAction(act)
        menu.addSeparator()
        aq = QAction("退出", self)
        aq.triggered.connect(self.close)
        menu.addAction(aq)
        self._tray.setContextMenu(menu)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray.show()

    def _sync_initial_state(self) -> None:
        self.telemetry.set_persona(self.orchestrator.config.persona)
        self.telemetry.update_llm_info(self.orchestrator.llm.provider_name, self.orchestrator.llm.model_name)
        stats = self.orchestrator.keenable.stats
        self.telemetry.update_keenable_stats(stats)
        self.keenable_pill.setText(f"KEENABLE: {stats['mode']}")
        self._sync_tts_mute_ui(self.orchestrator.tts_muted)
        self.chat.add_system_notice(
            f"◈ **J.A.R.V.I.S. {__codename__}** 全息驾驶舱已上线 — "
            "点击左下角 **「开始实时语音」** 即可开口对话，或直接输入问题、拖入 PDF/Word/图片。"
            "输入 `/help` 查看全部指令，点击右上角 **「🌐 AI浏览器」** 展开情报工作台。"
        )

    def play_boot_sequence(self) -> None:
        app = QApplication.instance()
        if app and app.platformName().lower() == "offscreen":
            return
        if self.orchestrator.config.ui.boot_animation:
            self.orchestrator.sfx.play("boot_chime")
            self.boot_overlay.start()

    def resizeEvent(self, event: object) -> None:
        super().resizeEvent(event)  # type: ignore[arg-type]
        if hasattr(self, "boot_overlay") and self.boot_overlay.isVisible() and self.centralWidget():
            self.boot_overlay.setGeometry(self.centralWidget().rect())

    def _on_theme_picked(self) -> None:
        tid = self.theme_combo.currentData()
        if tid:
            self.apply_theme(str(tid))

    def apply_theme(self, theme_id: str) -> None:
        self._theme_id = theme_id
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_qss(theme_id))
        self._canvas.set_theme(theme_id)
        self.reactor.set_theme(theme_id)
        self.orb.set_theme(theme_id)
        self.helmet.set_theme(theme_id)
        self.theme_combo.blockSignals(True)
        idx = self.theme_combo.findData(theme_id)
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)
        self.theme_combo.blockSignals(False)

    def _toggle_drawer(self, checked: bool) -> None:
        self.drawer.setVisible(checked)

    def _toggle_summon(self) -> None:
        self.show_orb() if self.isVisible() else self.show_hud()

    def show_orb(self) -> None:
        self.helmet.hide()
        self.hide()
        self.orb.show()
        self.orb.raise_()

    def show_helmet(self) -> None:
        self.orb.hide()
        self.hide()
        app = QApplication.instance()
        if app and app.platformName().lower() != "offscreen":
            self.helmet.showFullScreen()
        else:
            self.helmet.show()
        self.helmet.raise_()

    def show_hud(self) -> None:
        self.orb.hide()
        self.helmet.hide()
        self.show()
        self.raise_()
        self.activateWindow()

    def _send_input(self) -> None:
        text = self.input_box.text().strip()
        if not text:
            return
        self.input_box.record(text)
        self.input_box.clear()
        self.orchestrator.submit_user_input(text, speak_reply=True)

    def _quick_dossier(self) -> None:
        text = self.input_box.text().strip()
        if not text:
            self.input_box.setText("/dossier ")
            self.input_box.setFocus()
            return
        self.input_box.record(text)
        self.input_box.clear()
        self.orchestrator.submit_user_input(text if text.startswith("/") else f"/dossier {text}", speak_reply=True)

    def _run_protocol(self, cmd: str) -> None:
        if cmd == "focus":
            self.show_orb()
            return
        self.orchestrator.submit_user_input(cmd, speak_reply=True)

    def _capture_vision(self) -> None:
        try:
            self.orchestrator.trigger_screen_vision(mode="fullscreen")
        except Exception as exc:
            self.chat.add_system_notice(f"⚠️ 截屏失败: {exc}")

    def _pick_document(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择本地文档或图片",
            "",
            "All Supported (*.pdf *.docx *.txt *.md *.py *.js *.ts *.json *.csv *.png *.jpg *.jpeg);;All Files (*.*)",
        )
        if path:
            self._on_file_dropped(path)

    def _on_file_dropped(self, path: str) -> None:
        try:
            fn = self.orchestrator.attach_document(path)
            self.chat.add_system_notice(f"📎 已挂载文件：**{fn}** — 直接提问即可结合文件内容分析。")
        except Exception as exc:
            self.chat.add_system_notice(f"⚠️ 文件挂载失败: {exc}")

    def _toggle_mic(self) -> None:
        want = not self.orchestrator.recorder.is_listening
        ok = self.orchestrator.set_listening(want)
        active = want and ok
        self.mic_btn.setChecked(active)
        self.mic_btn.setObjectName("MicBtnActive" if active else "")
        self.mic_btn.style().unpolish(self.mic_btn)
        self.mic_btn.style().polish(self.mic_btn)
        self.mic_btn.setText("🟢 实时对话中" if active else "🎤 开始实时语音")
        self.voice_status_pill.setText("🎙️ 正在监听，请直接说话（可随时打断）" if active else "🎙️ 语音已暂停 · 点击下方按钮恢复实时对话")

    def _toggle_tts_mute(self) -> None:
        muted = self.orchestrator.set_tts_muted(not self.orchestrator.tts_muted)
        self._sync_tts_mute_ui(muted)

    def _sync_tts_mute_ui(self, muted: bool) -> None:
        self.tts_mute_btn.blockSignals(True)
        self.tts_mute_btn.setChecked(muted)
        self.tts_mute_btn.setText("🔇 静音" if muted else "🔊 播报")
        self.tts_mute_btn.blockSignals(False)

    def _interrupt(self) -> None:
        self.orchestrator.interrupt("user")

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.orchestrator, parent=self)
        if dlg.exec():
            self.telemetry.update_llm_info(self.orchestrator.llm.provider_name, self.orchestrator.llm.model_name)
            self.telemetry.set_persona(self.orchestrator.config.persona)
            self.apply_theme(self.orchestrator.config.ui.theme)

    def _on_event(self, event: Event) -> None:
        p: dict[str, Any] = event.payload
        et = event.type

        if et == EventType.STATE_CHANGED:
            try:
                st = JarvisState(str(p.get("state", "IDLE")))
            except ValueError:
                st = JarvisState.IDLE
            detail = str(p.get("detail", ""))
            self.reactor.set_state(st, detail)
            self.orb.set_state(st, detail)
            self.helmet.set_state(st, detail)
            self.state_pill.setText(st.label)

        elif et == EventType.PARTIAL_TRANSCRIPT:
            txt = str(p.get("text", ""))
            if txt:
                self.voice_status_pill.setText(txt)

        elif et == EventType.PARTIAL_SPEECH:
            self.chat.set_partial_line(str(p.get("text", "")))

        elif et == EventType.AUDIO_LEVEL:
            level = float(p.get("level", 0.0))
            spec = p.get("spectrum")
            sl = spec if isinstance(spec, list) else None
            self.reactor.set_audio_metrics(level, sl)
            self.orb.set_audio_metrics(level, sl)
            self.helmet.set_audio_metrics(level, sl)
            self.mic_meter.setValue(int(min(100, level * 100)))

        elif et == EventType.USER_MESSAGE:
            self.chat.clear_partial_line()
            self.chat.add_user_message(str(p.get("text", "")))

        elif et == EventType.ASSISTANT_TOKEN:
            delta = str(p.get("delta", ""))
            self.chat.append_assistant_token(delta, turn_id=event.turn_id)
            self.helmet.set_caption(delta)

        elif et == EventType.ASSISTANT_DONE:
            self.chat.finish_assistant_message(
                str(p.get("text", "")),
                latency_ms=float(p.get("latency_ms", 0.0)),
                cancelled=bool(p.get("cancelled", False)),
            )

        elif et == EventType.RESEARCH_SOURCES:
            self.chat.add_research_card(p)

        elif et == EventType.ACTION_CONFIRM_REQUEST:
            self.chat.add_action_confirm_card(p)

        elif et == EventType.SCREEN_CAPTURED:
            win_title = (p.get("window") or {}).get("title", "")
            self.chat.add_screen_preview(str(p.get("path", "")), win_title)

        elif et == EventType.MONITOR_ALERT:
            self.chat.add_system_notice(f"🛰 **哨兵预警 [{p.get('importance', 'NOTABLE').upper()}]**：{p.get('title')}\n{p.get('url')}")

        elif et == EventType.MEMORY_UPDATED:
            self.drawer.refresh_memory()

        elif et == EventType.LLM_ROUTE_CHANGED:
            route = str(p.get("route", ""))
            if "/" in route:
                prov, mdl = route.split("/", 1)
                self.telemetry.update_llm_info(prov, mdl)

        elif et == EventType.THEME_CHANGED:
            self.apply_theme(str(p.get("theme", "stark_gold")))

        elif et == EventType.TTS_STATE_CHANGED:
            self._sync_tts_mute_ui(bool(p.get("muted", False)))

        elif et == EventType.KEENABLE_USAGE:
            self.telemetry.update_keenable_stats(p)
            bal = p.get("balance_usd")
            self.keenable_pill.setText(f"KEENABLE: ${bal:.2f}" if bal is not None else f"KEENABLE: {p.get('mode', 'Public')}")

        elif et == EventType.PERSONA_CHANGED:
            self.telemetry.set_persona(str(p.get("id", "jarvis")))

        elif et == EventType.SYSTEM_LOG:
            self.telemetry.append_log(str(p.get("message", "")), str(p.get("level", "INFO")))

        elif et == EventType.ERROR:
            self.chat.add_system_notice(f"⚠️ {p.get('message', '')}")

        elif et == EventType.REMINDER_TRIGGERED:
            self.chat.add_system_notice(f"⏰ 提醒时间到：{p.get('message', '')}")

        elif et == EventType.GUI_SELF_WINDOW_MODE:
            self._apply_self_window_mode(p)

    def _apply_self_window_mode(self, payload: dict[str, Any]) -> None:
        mode = str(payload.get("mode", ""))
        if mode == "hidden":
            if self._saved_vis is None:
                self._saved_vis = (self.isVisible(), self.orb.isVisible(), self.helmet.isVisible())
            self.hide()
            self.orb.hide()
            self.helmet.hide()
        elif mode == "collapsed_orb":
            if self._saved_vis is None:
                self._saved_vis = (self.isVisible(), self.orb.isVisible(), self.helmet.isVisible())
            self.hide()
            self.helmet.hide()
            self.orb.show()
            pos = payload.get("suggested_pos")
            if isinstance(pos, (list, tuple)) and len(pos) == 2:
                self.orb.move(int(pos[0]), int(pos[1]))
        elif mode == "restore" and self._saved_vis is not None:
            hud_vis, orb_vis, helmet_vis = self._saved_vis
            self._saved_vis = None
            if hud_vis:
                self.show()
            else:
                self.hide()
            if orb_vis:
                self.orb.show()
            else:
                self.orb.hide()
            if helmet_vis:
                self.helmet.show()
            else:
                self.helmet.hide()

    def _begin_space_ptt(self) -> None:
        if not self._space_down or self._ptt_active:
            return
        if not self.isActiveWindow() or self.input_box.hasFocus():
            self._space_down = False
            return
        res = self.orchestrator.start_ptt()
        if res.get("ok"):
            self._ptt_active = True
            self.voice_status_pill.setText("🎙️ 按住空格说话中…（松开立即发送）")

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event and event.key() == Qt.Key.Key_Space and not self.input_box.hasFocus():
            if not self.isActiveWindow():
                super().keyPressEvent(event)
                return
            if not event.isAutoRepeat() and not self._space_down:
                self._space_down = True
                self._ptt_active = False
                self._space_hold_timer.start()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent | None) -> None:
        if event and event.key() == Qt.Key.Key_Space and self._space_down:
            if not event.isAutoRepeat():
                self._space_hold_timer.stop()
                self._space_down = False
                if self._ptt_active:
                    self._ptt_active = False
                    self.orchestrator.stop_ptt(submit=True)
                    self.voice_status_pill.setText("⚡ 正在识别并发送...")
            event.accept()
            return
        super().keyReleaseEvent(event)

    def closeEvent(self, event: object) -> None:
        self.hotkey.unregister()
        self.boot_overlay.stop()
        self.telemetry.stop()
        self.reactor.stop_animation()
        self.orb.reactor.stop_animation()
        self.helmet.core.stop_animation()
        self.orb.close()
        self.helmet.close()
        self.bridge.close()
        if hasattr(self, "_tray"):
            self._tray.hide()
        self.orchestrator.stop()
        super().closeEvent(event)  # type: ignore[arg-type]
