"""Toggleable 4-tab Keenable AI Browser Workbench & Memory Cortex drawer."""

from __future__ import annotations

import threading
import webbrowser
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.ui.theme import ACCENT_CYAN, ACCENT_GOLD, TEXT_SECONDARY


class KeenableBrowserDrawer(QFrame):
    """Right-side workbench: AI Browser, Monitors v2, Time Machine, and Memory Cortex."""

    _search_done = pyqtSignal(dict)
    _fetch_done = pyqtSignal(dict)
    _monitors_done = pyqtSignal(dict)
    _tm_done = pyqtSignal(dict)

    def __init__(self, orchestrator: JarvisOrchestrator, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.orchestrator = orchestrator
        self.setObjectName("HudPanel")
        self.setMinimumWidth(330)
        self.setMaximumWidth(460)

        self._search_done.connect(self._on_search_done)
        self._fetch_done.connect(self._on_fetch_done)
        self._monitors_done.connect(self._on_monitors_done)
        self._tm_done.connect(self._on_tm_done)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        hdr = QLabel("KEENABLE WORKBENCH // INTELLIGENCE")
        hdr.setObjectName("SectionTitle")
        layout.addWidget(hdr)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_browser_tab(), "浏览器")
        self.tabs.addTab(self._build_monitors_tab(), "哨兵监控")
        self.tabs.addTab(self._build_timemachine_tab(), "时光机")
        self.tabs.addTab(self._build_memory_tab(), "记忆中枢")
        layout.addWidget(self.tabs, 1)

    # ---- Tab 1: AI Browser ----
    def _build_browser_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(6)

        row = QHBoxLayout()
        self.b_query = QLineEdit()
        self.b_query.setPlaceholderText("搜索网页或输入 URL 精读...")
        self.b_query.returnPressed.connect(self._run_browser_search)
        self.b_mode = QComboBox()
        self.b_mode.addItem("Pro", "pro")
        self.b_mode.addItem("Fast", "realtime")
        self.b_mode.setFixedWidth(68)
        go = QPushButton("搜索")
        go.setObjectName("PrimaryBtn")
        go.clicked.connect(self._run_browser_search)
        row.addWidget(self.b_query, 1)
        row.addWidget(self.b_mode)
        row.addWidget(go)
        lay.addLayout(row)

        self.b_results = QListWidget()
        self.b_results.itemDoubleClicked.connect(self._fetch_selected_result)
        lay.addWidget(self.b_results, 1)

        btn_row = QHBoxLayout()
        read_btn = QPushButton("精读选中网页")
        read_btn.clicked.connect(self._fetch_selected_result)
        open_btn = QPushButton("外部打开")
        open_btn.clicked.connect(self._open_selected_external)
        btn_row.addWidget(read_btn)
        btn_row.addWidget(open_btn)
        lay.addLayout(btn_row)

        self.b_reader = QPlainTextEdit()
        self.b_reader.setReadOnly(True)
        self.b_reader.setPlaceholderText("双击或点击「精读选中网页」查看 Keenable 提取的干净 Markdown 正文...")
        lay.addWidget(self.b_reader, 1)
        return w

    def _run_browser_search(self) -> None:
        q = self.b_query.text().strip()
        if not q:
            return
        mode = str(self.b_mode.currentData())
        self.b_results.clear()
        self.b_results.addItem("正在通过 Keenable 检索...")

        def _worker() -> None:
            try:
                if q.startswith(("http://", "https://")):
                    resp = self.orchestrator.run_coro(self.orchestrator.keenable.fetch([q]), timeout=25.0)
                    page = resp.results[0] if resp.results else None
                    self._fetch_done.emit({"ok": bool(page and page.status == "ok"), "title": page.title if page else q, "content": page.content if page else "读取失败"})
                    return
                resp = self.orchestrator.run_coro(self.orchestrator.keenable.search(q, mode=mode, max_results=8), timeout=25.0)  # type: ignore[arg-type]
                self._search_done.emit({"ok": True, "results": [r.model_dump() for r in resp.results]})
            except Exception as exc:
                self._search_done.emit({"ok": False, "error": str(exc)})

        threading.Thread(target=_worker, daemon=True).start()

    def _on_search_done(self, payload: dict[str, Any]) -> None:
        self.b_results.clear()
        if not payload.get("ok"):
            self.b_results.addItem(f"错误: {payload.get('error')}")
            return
        for r in payload.get("results", []):
            title = r.get("title") or r.get("url")
            item = QListWidgetItem(f"{title}\n{r.get('url')}")
            item.setData(Qt.ItemDataRole.UserRole, r.get("url"))
            self.b_results.addItem(item)

    def _fetch_selected_result(self) -> None:
        item = self.b_results.currentItem()
        if not item:
            return
        url = item.data(Qt.ItemDataRole.UserRole)
        if not url:
            return
        self.b_reader.setPlainText(f"正在精读: {url} ...")

        def _worker() -> None:
            try:
                resp = self.orchestrator.run_coro(self.orchestrator.keenable.fetch([str(url)]), timeout=25.0)
                page = resp.results[0] if resp.results else None
                if page and page.status == "ok":
                    self._fetch_done.emit({"ok": True, "title": page.title or url, "content": page.content})
                else:
                    err = page.error.message if (page and page.error) else "无正文内容"
                    self._fetch_done.emit({"ok": False, "content": f"读取失败: {err}"})
            except Exception as exc:
                self._fetch_done.emit({"ok": False, "content": f"错误: {exc}"})

        threading.Thread(target=_worker, daemon=True).start()

    def _on_fetch_done(self, payload: dict[str, Any]) -> None:
        self.b_reader.setPlainText(str(payload.get("content", "")))

    def _open_selected_external(self) -> None:
        item = self.b_results.currentItem()
        url = item.data(Qt.ItemDataRole.UserRole) if item else None
        if url:
            webbrowser.open(str(url))

    # ---- Tab 2: Monitors v2 ----
    def _build_monitors_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(6)

        add_row = QHBoxLayout()
        self.m_query = QLineEdit()
        self.m_query.setPlaceholderText("输入要持续监控的主题/公司...")
        self.m_interval = QComboBox()
        for iv in ("10m", "1h", "6h", "1d"):
            self.m_interval.addItem(iv, iv)
        self.m_interval.setCurrentIndex(1)
        self.m_interval.setFixedWidth(64)
        add_btn = QPushButton("新建")
        add_btn.setObjectName("PrimaryBtn")
        add_btn.clicked.connect(self._create_monitor)
        add_row.addWidget(self.m_query, 1)
        add_row.addWidget(self.m_interval)
        add_row.addWidget(add_btn)
        lay.addLayout(add_row)

        self.m_list = QListWidget()
        lay.addWidget(self.m_list, 1)

        op_row = QHBoxLayout()
        ref_btn = QPushButton("刷新列表")
        ref_btn.clicked.connect(self.refresh_monitors)
        trig_btn = QPushButton("立即触发")
        trig_btn.clicked.connect(self._trigger_monitor)
        del_btn = QPushButton("删除")
        del_btn.setObjectName("DangerBtn")
        del_btn.clicked.connect(self._delete_monitor)
        op_row.addWidget(ref_btn)
        op_row.addWidget(trig_btn)
        op_row.addWidget(del_btn)
        lay.addLayout(op_row)

        self.m_status = QLabel("提示：需配置 Keenable API Key 启用哨兵监控。")
        self.m_status.setWordWrap(True)
        self.m_status.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        lay.addWidget(self.m_status)
        return w

    def refresh_monitors(self) -> None:
        self.m_status.setText("正在加载 Monitors v2...")

        def _worker() -> None:
            try:
                mons = self.orchestrator.run_coro(self.orchestrator.keenable.list_monitors(status="active"), timeout=15.0)
                self._monitors_done.emit({"ok": True, "monitors": [m.model_dump() for m in mons]})
            except Exception as exc:
                self._monitors_done.emit({"ok": False, "error": str(exc)})

        threading.Thread(target=_worker, daemon=True).start()

    def _create_monitor(self) -> None:
        q = self.m_query.text().strip()
        if not q:
            return
        iv = str(self.m_interval.currentData())
        self.m_query.clear()

        def _worker() -> None:
            try:
                self.orchestrator.run_coro(self.orchestrator.keenable.create_monitor(q, interval=iv), timeout=15.0)
                mons = self.orchestrator.run_coro(self.orchestrator.keenable.list_monitors(status="active"), timeout=15.0)
                self._monitors_done.emit({"ok": True, "monitors": [m.model_dump() for m in mons], "msg": f"已创建监控: {q}"})
            except Exception as exc:
                self._monitors_done.emit({"ok": False, "error": str(exc)})

        threading.Thread(target=_worker, daemon=True).start()

    def _trigger_monitor(self) -> None:
        item = self.m_list.currentItem()
        mid = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not mid:
            return

        def _worker() -> None:
            try:
                self.orchestrator.run_coro(self.orchestrator.keenable.trigger_monitor(str(mid)), timeout=15.0)
                self._monitors_done.emit({"ok": True, "keep": True, "msg": f"已触发监控 {mid}"})
            except Exception as exc:
                self._monitors_done.emit({"ok": False, "error": str(exc)})

        threading.Thread(target=_worker, daemon=True).start()

    def _delete_monitor(self) -> None:
        item = self.m_list.currentItem()
        mid = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not mid:
            return

        def _worker() -> None:
            try:
                self.orchestrator.run_coro(self.orchestrator.keenable.delete_monitor(str(mid)), timeout=15.0)
                mons = self.orchestrator.run_coro(self.orchestrator.keenable.list_monitors(status="active"), timeout=15.0)
                self._monitors_done.emit({"ok": True, "monitors": [m.model_dump() for m in mons], "msg": f"已删除监控 {mid}"})
            except Exception as exc:
                self._monitors_done.emit({"ok": False, "error": str(exc)})

        threading.Thread(target=_worker, daemon=True).start()

    def _on_monitors_done(self, payload: dict[str, Any]) -> None:
        if not payload.get("ok"):
            self.m_status.setText(f"错误: {payload.get('error')}")
            return
        if payload.get("keep"):
            self.m_status.setText(str(payload.get("msg", "操作成功")))
            return
        self.m_list.clear()
        mons = payload.get("monitors", [])
        for m in mons:
            q = (m.get("search") or {}).get("query") or m.get("name")
            item = QListWidgetItem(f"[{m.get('min_importance', 'notable')}] {m.get('name')}\n关键词: {q}")
            item.setData(Qt.ItemDataRole.UserRole, m.get("id"))
            self.m_list.addItem(item)
        self.m_status.setText(payload.get("msg") or f"共 {len(mons)} 个活跃监控任务")

    # ---- Tab 3: Time Machine ----
    def _build_timemachine_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(6)

        self.tm_target = QLineEdit()
        self.tm_target.setPlaceholderText("URL 或关键词（如 https://openai.com）")
        lay.addWidget(self.tm_target)

        d_row = QHBoxLayout()
        self.tm_date = QLineEdit("2025-01-01")
        self.tm_date.setPlaceholderText("YYYY-MM-DD")
        btn = QPushButton("回溯快照")
        btn.setObjectName("PrimaryBtn")
        btn.clicked.connect(self._run_tm)
        d_row.addWidget(self.tm_date, 1)
        d_row.addWidget(btn)
        lay.addLayout(d_row)

        self.tm_view = QPlainTextEdit()
        self.tm_view.setReadOnly(True)
        self.tm_view.setPlaceholderText("Time Machine 历史网页快照内容将显示在这里...")
        lay.addWidget(self.tm_view, 1)
        return w

    def _run_tm(self) -> None:
        target = self.tm_target.text().strip()
        date_s = self.tm_date.text().strip()
        if not target:
            return
        self.tm_view.setPlainText(f"正在检索 {date_s} 的历史快照...")

        def _worker() -> None:
            try:
                if target.startswith(("http://", "https://")):
                    resp = self.orchestrator.run_coro(self.orchestrator.keenable.time_machine_fetch([target], as_of=date_s), timeout=25.0)
                    p = resp.results[0] if resp.results else None
                    txt = p.content if (p and p.status == "ok") else "该时间点未找到快照。"
                    self._tm_done.emit({"text": txt})
                else:
                    resp = self.orchestrator.run_coro(self.orchestrator.keenable.time_machine_search(target, as_of=date_s, max_results=6), timeout=25.0)
                    txt = "\n\n".join(f"[{i}] {r.title}\n{r.url}\n{r.best_snippet}" for i, r in enumerate(resp.results, 1)) or "未找到匹配快照。"
                    self._tm_done.emit({"text": txt})
            except Exception as exc:
                self._tm_done.emit({"text": f"错误: {exc}"})

        threading.Thread(target=_worker, daemon=True).start()

    def _on_tm_done(self, payload: dict[str, Any]) -> None:
        self.tm_view.setPlainText(str(payload.get("text", "")))

    # ---- Tab 4: Memory Cortex ----
    def _build_memory_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(6)

        row = QHBoxLayout()
        self.mem_input = QLineEdit()
        self.mem_input.setPlaceholderText("搜索或新增长期记忆...")
        add_btn = QPushButton("记住")
        add_btn.setObjectName("PrimaryBtn")
        add_btn.clicked.connect(self._add_fact)
        search_btn = QPushButton("搜索")
        search_btn.clicked.connect(self.refresh_memory)
        row.addWidget(self.mem_input, 1)
        row.addWidget(search_btn)
        row.addWidget(add_btn)
        lay.addLayout(row)

        self.mem_list = QListWidget()
        lay.addWidget(self.mem_list, 1)

        del_btn = QPushButton("删除选中记忆")
        del_btn.setObjectName("DangerBtn")
        del_btn.clicked.connect(self._delete_fact)
        lay.addWidget(del_btn)
        self.refresh_memory()
        return w

    def refresh_memory(self) -> None:
        q = self.mem_input.text().strip()
        facts = self.orchestrator.memory.recall_facts(q, limit=30) if q else self.orchestrator.memory.list_facts(limit=40)
        self.mem_list.clear()
        for f in facts:
            item = QListWidgetItem(f"[{f.category}] {f.content}")
            item.setData(Qt.ItemDataRole.UserRole, f.id)
            self.mem_list.addItem(item)

    def _add_fact(self) -> None:
        txt = self.mem_input.text().strip()
        if not txt:
            return
        self.orchestrator.memory.remember_fact(txt, category="manual", source="ui")
        self.mem_input.clear()
        self.refresh_memory()

    def _delete_fact(self) -> None:
        item = self.mem_list.currentItem()
        fid = item.data(Qt.ItemDataRole.UserRole) if item else None
        if fid is not None:
            self.orchestrator.memory.delete_fact(int(fid))
            self.refresh_memory()
