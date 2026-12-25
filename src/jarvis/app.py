"""Application bootstrap for J.A.R.V.I.S. Mark XCIX (WebGL2 Native App, Edge App, or PyQt6 HUD)."""

from __future__ import annotations

import subprocess
import sys

from jarvis import __codename__
from jarvis.config import load_config
from jarvis.core.events import Event, EventType
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.gui_agent.env_check import run_startup_self_check
from jarvis.gui_agent.sensing.screen_sensor import enable_dpi_awareness
from jarvis.os_control.hotkey import Win32GlobalHotkeyThread
from jarvis.os_control.win32_tray import Win32TrayIcon
from jarvis.os_control.windows import resolve_app_executable
from jarvis.web_ui.server import JarvisWebServer


def _open_browser_app(url: str) -> None:
    exe = resolve_app_executable("浏览器")
    if exe is None:
        print("没找到浏览器，请告诉我安装路径")
        return
    subprocess.Popen([str(exe), f"--app={url}", "--window-size=1420,860"], shell=False)


def run_web_desktop(*, port: int = 8765, browser_only: bool = False) -> int:
    enable_dpi_awareness()
    config = load_config()
    report = run_startup_self_check(config)
    print(report.summary_line)
    if not report.has_gui_session:
        print("[错误] 当前没有桌面会话，无法执行GUI操作")
        return 1

    orchestrator = JarvisOrchestrator(config)
    orchestrator.start()
    orchestrator.events.log(report.summary_line, "INFO")
    if not report.platform_supported:
        orchestrator.events.log("当前操作系统不支持桌面 GUI 自动操作，已降级为仅语音与联网问答模式。", "WARN")

    window_ref: list[object] = [None]
    window_hidden = [False]
    force_quit = [False]
    tray_ref: list[Win32TrayIcon | None] = [None]

    def _show_window() -> None:
        win = window_ref[0]
        if win is None:
            return
        try:
            win.show()  # type: ignore[attr-defined]
            win.restore()  # type: ignore[attr-defined]
            window_hidden[0] = False
        except Exception:
            pass

    def _hide_window() -> None:
        win = window_ref[0]
        if win is None:
            return
        try:
            win.hide()  # type: ignore[attr-defined]
            window_hidden[0] = True
        except Exception:
            pass

    def _toggle_window() -> None:
        if window_hidden[0]:
            _show_window()
        else:
            _hide_window()

    def _on_self_window_mode(event: Event) -> None:
        mode_s = str(event.payload.get("mode", ""))
        if mode_s == "hidden":
            _hide_window()
        elif mode_s == "restore":
            _show_window()

    unsub_self_mode = orchestrator.events.subscribe(EventType.GUI_SELF_WINDOW_MODE, _on_self_window_mode)

    def _quit_app() -> None:
        force_quit[0] = True
        win = window_ref[0]
        if win is not None:
            try:
                win.destroy()  # type: ignore[attr-defined]
            except Exception:
                pass

    # Apply explicit startup mode (NO OS autostart, manual default!)
    mode = config.gui_agent.startup_mode
    if mode == "listen":
        orchestrator.recorder.wake_word_required = True
        orchestrator.set_listening(True)
        orchestrator.events.log("启动模式：listen（唤醒词待命监听中）", "INFO")
    elif mode == "resident":
        tray = Win32TrayIcon(
            tooltip=f"糖果 (Candy) · 贾维斯 {__codename__}",
            on_show=_show_window,
            on_exit=_quit_app,
        )
        if tray.start():
            tray_ref[0] = tray
            orchestrator.events.log("启动模式：resident（已启用系统托盘常驻，关闭窗口隐藏到托盘）", "INFO")
        else:
            orchestrator.events.log("启动模式：resident（系统托盘不可用，仍可通过全局热键唤起）", "WARN")
    else:
        orchestrator.events.log("启动模式：manual（默认待命，按热键/空格/点击开启任务，关窗退出）", "INFO")

    # Register system-wide emergency stop hotkey (default Ctrl+Alt+Q) + global summon hotkey (Ctrl+Shift+J)
    hotkey_thread = Win32GlobalHotkeyThread(on_warning=lambda msg: orchestrator.events.log(msg, "WARN"))
    hotkey_thread.add(
        config.gui_agent.emergency_stop_hotkey,
        lambda: orchestrator.interrupt("hotkey_stop"),
    )
    if config.ui.global_hotkey:
        hotkey_thread.add(config.ui.global_hotkey, _show_window)
    if config.gui_agent.toggle_ui_hotkey:
        hotkey_thread.add(config.gui_agent.toggle_ui_hotkey, _toggle_window)
    registered_hks = hotkey_thread.start()
    if registered_hks:
        orchestrator.events.log(f"全局热键已启用：{', '.join(registered_hks)}", "INFO")

    server = JarvisWebServer(orchestrator, port=port)
    orchestrator.run_coro(server.start(), timeout=10.0)
    print(f"[J.A.R.V.I.S. {__codename__}] WebGL2 HUD Server online: {server.url}")

    try:
        if browser_only:
            _open_browser_app(server.url)
            input("按 Enter 键关闭 J.A.R.V.I.S. ...\n")
            return 0

        try:
            import webview

            win = webview.create_window(
                title=f"J.A.R.V.I.S. {__codename__}",
                url=server.url,
                width=1420,
                height=860,
                min_size=(1024, 660),
                background_color="#02050c",
                text_select=True,
            )
            window_ref[0] = win

            def _on_closing() -> bool | None:
                if orchestrator.config.gui_agent.startup_mode == "resident" and not force_quit[0]:
                    try:
                        win.hide()
                    except Exception:
                        pass
                    return False  # Cancel close -> minimize to system tray
                return None

            win.events.closing += _on_closing
            webview.start(debug=False)
            return 0
        except Exception as exc:
            print(f"[提示] pywebview 启动失败 ({exc})，已自动切换为 Edge/浏览器应用窗口。")
            _open_browser_app(server.url)
            input("按 Enter 键关闭 J.A.R.V.I.S. ...\n")
            return 0
    except (KeyboardInterrupt, EOFError):
        return 0
    finally:
        unsub_self_mode()
        hotkey_thread.stop()
        if tray_ref[0] is not None:
            tray_ref[0].stop()
        try:
            orchestrator.run_coro(server.stop(), timeout=5.0)
        except Exception:
            pass
        orchestrator.stop()


