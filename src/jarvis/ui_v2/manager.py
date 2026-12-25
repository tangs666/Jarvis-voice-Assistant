"""JarvisV2UIManager: coordinates the 3 decoupled PySide6 windows & EventBus JSON translation."""

from __future__ import annotations

import sys
import time
from typing import Any

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal
from PySide6.QtWebEngineCore import QWebEngineProfile
from PySide6.QtWidgets import QApplication

from jarvis.audio.vad import AudioFrameMetrics
from jarvis.config import AppConfig
from jarvis.core.events import Event, EventBus, EventType
from jarvis.ui_v2.bridge import (
    build_action_point_payload,
    build_confirm_request_payload,
    build_plan_update_payload,
    build_speak_payload,
    build_state_change_payload,
    build_volume_payload,
    create_qt_bridge_class,
    map_jarvis_state_to_ui,
)
from jarvis.ui_v2.console_window import ConsoleWindow
from jarvis.ui_v2.dashboard_window import DashboardWindow
from jarvis.ui_v2.mic_probe import LiveMicProbe
from jarvis.ui_v2.orb_window import OrbWindow
from jarvis.ui_v2.overlay_window import ConfirmCardWindow, OverlayWindow


class _QtBusRelay(QObject):
    """Thread-safe signal relay from EventBus background threads to the Qt UI thread."""

    busEvent = Signal(object)
    collapseToOrb = Signal()


