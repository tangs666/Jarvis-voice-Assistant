<div align="center">

<img src="./docs/assets/hero_banner.png" alt="J.A.R.V.I.S. Mark XCIX Hero Banner" width="100%" />

# ◈ 糖果（Candy）· 贾维斯式 AI 语音助手（Mark XCIX）

**她的名字叫「糖果（Candy）」—— 贾维斯式全息交互驾驶舱 · WebGL2 体积光等离子球 · 22 kHz 录音棚神经语音 · 声纹锁定 · Keenable AI 浏览器 Pro**

> 💫 **核心设定**：「**糖果（Candy）**」是作者赋予这个助手的名字与灵魂；「贾维斯式」代表她的全息 HUD 交互形态与工程架构。默认人设已锁定为 `candy`（仍可在界面右上角随时切换「管家模式 / 首席架构师 / 情报研究员」）。

**简体中文** | [English](./README_EN.md) | [版本迭代日志 CHANGELOG](./CHANGELOG.md)

[![Identity](https://img.shields.io/badge/Core_Name-糖果_Candy-ff6b9d?style=for-the-badge)](#核心特性--highlights)
[![Version](https://img.shields.io/badge/Version-v5.6.1_Mark_XCIX-f5b041?style=for-the-badge)](./CHANGELOG.md)
[![Python](https://img.shields.io/badge/Python-3.11+-00e5ff?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![UI](https://img.shields.io/badge/UI-WebGL2_GLSL_+_PyQt6-9370ff?style=for-the-badge)](#界面展示--visual-showcase)
[![ASR](https://img.shields.io/badge/ASR-SenseVoiceSmall_INT8-00ff9d?style=for-the-badge)](#性能实测--benchmarks)
[![TTS](https://img.shields.io/badge/TTS-Matcha_Vocos_22kHz-ff9f43?style=for-the-badge)](#性能实测--benchmarks)
[![VAD](https://img.shields.io/badge/VAD-Silero_+_WeSpeaker-38bdf8?style=for-the-badge)](#核心特性--highlights)
[![Search](https://img.shields.io/badge/AI_Browser-Keenable_Pro-10b981?style=for-the-badge)](https://keenable.ai)
[![Tests](https://img.shields.io/badge/Tests-61_Passed-22c55e?style=for-the-badge)](#项目结构--project-structure)
[![License](https://img.shields.io/badge/License-Non--Commercial_%26_No--Competition-red?style=for-the-badge)](./LICENSE)

</div>

---

## 界面展示 / Visual Showcase

<p align="center">
  <img src="./docs/assets/hud_tactical.png" alt="J.A.R.V.I.S. Mark XCIX Tactical Cockpit" width="96%" />
</p>

| 战术驾驶舱（WebGL2 默认引擎） | 备用桌面 HUD（`--qt` PyQt6 引擎） |
| :---: | :---: |
| 体积光玻璃等离子球 · 3,200 神经粒子 · ACES 电影色调映射 · 实时声纹与延迟徽章 | 无边框斯塔克 HUD · 3D HoloCore · 悬浮球（`--orb`）· 头盔模式（`--helmet`） |

> 💡 项目内置 3 大视图模式：**战术（Tactical）** / **沉浸（Cinema）** / **大脑（Brain 力导向记忆图谱）**，以及 4 套主题：**斯塔克金青** / **白龙马幻彩** / **电弧青蓝** / **战备绯红**。

---

## 核心特性 / Highlights

| 模块 | 能力亮点 |
|---|---|
| 🎙️ **全双工语音 + 物理空格对讲机** | 短按 `Space`（< 180 ms）**瞬时打断**播报与推理；长按 `Space`（≥ 180 ms）进入**物理对讲机模式**，按住不断句、松开零等待立即识别发送（兼容中文输入法，且跳过声纹拦截）。 |
| ⚡ **22 kHz 本地神经语音（零网络延迟）** | 默认采用 `matcha-icefall-zh-baker` + `vocos-22khz-univ.onnx` 22,050 Hz 声码器 + 常驻低延迟 24 kHz 音频流，CPU 单句合成 **`56–165 ms`**；内置流式代码/JSON 吞噬器与英文科技词音译，彻底告别乱播报；支持右上角设置一键切换 `edge_tts`。 |
| 🛡️ **Silero 神经 VAD + 本人声纹锁定** | 集成 **Silero VAD**（0.61 MB）过滤风扇/键盘/背景杂音，自然停顿容忍 `850 ms`；集成 **WeSpeaker ResNet34**（25.3 MB）声纹模型，底部点击 `🔓 声纹` 说 3 句话即可锁定本人声音，屏蔽旁人/电视误触发。 |
| 🌐 **Keenable AI 浏览器 Pro（全栈）** | 完整对接 OpenAPI v0.1.88：**Pro 深度搜索 + 自动精读 Top 2 网页**、时光机历史快照（`/timemachine`）、Monitors v2 哨兵监控 CRUD、多跳并行情报档案（Markdown/HTML 导出），短追问自动衔接上轮主题并锚定年份。 |
| 🧠 **智能混合大模型路由** | `SmartLLMRouter` 自动优先级：**任意 OpenAI 兼容云端 API**（内置 Google Gemini、智谱 GLM-4-Flash、硅基流动、OpenRouter `:free`、Groq、DeepSeek、OpenAI 填法/预设） → **本地 Ollama RTX GPU 加速**（自动拉起） → 免费兜底。 |
| 👁️ **多模态识屏 · 文档 · 记忆图谱** | 一键截屏视觉问答 `/vision`、拖拽解析 PDF/Word/代码 `/doc`、SQLite WAL + FTS5 长期记忆库与可拖拽 **Memory Cortex 力导向图谱**、高危系统操作 `ActionGuard` 二次确认、全局热键 `Ctrl+Shift+J`。 |

---

## 性能实测 / Benchmarks

> 测试环境：Windows 11 · NVIDIA GeForce RTX 5060 Laptop GPU · Local `qwen2.5:7b` · CPU 4 线程语音推理

| 指标 | 优化前 | **Mark XCIX v5.6 实测** | 提升 |
|---|---|---|---|
| 中文语音识别（`SenseVoiceSmall INT8`） | 云端/慢模型 | **`70 – 157 ms`** | 本地离线、零网络抖动 |
| 闲聊首字延迟（`qwen2.5:7b` 热身） | ~3.5 s+ | **`250.0 ms`** | 智能跳过 16 个工具 Schema |
| 闲聊完整回复耗时 | ~5.8 s+ | **`469.0 ms`** | 提速 **12×+** |
| 语音合成单句耗时（`Matcha-Vocos 22kHz`） | `2,204 – 3,025 ms`（云端） | **`56.7 – 165.6 ms`** | 提速 **18× – 39×** |
| 声纹向量提取（`WeSpeaker 256-d`） | 无 | **`53.5 – 62.7 ms`** | 实时本人声纹校验 |
| 自动化单元测试覆盖 | 0 | **`61 passed in 9.67s`** | 100% 通过 |

---

## 系统架构 / Architecture

```mermaid
flowchart LR
    U["用户（麦克风 / 物理空格 / 文本 / 拖拽文件）"] --> REC["AudioRecorder\nSilero VAD + Space PTT + 尾音防回声"]
    REC --> VP["WeSpeaker ResNet34\n本人声纹锁定"]
    VP --> ASR["SenseVoiceSmall INT8\n中文高精识别 + 热词/幻觉过滤"]
    ASR --> ORCH["JarvisOrchestrator\n状态机 · 取消令牌 · 智能工具门控"]
    ORCH --> MEM["SQLite WAL + FTS5\n长期记忆图谱"]
    ORCH --> LLM["SmartLLMRouter\nGemini / DeepSeek / OpenAI ⇄ Ollama RTX"]
    ORCH --> WEB["Keenable AI Browser Pro\nSearch / Fetch / TimeMachine / Monitors v2"]
    ORCH --> CHK["SentenceChunker\n流式吞噬代码块/JSON + 首句极速切分"]
    CHK --> TTS["Matcha-Baker + Vocos 22kHz\n（可选 Edge TTS）"]
    TTS --> PLY["AudioPlayer\n常驻低延迟 24kHz 输出流"]
    ORCH --> UI["WebGL2 GLSL HUD + Brain UI\n（备用 PyQt6 / Orb / Helmet）"]
```

---

## 版本迭代全景 / Version Evolution

本项目严格遵循**零删除迭代原则**，每一个阶段均保留对应的 Git 标签（Tag）、源码与历史归档：

| 版本 | 代号 | 核心里程碑 | 归档 / 标签 |
|---|---|---|---|
| **v5.6.1** | **Candy XCIX** | 确立 **「糖果 (Candy)」** 为核心默认身份，新增根目录 `v1/`、非商禁赛协议、发布 12 个 GitHub Releases | `v5.6.1` |
| v5.6.0 | Mark XCIX | 禁用 WebView2 缓存、中文输入法安全空格双模式、一键启动脚本、中英双语旗舰文档与展示图 | `v5.6.0` |
| v5.5.0 | Mark XCIX | 物理空格键双模式（短按瞬时打断 / 长按 Push-to-Talk 松开即发）+ `/api/ptt/*` | `v5.5.0` |
| v5.4.0 | Mark XCIX | Silero 神经 VAD、WeSpeaker 声纹锁定、TTS 乱码与 ASR 幻觉根治、Keenable Pro 联网修复 | `v5.4.0` |
| v5.3.0 | Mark XCIX | 22 kHz 录音棚 Matcha-Baker + Vocos TTS、常驻低延迟 24 kHz 播放器、自适应 90 ms 语音打断 | `v5.3.0` |
| v5.2.0 | Mark XCIX | 本地离线神经 TTS、同音词正则纠偏、回声过滤、WebGL2 ACES 电影色调映射修复 | `v5.2.0` |
| v5.1.0 | Mark XCIX | 全双工打断续说、智能工具门控（250 ms 首字）、`🔊/🔇` 静音开关、清理 894 MB 冗余权重 | `v5.1.0` |
| v5.0.0 | Mark XCIX | WebGL2 体积光等离子球 + 3,200 粒子 + 白龙马灵感 Brain UI + SenseVoiceSmall | `v5.0.0` |
| v4.0.0 | Mark LXXXV | PyQt6 无边框斯塔克 HUD、Keenable v0.1.88 全栈、多模态识屏/文档、哨兵监控、ActionGuard | `v4.0.0` |
| v3.0.0 | Foundation | 模块化异步重构（`EventBus` / `StateMachine` / `MemoryStore` / `ToolRegistry` / 防泄密扫描） | `v3.0.0` |
| v2.0.0 | Cyan HUD | 青色科幻终端原型 | [`v2/`](./v2/) · `v2.0.0` |
| v1.0.0 | Prototype | 最初版单文件 PyQt5 语音助手 | [`v1/`](./v1/) · [`legacy/`](./legacy/) · `v1.0.0` |

> 完整更新细节请查看 [`CHANGELOG.md`](./CHANGELOG.md)。

---

## 快速开始 / Quick Start

### 1. 安装依赖

```powershell
git clone https://github.com/tangs666/Jarvis-voice-Assistant.git
cd Jarvis-voice-Assistant
python -m venv .venv
.\.venv\Scripts\pip.exe install -e ".[voice,vision]"
Copy-Item .env.example .env
```

### 2. 启动方式

```powershell
# 方式一：Windows 直接双击
.\启动贾维斯.bat

# 方式二：命令行启动 WebGL2 全息驾驶舱（默认）
.\.venv\Scripts\python.exe jarvis_gui.py

# 其他界面模式
.\.venv\Scripts\python.exe jarvis_gui.py --qt       # PyQt6 备用桌面 HUD
.\.venv\Scripts\python.exe jarvis_gui.py --orb      # 3D 迷你悬浮球
.\.venv\Scripts\python.exe jarvis_gui.py --helmet   # 全屏头盔 HUD
```

### 3. 接入 Google Gemini 或其他 API

点击右上角 **「设置」** → 填写以下任意 OpenAI 兼容接口 → 点 **「保存并热重载」**（无需改代码、无需重启）：

| 厂商 | 路由模式 | API Base URL | 模型名称示例 |
|---|---|---|---|
| **Google Gemini** | `auto` | `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-2.5-flash` |
| **智谱免费层** | `auto` | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` |
| **硅基流动免费模型** | `auto` | `https://api.siliconflow.cn/v1` | `Qwen/Qwen2.5-7B-Instruct` |
| **Groq / OpenRouter / DeepSeek / OpenAI** | `auto` | 界面「一键 LLM 预设」下拉框直接选择 | 自动填充 |
| **本地 Ollama（零费用）** | `ollama` | `http://localhost:11434` | `qwen2.5:7b` |

> 🔒 **安全提示**：真实密钥仅保存在本地 `.env` 与 `data/config.yaml`（均已加入 `.gitignore`），仓库内置 `scripts/check_secrets.py` 与 pre-commit 钩子防止误提交密钥。

---

## 常用快捷键与斜杠指令

| 操作 / 指令 | 功能 |
|---|---|
| `Space` 短按（< 180 ms） | 瞬时打断当前语音播报 / 生成 |
| `Space` 长按（≥ 180 ms） | 按住直接说话（松开零等待立即发送） |
| `Ctrl + Shift + J` | 全局呼出 / 隐藏悬浮球与主界面 |
| `🔓 声纹` / `🔒 声纹锁` | 录入本人 3 句声纹 / 开关声纹锁定 |
| `🔊 播报` / `🔇 已静音` | 一键开关语音播报 |
| `/search` · `/pro` · `/fetch` | Keenable 实时搜索 / Pro 深度搜索 / 网页精读 |
| `/research` · `/dossier` | 深度调研 / 生成本地 Markdown+HTML 情报档案 |
| `/timemachine <YYYY-MM-DD> <目标>` | 时光机历史快照检索 |
| `/monitors` · `/briefing` · `/gpu` | 哨兵监控 / 早间简报 / 硬件体检 |
| `/vision` · `/doc <路径>` · `/help` | 屏幕视觉 / 解析本地文档 / 查看全部指令 |

---

## 项目结构 / Project Structure

```text
Jarvis-voice-Assistant/
├── src/jarvis/
│   ├── audio/          # SenseVoice ASR · Silero/Adaptive VAD · WeSpeaker 声纹 · Matcha-Vocos TTS · PTT
│   ├── core/           # EventBus · StateMachine · CancellationToken · Orchestrator
│   ├── llm/            # SmartLLMRouter · Ollama RTX · OpenAI Compatible (Gemini/DeepSeek/...)
│   ├── web/            # Keenable AI Browser OpenAPI v0.1.88 & Multi-Hop Researcher
│   ├── tools/          # 16+ Native & Fenced Tool Registry
│   ├── memory/         # SQLite WAL + FTS5 Long-Term Memory & Personas
│   ├── vision/         # Screen Vision & PDF/Word/Code Document Reader
│   ├── os_control/     # Windows App Launcher · Volume · ActionGuard · Global Hotkey
│   ├── web_ui/         # Mark XCIX WebGL2 GLSL Cockpit & Brain Graph Server
│   └── ui/             # Mark LXXXV PyQt6 Cockpit / Floating Orb / Helmet HUD
├── config/             # Default YAML configuration
├── docs/assets/        # Showcase banner & HUD screenshots
├── scripts/            # Secret scanner (pre-commit hook)
├── tests/              # 61 automated unit & integration tests
├── v1/                 # Preserved original v1.0 prototype
├── v2/                 # Preserved original v2.0 HUD prototype
├── legacy/             # Preserved v1.0 & v2.0 prototypes archive
├── CHANGELOG.md        # Complete bilingual version history
├── README_EN.md        # Full English documentation
└── 启动贾维斯.bat       # One-click Windows launcher
```

---

## 📜 开源协议与使用限制（禁止商用 · 禁止参赛）

> [!CAUTION]
> **本项目采用《非商业且禁止参赛使用许可协议》（Copyright © 2026 tangs666），详见 [`LICENSE`](./LICENSE)：**
> - ✅ **允许**：保留作者署名（`tangs666`）与原始仓库链接的前提下，用于**个人学习、研究与非营利本地实验**。
> - ❌ **严禁商用**：未经作者书面授权，禁止转售、有偿部署、SaaS/收费 API、商业产品集成、代做/付费教程或任何盈利性变现。
> - ❌ **严禁参赛**：未经作者书面授权，禁止用于任何**学科竞赛、挑战杯、互联网+、黑客松（Hackathon）、创新创业大赛、商业路演、毕业设计或课程评比提交**。
> - 如需商业或赛事授权，请通过 GitHub Issues 联系原作者 `tangs666`。

---

<div align="center">

**License**: [Non-Commercial & Non-Competition License](./LICENSE) · Copyright © 2026 tangs666

</div>