def run_qt_gui(*, start_mode: str | None = None) -> int:
    enable_dpi_awareness()
    config = load_config()
    report = run_startup_self_check(config)
    print(report.summary_line)
    if not report.has_gui_session:
        print("[错误] 当前没有桌面会话，无法执行GUI操作")
        return 1

    from PyQt6.QtWidgets import QApplication

    from jarvis.ui.main_window import JarvisHUDWindow
    from jarvis.ui.theme import build_qss

    if start_mode in ("hud", "orb", "helmet"):
        config.ui.start_mode = start_mode  # type: ignore[assignment]

    app = QApplication(sys.argv)
    app.setStyleSheet(build_qss(config.ui.theme))

    orchestrator = JarvisOrchestrator(config)
    orchestrator.start()
    orchestrator.events.log(report.summary_line, "INFO")
    if not report.platform_supported:
        orchestrator.events.log("当前操作系统不支持桌面 GUI 自动操作，已降级为仅语音与联网问答模式。", "WARN")

    if config.gui_agent.startup_mode == "listen":
        orchestrator.recorder.wake_word_required = True
        orchestrator.set_listening(True)
        orchestrator.events.log("启动模式：listen（唤醒词待命监听中）", "INFO")

    hotkey_thread = Win32GlobalHotkeyThread(on_warning=lambda msg: orchestrator.events.log(msg, "WARN"))
    hotkey_thread.add(
        config.gui_agent.emergency_stop_hotkey,
        lambda: orchestrator.interrupt("hotkey_stop"),
    )
    registered_hks = hotkey_thread.start()
    if registered_hks:
        orchestrator.events.log(f"全局急停热键已启用：{', '.join(registered_hks)}", "INFO")

    window = JarvisHUDWindow(orchestrator)
    if config.ui.start_mode == "orb":
        window.show_orb()
    elif config.ui.start_mode == "helmet":
        window.show_helmet()
    else:
        window.show()
        window.play_boot_sequence()

    try:
        return app.exec()
    finally:
        unsub_self_mode()
        hotkey_thread.stop()
        orchestrator.stop()


def main() -> int:
    args = sys.argv[1:]
    if "--v2" in args:
        from jarvis.ui_v2.manager import run_pyside6_ui

        return run_pyside6_ui(mic_test="--mic-test" in args)
    if "--qt" in args:
        return run_qt_gui(start_mode="hud")
    if "--helmet" in args:
        return run_qt_gui(start_mode="helmet")
    if "--orb" in args:
        return run_qt_gui(start_mode="orb")
    return run_web_desktop(browser_only="--browser" in args)
