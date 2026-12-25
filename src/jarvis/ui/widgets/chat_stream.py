"""Rich dark-glass Markdown chat stream — ZERO white viewports, glowing Stark cards & drag-drop."""

from __future__ import annotations

import datetime
import webbrowser
from typing import Any

from markdown_it import MarkdownIt
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from jarvis.ui.theme import ACCENT_BLUE, ACCENT_CYAN, ACCENT_EMERALD, ACCENT_GOLD, TEXT_PRIMARY, TEXT_SECONDARY

_MD = MarkdownIt("commonmark", {"html": False, "breaks": True})


def render_markdown_html(text: str) -> str:
    """Render Markdown safely to sleek dark-glass Qt-friendly rich HTML."""
    body = _MD.render(text or "")
    styled = (
        body.replace("<code>", "<code style='background:rgba(0,229,255,0.12);color:#7dd3fc;padding:1px 5px;font-family:Consolas;'>")
        .replace("<pre>", "<pre style='background:#050d18;border:1px solid rgba(0,229,255,0.28);padding:10px;font-family:Consolas;font-size:12px;color:#d6eeff;'>")
        .replace("<a ", "<a style='color:#38bdf8;text-decoration:none;' ")
        .replace("<blockquote>", "<blockquote style='border-left:3px solid #f5b041;padding-left:10px;color:#9ab0c7;'>")
        .replace("<strong>", "<strong style='color:#fde68a;'>")
    )
    return styled


