"""Settings Dialog with 1-click official Free/Local/Cloud LLM presets & live Keenable balance test."""

from __future__ import annotations

import threading
from pathlib import Path

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from jarvis.config import AppConfig
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.llm.router import PROVIDER_PRESETS
from jarvis.memory.personas import list_personas
from jarvis.ui.theme import THEMES

_EDGE_VOICES = [
    ("zh-CN-YunxiNeural (男声 · J.A.R.V.I.S. 推荐)", "zh-CN-YunxiNeural"),
    ("zh-CN-YunyangNeural (新闻男声)", "zh-CN-YunyangNeural"),
    ("zh-CN-XiaoxiaoNeural (女声 · 糖果推荐)", "zh-CN-XiaoxiaoNeural"),
    ("zh-CN-XiaoyiNeural (知性女声)", "zh-CN-XiaoyiNeural"),
    ("en-US-GuyNeural (English Male)", "en-US-GuyNeural"),
    ("en-US-AriaNeural (English Female)", "en-US-AriaNeural"),
]


class SettingsDialog(QDialog):
    _keenable_test_done = pyqtSignal(dict)
    _models_loaded = pyqtSignal(list)

    def __init__(self, orchestrator: JarvisOrchestrator, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.orchestrator = orchestrator
        self._cfg = orchestrator.config.model_copy(deep=True)
        self.setWindowTitle("J.A.R.V.I.S. Mark LXXXV 系统控制台")
        self.resize(650, 560)

        self._keenable_test_done.connect(self._on_keenable_test_result)
        self._models_loaded.connect(self._on_models_loaded)

        root = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.addTab(self._build_llm_tab(), "智能大脑 (LLM)")
        tabs.addTab(self._build_keenable_tab(), "Keenable AI 浏览器")
        tabs.addTab(self._build_voice_tab(), "语音与听觉")
        tabs.addTab(self._build_hud_memory_tab(), "视觉 / 哨兵 / 记忆")
        root.addWidget(tabs, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存并热重载")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self._save)
        footer.addWidget(cancel_btn)
        footer.addWidget(save_btn)
        root.addLayout(footer)

    # ---- Tab 1: Smart LLM Router + Free Presets ----
    def _build_llm_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setSpacing(10)

        self.preset_combo = QComboBox()
        for preset in PROVIDER_PRESETS:
            self.preset_combo.addItem(f"{preset.label} — {preset.note}", preset.id)
        self.preset_combo.currentIndexChanged.connect(self._apply_preset)
        form.addRow("一键预设:", self.preset_combo)

        self.llm_provider = QComboBox()
        for label, val in [
            ("auto（自动路由：云端Key → 本地Ollama → 免费Pollinations）", "auto"),
            ("ollama（本地离线）", "ollama"),
            ("pollinations（免密钥免费公共节点）", "pollinations"),
            ("openai_compatible（云端/兼容接口）", "openai_compatible"),
        ]:
            self.llm_provider.addItem(label, val)
        idx = self.llm_provider.findData(self._cfg.llm.provider)
        if idx >= 0:
            self.llm_provider.setCurrentIndex(idx)
        form.addRow("路由模式:", self.llm_provider)

        self.llm_base = QLineEdit(self._cfg.llm.base_url or self._cfg.llm.ollama_base_url)
        form.addRow("API / Ollama 地址:", self.llm_base)

        model_row = QHBoxLayout()
        self.llm_model = QLineEdit(self._cfg.llm.model)
        scan_btn = QPushButton("扫描本地 Ollama")
        scan_btn.clicked.connect(self._scan_ollama_models)
        model_row.addWidget(self.llm_model, 1)
        model_row.addWidget(scan_btn)
        form.addRow("模型名称:", model_row)

        self.llm_key = QLineEdit(self._cfg.llm.api_key)
        self.llm_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.llm_key.setPlaceholderText("auto/ollama/pollinations 可留空；云端模型填 API Key")
        form.addRow("LLM API Key:", self.llm_key)

        self.llm_temp = QDoubleSpinBox()
        self.llm_temp.setRange(0.0, 2.0)
        self.llm_temp.setSingleStep(0.1)
        self.llm_temp.setValue(self._cfg.llm.temperature)
        form.addRow("Temperature:", self.llm_temp)

        self.llm_free_fallback = QCheckBox("本地 Ollama 离线时自动回退至免费公共节点 (Pollinations.ai)")
        self.llm_free_fallback.setChecked(self._cfg.llm.enable_pollinations_fallback)
        form.addRow("", self.llm_free_fallback)

        self.llm_auto_web = QCheckBox("智能自动联网路由（检测到链接或实时问题自动调用 Keenable）")
        self.llm_auto_web.setChecked(self._cfg.llm.auto_web_routing)
        form.addRow("", self.llm_auto_web)
        return w

    def _apply_preset(self) -> None:
        pid = str(self.preset_combo.currentData())
        preset = next((p for p in PROVIDER_PRESETS if p.id == pid), None)
        if not preset:
            return
        idx = self.llm_provider.findData(preset.provider)
        if idx >= 0:
            self.llm_provider.setCurrentIndex(idx)
        if preset.base_url:
            self.llm_base.setText(preset.base_url)
        self.llm_model.setText(preset.model)

    def _scan_ollama_models(self) -> None:
        base = self.llm_base.text().strip() or "http://localhost:11434"

        def _worker() -> None:
            import asyncio

            from jarvis.config import LLMConfig
            from jarvis.llm.ollama_provider import OllamaProvider

            prov = OllamaProvider(LLMConfig(provider="ollama", ollama_base_url=base))
            self._models_loaded.emit(asyncio.run(prov.list_models()))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_models_loaded(self, models: list) -> None:
        if not models:
            QMessageBox.information(self, "Ollama 扫描", "未检测到运行中的 Ollama 服务（auto 模式将自动使用免费公共节点）。")
            return
        self.llm_model.setText(str(models[0]))
        QMessageBox.information(self, "Ollama 模型", "已发现本地模型：\n" + "\n".join(str(m) for m in models))

    # ---- Tab 2: Keenable ----
    def _build_keenable_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setSpacing(10)

        key_row = QHBoxLayout()
        self.k_key = QLineEdit(self._cfg.keenable.api_key)
        self.k_key.setEchoMode(QLineEdit.EchoMode.Password)
        toggle_btn = QPushButton("显示")
        toggle_btn.setCheckable(True)
        toggle_btn.toggled.connect(
            lambda checked: self.k_key.setEchoMode(QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password)
        )
        key_row.addWidget(self.k_key, 1)
        key_row.addWidget(toggle_btn)
        form.addRow("Keenable API Key:", key_row)

        self.k_base = QLineEdit(self._cfg.keenable.base_url)
        form.addRow("Base URL:", self.k_base)

        self.k_mode = QComboBox()
        self.k_mode.addItem("pro（高质量深度检索）", "pro")
        self.k_mode.addItem("realtime（超低延迟）", "realtime")
        self.k_mode.setCurrentIndex(0 if self._cfg.keenable.default_mode == "pro" else 1)
        form.addRow("默认模式:", self.k_mode)

        self.k_max_results = QSpinBox()
        self.k_max_results.setRange(1, 20)
        self.k_max_results.setValue(self._cfg.keenable.default_max_results)
        form.addRow("返回条数:", self.k_max_results)

        self.k_max_chars = QSpinBox()
        self.k_max_chars.setRange(1000, 50000)
        self.k_max_chars.setSingleStep(1000)
        self.k_max_chars.setValue(self._cfg.keenable.fetch_max_chars)
        form.addRow("正文上限:", self.k_max_chars)

        self.k_keyless = QCheckBox("无 Key 时回退至 Public Keyless 接口")
        self.k_keyless.setChecked(self._cfg.keenable.allow_keyless_fallback)
        form.addRow("", self.k_keyless)

        self.k_test_btn = QPushButton("测试认证并查询账户实时余额")
        self.k_test_btn.clicked.connect(self._test_keenable)
        self.k_test_status = QLabel("提示：点击即可实时校验 org 与 USD 额度。")
        self.k_test_status.setWordWrap(True)
        form.addRow("", self.k_test_btn)
        form.addRow("状态:", self.k_test_status)
        return w

    def _test_keenable(self) -> None:
        self.k_test_btn.setEnabled(False)
        self.k_test_status.setText("正在连接 Keenable...")
        temp_cfg = self._cfg.keenable.model_copy(deep=True)
        temp_cfg.api_key = self.k_key.text().strip()
        temp_cfg.base_url = self.k_base.text().strip() or "https://api.keenable.ai"
        temp_cfg.allow_keyless_fallback = self.k_keyless.isChecked()

        def _worker() -> None:
            import asyncio

            from jarvis.web.keenable_client import KeenableClient

            async def _probe() -> dict[str, object]:
                async with KeenableClient(temp_cfg) as client:
                    if client.is_authenticated:
                        ov = await client.get_account_overview()
                        return {"ok": True, "mode": "API Key", "org": ov["identity"].get("org_name"), "balance": ov.get("balance_usd")}
                    resp = await client.search("keenable ai", mode="realtime", max_results=1, use_cache=False)
                    return {"ok": True, "mode": "Public Keyless", "latency_ms": round(resp.latency_ms, 1)}

            try:
                self._keenable_test_done.emit(asyncio.run(_probe()))
            except Exception as exc:
                self._keenable_test_done.emit({"ok": False, "error": str(exc)})

        threading.Thread(target=_worker, daemon=True).start()

    def _on_keenable_test_result(self, res: dict) -> None:
        self.k_test_btn.setEnabled(True)
        if res.get("ok"):
            if res.get("mode") == "API Key":
                bal = res.get("balance")
                bal_str = f" | 可用余额 ${bal:.2f} USD" if bal is not None else ""
                self.k_test_status.setText(f"✅ 认证成功！组织: {res.get('org')}{bal_str}")
            else:
                self.k_test_status.setText(f"✅ Public Keyless 连通（延迟 {res.get('latency_ms')} ms）")
        else:
            self.k_test_status.setText(f"❌ 失败：{res.get('error')}")

    # ---- Tab 3: Voice ----
    def _build_voice_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setSpacing(10)

        self.asr_engine = QComboBox()
        for eng in ("auto", "faster_whisper", "vosk", "speech_recognition", "disabled"):
            self.asr_engine.addItem(eng, eng)
        idx = self.asr_engine.findData(self._cfg.asr.engine)
        if idx >= 0:
            self.asr_engine.setCurrentIndex(idx)
        form.addRow("ASR 引擎:", self.asr_engine)

        vosk_row = QHBoxLayout()
        self.vosk_path = QLineEdit(self._cfg.asr.vosk_model_path)
        browse = QPushButton("浏览...")
        browse.clicked.connect(self._browse_vosk)
        vosk_row.addWidget(self.vosk_path, 1)
        vosk_row.addWidget(browse)
        form.addRow("Vosk 模型:", vosk_row)

        self.tts_engine = QComboBox()
        for eng in ("edge_tts", "openai_tts", "pyttsx3", "disabled"):
            self.tts_engine.addItem(eng, eng)
        tidx = self.tts_engine.findData(self._cfg.tts.engine)
        if tidx >= 0:
            self.tts_engine.setCurrentIndex(tidx)
        form.addRow("TTS 引擎:", self.tts_engine)

        self.tts_voice = QComboBox()
        self.tts_voice.setEditable(True)
        for label, val in _EDGE_VOICES:
            self.tts_voice.addItem(label, val)
        v_idx = self.tts_voice.findData(self._cfg.tts.voice)
        if v_idx >= 0:
            self.tts_voice.setCurrentIndex(v_idx)
        else:
            self.tts_voice.setCurrentText(self._cfg.tts.voice)
        form.addRow("语音音色:", self.tts_voice)

        self.tts_rate = QLineEdit(self._cfg.tts.rate)
        form.addRow("语速:", self.tts_rate)

        self.sfx_chk = QCheckBox("启用斯塔克全息交互音效 (Boot / Wake / Sweep / Alert)")
        self.sfx_chk.setChecked(self._cfg.sentinel.sfx_enabled)
        form.addRow("", self.sfx_chk)
        return w

    def _browse_vosk(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择 Vosk 模型目录")
        if folder:
            self.vosk_path.setText(folder)

    # ---- Tab 4: HUD Theme, Sentinel & Memory ----
    def _build_hud_memory_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)

        form = QFormLayout()
        self.theme_combo = QComboBox()
        for tid, pal in THEMES.items():
            self.theme_combo.addItem(pal.name, tid)
        th_idx = self.theme_combo.findData(self._cfg.ui.theme)
        if th_idx >= 0:
            self.theme_combo.setCurrentIndex(th_idx)
        form.addRow("HUD 主题:", self.theme_combo)

        self.persona_combo = QComboBox()
        for p in list_personas():
            self.persona_combo.addItem(f"{p.name} ({p.badge})", p.id)
        p_idx = self.persona_combo.findData(self._cfg.persona)
        if p_idx >= 0:
            self.persona_combo.setCurrentIndex(p_idx)
        form.addRow("默认角色:", self.persona_combo)

        self.hotkey_edit = QLineEdit(self._cfg.ui.global_hotkey)
        form.addRow("全局热键:", self.hotkey_edit)

        self.boot_chk = QCheckBox("启动时播放斯塔克开机自检动画")
        self.boot_chk.setChecked(self._cfg.ui.boot_animation)
        form.addRow("", self.boot_chk)

        self.auto_mem_chk = QCheckBox("对话中自动提取偏好/背景写入长期记忆")
        self.auto_mem_chk.setChecked(self._cfg.sentinel.auto_extract_memory)
        form.addRow("", self.auto_mem_chk)
        lay.addLayout(form)

        lay.addWidget(QLabel("SQLite FTS5 长期记忆库:"))
        self.facts_list = QListWidget()
        self._reload_facts()
        lay.addWidget(self.facts_list, 1)

        row = QHBoxLayout()
        del_btn = QPushButton("删除选中")
        del_btn.clicked.connect(self._delete_fact)
        exp_btn = QPushButton("导出对话 (Markdown)")
        exp_btn.clicked.connect(self._export_md)
        row.addWidget(del_btn)
        row.addStretch()
        row.addWidget(exp_btn)
        lay.addLayout(row)
        return w

    def _reload_facts(self) -> None:
        self.facts_list.clear()
        for f in self.orchestrator.memory.list_facts(limit=100):
            self.facts_list.addItem(f"[#{f.id}] ({f.category}) {f.content}")

    def _delete_fact(self) -> None:
        item = self.facts_list.currentItem()
        if not item:
            return
        t = item.text()
        if t.startswith("[#") and "]" in t:
            try:
                self.orchestrator.memory.delete_fact(int(t[2 : t.index("]")]))
                self._reload_facts()
            except ValueError:
                pass

    def _export_md(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "导出对话", "jarvis_chat.md", "Markdown (*.md)")
        if path:
            Path(path).write_text(self.orchestrator.memory.export_session_markdown(self.orchestrator.session.id), encoding="utf-8")

    def _save(self) -> None:
        cfg: AppConfig = self._cfg
        cfg.llm.provider = str(self.llm_provider.currentData())  # type: ignore[assignment]
        base = self.llm_base.text().strip()
        if cfg.llm.provider == "ollama":
            cfg.llm.ollama_base_url = base or "http://localhost:11434"
            cfg.llm.base_url = ""
        elif cfg.llm.provider == "openai_compatible":
            cfg.llm.base_url = base
        cfg.llm.model = self.llm_model.text().strip() or "qwen2.5:7b"
        cfg.llm.api_key = self.llm_key.text().strip()
        cfg.llm.temperature = self.llm_temp.value()
        cfg.llm.enable_pollinations_fallback = self.llm_free_fallback.isChecked()
        cfg.llm.auto_web_routing = self.llm_auto_web.isChecked()

        cfg.keenable.api_key = self.k_key.text().strip()
        cfg.keenable.base_url = self.k_base.text().strip() or "https://api.keenable.ai"
        cfg.keenable.default_mode = str(self.k_mode.currentData())  # type: ignore[assignment]
        cfg.keenable.default_max_results = self.k_max_results.value()
        cfg.keenable.fetch_max_chars = self.k_max_chars.value()
        cfg.keenable.allow_keyless_fallback = self.k_keyless.isChecked()

        cfg.asr.engine = str(self.asr_engine.currentData())  # type: ignore[assignment]
        cfg.asr.vosk_model_path = self.vosk_path.text().strip()
        cfg.tts.engine = str(self.tts_engine.currentData())  # type: ignore[assignment]
        vd = self.tts_voice.currentData()
        cfg.tts.voice = str(vd if vd else self.tts_voice.currentText()).strip()
        cfg.tts.rate = self.tts_rate.text().strip() or "+0%"

        cfg.ui.theme = str(self.theme_combo.currentData())  # type: ignore[assignment]
        cfg.ui.global_hotkey = self.hotkey_edit.text().strip() or "Ctrl+Shift+J"
        cfg.ui.boot_animation = self.boot_chk.isChecked()
        cfg.sentinel.sfx_enabled = self.sfx_chk.isChecked()
        cfg.sentinel.auto_extract_memory = self.auto_mem_chk.isChecked()
        cfg.persona = str(self.persona_combo.currentData())

        self.orchestrator.reload_config(cfg, persist=True)
        self.accept()