class JarvisV2UIManager:
    """Strictly decoupled PySide6 3-layer UI manager sharing ONE QWebEngineProfile."""

    def __init__(
        self,
        config: AppConfig,
        events: EventBus,
        *,
        orchestrator: Any = None,
        show_on_init: bool = True,
        dashboard_url: str = "",
        show_dashboard_on_init: bool = False,
    ) -> None:
        self.config = config
        self.events = events
        self.orchestrator = orchestrator
        self._dashboard_url = str(dashboard_url or "")

        # ONE shared WebEngineProfile for OrbWindow, ConsoleWindow, and DashboardWindow (minimizes memory!)
        self.profile = QWebEngineProfile("jarvis_v2_shared", QApplication.instance())
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)

        bridge_cls = create_qt_bridge_class()
        self.bridge = bridge_cls(
            on_send_command=self._on_send_command,
            on_toggle_listen=self._on_toggle_listen,
            on_pause_task=self._on_pause_task,
            on_resolve_confirm=self._on_resolve_confirm,
            on_toggle_console=self.toggle_console,
            on_toggle_dashboard=self.toggle_dashboard,
            on_save_orb_position=self._on_save_orb_position,
            on_set_low_spec=self._on_set_low_spec,
            on_set_mic_test=self.set_mic_test_mode,
        )

        saved_pos = None
        if config.ui.orb_position and len(config.ui.orb_position) == 2:
            saved_pos = (int(config.ui.orb_position[0]), int(config.ui.orb_position[1]))

        self.orb = OrbWindow(
            profile=self.profile,
            bridge=self.bridge,
            coexist_mode=config.gui_agent.coexist_overlay_mode,
            known_conflict_overlays=list(config.gui_agent.known_conflict_overlays),
            saved_pos=saved_pos,
            on_single_click=self._on_toggle_listen,
            on_double_click=self.toggle_console,
            on_long_press=self._on_pause_task,
            on_position_changed=self._on_save_orb_position,
            on_open_dashboard=self.toggle_dashboard,
            on_quit=self.quit_app,
        )
        self.console = ConsoleWindow(profile=self.profile, bridge=self.bridge)
        self.overlay = OverlayWindow()
        self.confirm_card = ConfirmCardWindow(on_choice=self._on_resolve_confirm)
        self.dashboard: DashboardWindow | None = None
        if self._dashboard_url:
            self.dashboard = DashboardWindow(
                self._dashboard_url,
                profile=self.profile,
                on_shown=self._on_dashboard_shown,
                on_hidden=self._on_dashboard_hidden,
            )

        self._saved_vis: tuple[bool, bool, bool, bool] | None = None
        self._last_volume_emit_ts = 0.0
        self._last_volume_source = ""
        self._mic_probe = LiveMicProbe(
            self._on_mic_probe_level,
            sample_rate=config.audio.sample_rate,
            block_ms=40,
        )
        self._relay = _QtBusRelay()
        self._relay.busEvent.connect(self._handle_bus_event, Qt.ConnectionType.QueuedConnection)
        self._relay.collapseToOrb.connect(self.collapse_to_orb, Qt.ConnectionType.QueuedConnection)
        self._unsub = self.events.subscribe(None, self._relay.busEvent.emit)

        if show_on_init:
            self.overlay.show()
            if show_dashboard_on_init and self.dashboard is not None:
                self.orb.hide()
                self.console.hide()
                self.dashboard.show_and_focus()
            else:
                self.orb.show()

    def _on_dashboard_shown(self) -> None:
        """Mutual exclusion: never let the floating orb or console block the big dashboard."""
        self.console.hide()
        self.orb.hide()

    def _on_dashboard_hidden(self) -> None:
        """Restore the floating orb immediately when the big dashboard is closed or minimized."""
        self.orb.show()
        self.orb.yield_zorder()
        print(
            "[Jarvis UI v2] 主面板已收起到悬浮球。双击悬浮球点「主面板 / 设置」或右键悬浮球可随时重新打开。",
            flush=True,
        )

    def collapse_to_orb(self) -> None:
        if self.dashboard is not None and self.dashboard.isVisible():
            self.dashboard.hide()
        self._on_dashboard_hidden()

    def toggle_dashboard(self) -> None:
        if self.dashboard is None:
            return
        if self.dashboard.isVisible():
            self.collapse_to_orb()
        else:
            self._on_dashboard_shown()
            self.dashboard.show_and_focus()

    def quit_app(self) -> None:
        if self.dashboard is not None:
            self.dashboard.allow_real_close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def dispatch_state(self, state_name: str, *, detail: str = "") -> str:
        ui_state = map_jarvis_state_to_ui(state_name)
        self.bridge.emit_json("state_change", build_state_change_payload(ui_state, detail=detail))
        return ui_state

    def toggle_console(self) -> None:
        if self.console.isVisible():
            self.console.hide()
        else:
            self.console.position_beside_orb(self.orb.pos(), self.orb.width())
            self.console.show()
            try:
                from jarvis.gui_agent.overlay_coexist import apply_non_competing_zorder, scan_topmost_overlays

                found = scan_topmost_overlays(list(self.config.gui_agent.known_conflict_overlays) or None)
                conflict_hwnds = [o.hwnd for o in found if o.is_known_conflict and o.is_topmost]
                apply_non_competing_zorder(
                    int(self.console.winId()),
                    conflict_hwnds=conflict_hwnds,
                    coexist_mode=self.config.gui_agent.coexist_overlay_mode,
                )
            except Exception:
                pass

    def _on_send_command(self, text: str) -> None:
        if self.orchestrator is not None:
            try:
                self.orchestrator.submit_user_input(text, speak_reply=True)
            except Exception as exc:
                self.events.log(f"发送指令失败：{exc}", "WARN")

    def _on_toggle_listen(self) -> None:
        if self.orchestrator is not None:
            try:
                sm_state = getattr(getattr(self.orchestrator, "state_machine", None), "state", None)
                st_val = str(getattr(sm_state, "value", "") or "").upper()
                is_playing = bool(getattr(getattr(self.orchestrator, "player", None), "is_playing", False))
                is_busy = is_playing or st_val in ("SPEAKING", "THINKING", "RESEARCHING", "EXECUTING")
                if is_busy:
                    # Single-clicking the orb while Jarvis talks/thinks MUST cut off immediately!
                    self.orchestrator.interrupt("orb_click")
                    self.orchestrator.set_listening(True)
                    return
                self.orchestrator.set_listening(not self.orchestrator.recorder.is_listening)
            except Exception as exc:
                self.events.log(f"切换倾听失败：{exc}", "WARN")

    def _on_pause_task(self) -> None:
        was_gui_running = False
        if self.orchestrator is not None:
            try:
                was_gui_running = bool(getattr(getattr(self.orchestrator, "gui_agent", None), "is_running", False))
                self.orchestrator.interrupt("user_pause")
            except Exception as exc:
                self.events.log(f"中断失败：{exc}", "WARN")
        self.dispatch_state("confirm" if was_gui_running else "idle", detail="已暂停" if was_gui_running else "已打断")

    def _on_resolve_confirm(self, choice: str) -> None:
        if self.orchestrator is not None:
            try:
                self.orchestrator.submit_user_input(choice, speak_reply=True)
            except Exception as exc:
                self.events.log(f"提交确认失败：{exc}", "WARN")

    def _on_save_orb_position(self, x: int, y: int) -> None:
        self.config.ui.orb_position = [int(x), int(y)]

    def _on_set_low_spec(self, enabled: bool) -> None:
        flag = "true" if enabled else "false"
        try:
            self.console.web_view.page().runJavaScript(f"document.documentElement.classList.toggle('low-spec', {flag});")
            self.orb.web_view.page().runJavaScript(f"if(window.__JARVIS_ORB__) window.__JARVIS_ORB__.setLowSpec({flag});")
        except Exception:
            pass

    def _on_mic_probe_level(self, metrics: AudioFrameMetrics) -> None:
        self.events.emit(
            EventType.AUDIO_LEVEL,
            {
                "rms": metrics.rms,
                "level": metrics.level,
                "spectrum": metrics.spectrum,
                "source": "mic",
            },
        )

    def set_mic_test_mode(self, enabled: bool) -> bool:
        """Toggle Stage 6 live microphone reaction test (streams real mic RMS straight to orb)."""
        if enabled:
            ok = self._mic_probe.start()
            if ok:
                self.dispatch_state("listening", detail="麦克风实时反应测试中")
            else:
                self.dispatch_state("error", detail="未检测到可用麦克风")
            return ok
        self._mic_probe.stop()
        self.dispatch_state("idle")
        return False

    def _handle_bus_event(self, event: Event) -> None:
        try:
            et = event.type
            p = event.payload or {}

            if et == EventType.STATE_CHANGED:
                self.dispatch_state(str(p.get("state", "IDLE")), detail=str(p.get("detail", "")))

            elif et == EventType.AUDIO_LEVEL:
                rms = float(p.get("level", p.get("rms", 0.0)))
                src = str(p.get("source", "mic"))
                now = time.monotonic()
                if rms > 0.001 and src == self._last_volume_source and (now - self._last_volume_emit_ts) < 0.025:
                    return
                self._last_volume_emit_ts = now
                self._last_volume_source = src
                bands = p.get("spectrum") if isinstance(p.get("spectrum"), list) else None
                self.bridge.emit_json("volume", build_volume_payload(rms, source=src, bands=bands))

            elif et == EventType.GUI_TASK_STARTED:
                goal = str(p.get("goal", ""))
                self.bridge.emit_json("plan_update", build_plan_update_payload(goal, [{"text": goal, "status": "active"}]))

            elif et == EventType.GUI_STEP_PROGRESS:
                act = p.get("action") or {}
                label = str(act.get("target") or act.get("action") or "执行步骤")
                self.bridge.emit_json(
                    "plan_update",
                    build_plan_update_payload("", [{"text": label, "status": "active"}], current_index=int(p.get("step_index", 0))),
                )
                if isinstance(act.get("value"), (list, tuple)) and len(act["value"]) == 2:
                    ap = build_action_point_payload(int(act["value"][0]) - 22, int(act["value"][1]) - 22, 44, 44, label=label)
                    self.bridge.emit_json("action_point", ap)
                    self.overlay.set_action_point(ap["x"], ap["y"], ap["w"], ap["h"], label=ap["label"], visible=True)

            elif et == EventType.GUI_STEP_DONE:
                ok = bool(p.get("ok", True))
                self.overlay.set_action_point(0, 0, visible=False)
                self.bridge.emit_json(
                    "plan_update",
                    build_plan_update_payload("", [{"text": str(p.get("summary", "")), "status": "done" if ok else "failed"}]),
                )

            elif et == EventType.GUI_TASK_COMPLETED:
                self.overlay.set_action_point(0, 0, visible=False)
                summary = str(p.get("summary", ""))
                if summary:
                    self.bridge.emit_json("speak", build_speak_payload(summary))
                    self.overlay.set_caption(summary)
                self.dispatch_state("idle")

            elif et == EventType.GUI_TASK_PAUSED:
                self.overlay.set_action_point(0, 0, visible=False)
                reason = str(p.get("reason", "已暂停"))
                self.bridge.emit_json("speak", build_speak_payload(reason))
                self.overlay.set_caption(reason)
                self.dispatch_state("confirm", detail=reason)

            elif et == EventType.ACTION_CONFIRM_REQUEST:
                q = str(p.get("question") or p.get("prompt") or "确认执行吗？")
                opts = p.get("options") if isinstance(p.get("options"), list) else ["确认", "取消"]
                anchor = p.get("anchor_rect")
                self.bridge.emit_json("confirm_request", build_confirm_request_payload(q, opts, anchor_rect=anchor))
                self.confirm_card.show_confirm(q, opts, anchor_rect=anchor)

            elif et == EventType.ERROR:
                msg = str(p.get("message", "出错"))
                self.dispatch_state("error", detail=msg)

            elif et == EventType.GUI_SELF_WINDOW_MODE:
                self._apply_self_window_mode(p)
        except Exception:
            # Strict decoupling: UI exceptions NEVER disrupt voice or GUI task execution!
            pass

    def _apply_self_window_mode(self, payload: dict[str, Any]) -> None:
        mode = str(payload.get("mode", ""))
        dash_vis = bool(self.dashboard and self.dashboard.isVisible())
        if mode == "hidden":
            if self._saved_vis is None:
                self._saved_vis = (self.orb.isVisible(), self.console.isVisible(), self.overlay.isVisible(), dash_vis)
            self.orb.hide()
            self.console.hide()
            self.overlay.hide()
            self.confirm_card.hide()
            if self.dashboard is not None:
                self.dashboard.hide()
        elif mode == "collapsed_orb":
            if self._saved_vis is None:
                self._saved_vis = (self.orb.isVisible(), self.console.isVisible(), self.overlay.isVisible(), dash_vis)
            self.console.hide()
            if self.dashboard is not None:
                self.dashboard.hide()
            self.orb.show()
            pos = payload.get("suggested_pos")
            if isinstance(pos, (list, tuple)) and len(pos) == 2:
                self.orb.move(int(pos[0]), int(pos[1]))
            self.orb.yield_zorder()
        elif mode == "restore" and self._saved_vis is not None:
            orb_v, con_v, ov_v, prev_dash_v = self._saved_vis
            self._saved_vis = None
            if orb_v:
                self.orb.show()
            else:
                self.orb.hide()
            if con_v:
                self.console.show()
            else:
                self.console.hide()
            if ov_v:
                self.overlay.show()
            else:
                self.overlay.hide()
            if self.dashboard is not None and prev_dash_v:
                self.dashboard.show()

    def close(self) -> None:
        try:
            self._mic_probe.stop()
        except Exception:
            pass
        try:
            self._unsub()
        except Exception:
            pass
        if self.dashboard is not None:
            try:
                self.dashboard.allow_real_close()
                self.dashboard.close()
            except Exception:
                pass
        for win in (self.confirm_card, self.overlay, self.console, self.orb):
            try:
                win.close()
            except Exception:
                pass