class ResearchCard(QFrame):
    """Inline Keenable AI Browser citation card with clickable source links."""

    def __init__(self, payload: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HudSubCard")
        self.setStyleSheet(
            "QFrame#HudSubCard { background-color: rgba(10, 22, 40, 0.88); "
            "border: 1px solid rgba(245, 176, 65, 0.35); border-left: 3px solid #f5b041; border-radius: 9px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(5)

        mode = str(payload.get("mode", "search"))
        lat = float(payload.get("latency_ms", 0.0))
        query = str(payload.get("query", ""))
        public = bool(payload.get("public", False))
        credits = float(payload.get("credits", 0.0))
        extra = f" · {credits:.1f} cr" if credits > 0 else (" · Public" if public else "")
        header = QLabel(f"🌐 KEENABLE · {mode.upper()} · {lat:.0f} ms{extra}")
        header.setStyleSheet(f"color: {ACCENT_GOLD}; font-family: 'Consolas', monospace; font-size: 11px; font-weight: bold;")
        layout.addWidget(header)

        if query:
            q_lbl = QLabel(query[:120])
            q_lbl.setWordWrap(True)
            q_lbl.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px; background: transparent;")
            layout.addWidget(q_lbl)

        for idx, src in enumerate(payload.get("sources", [])[:6], start=1):
            url = str(src.get("url", ""))
            title = str(src.get("title") or url)
            fetched = bool(src.get("fetched", False))
            row = QHBoxLayout()
            row.setSpacing(6)
            tag = QLabel("精读" if fetched else f"[{idx}]")
            tag.setFixedWidth(40)
            tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tag.setStyleSheet(
                f"color: {ACCENT_EMERALD if fetched else ACCENT_CYAN}; "
                "background: rgba(0,229,255,0.12); border: 1px solid rgba(0,229,255,0.28); border-radius: 4px; font-size: 10px; padding: 2px;"
            )
            link_btn = QPushButton(title[:74])
            link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            link_btn.setStyleSheet(
                f"QPushButton {{ text-align: left; border: none; background: transparent; color: {TEXT_PRIMARY}; "
                f"font-size: 12px; padding: 2px 4px; }} QPushButton:hover {{ color: {ACCENT_BLUE}; }}"
            )
            if url:
                link_btn.setToolTip(url)
                link_btn.clicked.connect(lambda _checked=False, u=url: webbrowser.open(u))
            row.addWidget(tag)
            row.addWidget(link_btn, 1)
            layout.addLayout(row)


class ActionConfirmCard(QFrame):
    """Interactive HUD approval card for MEDIUM/HIGH risk agent actions."""

    def __init__(self, payload: dict[str, Any], on_decide: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HudSubCard")
        self.setStyleSheet("QFrame#HudSubCard { border: 1px solid #ef4444; background: rgba(45,14,18,0.88); border-radius: 8px; }")
        aid = str(payload.get("id", ""))
        risk = str(payload.get("risk", "MEDIUM"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)

        hdr = QLabel(f"🛡️ 安全确认 [{risk}] — {payload.get('title', '敏感操作')}")
        hdr.setStyleSheet("color: #fca5a5; font-weight: bold; font-size: 12px; background: transparent;")
        lay.addWidget(hdr)

        detail = QLabel(str(payload.get("detail", ""))[:400])
        detail.setWordWrap(True)
        detail.setStyleSheet("color: #ffe4e6; font-family: Consolas, monospace; font-size: 11px; background: transparent;")
        lay.addWidget(detail)

        row = QHBoxLayout()
        status_lbl = QLabel("")
        status_lbl.setStyleSheet("color: #9ab0c7; font-size: 11px; background: transparent;")
        ok_btn = QPushButton("批准执行")
        ok_btn.setObjectName("PrimaryBtn")
        no_btn = QPushButton("拒绝")
        no_btn.setObjectName("DangerBtn")

        def _decide(approved: bool) -> None:
            ok_btn.setEnabled(False)
            no_btn.setEnabled(False)
            status_lbl.setText("已批准" if approved else "已拒绝")
            on_decide(aid, approved)

        ok_btn.clicked.connect(lambda: _decide(True))
        no_btn.clicked.connect(lambda: _decide(False))
        row.addWidget(status_lbl)
        row.addStretch()
        row.addWidget(no_btn)
        row.addWidget(ok_btn)
        lay.addLayout(row)


class ChatStreamWidget(QFrame):
    """Dark-glass translucent scrollable conversation stream with zero white background leaks."""

    file_dropped = pyqtSignal(str)
    action_decided = pyqtSignal(str, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HudPanel")
        self.setAcceptDrops(True)
        self._active_bubble_label: QLabel | None = None
        self._active_turn_id: int | None = None
        self._active_text = ""
        self._partial_label: QLabel | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        hdr = QLabel("TACTICAL DIALOGUE  //  MULTIMODAL STREAM")
        hdr.setObjectName("SectionTitle")
        hdr.setStyleSheet("background: transparent;")
        outer.addWidget(hdr)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        if self.scroll.viewport() is not None:
            self.scroll.viewport().setAutoFillBackground(False)
            self.scroll.viewport().setStyleSheet("background: transparent; border: none;")

        self.container = QWidget()
        self.container.setAutoFillBackground(False)
        self.container.setStyleSheet("background: transparent; border: none;")
        self.vbox = QVBoxLayout(self.container)
        self.vbox.setContentsMargins(2, 4, 6, 4)
        self.vbox.setSpacing(10)
        self.vbox.addStretch(1)
        self.scroll.setWidget(self.container)
        outer.addWidget(self.scroll, 1)

    def dragEnterEvent(self, event: QDragEnterEvent | None) -> None:
        if event and event.mimeData() and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent | None) -> None:
        if event and event.mimeData() and event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    self.file_dropped.emit(url.toLocalFile())

    def set_partial_line(self, text: str) -> None:
        cleaned = (text or "").strip()
        if not cleaned:
            self.clear_partial_line()
            return
        if self._partial_label is None:
            lbl = QLabel("")
            lbl.setWordWrap(True)
            lbl.setStyleSheet(
                f"color: {TEXT_SECONDARY}; font-style: italic; font-size: 12px; "
                "padding: 4px 10px; background: transparent; border: none;"
            )
            self._partial_label = lbl
            self._insert_widget(lbl)
        self._partial_label.setText(cleaned)
        self._partial_label.show()
        self._scroll_to_bottom()

    def clear_partial_line(self) -> None:
        if self._partial_label is not None:
            lbl = self._partial_label
            self._partial_label = None
            self.vbox.removeWidget(lbl)
            lbl.deleteLater()

    def add_user_message(self, text: str) -> None:
        self.clear_partial_line()
        self._finish_active_stream()
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        row = QHBoxLayout()
        row.addStretch(1)
        bubble = QFrame()
        bubble.setStyleSheet(
            "QFrame { background-color: rgba(245, 176, 65, 0.13); "
            "border: 1px solid rgba(245, 176, 65, 0.35); "
            "border-right: 3px solid #f5b041; border-radius: 10px; }"
        )
        b_lay = QVBoxLayout(bubble)
        b_lay.setContentsMargins(13, 8, 13, 8)
        b_lay.setSpacing(3)
        meta = QLabel(f"COMMANDER · {ts}")
        meta.setStyleSheet(f"color: {ACCENT_GOLD}; font-family: 'Consolas', monospace; font-size: 9px; font-weight: bold; background: transparent; border: none;")
        b_lay.addWidget(meta)

        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lbl.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 13px; background: transparent; border: none;")
        b_lay.addWidget(lbl)
        bubble.setMaximumWidth(560)
        row.addWidget(bubble)
        self._insert_item_layout(row)

    def append_assistant_token(self, delta: str, turn_id: int | None = None) -> None:
        if self._active_bubble_label is None or self._active_turn_id != turn_id:
            self._start_assistant_bubble(turn_id)
        self._active_text += delta
        assert self._active_bubble_label is not None
        self._active_bubble_label.setText(self._active_text)
        self._scroll_to_bottom()

    def finish_assistant_message(self, full_text: str = "", *, latency_ms: float = 0.0, cancelled: bool = False) -> None:
        if self._active_bubble_label is not None:
            content = full_text or self._active_text
            if cancelled:
                content = (content + " [已打断]").strip()
            self._active_bubble_label.setTextFormat(Qt.TextFormat.RichText)
            self._active_bubble_label.setOpenExternalLinks(True)
            self._active_bubble_label.setText(render_markdown_html(content))
        self._finish_active_stream()

    def add_research_card(self, payload: dict[str, Any]) -> None:
        self._insert_widget(ResearchCard(payload))

    def add_action_confirm_card(self, payload: dict[str, Any]) -> None:
        card = ActionConfirmCard(payload, on_decide=lambda aid, ok: self.action_decided.emit(aid, ok))
        self._insert_widget(card)

    def add_screen_preview(self, path: str, window_title: str = "") -> None:
        card = QFrame()
        card.setObjectName("HudSubCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 8, 10, 8)
        lbl = QLabel(f"👁 屏幕视觉捕获：{window_title or path}")
        lbl.setStyleSheet(f"color: {ACCENT_CYAN}; font-size: 11px; font-weight: bold; background: transparent;")
        lay.addWidget(lbl)
        pm = QPixmap(path)
        if not pm.isNull():
            img_lbl = QLabel()
            img_lbl.setStyleSheet("background: transparent;")
            img_lbl.setPixmap(pm.scaledToWidth(320, Qt.TransformationMode.SmoothTransformation))
            lay.addWidget(img_lbl)
        self._insert_widget(card)

    def add_system_notice(self, text: str) -> None:
        lbl = QLabel(render_markdown_html(text))
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setWordWrap(True)
        lbl.setOpenExternalLinks(True)
        lbl.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-size: 12px; padding: 8px 12px; "
            "background: rgba(10, 22, 38, 0.72); border: 1px solid rgba(0, 229, 255, 0.18); "
            "border-left: 3px solid #f5b041; border-radius: 7px;"
        )
        self._insert_widget(lbl)

    def _start_assistant_bubble(self, turn_id: int | None) -> None:
        self._active_turn_id = turn_id
        self._active_text = ""
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        row = QHBoxLayout()
        bubble = QFrame()
        bubble.setStyleSheet(
            "QFrame { background-color: rgba(8, 18, 34, 0.84); "
            "border: 1px solid rgba(0, 229, 255, 0.25); "
            "border-left: 3px solid #00e5ff; border-radius: 10px; }"
        )
        b_lay = QVBoxLayout(bubble)
        b_lay.setContentsMargins(13, 9, 13, 9)
        b_lay.setSpacing(4)
        role_lbl = QLabel(f"◈ J.A.R.V.I.S. · {ts}")
        role_lbl.setStyleSheet(f"color: {ACCENT_CYAN}; font-family: 'Consolas', monospace; font-size: 9px; font-weight: bold; background: transparent; border: none;")
        b_lay.addWidget(role_lbl)

        text_lbl = QLabel("")
        text_lbl.setWordWrap(True)
        text_lbl.setTextFormat(Qt.TextFormat.PlainText)
        text_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        text_lbl.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 13px; background: transparent; border: none;")
        b_lay.addWidget(text_lbl)
        bubble.setMaximumWidth(660)
        row.addWidget(bubble)
        row.addStretch(1)
        self._insert_item_layout(row)
        self._active_bubble_label = text_lbl

    def _finish_active_stream(self) -> None:
        self._active_bubble_label = None
        self._active_turn_id = None
        self._active_text = ""

    def _insert_widget(self, w: QWidget) -> None:
        idx = max(0, self.vbox.count() - 1)
        if self._partial_label is not None and w is not self._partial_label:
            p_idx = self.vbox.indexOf(self._partial_label)
            if p_idx >= 0:
                idx = p_idx
        self.vbox.insertWidget(idx, w)
        self._scroll_to_bottom()

    def _insert_item_layout(self, lay: QHBoxLayout) -> None:
        idx = max(0, self.vbox.count() - 1)
        if self._partial_label is not None:
            p_idx = self.vbox.indexOf(self._partial_label)
            if p_idx >= 0:
                idx = p_idx
        self.vbox.insertLayout(idx, lay)
        self._scroll_to_bottom()

    def _scroll_to_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.maximum())
