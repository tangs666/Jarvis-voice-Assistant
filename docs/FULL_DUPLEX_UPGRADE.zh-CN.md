# Jarvis 全双工增量升级与云电脑实测记录

日期：2026-12-25  
原项目版本：`554f8a5fd77915f40350f08101ce1384ae7ae926`

## 1. 这轮做到了什么

这不是把项目重写成另一个助手，而是在原有音频、Orchestrator 和 GUI Agent 架构上做了三组可独立回退的增量改造：

1. **录音和 ASR 解耦**：识别变慢时，录音线程仍继续收帧和分句；旧监听器识别结果不会进入新会话。
2. **播报回声治理**：能量只创建“插话候选”，不再必然打断；结合当前 TTS 文本、流式临时识别或最终识别确认真人插话。
3. **执行中语音软暂停**：GUI 任务运行中检测到用户说话，只暂停下一步动作，不硬取消任务；改口仍使用原有改派流程。

另外补齐了 `sherpa-onnx` 语音依赖、SenseVoice 自动 CPU 线程数、模型一键下载脚本和真实 PCM 基准脚本。

**当前状态是“全双工基础链路的第一阶段”，不是已经达到电影贾维斯或 OpenAI 内部语音系统的完整效果。** 真机声学回声消除、真正的增量 ASR 和说话中预备动作仍是后续工作。

## 2. 参考项目与实际借鉴点

