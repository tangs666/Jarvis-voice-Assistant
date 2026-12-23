"""Application bootstrap for J.A.R.V.I.S. Mark XCIX (WebGL2 Native App, Edge App, or PyQt6 HUD)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import webbrowser

from jarvis import __codename__
from jarvis.config import load_config
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.web_ui.server import JarvisWebServer


def _open_browser_app(url: str) -> None:
    for exe in ("msedge", "chrome", "chromium"):
        path = shutil.which(exe)
        if path:
            try:
                subprocess.Popen([path, f"--app={url}", "--window-size=1420,860"])
                return
            except Exception:
                continue
    webbrowser.open(url)


def run_web_desktop(*, port: int = 8765, browser_only: bool = False) -> int:
    config = load_config()
    orchestrator = JarvisOrchestrator(config)
    orchestrator.start()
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

            webview.create_window(
                title=f"J.A.R.V.I.S. {__codename__}",
                url=server.url,
                width=1420,
                height=860,
                min_size=(1024, 660),
                background_color="#02050c",
                text_select=True,
            )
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
        try:
            orchestrator.run_coro(server.stop(), timeout=5.0)
        except Exception:
            pass
        orchestrator.stop()


def run_qt_gui(*, start_mode: str | None = None) -> int:
    from PyQt6.QtWidgets import QApplication

    from jarvis.ui.main_window import JarvisHUDWindow
    from jarvis.ui.theme import build_qss

    config = load_config()
    if start_mode in ("hud", "orb", "helmet"):
        config.ui.start_mode = start_mode  # type: ignore[assignment]

    app = QApplication(sys.argv)
    app.setStyleSheet(build_qss(config.ui.theme))

    orchestrator = JarvisOrchestrator(config)
    orchestrator.start()

    window = JarvisHUDWindow(orchestrator)
    if config.ui.start_mode == "orb":
        window.show_orb()
    elif config.ui.start_mode == "helmet":
        window.show_helmet()
    else:
        window.show()
        window.play_boot_sequence()

    return app.exec()


def main() -> int:
    args = sys.argv[1:]
    if "--qt" in args:
        return run_qt_gui(start_mode="hud")
    if "--helmet" in args:
        return run_qt_gui(start_mode="helmet")
    if "--orb" in args:
        return run_qt_gui(start_mode="orb")
    return run_web_desktop(browser_only="--browser" in args)