def run_pyside6_ui(*, mic_test: bool = False) -> int:
    """Launch J.A.R.V.I.S. with the full WebGL2 main dashboard AND PySide6 3-layer UI v2 (--v2)."""
    from jarvis.config import load_config
    from jarvis.core.orchestrator import JarvisOrchestrator
    from jarvis.gui_agent.env_check import run_startup_self_check
    from jarvis.gui_agent.sensing.screen_sensor import enable_dpi_awareness
    from jarvis.os_control.hotkey import Win32GlobalHotkeyThread
    from jarvis.web_ui.server import JarvisWebServer

    enable_dpi_awareness()
    config = load_config()
    report = run_startup_self_check(config)
    print(report.summary_line)
    if not report.has_gui_session:
        print("[错误] 当前没有桌面会话，无法执行GUI操作")
        return 1

    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication.instance() or QApplication(sys.argv)
    orchestrator = JarvisOrchestrator(config)
    orchestrator.start()
    orchestrator.events.log(report.summary_line, "INFO")

    server = JarvisWebServer(orchestrator, port=8765)
    orchestrator.run_coro(server.start(), timeout=10.0)
    print(f"[Jarvis UI v2] 完整主控台与设置服务已就绪: {server.url}", flush=True)

    ui = JarvisV2UIManager(
        config,
        orchestrator.events,
        orchestrator=orchestrator,
        show_on_init=True,
        dashboard_url=server.url,
        show_dashboard_on_init=not mic_test,
    )
    server.on_collapse_to_orb = ui._relay.collapseToOrb.emit
    app.aboutToQuit.connect(lambda: ui.dashboard.allow_real_close() if ui.dashboard is not None else None)
    if mic_test:
        ui.set_mic_test_mode(True)
    pos = ui.orb.pos()
    print(
        f"[Jarvis UI v2] 悬浮球已就绪，位置: ({pos.x()}, {pos.y()}) — 单击打断/倾听，双击展开指令台，右键可打开主面板/退出。",
        flush=True,
    )
    hotkey_thread = Win32GlobalHotkeyThread(on_warning=lambda msg: orchestrator.events.log(msg, "WARN"))
    hotkey_thread.add(config.gui_agent.emergency_stop_hotkey, lambda: orchestrator.interrupt("hotkey_stop"))
    if config.ui.global_hotkey:
        hotkey_thread.add(config.ui.global_hotkey, ui.toggle_dashboard)
    if config.gui_agent.toggle_ui_hotkey:
        hotkey_thread.add(config.gui_agent.toggle_ui_hotkey, ui.toggle_console)
    hotkey_thread.start()

    try:
        return int(app.exec())
    finally:
        hotkey_thread.stop()
        ui.close()
        try:
            orchestrator.run_coro(server.stop(), timeout=5.0)
        except Exception:
            pass
        orchestrator.stop()