| 项目 | 核实版本 | 这轮借鉴什么 | 没有照搬什么 |
|---|---|---|---|
| [Open Skydive](https://github.com/Valen-Team/open-skydive) | `3f4dbd34aea51098aaf75a22dc0d88f8c45a2c00` | TTS 回声候选、临时/最终文本门控、停止播放后清空旧音频 | 不引入其完整 Electron 应用 |
| [MiniSkydive（南京大学 MiG 团队）](https://github.com/MiG-NJU/MiniSkydive) | `3979e60fe35ad90b97a7f3c2ac1d9ec3cab85453` | 执行中软暂停、说话中监听、修正后作废旧计划 | 不把离线 SenseVoice 误称为真正增量 ASR，不直接照搬其运行时 |
| [AnyDive（京东）](https://github.com/jd-opensource/AnyDive) | `a28feb8ffe4f69cf31aec119ef94d5955e03fdb5` | 回声归一化、子串/bigram 相似度、短文本保护、改派上下文 | 不把每次插话都当新任务，也不改变现有 GUI 总架构 |

MiniSkydive 的本地 SenseVoice 实现仍属于整句推理。Jarvis 当前也一样：**Vosk 后端可用临时文本提前确认；SenseVoice 后端以最终整句识别作为兜底确认。**

## 3. 具体代码改动

### 3.1 ASR 不再阻塞录音消费

文件：`src/jarvis/audio/recorder.py`

- 新增独立 `JarvisASRWorker`。
- 最多暂存 8 个待识别语音段，防止慢识别无限积累延迟。
- 队列满时丢弃最旧片段并记录计数，优先跟进用户最新表达。
- 每次启动/停止监听更新 generation；停止后才完成的旧识别直接丢弃。
- PTT 和连续监听共用后台识别入口。
- 测试直接注入单帧时保留同步路径，便于确定性单元测试；真实 `start()` 必走异步工作者。

解决问题：原链路在 `_process_frame_once()` 中同步执行 ASR。实测 5.592 秒音频一次识别约 0.23–0.37 秒，如果识别更慢，录音消费会被同等时间卡住。

### 3.2 TTS 回声不再被直接当作用户命令

文件：

- `src/jarvis/audio/player.py`
- `src/jarvis/audio/recorder.py`
- `src/jarvis/core/orchestrator.py`
- `src/jarvis/config.py`

流程：

1. 播放器提供当前播报文本和最近最多 4 句文本。
2. 麦克风能量达到阈值时，只建立插话候选并保留 pre-roll，不立即停播报。
3. Vosk 有临时文本时，达到最小有效字符且不像 TTS 回声即可提前打断。
4. 没有临时文本的后端继续收完这一句，最终 ASR 后再确认。
5. 最终文本若与播报内容相同、为其子串或 bigram 相似度达到阈值，则丢弃，不停止播报、不提交大模型。
6. “停一下”等纯停止命令优先处理，不创建新对话轮次。

新增配置：

```yaml
audio:
  echo_suppression_enabled: true
  echo_similarity_threshold: 0.80
  barge_in_min_chars: 2
```

需要回退到旧的纯能量行为时，可将 `echo_suppression_enabled` 设为 `false`。这只是排障开关，不建议日常关闭。

### 3.3 执行中说话采用软暂停，而非硬取消

文件：

- `src/jarvis/audio/recorder.py`
- `src/jarvis/gui_agent/task_manager.py`
- `src/jarvis/core/orchestrator.py`

行为：

- VAD 确认开始说话且 GUI 任务正在运行时，触发 `suspend_for_speech()`。
- 当前正在执行的不可中断系统调用无法凭空撤回，但**下一步动作会等待**。
- 说话结束后保留 350 ms 识别/修正宽限期。
- 新指令到达后解除软暂停；“改成……”继续走原有 `_pending_correction` 和重新规划。
- 没有有效新指令时自动继续，避免被一阵噪声永久暂停。
- 真正的“停止/算了”仍走原急停，不削弱安全边界。

### 3.4 依赖、模型和 CPU

- `requirements-voice.txt` 与 `pyproject.toml` 增加 `sherpa-onnx>=1.12.17,<3`。
- SenseVoice 默认根据可用 CPU/affinity 自动选 1–4 线程，也可通过 `asr.num_threads` 固定。
- `scripts/setup_voice_models.py`：下载并校验 SenseVoice、Silero 和官方中文样本；重复运行会跳过完整文件。
- `scripts/benchmark_full_duplex.py`：真实模型、真实 VAD、真实 ASR 队列的无硬件基准。

## 4. 云电脑真实测试

环境：Linux、Python 3.12.11、2 个可用 CPU 核、无 NVIDIA GPU、无实体麦克风/扬声器。

### 4.1 测试数量

| 阶段 | 通过 | 失败 | 跳过 | 说明 |
|---|---:|---:|---:|---|
| 原版基线 | 145 | 39 | 9 | 包含 3 个未安装 PySide6 的可选 UI 测试失败 |
| 最终完整回归 | 156 | 36 | 9 | 新增 8 项全通过；安装 UI 可选依赖后原 3 项也通过 |
| 最终语音与软暂停专项 | 25 | 2 | 3 | 2 项为原声纹环境和无实体麦克风问题 |

剩余 36 项均不是这轮新增失败，主要来自 Windows 桌面、QQ/微信、屏幕感知和实体音频设备假设。云电脑明确拒绝这些 GUI 动作，没有伪报“真机操控成功”。

### 4.2 真实模型结果

官方样本：`test-zh.wav`，16 kHz，5.592 秒。  
识别文本：`开饭时间早上9点至下午5点。`

最后一次可复现脚本结果：

| 指标 | 实测值 |
|---|---:|
| SenseVoice 模型加载 | 2537.4 ms |
| 直接 ASR 第 1/2/3 次 | 260.9 / 229.1 / 227.3 ms |
| 语音开始事件 | 47.5 ms |
| 语音结束/分句事件 | 142.6 ms |
| 完整 PCM→VAD→队列→ASR 文本 | 352.5 ms |
| 丢弃语音段 | 0 |

这些时间来自**快速送入内存 PCM 帧的计算链路**，不是按真实时间播放麦克风测得的端到手延迟，也不包含用户说完话的自然时间和真实声卡延迟。

另一次直接实测中，三次 ASR 为 366.4 / 312.0 / 298.8 ms；波动属于正常 CPU 预热和负载差异。

### 4.3 新增回归场景

- ASR 被人为阻塞时，第二句话仍能被分句并入队。
- 停止监听后，旧 ASR 结果不会提交。
- 播报自己的原话不会打断，也不会成为新命令。
- 最终识别确认非回声后，先打断再提交。
- 非回声临时文本可提前打断。
- 最终识别为“停一下”时停止播报，但不创建新轮次。
- 小幅 ASR 错字仍能判为回声。
- 执行中语音软暂停不取消任务，并能自动解除。

## 5. 在本机直接运行

Windows PowerShell，在项目根目录：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[voice,ui-v2,dev]"
.\.venv\Scripts\python.exe scripts\setup_voice_models.py
.\.venv\Scripts\python.exe scripts\benchmark_full_duplex.py --expect "开饭时间早上9点至下午5点。"
.\.venv\Scripts\python.exe -m jarvis --v2
```

说明：

- 模型约 229 MiB，首次下载需要等待；模型目录被 Git 忽略，不包含在补丁里。
- `--mic-test` 主要是麦克风反应界面测试，不等于完整 ASR 任务链路。
- 正常启动后在界面中开启聆听；具体常驻/手动行为仍遵循原项目设置。
- 云电脑使用 `QT_QPA_PLATFORM=offscreen` 做 UI 子进程测试；Windows 本机不需要这个变量。

运行测试：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

如使用补丁：

```powershell
git apply --check Jarvis-full-duplex.patch
git apply Jarvis-full-duplex.patch
```

## 6. 本机真机验收清单

建议每项录屏并保留日志，不用密码框、不自动发消息。

1. **长播报不自断**：让助手连续播报 30–60 秒，用户保持安静；不应生成重复命令。
2. **明确停止**：播报中说“停一下”；应停止且不再向大模型提交该句。
3. **自然改口**：播报中说“别找这个了，改成搜索今天天气”；应停止旧播报并只执行新意图。
4. **执行中改派**：用 QQ“我的手机/我的电脑”会话做草稿测试；执行中说“等一下，改成……”，不自动发送。
5. **噪声与电视**：播放别人讲话、风扇和音乐；观察是否误暂停或误触发，记录误报。
6. **快速停止再启动**：一句话识别中停止聆听，再启动说新命令；旧文本不得出现。
7. **连续追问**：围绕同一任务补充条件，确认不会每句都开成无关新任务。
8. **耳机/外放分别测**：文本回声门控不是声学 AEC，外放难度更高，两种都要记录。

建议记录四个时间：VAD 开始、候选建立、确认打断、最终文本；不要只凭主观“感觉快”。

## 7. 下一阶段升级顺序

### P1：真正的增量 ASR + SenseVoice 终稿

- 引入 sherpa-onnx Online Zipformer 等流式中文模型做临时文本。
- SenseVoice 保留为最终高精度纠错。
- 每个 partial 携带 revision/epoch；旧 revision 不更新 UI、不触发动作。
- 目标：现在只有 Vosk 能提前确认，升级后本地中文主链路也能提前确认。

### P1：真正的声学回声消除 AEC

- 当前方案是文本回声门控，不能代替 WebRTC AEC3 或操作系统 AEC。
- 需要采集扬声器参考信号、处理时钟漂移和播放缓冲延迟。
- 先用“安静播报不自断 + 外放真人插话可识别”建立数据集，再接入 AEC，避免直接堆库。

### P2：MiniSkydive 式预备动作，但严格限制风险

- 只对稳定 partial 做只读、可撤销预备，例如重新看屏幕、查询窗口、准备搜索词。
- 不根据 partial 自动发送消息、不点高风险按钮。
- 新 partial、最终文本、截图发生变化时作废旧预备结果。
- 字符输入采用逐字符可中止方式，不能像一次性粘贴那样假装可以中途撤回。

### P2：更细的插话语义

沿用 AnyDive 的方向区分：替换旧任务、补充当前任务、继续、纯停止、独立新任务。先用现有规则覆盖高频中文，再考虑小模型分类；不能让自由文本分类绕过发送确认。

### P2/P3：首音延迟与指标面板

- 现有按句 TTS 继续保留，单独测量文本首字→合成完成→播放器出声。
- 记录 ASR、LLM 首 token、TTS 首音、确认打断的 p50/p95，而非只显示单次最好成绩。
- 在真实 Windows + 常用麦克风/扬声器上形成设备矩阵。

## 8. 明确未宣称完成的内容

- 未在云电脑验证实体麦克风、扬声器、声学回声和真实打断听感。
- 未验证 Windows 上 QQ/微信的真实窗口操控；云电脑会显式拒绝。
- 未接入 WebRTC AEC3。
- 未把 SenseVoice 变成真正流式 ASR。
- 未实现任意 partial 的自动执行或自动发送。
- 未重写原项目架构，也未修改其既有 UI 视觉方向。
