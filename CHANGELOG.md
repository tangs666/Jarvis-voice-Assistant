# Changelog / 版本迭代日志

All notable iterations of **J.A.R.V.I.S. Voice Assistant** are permanently preserved with Git tags and legacy archives.  
本项目的每一个历史版本均以独立 Git Commit + Tag 与 `legacy/` / `v2/` 归档完整保留（绝不删除旧版本）。

---

## [v8.5.0] — Flicker-Free Tactical Orb, Deduplicated Permanent Memory & Auto-Growing 3D Brain (2026-12-27)
- **配图与实测展示**：[`docs/releases/v8.5.0.md`](./docs/releases/v8.5.0.md)（含主光球实拍与 N=12/60/150 生长实拍）。
- **主光球频闪/跳层/掉帧彻底修复**：移除动态 WebGL 上方全部 `backdrop-filter` 改用静态半透明渐变；`orb_webgl.js` 限长边 1280px、HUD 限 1.5x/30fps、缓存全量 uniform location、接入 `webglcontextlost/restored` 与大脑模式/隐藏页自动暂停。
- **记忆写入去重（绝不自动遗忘）与防误抓**：`MemoryStore.remember_fact()` 按 NFKC+去空白标点规范化严格查重并刷新 `updated_at`、升级 `auto` 来源，不同信息永久保留；修复 `sentinel.py` 拒抓「我叫你……」假档案。
- **大脑 3D 神经元自动生长**：`growthTargets(factCount)` 随记忆数量动态扩展胞体（28→160）、光纤（480→960）、突触节点（64→160）与轴突（上限 480）；服务端加载上限升至 500 条；全量 **`364 passed`**。

## [v8.4.0] — Dual-Mode 3D Brain (Fiber Core + Neuron Network) & Targeted Clear Verification (2026-12-27)
- **配图与实测展示**：[`docs/releases/v8.4.0.md`](./docs/releases/v8.4.0.md)。
- **大脑 3D 双模式视觉重做**：支持一键切换「光纤星核（480 光纤 + 202 突触连线）」与「神经元网（28 胞体 + 1,169 树突/轴突 + 神经电脉冲流）」，真 WebGL2 60 FPS 验收通过。
- **清空闭环与防幻觉**：目标清空意图路由、`clear_and_retype` 读回核验、防幻觉护栏与播报诊断日志节流（**`359 passed`**）。

## [v8.3.0] — Hybrid Vector Memory, Local Archive, WebGL2 3D Brain & Diagnostics Pack (2026-12-26)
- **配图与说明**：[`docs/releases/v8.3.0.md`](./docs/releases/v8.3.0.md)。
- 叠词清空/取消统一与空输入免重试守卫；长期记忆向量嵌入 + FTS5/RRF 混合检索；本地文档档案库 `/archive` 与 `search_archive`；WebGL2 3D 记忆大脑 + Bloom 辉光与 `MEMORY_RECALLED` 召回光流；体检 Top 5 进程与 `/diag pack` 脱敏诊断包（**`350 passed`**）。

## [v8.2.0] — Live Acceptance Hardening: Native Douyin, QQ Tray/Login & Voice Anti-Self-Interrupt (2026-12-26)
- **配图与说明**：[`docs/releases/v8.2.0.md`](./docs/releases/v8.2.0.md)。
- 抖音原生单路径检索与窗口名归一化；QQ 当前聊天框全口语覆盖、托盘隐藏窗检测、登录窗识别与联系人切换复核；语音终稿 3 秒残片去重、多段播报回声参考窗与可追溯 `paused_reason`。

## [v8.1.0] — Full-Duplex Streaming Voice & Continuous Vision Upgrade Stages 0–4 (2026-12-25)
- **配图与说明**：[`docs/releases/v8.1.0.md`](./docs/releases/v8.1.0.md)。
- 全双工语音升级 0–4 阶段：流式 `PARTIAL_SPEECH`（850ms 硬超时 Flush + 300ms 预卷）、6 秒 Hold 进度追问、三态输入账本校验、默认关闭的异步受限预执行（1.5 秒安全撤销）与持续看屏多帧校验（**`255+ passed`**）。

## [v8.0.0] — QQNT Visual Chat Automation, Demo Video & Full Verified Release (2026-12-25)
- **配图与演示视频**：详见 [`docs/releases/v8.0.0.md`](./docs/releases/v8.0.0.md) 与 [`docs/assets/releases/v8.0.0_demo.mp4`](./docs/assets/releases/v8.0.0_demo.mp4)。
- **攻克 Electron QQNT 无 UIA 子控件难题**：新增排除 14px 窗口边框的蓝/绿圆角「发送」键像素检测（`_detect_send_button_pill`）、校准头部标题裁剪区（`y ∈ [48, 145]`）与粘贴校验带（`iy-190 .. iy+95`）。
- **无 UIA 三阶段安全选人**：Stage 0 标题复用 → Stage 1 侧边栏 OCR 点击 → Stage 2 顶部「搜索」框粘贴 + 下拉 OCR 点击（多结果歧义必停，绝不盲按回车）。
- **全链路核验**：`scripts/check_secrets.py` 0 风险，`pytest -q` → **`193 passed in 95.95s`**；QQNT「我的手机」当前会话仅输入/清空、选中并确认发送 `你真帅` 双项真机通过。

