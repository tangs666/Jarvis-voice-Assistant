# Changelog / 版本迭代日志

All notable iterations of **J.A.R.V.I.S. Voice Assistant** are permanently preserved with Git tags and legacy archives.  
本项目的每一个历史版本均以独立 Git Commit + Tag 与 `legacy/` / `v2/` 归档完整保留（绝不删除旧版本）。

---

## [v5.6.1] — Candy (糖果) Core Identity, License Protection, Explicit `v1/` Archive & GitHub Releases (2026-12-23)
**中文**
- **确立核心身份「糖果（Candy）」**：将默认人设 `persona` 切换为 `candy`（放在 `BUILTIN_PERSONAS` 首位，`badge="核心"`），同步更新 WebGL2 / PyQt6 顶部品牌、消息气泡、启动器、展示图及双语文档；「贾维斯式」仅代表全息交互风格与架构。
- 协议升级为中英双语 **《非商业且禁止参赛使用许可协议》（Non-Commercial & Non-Competition License）**：允许保留署名的个人学习研究，严禁未经作者 `tangs666` 书面授权的**商业用途**与**任何比赛/竞赛/评比提交**（详见 [`LICENSE`](./LICENSE)）。
- 在仓库根目录显式新增 `v1/`（与 `v2/` 并列，保留原版 `jarvis_gui.py` 与 `README.md`），让历史版本在 GitHub 文件树中一目了然。
- 为 **`v1.0.0` → `v5.6.1` 全部 12 个版本**正式发布 GitHub Releases（右侧栏即可直达下载各版本源码包与双语说明）。

**English**
- **Core Identity — Candy (糖果)**: Promoted `candy` to the default persona (`badge="核心"`), updating WebGL2/PyQt6 branding, chat bubble headers, launcher, showcase visuals, and bilingual docs (`J.A.R.V.I.S.-style` describes the holographic cockpit style).
- Updated `LICENSE` to the bilingual **Non-Commercial & Non-Competition License**: permits attributed personal learning/research only; strictly forbids commercial use and competition/contest submissions without written consent from `tangs666`.
- Added an explicit top-level `v1/` folder alongside `v2/` so original v1.0 & v2.0 releases are immediately visible in the repository tree.
- Published official GitHub Releases for all **12 version tags (`v1.0.0` through `v5.6.1`)**.

---

## [v5.6.0] — Mark XCIX Flagship Release (2026-12-23)
**中文**
- 彻底禁止 Edge WebView2 静态资源缓存（`Cache-Control: no-store` 中间件 + `?v=56` 查询参数），确保升级即生效。
- 强化物理空格键长短按捕获：改为 `document` capture 阶段兼容中文输入法（`code`/`key`/`keyCode`），长按阈值优化至 `180 ms`，点击按钮自动 `blur()`，修复遥测刷新覆盖「松开发送」状态以及松开瞬间的尾音队列排空。
- 新增 Windows 一键启动脚本 `启动贾维斯.bat`，完整恢复保留 `v2/` 与 `legacy/` 历史原型。
- 新增中英双语旗舰文档（`README.md` / `README_EN.md`）、架构图、实测基准表与可视化界面展示。

**English**
- Disabled stale Edge WebView2 caching via `no-store` aiohttp middleware and `?v=56` cache-busting asset URLs.
- Hardened physical Spacebar dual-action handler (capture phase, Windows CJK IME resilience, `180 ms` hold threshold, button auto-blur, telemetry-safe mic label, and trailing `_frame_queue` drain on PTT release).
- Added one-click launcher `启动贾维斯.bat`, restored `v2/` alongside `legacy/` archives, and shipped flagship bilingual documentation and visuals.

---

## [v5.5.0] — Physical Spacebar Push-to-Talk (2026-12-23)
- **Short-tap Space (< 180 ms)**：瞬时打断当前播报与推理。
- **Long-press Space (≥ 180 ms)**：物理对讲机模式（Push-to-Talk），按住不受 VAD 断句干扰、松开零等待立即识别并发送；跳过声纹拦截与尾音过滤。
- 新增 `POST /api/ptt/start`、`POST /api/ptt/stop`；PyQt6 备用界面同步支持 `QTimer` 长短按空格控制。

## [v5.4.0] — Silero Neural VAD, Voiceprint Lock & Real-Time Pro Search (2026-12-23)
- **Silero Neural VAD**（0.61 MB）：替代纯能量阈值检测，显著抗风扇/键盘/背景杂音，并将断句等待调整至 `850 ms`，避免抢答截断。
- **WeSpeaker ResNet34 声纹锁定**（25.3 MB）：支持底部栏 `🔓 声纹 / 🔒 声纹锁` 一键 3 句录入与余弦相似度校验，忽略旁人/电视说话误触发。
- **TTS 乱码与 ASR 幻觉根治**：流式 `SentenceChunker` 跨块吞掉 ```` ``` ```` 与 `<tool_call>`；中文 TTS 音译预处理去除裸空格与 `-4` 负号异常；`SenseVoiceASR` 锁定 `language="zh"` 并过滤 `あ。`/`不レ。`/`cecece` 等环境幻觉；支持 `"停停停停。"` 等重复停止词。
- **Keenable Pro 联网搜索升级**：`parse_react_tool_calls()` 兼容围栏式 ```` ```python/json ```` 工具块与 `web_search` 别名；短追问自动拼接上轮主题并锚定年份 `2026`；启用 `mode="pro"` 并自动精读前 2 条网页。

