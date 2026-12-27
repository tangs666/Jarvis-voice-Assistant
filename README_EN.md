<div align="center">

<img src="./docs/assets/hero_banner.png" alt="J.A.R.V.I.S. Mark XCIX Hero Banner" width="100%" />

# ◈ Candy (糖果) · J.A.R.V.I.S.-Style AI Voice Cockpit (Mark XCIX)

**Her name is Candy (糖果) — J.A.R.V.I.S.-Style Holographic Voice Cockpit · WebGL2 Plasma Core · 22 kHz Local Neural TTS · Voiceprint Lock · Keenable AI Browser Pro**

> 💫 **Core Identity**: **Candy (糖果)** is the assistant's core given name and soul; *"J.A.R.V.I.S.-style"* describes the holographic Iron-Man cockpit experience and architecture. `candy` is the default persona (with optional switchable Butler / Architect / Researcher modes).

[简体中文](./README.md) | **English** | [CHANGELOG](./CHANGELOG.md)

[![Identity](https://img.shields.io/badge/Core_Name-Candy_糖果-ff6b9d?style=for-the-badge)](#highlights)
[![Version](https://img.shields.io/badge/Version-v8.5.0_Mark_XCIX-f5b041?style=for-the-badge)](./CHANGELOG.md)
[![Python](https://img.shields.io/badge/Python-3.11+-00e5ff?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![UI](https://img.shields.io/badge/UI-WebGL2_GLSL_+_PyQt6-9370ff?style=for-the-badge)](#visual-showcase)
[![ASR](https://img.shields.io/badge/ASR-SenseVoiceSmall_INT8-00ff9d?style=for-the-badge)](#benchmarks)
[![TTS](https://img.shields.io/badge/TTS-Matcha_Vocos_22kHz-ff9f43?style=for-the-badge)](#benchmarks)
[![VAD](https://img.shields.io/badge/VAD-Silero_+_WeSpeaker-38bdf8?style=for-the-badge)](#highlights)
[![Search](https://img.shields.io/badge/AI_Browser-Keenable_Pro-10b981?style=for-the-badge)](https://keenable.ai)
[![Tests](https://img.shields.io/badge/Tests-364_Passed-22c55e?style=for-the-badge)](#project-structure)
[![License](https://img.shields.io/badge/License-Non--Commercial_%26_No--Competition-red?style=for-the-badge)](./LICENSE)

</div>

---

## Latest v8.5.0 Showcase (Flicker-Free Orb · Permanent Deduplicated Memory · Auto-Growing 3D Brain)

<p align="center">
  <img src="./docs/assets/releases/v8.5.0_hero_showcase.png" alt="Candy Mark XCIX v8.5.0 Hero Showcase" width="100%" />
</p>

> 📌 **[View v8.5.0 Release Notes & Full-Res Captures](https://github.com/tangs666/Jarvis-voice-Assistant/releases/tag/v8.5.0)** · **`364 passed / 0 failed`** · `0` secret leaks

| Memory N = 12 (43 Somas / 1,269 Branches) | Memory N = 60 (103 Somas / 2,086 Branches) |
| :---: | :---: |
| <img src="./docs/assets/releases/v8.5.0_neuron_12.png" alt="3D Brain Neuron Growth N=12" width="100%" /> | <img src="./docs/assets/releases/v8.5.0_neuron_60.png" alt="3D Brain Neuron Growth N=60" width="100%" /> |

| Memory N = 150 (160 Somas / 3,120 Branches) | Fiber Core N = 150 (960 Fibers / 521 Synapses) |
| :---: | :---: |
| <img src="./docs/assets/releases/v8.5.0_neuron_150.png" alt="3D Brain Neuron Growth N=150" width="100%" /> | <img src="./docs/assets/releases/v8.5.0_fiber_150.png" alt="3D Brain Fiber Core N=150" width="100%" /> |

---

## v8.0.0 Live Desktop Showcase & Demo Video

<p align="center">
  <img src="./docs/assets/releases/v8.0.0_hero_showcase.png" alt="Candy Mark XCIX v8.0.0 Hero Showcase" width="100%" />
</p>

> 🎬 **Full Demo Video**: [`docs/assets/releases/v8.0.0_demo.mp4`](./docs/assets/releases/v8.0.0_demo.mp4) (`1280×720` H.264, `0.65 MB`) · **[View / Download on v8.0.0 Release](https://github.com/tangs666/Jarvis-voice-Assistant/releases/tag/v8.0.0)**

| Asset-Driven 6-State Nebula Orb (Live RMS) | Live QQNT Electron Draft → Confirmed Send |
| :---: | :---: |
| <img src="./docs/assets/releases/v7.7.0_orb_demo.gif" alt="Floating Orb Live Loop" width="320" /> | <img src="./docs/assets/releases/v8.0.0_qqnt_live.png" alt="QQNT Live Draft and Send" width="520" /> |

<p align="center">
  <img src="./docs/assets/releases/v7.9.0_douyin_live.png" alt="Native Douyin Desktop Search for vivo手机" width="90%" />
</p>

> Launchers: `启动贾维斯_v2.bat` (Full Dashboard + mutually-exclusive Floating Orb), `启动贾维斯_v2_麦克风测试.bat` (Live Mic RMS probe), `启动贾维斯.bat` (Legacy launcher preserved).

---

## Visual Showcase

<p align="center">
  <img src="./docs/assets/hud_tactical.png" alt="J.A.R.V.I.S. Mark XCIX Tactical Cockpit" width="96%" />
</p>

| Tactical Cockpit (Default WebGL2 Engine) | Fallback Desktop HUD (`--qt` PyQt6 Engine) |
| :---: | :---: |
| Volumetric glass-plasma orb · 3,200 neural particles · ACES filmic tone-mapping · Live latency badges | Frameless Stark HUD · 3D HoloCore · Floating Orb (`--orb`) · Helmet Overlay (`--helmet`) |

> Switch smoothly between **Tactical**, **Cinema**, and **Brain (Force-Directed Memory Graph)** views with 4 built-in themes: **Stark Gold**, **BaiLongma Iridescent**, **Arc Cyan**, and **Combat Red**.

---

## Highlights

| Subsystem | Capabilities |
|---|---|
| 🎙️ **Full-Duplex Voice + Physical Spacebar PTT** | Short-tap `Space` (< 180 ms) for **instant barge-in**; hold `Space` (≥ 180 ms) for **Push-to-Talk** (bypass VAD pauses, release for zero-wait transcription & submit, IME-safe, immune to background noise). |
| ⚡ **22 kHz Studio Local Neural TTS** | Offline `matcha-icefall-zh-baker` + `vocos-22khz-univ.onnx` with persistent low-latency 24 kHz output stream (**`56–165 ms`** per sentence on CPU). Streaming code/JSON suppression + tech-term transliteration prevent garbled speech. Switchable to `edge_tts` in Settings. |
| 🛡️ **Silero Neural VAD + Voiceprint Lock** | **Silero VAD** (0.61 MB) filters fan/keyboard/TV noise with natural `850 ms` pause tolerance. **WeSpeaker ResNet34** (25.3 MB) enrolls your voice in 3 utterances and ignores bystander speech. |
| 🌐 **Keenable AI Browser Pro (Full OpenAPI v0.1.88)** | Pro real-time web search + automatic deep-read of top 2 URLs, Time Machine snapshots (`/timemachine`), Monitors v2 CRUD, multi-hop Markdown/HTML dossiers, and context-aware year-anchored follow-up queries. |
| 🧠 **Smart Hybrid LLM Router** | Priority failover: **Any OpenAI-compatible Cloud API** (Google Gemini, Zhipu GLM-4-Flash, SiliconFlow, OpenRouter `:free`, Groq, DeepSeek, OpenAI) → **Local Ollama RTX GPU** (auto-launched) → free fallback. |
| 👁️ **Vision · Docs · Memory Cortex** | Screen vision `/vision`, drag-and-drop PDF/Word/code reader `/doc`, SQLite WAL + FTS5 long-term memory with interactive force-directed graph, `ActionGuard` confirmation cards, and `Ctrl+Shift+J` global hotkey. |

---

## Benchmarks

> Test rig: Windows 11 · NVIDIA GeForce RTX 5060 Laptop GPU · Local `qwen2.5:7b` · 4-thread CPU speech stack

| Metric | Before | **Mark XCIX v5.6 Measured** | Gain |
|---|---|---|---|
| Mandarin/Mixed ASR (`SenseVoiceSmall INT8`) | Cloud / slow | **`70 – 157 ms`** | 100% local & offline |
| Warm First-Token Latency (`qwen2.5:7b`) | ~3.5 s+ | **`250.0 ms`** | Smart tool gating |
| Warm Full Casual Reply | ~5.8 s+ | **`469.0 ms`** | **12×+** faster |
| TTS Synthesis (`Matcha-Vocos 22kHz`) | `2,204 – 3,025 ms` (Cloud) | **`56.7 – 165.6 ms`** | **18× – 39×** faster |
| Voiceprint Extraction (`WeSpeaker 256-d`) | — | **`53.5 – 62.7 ms`** | Real-time lock |
| Automated Test Suite | 0 | **`61 passed in 9.67s`** | Full green |

---

## Architecture

```mermaid
flowchart LR
    U["User (Mic / Spacebar / Text / Drop File)"] --> REC["AudioRecorder\nSilero VAD + Space PTT + Echo Guard"]
    REC --> VP["WeSpeaker ResNet34\nVoiceprint Lock"]
    VP --> ASR["SenseVoiceSmall INT8\nASR + Homophone & Noise Filter"]
    ASR --> ORCH["JarvisOrchestrator\nStateMachine · CancelToken · Smart Tool Gate"]
    ORCH --> MEM["SQLite WAL + FTS5\nMemory Cortex"]
    ORCH --> LLM["SmartLLMRouter\nGemini / DeepSeek / OpenAI ⇄ Ollama RTX"]
    ORCH --> WEB["Keenable AI Browser Pro\nSearch / Fetch / TimeMachine / Monitors v2"]
    ORCH --> CHK["SentenceChunker\nCode/JSON Swallower + Fast First Chunk"]
    CHK --> TTS["Matcha-Baker + Vocos 22kHz\n(Optional Edge TTS)"]
    TTS --> PLY["AudioPlayer\nPersistent 24kHz Low-Latency Stream"]
    ORCH --> UI["WebGL2 GLSL HUD + Brain UI\n(Fallback PyQt6 / Orb / Helmet)"]
```

---

## Version Evolution

Every milestone is permanently preserved via Git tags and `legacy/` + `v2/` archives (nothing deleted):

| Version | Codename | Highlights | Archive / Tag / Notes |
|---|---|---|---|
| **v8.5.0** | **Mark XCIX** | **Flicker-free WebGL2 tactical orb (no backdrop-filter / 1280px cap / auto-pause), deduplicated permanent memory, auto-growing 3D neural brain (28→160 somas, 364 Passed)** | [`v8.5.0`](./docs/releases/v8.5.0.md) |
| v8.4.0 | Mark XCIX | Dual-mode 3D Brain overhaul (Fiber Core 480 fibers + Neuron Network 28 somas / 1,169 branches), verified targeted clear & anti-hallucination (359 Passed) | [`v8.4.0`](./docs/releases/v8.4.0.md) |
| v8.3.0 | Mark XCIX | Vector + FTS5/RRF hybrid memory recall, local `/archive` docs, WebGL2 3D brain + Bloom recall light-flow, `/diag pack` telemetry (350 Passed) | [`v8.3.0`](./docs/releases/v8.3.0.md) |
| v8.2.0 | Mark XCIX | Native Douyin single-path search, window query normalization, QQ tray/login-window guards, voice fragment dedup & anti-self-interrupt | [`v8.2.0`](./docs/releases/v8.2.0.md) |
| v8.1.0 | Full-Duplex | Full-duplex upgrade Stages 0–4: streaming partial (850ms flush + 300ms pre-roll), 6s hold Q&A, 3-state input ledger, opt-in speculative exec & continuous vision | [`v8.1.0`](./docs/releases/v8.1.0.md) |
| v8.0.0 | Mark XCIX | Electron QQNT zero-UIA support, blue/green Send pill detection, 3-stage contact selection, live-verified draft/send + **demo video** | [`v8.0.0`](./docs/releases/v8.0.0.md) |
| v7.9.0 | Mark XCIX | Live-verified native Douyin desktop search, whitelist `Title (proc.exe)` fix, stale-confirm guard, Dashboard ↔ Orb mutual exclusion | [`v7.9.0`](./docs/releases/v7.9.0.md) |
| v7.8.0 | Mark XCIX | Full Dashboard restoration (shared profile), `<20ms` speech interrupt, clean TTS sanitizer, deterministic Bilibili/Douyin routing | [`v7.8.0`](./docs/releases/v7.8.0.md) |
| v7.7.0 | UI v2 | Approved asset-driven 6-state WebGL orb (5,200 particles), live mic RMS, PyQt6/PySide6 DLL & GBK launcher fixes | [`v7.7.0`](./docs/releases/v7.7.0.md) |
| v7.5.0 | Hardening | Strict `.exe` launcher, 15s/20s timeouts, password default-deny, `focusd-island.exe` coexistence & 3 UI previews | [`v7.5.0`](./docs/releases/v7.5.0.md) |
| v7.0.0 | GUI Agent v7 | 5-layer architecture (`sensing`→`planner`→`executor`→`verifier`→`audit`), 3 startup modes, safety guardrails | [`v7.0.0`](./docs/releases/v7.0.0.md) |
| v6.3.1 | Mark XCIX | Real Edge CDP control, Sky-class offline WinRT OCR, zero-hallucination direct action router, safe chat drafts | [`v6.3.1`](./docs/releases/v6.3.1.md) |
| v5.6.1 | Candy XCIX | Promoted **Candy (糖果)** to core default identity, explicit `v1/` archive, Non-Commercial & Non-Competition License, 12 GitHub Releases | [`v5.6.1`](./docs/releases/v5.6.1.md) |
| v5.6.0 | Mark XCIX | No-store WebView2 middleware, IME-safe Spacebar PTT, one-click launcher, bilingual flagship docs & visuals | [`v5.6.0`](./docs/releases/v5.6.0.md) |
| v5.5.0 | Mark XCIX | Physical Spacebar dual-action (short-tap interrupt / long-press PTT) + `/api/ptt/*` | [`v5.5.0`](./docs/releases/v5.5.0.md) |
| v5.4.0 | Mark XCIX | Silero VAD, WeSpeaker Voiceprint Lock, TTS/ASR anti-garble overhaul, Keenable Pro search fix | [`v5.4.0`](./docs/releases/v5.4.0.md) |
| v5.3.0 | Mark XCIX | 22 kHz Matcha-Baker + Vocos TTS, persistent 24 kHz low-latency AudioPlayer, 90 ms adaptive barge-in | [`v5.3.0`](./docs/releases/v5.3.0.md) |
| v5.2.0 | Mark XCIX | Local neural TTS, regex hotwords, post-TTS echo guard, WebGL2 ACES filmic shader fix | [`v5.2.0`](./docs/releases/v5.2.0.md) |
| v5.1.0 | Mark XCIX | Full-duplex barge-in carry-over, smart tool gating (`250 ms` TTFT), mute toggle, 894 MB cleanup | [`v5.1.0`](./docs/releases/v5.1.0.md) |
| v5.0.0 | Mark XCIX | WebGL2 volumetric plasma orb + 3,200 particles + Brain UI + SenseVoiceSmall | [`v5.0.0`](./docs/releases/v5.0.0.md) |
| v4.0.0 | Mark LXXXV | PyQt6 Stark HUD, full Keenable v0.1.88, vision/doc tools, Sentinel, ActionGuard | [`v4.0.0`](./docs/releases/v4.0.0.md) |
| v3.0.0 | Foundation | Clean async architecture (`src/jarvis/`), SQLite FTS5, EventBus, secret scanner | [`v3.0.0`](./docs/releases/v3.0.0.md) |
| v2.0.0 | Cyan HUD | Original Cyan HUD terminal prototype | [`v2/`](./v2/) · [`v2.0.0`](./docs/releases/v2.0.0.md) |
| v1.0.0 | Prototype | Original single-file PyQt5 voice assistant | [`v1/`](./v1/) · [`v1.0.0`](./docs/releases/v1.0.0.md) |

See [`CHANGELOG.md`](./CHANGELOG.md) for full bilingual release notes.

---

## Quick Start

```powershell
git clone https://github.com/tangs666/Jarvis-voice-Assistant.git
cd Jarvis-voice-Assistant
python -m venv .venv
.\.venv\Scripts\pip.exe install -e ".[voice,vision]"
Copy-Item .env.example .env

# Launch default WebGL2 cockpit (or double-click 启动贾维斯.bat on Windows)
.\.venv\Scripts\python.exe jarvis_gui.py

# Alternative UI modes
.\.venv\Scripts\python.exe jarvis_gui.py --qt
.\.venv\Scripts\python.exe jarvis_gui.py --orb
.\.venv\Scripts\python.exe jarvis_gui.py --helmet
```

### Connecting Google Gemini or Any OpenAI-Compatible API

Open **Settings (`设置`)** → fill in the fields → click **Save & Hot Reload**:

| Provider | Mode | Base URL | Example Model |
|---|---|---|---|
| **Google Gemini** | `auto` | `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-2.5-flash` |
| **Zhipu Free Tier** | `auto` | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` |
| **SiliconFlow Free** | `auto` | `https://api.siliconflow.cn/v1` | `Qwen/Qwen2.5-7B-Instruct` |
| **Groq / OpenRouter / DeepSeek / OpenAI** | `auto` | Select from the built-in Preset dropdown | Auto-filled |
| **Local Ollama (Free)** | `ollama` | `http://localhost:11434` | `qwen2.5:7b` |

> 🔒 Real API keys live strictly in local `.env` and `data/config.yaml` (both gitignored). `scripts/check_secrets.py` + pre-commit hook guard against accidental commits.

---

## Controls & Slash Commands

| Control / Command | Action |
|---|---|
| Short-tap `Space` (< 180 ms) | Instant barge-in / stop playback & generation |
| Hold `Space` (≥ 180 ms) | Push-to-Talk (release to transcribe & send instantly) |
| `Ctrl + Shift + J` | Global summon / toggle Floating Orb |
| `🔓 声纹` / `🔒 声纹锁` | 3-sentence voiceprint enrollment / lock toggle |
| `🔊 播报` / `🔇 已静音` | Instant TTS mute toggle |
| `/search` · `/pro` · `/fetch` | Keenable realtime / Pro search / page extraction |
| `/research` · `/dossier` | Deep research / export Markdown+HTML dossier |
| `/timemachine <YYYY-MM-DD> <target>` | Historical web snapshot query |
| `/monitors` · `/briefing` · `/gpu` | Monitors v2 / Morning Briefing / Hardware Diagnostics |
| `/vision` · `/doc <path>` · `/help` | Screen vision / local docs / full command list |

---

## Project Structure

```text
Jarvis-voice-Assistant/
├── src/jarvis/         # Modular async runtime (audio, core, llm, web, tools, memory, vision, os_control, web_ui, ui)
├── config/             # Default YAML config
├── docs/assets/        # Showcase banner & screenshots
├── scripts/            # Secret scanner & pre-commit guard
├── tests/              # 61 automated unit & integration tests
├── v1/                 # Preserved original v1.0 prototype
├── v2/                 # Preserved original v2.0 HUD prototype
├── legacy/             # Preserved v1.0 & v2.0 prototypes archive
├── CHANGELOG.md        # Complete bilingual version history
├── README.md           # Chinese documentation
└── 启动贾维斯.bat       # One-click Windows launcher
```

---

## 📜 License & Usage Restrictions (No Commercial / No Competition Use)

> [!CAUTION]
> **This repository is licensed under the Non-Commercial & Non-Competition License (Copyright © 2026 tangs666). See [`LICENSE`](./LICENSE) for full bilingual terms:**
> - ✅ **Allowed**: Personal learning, research, and non-profit local experimentation with clear attribution (`tangs666` + original repo link).
> - ❌ **NO Commercial Use**: Resale, paid deployment, SaaS/API monetization, commercial product integration, paid tutoring/freelancing, or any revenue-generating use is strictly prohibited without prior written consent.
> - ❌ **NO Competition / Contest Submission**: Submitting or adapting this project for any hackathon, competition, contest, "Challenge Cup", "Internet+", commercial pitch, graded capstone/graduation project, or academic award evaluation is strictly prohibited without prior written consent.
> - Contact `tangs666` via GitHub Issues for written authorization.

---

<div align="center">

**License**: [Non-Commercial & Non-Competition License](./LICENSE) · Copyright © 2026 tangs666

</div>