## [v7.9.0] — Native Douyin Search, Whitelist Fix & Dashboard/Orb Mutual Exclusion (2026-12-25)
- **配图与说明**：[`docs/releases/v7.9.0.md`](./docs/releases/v7.9.0.md)。
- **桌面抖音原生搜索「vivo手机」真机跑通**：扩展 `_VIDEO_SEARCH_RE` / `_OPEN_STANDALONE_APP_RE` 并上移应用启动优先级；`VideoAdapter.open_and_search()` 优先启动 `douyin.exe` 定位搜索框剪贴板粘贴并回车。
- **白名单与陈旧确认修复**：`AppWhitelistGuard.is_allowed()` 支持解析 `"标题 (进程名.exe)"`；新增 `is_pending_confirm_reply()` / `clear_stale_confirm()` 防止普通对话被陈旧确认劫持。
- **当前聊天页面路由与工作台↔悬浮球互斥**：新增 `_CHAT_CURRENT_WINDOW_RE` 与 `_find_input_via_uia` 顶部 45% 过滤；大面板显示时自动隐藏悬浮球，关闭/最小化或点击 **「◎ 悬浮球」** 切回球。

## [v7.8.0] — Full Dashboard Restoration, `<20ms` Interrupt & Clean TTS (2026-12-25)
- **配图与说明**：[`docs/releases/v7.8.0.md`](./docs/releases/v7.8.0.md)。
- **完整主控台回归**：新增 `DashboardWindow` 共享同一 `QWebEngineProfile`，修复 `quit_app()` 干净退出。
- **瞬时打断与输入修复**：修复 `submit_text()` 静默丢弃 bug，新增 `_speech_epoch` / `_speech_tasks` 取消机制，实现 `<20ms` 即时打断。
- **TTS 杂项净化**：剥离流式 `<think>`、蛇形工具名（`browser_open`）、YAML/JSON、URL 与路径；B站/抖音确定性直连并支持进程别名校验（`185 passed`）。

## [v7.7.0] — Asset-Driven 6-State Nebula Orb & Live Mic RMS (2026-12-25)
- **配图与动图**：[`docs/releases/v7.7.0.md`](./docs/releases/v7.7.0.md)。
- **三层透明 PySide6 + WebGL 悬浮球（验收通过）**：`orb-asset.png` + 单一 WebGL 上下文 + `5,200` 高斯粒子 + 2x 超采样，支持六态切换、低配模式与 Canvas2D 降级。
- **Stage 6 真实麦克风 RMS 与 TTS 音量包络**：新增 `mic_probe.py` 与 `--mic-test`（`启动贾维斯_v2_麦克风测试.bat`）。
- **Windows 稳定性根治**：修复 PyQt6/PySide6 DLL 冲突、GBK+CRLF 启动器闪退、高 DPI 停靠偏移与置顶退让（`178 passed`）。

## [v7.5.0] — Live Hardening, Strict Launcher & Overlay Coexistence (2026-12-24)
- **配图与说明**：[`docs/releases/v7.5.0.md`](./docs/releases/v7.5.0.md)。
- 严格 `.exe` 绝对路径启动（消除 Microsoft Store 弹窗）、15s 强制超时截图与 20s 网页空白诊断（「页面慢」vs「页面被拦」）、密码框默认拦截、管理员权限友好提示、`focusd-island.exe` 灵动岛共存及三套 1440×900 静态 UI 方向预览。

## [v7.0.0] — Five-Layer Desktop GUI Agent Architecture (2026-12-24)
- **配图与说明**：[`docs/releases/v7.0.0.md`](./docs/releases/v7.0.0.md)。
- 重构五层解耦桌面 GUI Agent（`sensing` → `planner` → `executor` → `verifier` → `audit`），统一 `execute(action)` 入口、双模浏览器、5 款聊天软件统一草稿、短视频像素差翻页、三种启动模式（`manual` 默认 / `listen` / `resident`）与硬性安全守卫。

## [v6.3.1] — Desktop & Real Edge Browser Control (2026-12-24)
- **配图与说明**：[`docs/releases/v6.3.1.md`](./docs/releases/v6.3.1.md)。
- 新增 `EdgeCDPController` 本机 Edge 直控、Windows 11 原生离线 WinRT 中文 OCR（`sky_context.py`）、`parse_direct_action()` 零幻觉直连路由与多轮聊天草稿防误发守卫。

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
