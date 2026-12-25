"""L1常驻球窗口壳（固定 160x160，真透明，QWebEngineView + QWebChannel，避让 focusd-island.exe）."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, QUrl
from PySide6.QtGui import QMouseEvent, QRegion, QShowEvent
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMenu, QVBoxLayout, QWidget

from jarvis.gui_agent.overlay_coexist import (
    apply_non_competing_zorder,
    compute_safe_dock_position,
    scan_topmost_overlays,
)

ORB_WINDOW_SIZE = 160
EDGE_SNAP_PX = 28
LONG_PRESS_MS = 500
_ORB_HTML_PATH = Path(__file__).resolve().parent / "web" / "orb_shell.html"


class OrbWindow(QWidget):
    """Fixed 160x160 translucent orb shell hosting the single WebGL context in Stage 5."""

    def __init__(
        self,
        *,
        profile: QWebEngineProfile,
        bridge: object,
        coexist_mode: bool = True,
        known_conflict_overlays: list[str] | None = None,
        saved_pos: tuple[int, int] | None = None,
        on_single_click: Callable[[], None] | None = None,
        on_double_click: Callable[[], None] | None = None,
        on_long_press: Callable[[], None] | None = None,
        on_position_changed: Callable[[int, int], None] | None = None,
        on_open_dashboard: Callable[[], None] | None = None,
        on_quit: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._coexist_mode = bool(coexist_mode)
        self._known_conflict_overlays = list(known_conflict_overlays or [])
        self._saved_pos = saved_pos
        self._docked_once = False
        self._is_edge_docked = False
        self._on_single_click = on_single_click
        self._on_double_click = on_double_click
        self._on_long_press = on_long_press
        self._on_position_changed = on_position_changed
        self._on_open_dashboard = on_open_dashboard
        self._on_quit = on_quit

        self._press_global: QPoint | None = None
        self._drag_offset: QPoint | None = None
        self._moved_during_press = False
        self._long_press_fired = False

        self._long_press_timer = QTimer(self)
        self._long_press_timer.setSingleShot(True)
        self._long_press_timer.setInterval(LONG_PRESS_MS)
        self._long_press_timer.timeout.connect(self._handle_long_press)

        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(220)
        self._click_timer.timeout.connect(self._handle_single_click)

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(ORB_WINDOW_SIZE, ORB_WINDOW_SIZE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.web_view = QWebEngineView(self)
        self._page = QWebEnginePage(profile, self.web_view)
        self._page.setBackgroundColor(Qt.GlobalColor.transparent)
        self._page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        self.web_view.setPage(self._page)
        self.web_view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.web_view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.web_view.setStyleSheet("background: transparent;")
        self.web_view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)

        self.channel = QWebChannel(self._page)
        self.channel.registerObject("jarvisBridge", bridge)  # type: ignore[arg-type]
        self._page.setWebChannel(self.channel)
        self.web_view.load(QUrl.fromLocalFile(str(_ORB_HTML_PATH)))
        layout.addWidget(self.web_view)

        # Keep native DWM per-pixel alpha transparency so the full glowing orb & right galaxy tail never clip!

    @property
    def is_edge_docked(self) -> bool:
        return self._is_edge_docked

    def _apply_click_through_mask(self) -> None:
        sphere_region = QRegion(QRect(14, 6, 132, 132), QRegion.RegionType.Ellipse)
        label_region = QRegion(QRect(26, 132, 108, 24), QRegion.RegionType.Rectangle)
        self.setMask(sphere_region.united(label_region))

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        overlays = scan_topmost_overlays(self._known_conflict_overlays or None)
        if not self._docked_once:
            self._docked_once = True
            screen = QApplication.primaryScreen()
            if screen is not None:
                geo = screen.geometry()
                dpr = max(1.0, float(screen.devicePixelRatio()))
                # Scale physical Win32 overlay rects into Qt logical coordinates before collision check!
                logical_rects = [
                    (
                        int(o.rect[0] / dpr),
                        int(o.rect[1] / dpr),
                        int(o.rect[2] / dpr),
                        int(o.rect[3] / dpr),
                    )
                    for o in overlays
                ]
                x, y, _slot = compute_safe_dock_position(
                    (geo.left(), geo.top(), geo.right(), geo.bottom()),
                    (self.width(), self.height()),
                    logical_rects,
                    saved_pos=self._saved_pos,
                    coexist_mode=self._coexist_mode,
                )
                self.move(x, y)
        self.yield_zorder(overlays)

    def yield_zorder(self, overlays: list | None = None) -> None:
        """Yield z-order below known topmost conflict overlays (e.g. focusd-island.exe) while staying above normal apps."""
        found = overlays if overlays is not None else scan_topmost_overlays(self._known_conflict_overlays or None)
        conflict_hwnds = [o.hwnd for o in found if o.is_known_conflict and o.is_topmost]
        apply_non_competing_zorder(
            int(self.winId()),
            conflict_hwnds=conflict_hwnds,
            coexist_mode=self._coexist_mode,
        )

    def _handle_long_press(self) -> None:
        if self._moved_during_press:
            return
        self._long_press_fired = True
        if self._on_long_press is not None:
            self._on_long_press()

    def _handle_single_click(self) -> None:
        if self._on_single_click is not None:
            self._on_single_click()

    def _snap_to_edges(self, pos: QPoint) -> QPoint:
        screen = QApplication.screenAt(pos + QPoint(self.width() // 2, self.height() // 2)) or QApplication.primaryScreen()
        if screen is None:
            self._is_edge_docked = False
            return pos
        geo = screen.geometry()
        x, y = pos.x(), pos.y()
        snapped = False
        if abs(x - geo.left()) <= EDGE_SNAP_PX:
            x = geo.left()
            snapped = True
        elif abs((x + self.width()) - (geo.left() + geo.width())) <= EDGE_SNAP_PX:
            x = geo.left() + geo.width() - self.width()
            snapped = True
        if abs(y - geo.top()) <= EDGE_SNAP_PX:
            y = geo.top()
            snapped = True
        elif abs((y + self.height()) - (geo.top() + geo.height())) <= EDGE_SNAP_PX:
            y = geo.top() + geo.height() - self.height()
            snapped = True
        self._is_edge_docked = snapped
        return QPoint(x, y)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            menu = QMenu(self)
            menu.setStyleSheet(
                "QMenu { background: #14161C; color: #E8EAED; border: 1px solid rgba(255,255,255,0.14); border-radius: 10px; padding: 6px; }"
                "QMenu::item { padding: 7px 18px; border-radius: 6px; }"
                "QMenu::item:selected { background: rgba(124,92,255,0.28); }"
            )
            if self._on_open_dashboard is not None:
                menu.addAction("打开 / 隐藏 主面板与设置", self._on_open_dashboard)
            if self._on_double_click is not None:
                menu.addAction("展开 / 收起 快捷指令台", self._on_double_click)
            if self._on_long_press is not None:
                menu.addAction("停止 / 打断当前播报", self._on_long_press)
            if self._on_quit is not None:
                menu.addSeparator()
                menu.addAction("退出贾维斯", self._on_quit)
            menu.exec(event.globalPosition().toPoint())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            gp = event.globalPosition().toPoint()
            self._press_global = gp
            self._drag_offset = gp - self.frameGeometry().topLeft()
            self._moved_during_press = False
            self._long_press_fired = False
            self._long_press_timer.start()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            gp = event.globalPosition().toPoint()
            if self._press_global is not None and (gp - self._press_global).manhattanLength() >= 6:
                self._moved_during_press = True
                self._long_press_timer.stop()
                self._is_edge_docked = False
                self.move(gp - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._long_press_timer.stop()
            if self._moved_during_press:
                snapped = self._snap_to_edges(self.pos())
                self.move(snapped)
                if self._on_position_changed is not None:
                    self._on_position_changed(snapped.x(), snapped.y())
            elif not self._long_press_fired:
                self._click_timer.start()
            self._press_global = None
            self._drag_offset = None
            event.accept()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self._long_press_timer.stop()
            if self._on_double_click is not None:
                self._on_double_click()
            event.accept()