## [v5.3.0] — 22 kHz Studio Matcha-Baker + Vocos TTS & Responsive Barge-In (2026-12-23)
- 本地神经语音从 8 kHz AISHELL-3 升级为 **22,050 Hz `matcha-icefall-zh-baker` + `vocos-22khz-univ.onnx`**（CPU 实测 `56.7–165.6 ms` / 句，`RTF 0.048–0.075`），加入温和峰值归一化与 8 ms 淡入淡出防爆音。
- `AudioPlayer` 升级为**常驻低延迟 24 kHz `OutputStream`**（内建向量化重采样与 20 ms 写入分片），启动时后台预热 `JarvisTTSWarmup`。
- 修复扬声器数字信号抬高打断阈值的缺陷，改为自适应麦克风底噪阈值，连续 3 帧（90 ms）即可打断；新增 `is_interrupt_only_command()` 防止纯停止口令触发多余回复。

## [v5.2.0] — Local Offline Neural TTS & WebGL2 Visual Polish (2026-12-23)
- 新增 `SherpaLocalTTSEngine` 与 `EdgeTTSEngine` 连接复用，将 TTS 合成延迟从云端 `2.2–3.0 s` 骤降至本地毫秒级。
- 正则化 `贾维斯` / `糖果` 同音热词纠偏（修复 `"交微丝"` 等），新增播报后 0.8 s 尾音回声过滤（丢弃孤立 `"吧。"`）。
- 重构 WebGL2 核心球体着色器（背面剔除 + 预乘 Alpha + **ACES 电影级色调映射**），彻底消除白球过曝；聊天气泡改为 `turnBubbles` Map 独立管理并修复人格下拉框拉长与延迟徽章换行问题。

## [v5.1.0] — Full-Duplex Voice Pipeline & Smart Tool Gating (2026-12-23)
- 新增 `needs_tools()` 智能工具门控：日常闲聊跳过 16 个工具 Schema 注入，从 Token #1 开启流式并行 TTS 预合成（RTX 5060 `qwen2.5:7b` 热身首字 **`250.0 ms`**，总耗时 **`469.0 ms`**）。
- 新增 `AdaptiveVAD.seed_speech()` 与 `AudioPlayer.current_rms`，打断瞬间无缝保留打断时说的话送入 ASR。
- 双端新增 `🔊 播报 / 🔇 已静音` 一键切换按钮（`POST /api/tts/toggle`）及每轮回复首字延迟徽章。
- 清理未使用的 SenseVoice FP32 重复权重，释放 **894.2 MB** 磁盘空间。

## [v5.0.0] — Mark XCIX WebGL2 Volumetric HUD & Brain UI (2026-12-23)
- 全新 **WebGL2 GLSL 体积光等离子球 + 3,200 神经粒子**全息驾驶舱（`pywebview` Edge WebView2 默认引擎，保留 `--qt` PyQt6 备用界面）。
- 支持战术 / 沉浸 / 大脑三种视图，内置力导向 **Memory Cortex 记忆图谱** 与认知思考流（灵感参考白龙马架构）。
- 集成阿里达摩院 **SenseVoiceSmall INT8** 本地中文高精度识别（`~70–157 ms`）。

## [v4.0.0] — Mark LXXXV Stark Tactical Cockpit & Full Keenable Pro (2026-12-23)
- PyQt6 无边框斯塔克驾驶舱：3D `HoloCoreWidget`、环形遥测表盘（CPU/RAM/NVIDIA GPU）、启动过场动画、迷你悬浮球（`--orb`）、头盔 HUD（`--helmet`）、全局热键 `Ctrl+Shift+J`。
- 完整对接 **Keenable AI Browser OpenAPI v0.1.88**：实时/Pro 搜索、网页精读、时光机快照、Monitors v2 哨兵监控 CRUD、多跳情报档案（Markdown/HTML 导出）、额度解析。
- 智能混合大模型路由 `SmartLLMRouter`（云端 OpenAI 兼容 → 本地 Ollama 自动拉起 → 免费兜底），支持多模态识屏 `/vision`、本地 PDF/Word/代码解析 `/doc`、高危操作二次确认 `ActionGuard`、早间简报与后台哨兵。

## [v3.0.0] — Clean Async Architecture Foundation (2026-12-23)
- 从零重构为模块化异步架构（`src/jarvis/`）：类型化 `EventBus`、状态机 `StateMachine`、协作式取消令牌 `CancellationToken`、SQLite WAL + FTS5 长期记忆库、工具注册中心 `ToolRegistry`、流式分句器 `SentenceChunker`、YAML + `.env` 分层配置与 `scripts/check_secrets.py` 密钥防泄露扫描。
- 原始 `v1.0` / `v2.0` 完整归档至 `legacy/`。

## [v2.0.0] — Cyan HUD Terminal Prototype
- 青色科技风 HUD 终端原型，完整保留于 [`v2/`](./v2/) 与 Git 标签 `v2.0.0`。

## [v1.0.0] — Original Voice Assistant Prototype
- 最初版单文件 PyQt5 语音助手原型，完整保留于 [`legacy/jarvis_gui_v1.py`](./legacy/jarvis_gui_v1.py) 与 Git 标签 `v1.0.0`。
