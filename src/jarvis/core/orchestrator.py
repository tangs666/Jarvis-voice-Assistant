"""Master async orchestrator for J.A.R.V.I.S. Mark LXXXV."""

from __future__ import annotations

import asyncio
import datetime
import json
import re
import threading
import time
from typing import Any

from jarvis.audio.asr import ASREngine, NullASR, create_asr_engine
from jarvis.audio.chunker import SentenceChunker
from jarvis.audio.player import AudioPlayer
from jarvis.audio.recorder import AudioRecorder, _normalize_echo_text
from jarvis.audio.sfx import StarkSFX
from jarvis.audio.tts import TTSEngine, create_tts_engine
from jarvis.audio.vad import AudioFrameMetrics
from jarvis.audio.voiceprint import VoiceprintVerifier
from jarvis.config import AppConfig, save_user_config
from jarvis.core.cancellation import CancelledError, TurnContext
from jarvis.core.diag_pack import build_diagnostics_zip
from jarvis.core.events import EventBus, EventType
from jarvis.core.latency import LatencyLedger
from jarvis.core.state import JarvisState, StateMachine
from jarvis.gui_agent.planner import is_clear_correction, is_gui_agent_intent, match_targeted_chat_clear
from jarvis.gui_agent.task_manager import GUITaskManager, format_pause_reason, is_confirm_whitelist_utterance
from jarvis.llm.base import LLMProvider, ToolCallRequest
from jarvis.llm.factory import create_llm_provider
from jarvis.memory.archive import run_archive_command
from jarvis.memory.personas import detect_role_command, get_persona, list_personas
from jarvis.memory.store import MemoryStore
from jarvis.os_control.action_router import (
    PendingChatAction,
    parse_direct_action,
    parse_followup_action,
)
from jarvis.os_control.browser_cdp import EdgeCDPController
from jarvis.os_control.desktop import DesktopController
from jarvis.os_control.guard import ActionGuard
from jarvis.os_control.windows import AppLauncher, control_media_or_volume, get_gpu_stats
from jarvis.protocols import build_combat_diagnostics, run_morning_briefing
from jarvis.sentinel import JarvisSentinel, extract_candidate_facts
from jarvis.tools.desktop_browser_tools import register_desktop_browser_tools
from jarvis.tools.extended_tools import register_extended_tools
from jarvis.tools.keenable_tools import register_keenable_tools
from jarvis.tools.memory_tools import register_memory_tools
from jarvis.tools.registry import ToolRegistry, parse_react_tool_calls
from jarvis.tools.system_tools import register_system_tools
from jarvis.vision.documents import read_local_document
from jarvis.vision.screen import capture_screen, get_active_window_context
from jarvis.web.keenable_client import KeenableClient, KeenableError
from jarvis.web.researcher import KeenableResearcher

_URL_RE = re.compile(r"https?://\S+")
_YEAR_RE = re.compile(r"\b20\d{2}\b")
_WEB_INTENT_RE = re.compile(
    r"(最新|最近|目前|现在|今年|今天|刚刚|2025|2026|推出|发布|版本|模型|新闻|热搜|股价|天气|"
    r"会谈|会晤|总统|主席|事件|查一下|查一查|搜一下|搜索|帮我搜|帮我查|给我查|浏览器|调研|"
    r"网页|链接|官网|多少钱|排名|比分|更新|gpt|openai|chatgpt|claude|gemini|deepseek|"
    r"特朗普|习近平|歌曲|电影|上线|怎么样了|参数)",
    re.IGNORECASE,
)
_DIRECT_CONTROL_INTENT_RE = re.compile(
    r"("
    r"(?:打开|拉起|启动|前往|跳转到)\s*.{0,16}(?:edge|chrome|b站|bilibili|哔哩哔哩|知乎|百度|必应|bing|github|淘宝|京东|小红书|抖音|微博|豆瓣|youtube|google|谷歌|浏览器|网页|网站|微信|qq|记事本|计算器|画图|任务管理器|终端|vscode|酷狗|网易云|波点|wps|word|excel|ppt|剪映|学习通|文件夹|目录|桌面|下载|文档|图片|音乐|c盘|d盘|重要文件|停止系统)|"
    r"用\s*(?:edge|chrome|浏览器|真浏览器)|"
    r"在\s*(?:edge|浏览器|网页|当前网页|当前页面|qq|微信)\s*(?:里|中|上)|"
    r"帮我点|点击一下|点击|滚动|翻页|往下滑|往上滑|后退|返回上一页|关掉标签页|关闭标签页|"
    r"(?:总结|读|看看|读取).{0,6}(?:当前网页|这个网页|当前页面)|"
    r"切到|切换窗口|列出.{0,4}窗口|有哪些窗口|查看.{0,4}窗口|最小化|最大化|还原窗口|关闭窗口|显示桌面|"
    r"输入文字|帮我写|帮我打字|聊天框|输入框|发消息|发一条|发送给|快捷键|按一下|按下|粘贴|复制|保存一下|打开文件夹"
    r")",
    re.IGNORECASE,
)
_TOOL_INTENT_RE = re.compile(
    r"("
    r"search|web|url|http|news|weather|time|date|clock|cpu|ram|memory|gpu|process|app|open|launch|"
    r"volume|mute|music|media|play|pause|next|prev|screen|vision|screenshot|file|doc|pdf|docx|"
    r"remember|recall|remind|timer|monitor|watch|code|python|exec|run|calc|briefing|dossier|archive|timemachine|"
    r"edge|chrome|bilibili|b站|哔哩哔哩|知乎|百度|必应|github|淘宝|京东|小红书|抖音|微博|微信|qq|酷狗|网易云|波点|wps|word|excel|学习通|"
    r"gpt|openai|chatgpt|claude|gemini|deepseek|特朗普|习近平|会谈|会晤|总统|主席|事件|歌曲|电影|"
    r"搜索|搜一下|查一下|查一查|帮我搜|帮我查|给我查|查询|浏览器|调研|网页|链接|官网|新闻|热搜|股价|天气|"
    r"最新|最近|目前|现在|今年|刚刚|实时|推出|发布|版本|模型|更新|上线|多少钱|排名|比分|参数|怎么样了|"
    r"时间|几点|日期|几号|星期|今天|明天|昨天|提醒|闹钟|倒计时|记住|记得|忘了|回忆|偏好|"
    r"监控|哨兵|简报|档案|时光机|打开|启动|关闭|音量|调大|调小|静音|播放|暂停|切歌|上一首|下一首|"
    r"截屏|截图|屏幕|看屏幕|识屏|画面|文档|文件|文件夹|目录|桌面|下载|读取|进程|内存|显卡|cpu|gpu|系统状态|体检|"
    r"切到|窗口|最小化|最大化|还原|点击|滚动|翻页|后退|返回上一页|打字|输入文字|输入|聊天框|输入框|发消息|发一条|发送|找到|找一下|快捷键|按一下|复制|粘贴|保存|"
    r"代码|python|运行|执行|计算|帮我算"
    r")",
    re.IGNORECASE,
)
_CONTROL_TOOL_NAMES = frozenset(
    {
        "browser_open",
        "browser_control",
        "launch_app",
        "window_control",
        "desktop_input",
        "open_folder",
        "send_chat_message",
        "inspect_active_chat",
        "control_media_volume",
        "capture_screen_vision",
        "get_active_window",
    }
)
_FAKE_ACTION_CLAIM_RE = re.compile(
    r"(我已经(?:为|帮)?[你您]?(?:打开|输入|填入|写好|发送|切换|启动)|"
    r"已经(?:将|把).{0,24}(?:输入|填入|写|发)|"
    r"已经(?:成功)?(?:为|帮)?[你您]?(?:打开|输入|填入|写好|发送|切换|启动)|"
    r"应用已运行|已运行|并?切换到了|正在切换|"
    r"正在(?:为|帮)?[你您]?打开|成功启动|已成功(?:打开|启动|输入|发送)|"
    r"(?:应该)?已经(?:打开|启动|切换)|"
    r"正在切换到.{0,12}窗口|"
    r"已(?:为[你您]|帮[你您])?(?:打开|输入|填入|写好|发送|启动)|"
    r"已(?:经)?(?:完全)?清空|已完成清空|完成清空操作|"
    r"已(?:经)?(?:直接)?(?:清除|删除|删掉)(?:了|掉)?(?:当前|聊天框|输入框|文字|内容)?|"
    r"输入框(?:已|已经)(?:清空|空了)|已经被删除|内容已删除)"
)


def is_direct_control_intent(user_text: str) -> bool:
    """Return True when the user explicitly asks to drive real Edge or Windows desktop apps/windows."""
    return bool(_DIRECT_CONTROL_INTENT_RE.search(user_text or ""))
_SEARCH_FILLER_RE = re.compile(
    r"(你去网上查一下|你去网上查|我叫你通过浏览器查询啊|我叫你通过浏览器查询|通过浏览器查询|通过浏览器查|"
    r"这样吧[，,]?你给我查|你给我查一下|你给我查|帮我查一下|帮我搜一下|帮我查|帮我搜|查一下|搜一下|"
    r"你直接跟我说就行了|直接跟我说|不对不对|告诉我|请问一下|请问|一下吧|吧$|啊$|[？?！!。，,]+)",
    re.IGNORECASE,
)


def build_search_query(user_text: str, history_records: list[Any] | None = None) -> str:
    """Distill a clean, topic-aware, year-anchored search query from conversational speech."""
    cleaned = _SEARCH_FILLER_RE.sub(" ", user_text).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) <= 10 and history_records:
        # Prepend topic from the most recent substantive user message
        for rec in reversed(history_records):
            if getattr(rec, "role", "") != "user":
                continue
            prev = _SEARCH_FILLER_RE.sub(" ", str(getattr(rec, "content", ""))).strip()
            prev = re.sub(r"\s+", " ", prev).strip()
            if len(prev) >= 6 and prev != cleaned:
                cleaned = f"{prev} {cleaned}".strip()
                break
    if not cleaned:
        cleaned = user_text.strip()
    if any(k in user_text for k in ("最新", "最近", "今年", "目前", "现在")) and not _YEAR_RE.search(cleaned):
        year = str(datetime.datetime.now().year)
        cleaned = f"{cleaned} {year}"
    return cleaned[:160]


def format_interrupt_pause_reason(reason: str) -> str:
    """Map internal interrupt reason codes to human-readable Chinese pause messages."""
    return format_pause_reason(reason)


def needs_tools(user_text: str, *, has_attachment: bool = False) -> bool:
    """Fast heuristic deciding whether to inject all tool schemas for a turn."""
    if has_attachment:
        return True
    if _URL_RE.search(user_text):
        return True
    return bool(_TOOL_INTENT_RE.search(user_text))


class JarvisOrchestrator:
    """Owns the background asyncio loop and coordinates every Mark LXXXV subsystem."""

    def __init__(
        self,
        config: AppConfig,
        *,
        event_bus: EventBus | None = None,
        state_machine: StateMachine | None = None,
        llm_provider: LLMProvider | None = None,
        keenable_client: KeenableClient | None = None,
        tts_engine: TTSEngine | None = None,
        asr_engine: ASREngine | None = None,
        memory_store: MemoryStore | None = None,
        enable_audio_hardware: bool = True,
    ) -> None:
        self.config = config
        self.events = event_bus or EventBus()
        self.state_machine = state_machine or StateMachine()
        self.state_machine.subscribe(
            lambda snap: self.events.emit(
                EventType.STATE_CHANGED,
                {
                    "state": snap.state.value,
                    "label": snap.state.label,
                    "previous": snap.previous.value,
                    "detail": snap.detail,
                },
                turn_id=snap.turn_id,
            )
        )

        self.memory = memory_store or MemoryStore(
            config.memory.resolved_db_path(),
            embed_enabled=config.memory.embed_enabled,
            embed_base_url=config.memory.embed_base_url or config.llm.ollama_base_url,
            embed_model=config.memory.embed_model,
            embed_timeout_s=config.memory.embed_timeout_s,
            embed_fallback_hash=config.memory.embed_fallback_hash,
            vector_candidate_limit=config.memory.vector_candidate_limit,
            hybrid_rrf_k=config.memory.hybrid_rrf_k,
        )
        self.session = self.memory.ensure_latest_session(persona_id=config.persona)
        self.custom_role_prompt: str | None = None

        self.keenable = keenable_client or KeenableClient(config.keenable)
        self.researcher = KeenableResearcher(self.keenable)
        self.llm = llm_provider or create_llm_provider(
            config.llm,
            on_route_change=lambda route: self.events.emit(EventType.LLM_ROUTE_CHANGED, {"route": route}),
        )
        self.tts = tts_engine or create_tts_engine(config.tts)
        self.asr = asr_engine if asr_engine is not None else NullASR()
        self._init_asr_later = asr_engine is None and enable_audio_hardware

        self.sfx = StarkSFX(enabled=enable_audio_hardware and config.sentinel.sfx_enabled)
        self.launcher = AppLauncher()
        self.browser_cdp = EdgeCDPController()
        self.desktop = DesktopController()
        self.guard = ActionGuard(
            on_request=lambda payload: self.events.emit(EventType.ACTION_CONFIRM_REQUEST, payload),
        )
        self.sentinel = JarvisSentinel(
            config.sentinel,
            self.keenable,
            on_alert=self._handle_sentinel_alert,
        )

        self.tools = ToolRegistry()
        self._register_tools()

        self._enable_audio_hw = enable_audio_hardware
        self.tts_muted: bool = bool(config.tts.muted)
        self.latency = LatencyLedger()
        self._latency_emitted_turn: int = -1
        self.player = AudioPlayer(
            on_level=lambda m: self._emit_audio_level(m, source="tts"),
            on_idle=self._on_playback_idle,
            on_first_audio=self._on_tts_first_audio,
        )
        self.voiceprint = VoiceprintVerifier(
            model_path=config.audio.voiceprint_model_path,
            profile_path=config.audio.voiceprint_profile_path,
        )
        self.recorder = AudioRecorder(
            config.audio,
            self.asr,
            on_level=lambda m: self._emit_audio_level(m, source="mic"),
            on_transcript=self._on_voice_transcript,
            on_partial=self._on_partial_speech,
            on_barge_in=self.interrupt,
            on_speech_start=lambda: self.gui_agent.suspend_for_speech(),
            on_speech_end=lambda: self.gui_agent.finish_speech(),
            on_status=lambda s: self.events.emit(EventType.PARTIAL_TRANSCRIPT, {"text": s}),
            on_log=lambda msg, lvl: self.events.log(msg, lvl),
            is_speaking_fn=lambda: self.player.is_playing or self.state_machine.state == JarvisState.SPEAKING,
            playback_rms_fn=lambda: self.player.current_rms,
            playback_text_fn=lambda: self.player.playback_text,
            playback_texts_fn=lambda: self.player.recent_playback_texts,
            has_pending_confirm_fn=lambda: self.gui_agent.has_pending_confirm,
            voiceprint=self.voiceprint,
            on_voiceprint_event=self._on_voiceprint_update,
            language=config.asr.language or "zh",
            wake_word_required=(config.gui_agent.startup_mode == "listen"),
            on_wake=lambda: self.sfx.play("wake_ping"),
            is_task_active_fn=lambda: self.gui_agent.is_task_active,
            latency_ledger=self.latency,
        )
        self.gui_agent = GUITaskManager(
            config,
            events=self.events,
            state_machine=self.state_machine,
            llm=self.llm,
            desktop=self.desktop,
            launcher=self.launcher,
            browser_cdp=self.browser_cdp,
            speak_fn=self._speak_async_fire_and_forget,
            is_playing_fn=lambda: self.player.is_playing or self.state_machine.state == JarvisState.SPEAKING,
            asr_decode_ms_fn=lambda: float(getattr(self.asr, "last_decode_ms", 0.0)),
        )

        self._pending_images_b64: list[str] = []
        self._pending_doc_context: str = ""
        self._pending_chat: PendingChatAction | None = None
        self._turn_seq = 0
        self._turn_first_ms: dict[int, float] = {}
        self._last_submit_norm: str = ""
        self._last_submit_ts: float = 0.0
        self._active_turn: TurnContext | None = None
        self._turn_lock = threading.Lock()
        self._speech_epoch: int = 0
        self._speech_tasks: set[asyncio.Task[Any]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._started = False

    def _register_tools(self) -> None:
        self.tools = ToolRegistry()
        register_keenable_tools(self.tools, self.researcher)
        register_memory_tools(self.tools, self.memory)
        register_system_tools(self.tools, on_reminder=self._handle_reminder)
        register_extended_tools(
            self.tools,
            self.researcher,
            self.guard,
            self.launcher,
            on_screen_captured=lambda cap: self.events.emit(EventType.SCREEN_CAPTURED, cap.to_dict()),
        )
        register_desktop_browser_tools(self.tools, self.browser_cdp, self.desktop, self.guard, self.launcher)

    def _handle_reminder(self, message: str) -> None:
        self.sfx.play("alert_tone")
        self.events.emit(EventType.REMINDER_TRIGGERED, {"message": message})
        self.events.log(f"提醒：{message}", "INFO")
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self._speak_one_shot(f"提醒时间到了：{message}"),
                self._loop,
            )

    def _handle_sentinel_alert(self, kind: str, message: str, payload: dict[str, Any]) -> None:
        self.sfx.play("alert_tone")
        if kind == "monitor":
            self.events.emit(EventType.MONITOR_ALERT, payload)
        self.events.log(message, "WARN" if kind == "alert" else "INFO")

    def _emit_audio_level(self, metrics: AudioFrameMetrics, *, source: str = "mic") -> None:
        self.events.emit(
            EventType.AUDIO_LEVEL,
            {
                "rms": metrics.rms,
                "level": metrics.level,
                "spectrum": metrics.spectrum,
                "source": "tts" if source == "tts" else "mic",
            },
        )

    def _on_tts_first_audio(self) -> None:
        self.latency.mark_once("tts_first_audio")
        if self.gui_agent.visual_stream.is_running:
            self.gui_agent.visual_stream.pause("tts_playing")

    def _on_partial_speech(self, text: str, stable: bool) -> None:
        self.events.emit(EventType.PARTIAL_SPEECH, {"text": text, "stable": stable})
        if self.config.gui_agent.speculative_enabled:
            self.gui_agent.on_partial_speech(text, stable)

    def _on_voice_transcript(self, text: str) -> None:
        self.gui_agent.reconcile_speculative_final(text)
        self.submit_user_input(text, speak_reply=True)

    def _emit_latency_log(self, turn_id: int | None = None) -> None:
        if not self.latency.has_marks():
            return
        payload = self.latency.format_log_payload(turn=turn_id)
        t_val = int(payload["turn"])
        if t_val == self._latency_emitted_turn and t_val > 0:
            return
        self._latency_emitted_turn = t_val
        self.events.log(json.dumps(payload, ensure_ascii=False), "INFO", turn_id=t_val or None)

    def _on_playback_idle(self) -> None:
        self.recorder.notify_playback_ended()
        self.gui_agent.notify_reply_playback_ended()
        self.gui_agent.visual_stream.resume()
        if self.latency.has_marks():
            self.latency.mark("playback_end")
            self._emit_latency_log()
        if self.state_machine.state == JarvisState.SPEAKING:
            if self.gui_agent.is_running:
                self.state_machine.transition(JarvisState.EXECUTING)
            elif self.gui_agent.has_pending_confirm:
                self.state_machine.transition(JarvisState.AWAITING_CONFIRM)
            else:
                self.state_machine.transition(JarvisState.IDLE)

    # ---------- Lifecycle ----------
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        ready = threading.Event()

        def _runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            ready.set()
            loop.run_forever()
            pending = asyncio.all_tasks(loop)
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

        self._loop_thread = threading.Thread(target=_runner, daemon=True, name="JarvisAsyncLoop")
        self._loop_thread.start()
        ready.wait(timeout=5.0)

        if self._enable_audio_hw:
            self.player.start()
            if self.tts.name != "disabled":
                threading.Thread(target=self.tts.warm_up, daemon=True, name="JarvisTTSWarmup").start()
            if self._init_asr_later and self.config.asr.engine != "disabled":
                self._init_asr_later = False
                threading.Thread(target=self._lazy_load_asr, daemon=True, name="JarvisASRInit").start()

        assert self._loop is not None
        if self._enable_audio_hw:
            self._loop.call_soon_threadsafe(self.sentinel.start, self._loop)
            asyncio.run_coroutine_threadsafe(self._warm_llm_route(), self._loop)
            if self.keenable.is_authenticated:
                asyncio.run_coroutine_threadsafe(self._warm_keenable_overview(), self._loop)

        keenable_mode = "API Key 已认证" if self.keenable.is_authenticated else "Public Keyless"
        self.events.log(
            f"J.A.R.V.I.S. Mark LXXXV 启动 | LLM: {self.llm.provider_name}/{self.llm.model_name} | Keenable: {keenable_mode}",
            "INFO",
        )
        self.events.emit(EventType.KEENABLE_USAGE, self.keenable.stats)

    async def _warm_llm_route(self) -> None:
        try:
            info = await self.llm.health_check()
            route = str(info.get("active_route") or f"{self.llm.provider_name}/{self.llm.model_name}")
            self.events.emit(EventType.LLM_ROUTE_CHANGED, {"route": route})
            self.events.log(f"大模型路由已就绪: {route}", "INFO")
        except Exception:
            pass

    async def _warm_keenable_overview(self) -> None:
        try:
            ov = await self.keenable.get_account_overview()
            self.events.emit(EventType.KEENABLE_USAGE, self.keenable.stats)
            bal = ov.get("balance_usd")
            org = ov.get("identity", {}).get("org_name") or ""
            if bal is not None:
                self.events.log(f"Keenable 已连接 [{org}]，可用额度 ${bal:.2f} USD", "INFO")
        except Exception:
            pass

    def _lazy_load_asr(self) -> None:
        engine = create_asr_engine(self.config.asr, sample_rate=self.config.audio.sample_rate)
        self.asr = engine
        self.recorder.set_asr(engine)
        if engine.name != "disabled":
            self.events.log(f"语音识别引擎就绪: {engine.name}", "INFO")
            if self.config.audio.continuous_listening:
                self.set_listening(True)

    def stop(self) -> None:
        self.sentinel.stop()
        self.interrupt("shutdown")
        self.recorder.stop()
        self.player.shutdown()
        if self._loop and self._loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self._aclose_clients(), self._loop)
            try:
                fut.result(timeout=3.0)
            except Exception:
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._loop_thread and self._loop_thread.is_alive():
            self._loop_thread.join(timeout=2.0)
        self.memory.close()
        self._started = False

    async def _aclose_clients(self) -> None:
        await self.browser_cdp.aclose()
        await self.keenable.aclose()
        await self.llm.aclose()
        await self.tts.aclose()

    def run_coro(self, coro: Any, timeout: float = 30.0) -> Any:
        if self._loop and self._loop.is_running():
            return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)
        return asyncio.run(coro)

    def attach_document(self, path: str) -> str:
        doc = read_local_document(path)
        if doc.image_b64:
            self._pending_images_b64.append(doc.image_b64)
        else:
            self._pending_doc_context = f"### 已挂载文档：{doc.filename} ({doc.kind})\n{doc.text}"
        self.events.emit(
            EventType.DOCUMENT_ATTACHED,
            {"filename": doc.filename, "kind": doc.kind, "path": doc.path},
        )
        self.events.log(f"已载入本地文档：{doc.filename} ({doc.kind})", "INFO")
        return doc.filename

    def trigger_screen_vision(self, mode: str = "fullscreen") -> dict[str, Any]:
        cap = capture_screen(mode=mode)
        self._pending_images_b64.append(cap.b64_png)
        self._pending_doc_context = f"前台窗口：{cap.window.to_summary()}"
        self.events.emit(EventType.SCREEN_CAPTURED, cap.to_dict())
        self.sfx.play("wake_ping")
        self.events.log(f"已捕获屏幕画面（{cap.width}×{cap.height}）：{cap.window.to_summary()}", "INFO")
        return cap.to_dict()

    # ---------- Config & Controls ----------
    def reload_config(self, new_config: AppConfig, *, persist: bool = True) -> None:
        self.config = new_config
        self.custom_role_prompt = None
        if persist:
            save_user_config(new_config)
        self.keenable.update_config(new_config.keenable)
        self.llm = create_llm_provider(
            new_config.llm,
            on_route_change=lambda route: self.events.emit(EventType.LLM_ROUTE_CHANGED, {"route": route}),
        )
        old_tts = self.tts
        old_path = getattr(old_tts, "model_dir", None)
        if (
            old_tts.name == "sherpa_tts"
            and new_config.tts.engine in ("auto", "sherpa_tts")
            and (not new_config.tts.sherpa_model_path.strip() or str(old_path) == new_config.tts.sherpa_model_path.strip())
        ):
            old_tts.config = new_config.tts  # type: ignore[attr-defined]
        else:
            self.tts = create_tts_engine(new_config.tts)
        self.tts_muted = bool(new_config.tts.muted)
        self.recorder.update_config(new_config.audio)
        self.recorder.wake_word_required = new_config.gui_agent.startup_mode == "listen"
        self.gui_agent.update_config(new_config, llm=self.llm)
        self.sfx.enabled = self._enable_audio_hw and new_config.sentinel.sfx_enabled
        self.events.emit(EventType.KEENABLE_USAGE, self.keenable.stats)
        self.events.emit(EventType.THEME_CHANGED, {"theme": new_config.ui.theme})
        self.events.emit(EventType.TTS_STATE_CHANGED, {"muted": self.tts_muted})
        persona = get_persona(new_config.persona)
        self.events.emit(EventType.PERSONA_CHANGED, {"id": persona.id, "name": persona.name, "badge": persona.badge})
        self.events.log(
            f"配置已热更新 | LLM: {new_config.llm.provider}/{new_config.llm.model} | "
            f"Keenable: {'API Key' if self.keenable.is_authenticated else 'Public Keyless'}",
            "INFO",
        )

    def set_persona(self, persona_id: str) -> None:
        p = get_persona(persona_id)
        self.config.persona = p.id
        self.custom_role_prompt = None
        if p.recommended_voice and self.config.tts.engine in ("auto", "sherpa_tts", "edge_tts"):
            self.config.tts.voice = p.recommended_voice
            if self.tts.name == "sherpa_tts":
                self.tts.config.voice = p.recommended_voice  # type: ignore[attr-defined]
            else:
                self.tts = create_tts_engine(self.config.tts)
        self.events.emit(EventType.PERSONA_CHANGED, {"id": p.id, "name": p.name, "badge": p.badge})
        self.events.log(f"已切换角色: {p.name} ({p.badge})", "INFO")

    def set_theme(self, theme_name: str) -> None:
        if theme_name in ("stark_gold", "arc_cyan", "combat_red", "bailongma"):
            self.config.ui.theme = theme_name  # type: ignore[assignment]
            self.events.emit(EventType.THEME_CHANGED, {"theme": theme_name})

    def _on_voiceprint_update(self, status: dict[str, Any]) -> None:
        if status.get("enrolled") and not status.get("enrolling") and not self.config.audio.voiceprint_enabled:
            self.config.audio.voiceprint_enabled = True
            self.recorder.config.voiceprint_enabled = True
        payload = {**status, "enabled": bool(self.config.audio.voiceprint_enabled)}
        self.events.emit(EventType.VOICEPRINT_STATUS, payload)

    def voiceprint_status(self) -> dict[str, Any]:
        return {
            **self.voiceprint.status(),
            "enabled": bool(self.config.audio.voiceprint_enabled),
            "threshold": float(self.config.audio.voiceprint_threshold),
        }

    def start_voiceprint_enrollment(self, target_samples: int = 3) -> dict[str, Any]:
        if not self.voiceprint.is_available:
            return {"ok": False, "error": "声纹模型未安装", **self.voiceprint_status()}
        self.voiceprint.start_enrollment(target_samples=target_samples)
        if not self.recorder.is_listening and self._enable_audio_hw:
            self.set_listening(True)
        st = self.voiceprint_status()
        self.events.emit(EventType.VOICEPRINT_STATUS, st)
        self.events.emit(
            EventType.PARTIAL_TRANSCRIPT,
            {"text": f"🎙️ 声纹录入已开始（0/{target_samples}），请自然说 3 句完整的话..."},
        )
        return {"ok": True, **st}

    def set_voiceprint_enabled(self, enabled: bool) -> dict[str, Any]:
        self.config.audio.voiceprint_enabled = bool(enabled)
        self.recorder.config.voiceprint_enabled = bool(enabled)
        st = self.voiceprint_status()
        self.events.emit(EventType.VOICEPRINT_STATUS, st)
        self.events.log("已开启声纹锁定（仅响应本人声音）" if enabled else "已关闭声纹锁定", "INFO")
        return {"ok": True, **st}

    def clear_voiceprint(self) -> dict[str, Any]:
        self.voiceprint.clear()
        self.config.audio.voiceprint_enabled = False
        self.recorder.config.voiceprint_enabled = False
        st = self.voiceprint_status()
        self.events.emit(EventType.VOICEPRINT_STATUS, st)
        self.events.log("已清除本地声纹数据。", "INFO")
        return {"ok": True, **st}

    def set_tts_muted(self, muted: bool) -> bool:
        self.tts_muted = bool(muted)
        self.config.tts.muted = self.tts_muted
        if self.tts_muted:
            self.player.stop()
            if self.state_machine.state == JarvisState.SPEAKING:
                self.state_machine.transition(JarvisState.IDLE)
        self.events.emit(EventType.TTS_STATE_CHANGED, {"muted": self.tts_muted})
        self.events.log("已关闭语音播报（静音模式）" if self.tts_muted else "已开启语音播报", "INFO")
        return self.tts_muted

    def _needs_tools(self, user_text: str) -> bool:
        has_att = bool(self._pending_images_b64 or self._pending_doc_context)
        return needs_tools(user_text, has_attachment=has_att)

    def _record_first_token(self, turn: TurnContext) -> None:
        if turn.turn_id not in self._turn_first_ms:
            self._turn_first_ms[turn.turn_id] = round(turn.elapsed_ms, 1)
        self.latency.mark_once("llm_first")

    def set_listening(self, enabled: bool) -> bool:
        if enabled:
            ok = self.recorder.start()
            if ok:
                self.sfx.play("wake_ping")
                self.state_machine.transition(JarvisState.LISTENING, "麦克风监听中")
            return ok
        self.recorder.stop()
        if self.state_machine.state == JarvisState.LISTENING:
            self.state_machine.transition(JarvisState.IDLE)
        return True

    def start_ptt(self) -> dict[str, Any]:
        """Interrupt active response and begin physical Spacebar Push-to-Talk recording."""
        if (
            self.player.is_playing
            or self.gui_agent.is_running
            or self.state_machine.state
            in (
                JarvisState.SPEAKING,
                JarvisState.THINKING,
                JarvisState.RESEARCHING,
            )
        ):
            self.interrupt("ptt_hold")
        ok = self.recorder.start_ptt()
        if ok:
            self.sfx.play("wake_ping")
            self.state_machine.transition(JarvisState.LISTENING, "按住空格说话中…")
        return {
            "ok": ok,
            "ptt": ok,
            "asr": self.asr.name,
            "listening": self.recorder.is_listening,
        }

    def stop_ptt(self, *, submit: bool = True) -> dict[str, Any]:
        """Finish Spacebar Push-to-Talk recording and immediately transcribe/send."""
        was_active = self.recorder.stop_ptt(submit=submit)
        if not self.recorder.is_listening and self.state_machine.state == JarvisState.LISTENING:
            self.state_machine.transition(JarvisState.IDLE)
        return {
            "ok": True,
            "ptt": False,
            "was_active": was_active,
            "listening": self.recorder.is_listening,
        }

    def _cancel_all_speech(self) -> None:
        """Bump speech epoch, cancel every tracked TTS task, and halt playback immediately."""
        self._speech_epoch += 1
        self.player.stop()
        tasks = list(self._speech_tasks)
        self._speech_tasks.clear()
        if tasks and self._loop and self._loop.is_running():
            def _cancel_on_loop() -> None:
                for t in tasks:
                    if not t.done():
                        t.cancel()
            try:
                cur_loop = asyncio.get_running_loop()
            except RuntimeError:
                cur_loop = None
            if cur_loop is self._loop:
                _cancel_on_loop()
            else:
                self._loop.call_soon_threadsafe(_cancel_on_loop)

    def _speak_async_fire_and_forget(self, text: str) -> None:
        if self.tts_muted or not self._enable_audio_hw or not text:
            return
        self.player.register_text(text)
        if self._loop and self._loop.is_running():
            epoch = self._speech_epoch
            asyncio.run_coroutine_threadsafe(self._speak_one_shot(text, speech_epoch=epoch), self._loop)

    def interrupt(self, reason: str = "user") -> None:
        # Halt audio and queued TTS tasks FIRST for instant (<20ms) silence
        self._cancel_all_speech()
        human_reason = format_interrupt_pause_reason(reason)
        self.gui_agent.visual_stream.invalidate(f"barge_in:{reason}")
        if self.gui_agent.is_running:
            self.gui_agent.pause(reason=human_reason)
        with self._turn_lock:
            active = self._active_turn
            self._active_turn = None
        if active is not None:
            active.cancel(reason)
        if reason != "shutdown":
            self.sfx.play("interrupt_cut")
            self.state_machine.transition(JarvisState.INTERRUPTED, human_reason)
            self.events.log(f"已中断当前响应 ({reason})", "WARN")
            target_state = (
                JarvisState.LISTENING
                if self.recorder.is_listening and "barge_in" in reason
                else JarvisState.IDLE
            )
            self.state_machine.transition(target_state)

    def submit_text(self, text: str, *, speak_reply: bool = True) -> int | None:
        """Convenience alias for submit_user_input (used by UI bridges)."""
        return self.submit_user_input(text, speak_reply=speak_reply)

    # ---------- Input Submission ----------
    def submit_user_input(self, text: str, *, speak_reply: bool = True) -> int | None:
        cleaned = text.strip()
        if not cleaned:
            return None
        if not cleaned.startswith("/"):
            norm = _normalize_echo_text(cleaned)
            has_confirm = bool(
                self.gui_agent.has_pending_confirm
                or self._pending_chat is not None
                or bool(getattr(self.guard, "_waiters", None))
            )
            if len(norm) <= 1 and not is_confirm_whitelist_utterance(cleaned) and not has_confirm:
                self.events.log(f"忽略单字/标点无效输入: {cleaned!r}", "INFO")
                return None
            now_m = time.monotonic()
            if norm and norm == self._last_submit_norm and (now_m - self._last_submit_ts) <= 2.0:
                self.events.log(f"忽略 2s 内重复输入: {cleaned!r}", "INFO")
                return None
            self._last_submit_norm = norm
            self._last_submit_ts = now_m
        if self._loop is None or not self._loop.is_running():
            self.start()
        assert self._loop is not None

        # If a GUI task is actively executing, route mid-flight input to GUITaskManager
        # WITHOUT killing the running turn (supports interrupt/redirect, merge, and max-3 queueing!).
        if self.gui_agent.is_running and not cleaned.startswith("/"):
            self._turn_seq += 1
            turn_id = self._turn_seq
            self.events.emit(EventType.USER_MESSAGE, {"text": cleaned}, turn_id=turn_id)
            self.memory.add_message(self.session.id, "user", cleaned)
            asyncio.run_coroutine_threadsafe(
                self.gui_agent.handle_user_input(cleaned),
                self._loop,
            )
            return turn_id

        with self._turn_lock:
            prev = self._active_turn
            self._turn_seq += 1
            turn_id = self._turn_seq
            turn = TurnContext(turn_id=turn_id)
            self._active_turn = turn

        if prev is not None:
            prev.cancel("superseded")
            self.player.stop()

        self.latency.set_turn(turn_id)
        self.events.emit(EventType.USER_MESSAGE, {"text": cleaned}, turn_id=turn_id)
        self.memory.add_message(self.session.id, "user", cleaned)

        # Auto long-term memory extraction
        if self.config.sentinel.auto_extract_memory:
            for cat, fact in extract_candidate_facts(cleaned):
                rec = self.memory.remember_fact(fact, category=cat, source="auto")
                if not getattr(rec, "deduped", False):
                    self.events.emit(EventType.MEMORY_UPDATED, {"content": fact, "category": cat})

        asyncio.run_coroutine_threadsafe(
            self.process_turn(cleaned, turn=turn, speak_reply=speak_reply),
            self._loop,
        )
        return turn_id

    async def process_turn(
        self,
        user_text: str,
        *,
        turn: TurnContext | None = None,
        speak_reply: bool = True,
    ) -> str:
        if turn is None:
            self._turn_seq += 1
            turn = TurnContext(turn_id=self._turn_seq)
        turn_id = turn.turn_id
        token = turn.token

        try:
            if user_text.startswith("/"):
                reply, sources = await self._handle_slash_command(user_text, turn, speak_reply=speak_reply)
                return self._finalize_turn(turn, reply, sources)

            # Route replay queries, active GUI confirmations (ONLY when reply actually targets confirmation!),
            # paused tasks, and ALL desktop/browser/chat control intents to GUITaskManager
            is_real_desktop = isinstance(self.desktop, DesktopController)
            is_legacy_mock_llm = self.llm.provider_name in ("never", "halluc")
            is_confirm_reply = self.gui_agent.has_pending_confirm and self.gui_agent.is_pending_confirm_reply(user_text)
            is_fast_gui = self.gui_agent.planner.parse_fast_plan(
                user_text,
                has_active_draft=bool(self.gui_agent.chat.active_draft and not self.gui_agent.chat.active_draft.is_expired()),
            ) is not None
            is_ctrl_gui = is_direct_control_intent(user_text)
            if self.gui_agent._pending_confirm_action is not None and not is_confirm_reply and not is_fast_gui and not is_ctrl_gui:
                self.gui_agent.clear_stale_confirm()
            if (
                self.gui_agent.is_replay_query(user_text)
                or is_confirm_reply
                or bool(self.gui_agent._paused_steps)
                or (
                    is_real_desktop
                    and self._pending_chat is None
                    and not is_legacy_mock_llm
                    and (
                        is_fast_gui
                        or is_ctrl_gui
                        or is_gui_agent_intent(user_text)
                        or match_targeted_chat_clear(user_text)
                        or is_clear_correction(user_text)
                    )
                )
            ):
                reply = await self.gui_agent.handle_user_input(user_text, token=token)
                self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=turn_id)
                return self._finalize_turn(turn, reply, [])

            role_desc = detect_role_command(user_text)
            if role_desc is not None:
                self.custom_role_prompt = (
                    f"角色设定：{role_desc}。请严格保持该角色的性格与语气，回答简短自然，适合语音播报。"
                )
                reply = f"好的，角色设定已更新：{role_desc}。"
                self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=turn_id)
                if speak_reply:
                    await self._speak_one_shot(reply, token=token)
                return self._finalize_turn(turn, reply, [])

            reply, sources = await self._run_agent_loop(user_text, turn, speak_reply=speak_reply)
            return self._finalize_turn(turn, reply, sources)
        except CancelledError:
            self._turn_first_ms.pop(turn_id, None)
            self.events.emit(
                EventType.ASSISTANT_DONE,
                {"text": "", "cancelled": True, "latency_ms": turn.elapsed_ms},
                turn_id=turn_id,
            )
            return ""
        except Exception as exc:
            err_msg = f"处理失败：{exc}"
            self.events.emit(EventType.ERROR, {"message": err_msg}, turn_id=turn_id)
            self.events.log(err_msg, "ERROR", turn_id=turn_id)
            self.state_machine.transition(JarvisState.ERROR, str(exc)[:60], turn_id=turn_id)
            self.state_machine.transition(JarvisState.IDLE)
            return ""
        finally:
            with self._turn_lock:
                if self._active_turn is turn:
                    self._active_turn = None

    def _finalize_turn(self, turn: TurnContext, reply: str, sources: list[dict[str, Any]]) -> str:
        latency_ms = turn.elapsed_ms
        llm_first_ms = self._turn_first_ms.pop(turn.turn_id, None)
        if reply:
            self.memory.add_message(
                self.session.id,
                "assistant",
                reply,
                sources=sources,
                latency_ms=latency_ms,
            )
        payload: dict[str, Any] = {
            "text": reply,
            "sources": sources,
            "latency_ms": round(latency_ms, 1),
            "total_ms": round(latency_ms, 1),
            "cancelled": False,
        }
        if llm_first_ms is not None:
            payload["llm_first_ms"] = llm_first_ms
        self.events.emit(
            EventType.ASSISTANT_DONE,
            payload,
            turn_id=turn.turn_id,
        )
        if not self.player.is_playing and self.latency.has_marks():
            self._emit_latency_log(turn.turn_id)
        if self.state_machine.state not in (JarvisState.SPEAKING, JarvisState.LISTENING):
            self.state_machine.transition(JarvisState.IDLE)
        return reply

    # ---------- Slash Commands ----------
    async def _handle_slash_command(
        self,
        raw: str,
        turn: TurnContext,
        *,
        speak_reply: bool,
    ) -> tuple[str, list[dict[str, Any]]]:
        parts = raw.strip().split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        tid = turn.turn_id
        token = turn.token

        if cmd == "/help":
            reply = (
                "### ◈ J.A.R.V.I.S. Mark LXXXV 指令全表\n"
                "- `/search <关键词>` — Keenable 实时搜索（realtime）\n"
                "- `/pro <关键词>` — Keenable 高质量深度搜索（pro）\n"
                "- `/fetch <URL> [提取问题]` — Keenable 抓取网页干净 Markdown 或定向提取\n"
                "- `/research <主题>` — Keenable 深度调研 + LLM 带引用综合\n"
                "- `/dossier <主题>` — 多路并行调研并生成本地 Markdown/HTML **情报档案**\n"
                "- `/archive import <路径>` / `/archive list` / `/archive search <词>` / `/archive forget <id>` — 本地档案库导入与带出处检索\n"
                "- `/monitors` — 查看运行中的 Keenable Monitors v2 哨兵监控\n"
                "- `/timemachine <YYYY-MM-DD> <关键词或URL>` — Keenable 时光机快照\n"
                "- `/briefing` — **早间战术简报协议**（时间 + 硬件 + 科技热点 + 监控）\n"
                "- `/gpu` — 查看全舰硬件与 NVIDIA GPU 体检报告\n"
                "- `/diag pack` — 打包本地诊断包（脱敏配置+日志+数据库快照，仅存本机）\n"
                "- `/vision` — 截取当前屏幕画面供多模态分析\n"
                "- `/doc <文件路径>` — 解析本地 PDF / Word / 代码 / 文本\n"
                "- `/apps <应用名>` — 模糊启动或置顶本机应用\n"
                "- `/browser <网站或URL> [搜索词]` — 在本机真实 Edge 中打开/搜索\n"
                "- `/windows` — 列出当前桌面可见窗口\n"
                "- `/vol <up|down|mute>` — 控制 Windows 音量\n"
                "- `/theme <stark_gold|arc_cyan|combat_red>` — 切换斯塔克 HUD 主题\n"
                "- `/persona <jarvis|candy|architect|researcher>` — 切换人格与音色\n"
                "- `/status` · `/clear` · **`Space`（瞬时打断）** · **`Ctrl+Shift+J`（全局呼出）**"
            )
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/clear":
            self.session = self.memory.create_session(title="新对话", persona_id=self.config.persona)
            reply = "已开启全新对话会话，长期记忆库与监控哨兵继续保持在线。"
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/theme":
            target = arg.lower()
            if target in ("stark_gold", "arc_cyan", "combat_red"):
                self.set_theme(target)
                reply = f"已切换 HUD 视觉主题为 `{target}`。"
            else:
                reply = "可选主题：`stark_gold`（斯塔克金青）、`arc_cyan`（电弧蓝）、`combat_red`（战备红）。"
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/persona":
            if not arg:
                names = ", ".join(f"`{p.id}` ({p.name})" for p in list_personas())
                reply = f"可用角色：{names}"
            else:
                self.set_persona(arg)
                p = get_persona(arg)
                reply = f"已切换至 **{p.name}** — {p.description}"
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd in ("/gpu", "/diagnostics"):
            reply = build_combat_diagnostics()
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/diag":
            sub = arg.strip().lower()
            if sub not in ("", "pack"):
                reply = "用法：`/diag pack` — 打包本地诊断包（脱敏配置 + 日志 + 数据库快照，仅保存在本机）"
            else:
                try:
                    root = Path(self.config.memory.resolved_db_path()).resolve().parent.parent
                    zpath = await asyncio.to_thread(build_diagnostics_zip, root)
                    size_kb = zpath.stat().st_size / 1024.0
                    reply = f"诊断包已打包（仅保存在本机，未上传）：\n{zpath}（{size_kb:.1f} KB）"
                except Exception as exc:
                    reply = f"诊断包打包失败：{exc}"
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/briefing":
            self.state_machine.transition(JarvisState.RESEARCHING, "早间战术简报...", turn_id=tid)
            reply, srcs = await run_morning_briefing(self.researcher)
            if srcs:
                self.events.emit(EventType.RESEARCH_SOURCES, {"query": "早间简报", "mode": "briefing", "sources": srcs, "latency_ms": 0.0}, turn_id=tid)
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            if speak_reply:
                await self._speak_one_shot("先生，今日战术简报已生成完毕，已展示在右侧面板。", token=token)
            return reply, srcs

        if cmd == "/vision":
            cap = self.trigger_screen_vision(mode="active_window" if arg == "window" else "fullscreen")
            reply = f"已捕获屏幕（{cap['width']}×{cap['height']}），前台窗口：`{cap['window'].get('title')}`。\n你可以直接提问「帮我看看屏幕上这个报错/内容」。"
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/doc":
            if not arg:
                reply = "用法：`/doc <本地文件路径>`（支持 PDF / Word / 代码 / 文本 / 图片）"
            else:
                fn = self.attach_document(arg.strip('"').strip("'"))
                reply = f"已成功挂载文档 **`{fn}`**，下一条提问将自动结合其内容回答。"
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/apps":
            if not arg:
                reply = "用法：`/apps <应用名>`，例如 `/apps 计算器` 或 `/apps chrome`"
            else:
                _, reply = self.launcher.launch(arg)
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/browser":
            if not arg:
                reply = "用法：`/browser <网站或URL> [可选搜索词]`，例如 `/browser B站 钢铁侠`"
            else:
                bparts = arg.split(maxsplit=1)
                b_target = bparts[0]
                b_query = bparts[1].strip() if len(bparts) > 1 else ""
                self.state_machine.transition(JarvisState.RESEARCHING, f"Edge 操控: {b_target[:20]}", turn_id=tid)
                snap = await self.browser_cdp.open_page(b_target, search_query=b_query, token=token)
                if snap.get("ok"):
                    reply = f"已在本机 Edge 打开：**{snap.get('title') or b_target}**\nURL：`{snap.get('url')}`"
                else:
                    reply = f"Edge 打开失败：{snap.get('error')}"
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/windows":
            _, reply = self.desktop.window_action("list")
            reply = f"### ◈ 当前桌面可见窗口\n{reply}"
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/vol":
            mapping = {"up": "volume_up", "down": "volume_down", "mute": "volume_mute", "play": "media_play_pause", "next": "media_next", "prev": "media_prev"}
            action = mapping.get(arg.lower(), arg.lower() or "volume_up")
            _, reply = control_media_or_volume(action)
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/monitors":
            mons = await self.keenable.list_monitors(status="active", token=token)
            if not mons:
                reply = "当前没有活跃的 Keenable 监控任务。可在右侧「哨兵监控」标签页或直接对我说「监控某某动态」创建。"
            else:
                lines = ["### ◈ Keenable 哨兵监控列表", ""]
                for m in mons:
                    lines.append(f"- `{m.id}` | **{m.name}** | 关键词：`{m.query}` | 阈值：`{m.min_importance}`")
                reply = "\n".join(lines)
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/dossier":
            if not arg:
                reply = "用法：`/dossier <情报调研主题>`"
                self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
                return reply, []
            self.sfx.play("research_sweep")
            self.state_machine.transition(JarvisState.RESEARCHING, f"多跳情报档案: {arg[:22]}", turn_id=tid)
            report = await self.researcher.multi_hop_research(arg, top_k=4, save_dossier=True, token=token)
            srcs = [s.to_dict() for s in report.sources]
            self.events.emit(
                EventType.RESEARCH_SOURCES,
                {"query": arg, "mode": "multi_hop_dossier", "sources": srcs, "latency_ms": round(report.latency_ms, 1), "credits": report.total_credits},
                turn_id=tid,
            )
            self.events.emit(EventType.KEENABLE_USAGE, self.keenable.stats)
            reply = (
                f"### ◈ STARK 情报档案已生成：{arg}\n"
                f"- 耗时：`{report.latency_ms:.0f} ms` | 来源数：`{len(report.sources)}` | 消耗 Credits：`{report.total_credits:.2f}`\n"
                f"- Markdown：`{report.dossier_md_path}`\n"
                f"- HTML 报告：`{report.dossier_html_path}`\n\n"
            )
            for i, s in enumerate(report.sources[:6], 1):
                reply += f"{i}. [{s.title}]({s.url}) {'`已精读`' if s.fetched else ''}\n"
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            try:
                self.memory.remember_fact(
                    f"情报档案《{arg}》：已生成调研报告，Markdown：{getattr(report, 'dossier_md_path', '') or '未保存路径'}，参考来源 {len(getattr(report, 'sources', None) or [])} 个。",
                    category="dossier",
                    source="dossier",
                )
            except Exception:
                pass
            return reply, srcs

        if cmd == "/archive":
            reply = await run_archive_command(self.memory, arg)
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd == "/status":
            diag = await self.run_diagnostics()
            k_stats = self.keenable.stats
            gpu = get_gpu_stats()
            gpu_txt = f"{gpu.name} ({gpu.utilization_percent:.0f}%, {gpu.temperature_c:.0f}°C)" if gpu else "无 NVIDIA GPU"
            bal_txt = f"${k_stats['balance_usd']:.2f} USD" if k_stats.get("balance_usd") is not None else "Public 免费层"
            reply = (
                f"### ◈ 系统状态报告\n"
                f"- **LLM 路由**: `{diag['llm'].get('active_route') or (diag['llm']['provider'] + '/' + diag['llm']['model'])}` "
                f"({'在线' if diag['llm']['online'] else '离线'})\n"
                f"- **Keenable**: `{k_stats['mode']}` | 余额 `{bal_txt}` | 请求 `{k_stats['total_requests']}`\n"
                f"- **GPU**: {gpu_txt}\n"
                f"- **ASR / TTS**: `{self.asr.name}` / `{self.tts.name}`"
            )
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, []

        if cmd in ("/search", "/pro"):
            if not arg:
                reply = f"用法：`{cmd} <搜索关键词>`"
                self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
                return reply, []
            mode = "pro" if cmd == "/pro" else "realtime"
            self.sfx.play("research_sweep")
            self.state_machine.transition(JarvisState.RESEARCHING, f"Keenable {mode}: {arg[:24]}", turn_id=tid)
            resp = await self.researcher.quick_search(arg, mode=mode, max_results=self.config.keenable.default_max_results, token=token)
            sources = [
                {"title": r.title or r.url, "url": r.url, "snippet": r.best_snippet[:260], "published_at": r.published_at, "fetched": False}
                for r in resp.results
            ]
            self.events.emit(
                EventType.RESEARCH_SOURCES,
                {"query": arg, "mode": resp.mode, "sources": sources, "latency_ms": round(resp.latency_ms, 1), "credits": float(resp.usage.credits) if resp.usage else 0.0, "public": resp.used_public_fallback},
                turn_id=tid,
            )
            self.events.emit(EventType.KEENABLE_USAGE, self.keenable.stats)
            self.memory.log_usage("keenable", f"search.{mode}", credits=float(resp.usage.credits) if resp.usage else 0.0, latency_ms=resp.latency_ms)
            if not resp.results:
                reply = f"未搜索到与「{arg}」相关的结果。"
            else:
                tag = "Public Keyless" if resp.used_public_fallback else resp.mode
                lines = [f"### Keenable 搜索：{arg}（`{tag}`，{resp.latency_ms:.0f} ms）", ""]
                for i, r in enumerate(resp.results, 1):
                    pub = f" · `{r.published_at[:10]}`" if r.published_at else ""
                    lines.append(f"{i}. [{r.title or r.url}]({r.url}){pub}")
                    if r.best_snippet:
                        lines.append(f"   > {r.best_snippet[:220]}")
                reply = "\n".join(lines)
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            if speak_reply:
                await self._speak_one_shot(f"已通过 Keenable 找到 {len(resp.results)} 条结果。", token=token)
            return reply, sources

        if cmd == "/fetch":
            if not arg:
                reply = "用法：`/fetch <URL> [可选提取问题]`"
                self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
                return reply, []
            sub = arg.split(maxsplit=1)
            url = sub[0]
            question = sub[1] if len(sub) > 1 else None
            self.state_machine.transition(JarvisState.RESEARCHING, "Keenable 读取网页...", turn_id=tid)
            resp = await self.researcher.read_pages([url], question=question, token=token)
            page = resp.results[0] if resp.results else None
            sources: list[dict[str, Any]] = []
            if page and page.status == "ok":
                sources.append({"title": page.title or page.url, "url": page.url, "snippet": page.content[:260], "published_at": str(page.published_at) if page.published_at else None, "fetched": True})
                self.events.emit(EventType.RESEARCH_SOURCES, {"query": url, "mode": "fetch", "sources": sources, "latency_ms": round(resp.latency_ms, 1), "public": resp.used_public_fallback}, turn_id=tid)
                reply = f"### {page.title or page.url}\n\n{page.content[:4000]}"
            else:
                reason = page.error.message if (page and page.error) else "无法读取该网页"
                reply = f"读取失败：{reason}"
            self.events.emit(EventType.KEENABLE_USAGE, self.keenable.stats)
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, sources

        if cmd == "/research":
            if not arg:
                reply = "用法：`/research <深度调研主题>`"
                self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
                return reply, []
            self.sfx.play("research_sweep")
            self.state_machine.transition(JarvisState.RESEARCHING, f"深度调研: {arg[:24]}", turn_id=tid)
            report = await self.researcher.deep_research(arg, top_k=3, token=token)
            sources = [s.to_dict() for s in report.sources]
            self.events.emit(
                EventType.RESEARCH_SOURCES,
                {"query": arg, "mode": "deep_research", "sources": sources, "latency_ms": round(report.latency_ms, 1), "credits": report.total_credits, "public": report.used_public_fallback},
                turn_id=tid,
            )
            self.events.emit(EventType.KEENABLE_USAGE, self.keenable.stats)
            self.memory.log_usage("keenable", "deep_research", credits=report.total_credits, latency_ms=report.latency_ms)

            synth_messages = [
                {"role": "system", "content": self._build_system_prompt()},
                {"role": "user", "content": f"请基于以下 Keenable 深度调研材料，用清晰简洁的中文回答「{arg}」，保留关键事实与来源编号引用（[1]、[2]）：\n\n{report.extracted_context[:12000]}"},
            ]
            try:
                reply = await self._stream_llm_with_tts(synth_messages, tools=None, turn=turn, speak_reply=speak_reply)
                if reply.strip():
                    return reply, sources
            except Exception as exc:
                self.events.log(f"LLM 综合不可用，已直接展示 Keenable 调研摘要: {exc}", "WARN", turn_id=tid)

            fallback_lines = [f"### Keenable 深度调研：{arg}（{report.latency_ms:.0f} ms）", ""]
            for i, s in enumerate(report.sources, 1):
                fallback_lines.append(f"{i}. [{s.title}]({s.url}) {'`已精读`' if s.fetched else ''}\n   > {s.snippet}")
            reply = "\n".join(fallback_lines)
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, sources

        if cmd == "/timemachine":
            sub = arg.split(maxsplit=1)
            if len(sub) < 2:
                reply = "用法：`/timemachine <YYYY-MM-DD> <关键词或URL>`"
                self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
                return reply, []
            as_of, target = sub[0], sub[1].strip()
            self.state_machine.transition(JarvisState.RESEARCHING, f"时光机: {as_of}", turn_id=tid)
            if target.startswith(("http://", "https://")):
                resp = await self.keenable.time_machine_fetch([target], as_of=as_of, token=token)
                page = resp.results[0] if resp.results else None
                if page and page.status == "ok":
                    srcs = [{"title": page.title or page.url, "url": page.url, "snippet": page.content[:220], "fetched": True}]
                    reply = f"### 时光机快照 ({as_of}) — {page.title or page.url}\n\n{page.content[:3500]}"
                    self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
                    return reply, srcs
                reply = f"未找到 `{target}` 在 `{as_of}` 的历史快照。"
                self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
                return reply, []
            resp = await self.keenable.time_machine_search(target, as_of=as_of, max_results=5, token=token)
            srcs = [{"title": r.title or r.url, "url": r.url, "snippet": r.best_snippet[:240], "published_at": r.published_at, "fetched": False} for r in resp.results]
            self.events.emit(EventType.RESEARCH_SOURCES, {"query": target, "mode": f"time_machine:{as_of}", "sources": srcs, "latency_ms": round(resp.latency_ms, 1)}, turn_id=tid)
            lines = [f"### 时光机搜索 ({as_of})：{target}", ""]
            for i, r in enumerate(resp.results, 1):
                lines.append(f"{i}. [{r.title or r.url}]({r.url})\n   > {r.best_snippet[:220]}")
            reply = "\n".join(lines) if resp.results else "该时间点未检索到匹配快照。"
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            return reply, srcs

        reply = f"未知指令 `{cmd}`，输入 `/help` 查看全部可用指令。"
        self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
        return reply, []

    # ---------- Agent Loop ----------
    def _build_system_prompt(self, *, recalled_facts: list[str] | None = None, include_react: bool = False) -> str:
        base = self.custom_role_prompt or get_persona(self.config.persona).system_prompt
        now = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M (%Z)")
        parts = [
            base,
            f"当前本地时间：{now}。",
            "重要纪律：当你当前没有收到电脑操作工具的执行成功结果时，绝对禁止声称自己已经删除、清空、点击、输入或发送了任何东西，也不要假装说“请稍候我执行”。若用户反馈操作未生效，只能简短回应交由系统重新执行，严禁编造执行结果。",
        ]
        if recalled_facts:
            parts.append("关于用户的长期记忆：\n" + "\n".join(f"- {f}" for f in recalled_facts))
        if include_react:
            parts.append(self.tools.react_instructions())
        return "\n\n".join(parts)

    async def _maybe_auto_prefetch_web(
        self,
        user_text: str,
        turn: TurnContext,
        history_records: list[Any] | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        if not self.config.llm.auto_web_routing:
            return "", []
        if is_direct_control_intent(user_text):
            return "", []
        urls = _URL_RE.findall(user_text)
        if urls:
            self.state_machine.transition(JarvisState.RESEARCHING, "Keenable 自动读取链接", turn_id=turn.turn_id)
            try:
                resp = await self.researcher.read_pages(urls[:3], question=user_text, token=turn.token)
                sources: list[dict[str, Any]] = []
                chunks: list[str] = []
                for p in resp.results:
                    if p.status == "ok":
                        sources.append({"title": p.title or p.url, "url": p.url, "snippet": p.content[:220], "fetched": True})
                        chunks.append(f"### {p.title or p.url}\nURL: {p.url}\n{p.content[:4000]}")
                if sources:
                    self.events.emit(EventType.RESEARCH_SOURCES, {"query": urls[0], "mode": "auto_fetch", "sources": sources, "latency_ms": round(resp.latency_ms, 1), "public": resp.used_public_fallback}, turn_id=turn.turn_id)
                    self.events.emit(EventType.KEENABLE_USAGE, self.keenable.stats)
                return "\n\n".join(chunks), sources
            except Exception:
                return "", []

        if _WEB_INTENT_RE.search(user_text):
            search_query = build_search_query(user_text, history_records=history_records)
            self.state_machine.transition(JarvisState.RESEARCHING, f"Keenable Pro 检索: {search_query[:22]}", turn_id=turn.turn_id)
            try:
                mode = self.config.keenable.default_mode if self.keenable.is_authenticated else "realtime"
                resp = await self.researcher.quick_search(search_query, mode=mode, max_results=6, token=turn.token)
                sources = [
                    {"title": r.title or r.url, "url": r.url, "snippet": r.best_snippet[:240], "published_at": r.published_at, "fetched": False}
                    for r in resp.results
                ]
                # Deep-read top 2 URLs for rich up-to-date factual grounding
                fetched_blocks: list[str] = []
                top_urls = [r.url for r in resp.results[:2] if r.url.startswith(("http://", "https://"))]
                if top_urls and self.keenable.is_authenticated:
                    try:
                        pages = await self.researcher.read_pages(top_urls, question=search_query, token=turn.token)
                        fetched_map = {p.url: p for p in pages.results if p.status == "ok"}
                        for s in sources:
                            p = fetched_map.get(s["url"])
                            if p is not None:
                                s["fetched"] = True
                                fetched_blocks.append(f"### 精读：{p.title or p.url}\nURL: {p.url}\n{p.content[:3200]}")
                    except Exception:
                        pass
                if sources:
                    self.events.emit(
                        EventType.RESEARCH_SOURCES,
                        {"query": search_query, "mode": resp.mode, "sources": sources, "latency_ms": round(resp.latency_ms, 1), "public": resp.used_public_fallback},
                        turn_id=turn.turn_id,
                    )
                    self.events.emit(EventType.KEENABLE_USAGE, self.keenable.stats)
                snippet_ctx = "\n\n".join(
                    f"[{i}] {r.title} ({r.published_at[:10] if r.published_at else '未知日期'})\nURL: {r.url}\n{r.best_snippet}"
                    for i, r in enumerate(resp.results, 1)
                )
                combined = "\n\n".join([snippet_ctx, *fetched_blocks]).strip()
                return combined, sources
            except Exception:
                return "", []
        return "", []

    def _emit_memory_recalled(self, facts: list[Any], turn_id: int | None = None) -> None:
        try:
            ids = [int(getattr(f, "id", 0) or 0) for f in (facts or []) if getattr(f, "id", None) is not None]
            ids = [i for i in ids if i > 0][:6]
            if ids:
                self.events.emit(EventType.MEMORY_RECALLED, {"fact_ids": ids}, turn_id=turn_id)
        except Exception:
            pass

    async def _run_agent_loop(
        self,
        user_text: str,
        turn: TurnContext,
        *,
        speak_reply: bool,
    ) -> tuple[str, list[dict[str, Any]]]:
        tid = turn.turn_id
        token = turn.token
        facts = self.memory.recall_facts(user_text, limit=self.config.memory.recall_fact_limit)
        self._emit_memory_recalled(facts, tid)
        recalled = [f.content for f in facts]

        history_records = self.memory.get_recent_messages(self.session.id, limit=self.config.llm.context_messages)
        if history_records and history_records[-1].role == "user" and history_records[-1].content == user_text:
            history_records = history_records[:-1]

        use_tools_for_turn = self.config.llm.max_tool_rounds > 0 and self._needs_tools(user_text)

        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": self._build_system_prompt(
                    recalled_facts=recalled,
                    # Avoid conflicting ReAct instructions when using native tool schemas
                    include_react=False,
                ),
            }
        ]
        for rec in history_records:
            messages.append({"role": rec.role, "content": rec.content})

        collected_sources: list[dict[str, Any]] = []
        if use_tools_for_turn:
            messages.append(
                {
                    "role": "system",
                    "content": (
                        "工具路由指引：\n"
                        "- 查实时新闻/信息问答 → 优先用 `keenable_search` / `keenable_fetch`；\n"
                        "- 在本机真实 Edge 打开网站/搜索/输入/点击/滚动/读当前页 → 用 `browser_open` / `browser_control`；\n"
                        "- 打开或操控桌面软件、文件夹、窗口、快捷键、打字、QQ/微信发消息 → 用 `launch_app` / `open_folder` / `window_control` / `desktop_input` / `send_chat_message` / `control_media_volume`。\n"
                        "- 用户询问自己的档案、笔记、已导入资料内容 → 调 `search_archive`，回答保留【来源：《标题》 片段#N】，查不到就直说没有，不得编造出处。\n"
                        "- 严禁在未调用工具的情况下假装已经打开了应用、文件夹或网页！必须真实调用工具，并严格按工具返回结果如实回复。"
                    ),
                }
            )
            web_ctx, auto_sources = await self._maybe_auto_prefetch_web(user_text, turn, history_records=history_records)
            if web_ctx:
                today_str = datetime.datetime.now().strftime("%Y-%m-%d")
                collected_sources.extend(auto_sources)
                messages.append(
                    {
                        "role": "system",
                        "content": (
                            f"今天是 {today_str}。以下是 Keenable AI 浏览器实时检索到的最新权威资料。"
                            "请严格依据这些最新资料回答，禁止用你训练时的旧记忆（如 2023/2024 年信息）覆盖检索结果，"
                            "不要输出任何代码块、JSON 或工具调用文本，用自然简洁的中文直接作答并注明来源编号：\n\n"
                            f"{web_ctx[:11000]}"
                        ),
                    }
                )

        if self._pending_doc_context:
            messages.append({"role": "system", "content": self._pending_doc_context})
            self._pending_doc_context = ""

        # Build user message (with optional image attachment for multimodal vision models)
        if self._pending_images_b64:
            imgs = list(self._pending_images_b64)
            self._pending_images_b64.clear()
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_text},
                        *[
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}
                            for b64 in imgs
                        ],
                    ],
                }
            )
        else:
            messages.append({"role": "user", "content": user_text})

        effective_speak = speak_reply and not self.tts_muted

        # 1. Resolve multi-turn pending QQ/WeChat action first (e.g. Turn 2: "是张三的聊天框")
        direct = None
        if self._pending_chat is not None:
            if self._pending_chat.is_expired():
                self._pending_chat = None
            else:
                followup = parse_followup_action(user_text, self._pending_chat)
                if followup is not None:
                    self._pending_chat = None
                    if followup.tool == "__cancel_pending__":
                        reply = "好的，已取消刚才的待发消息。"
                        self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
                        if effective_speak:
                            await self._speak_one_shot(reply, token=token)
                        return reply, collected_sources
                    direct = followup

        # 2. Deterministic zero-hallucination fast path for explicit desktop & browser commands
        if direct is None:
            direct = parse_direct_action(user_text, self.launcher)
        if direct is not None:
            call_id = f"direct_{tid}"
            self.state_machine.transition(JarvisState.RESEARCHING, f"执行 {direct.tool}...", turn_id=tid)
            self.events.emit(
                EventType.TOOL_CALL_START,
                {"id": call_id, "name": direct.tool, "arguments": direct.arguments},
                turn_id=tid,
            )
            if direct.tool == "send_chat_message" and direct.arguments.get("auto_send"):
                self.sfx.play("wake_ping")
            res = await self.tools.execute(
                ToolCallRequest(id=call_id, name=direct.tool, arguments=direct.arguments),
                token=token,
            )
            self.events.emit(
                EventType.TOOL_CALL_RESULT,
                {"id": call_id, "name": direct.tool, "ok": res.ok, "latency_ms": round(res.latency_ms, 1), "credits": 0.0},
                turn_id=tid,
            )
            # Save pending chat context when QQ/WeChat has no open chat yet or after a draft succeeds
            if direct.tool == "send_chat_message" and isinstance(res.data, dict):
                if res.data.get("needs_contact"):
                    self._pending_chat = PendingChatAction(
                        app=str(res.data.get("app") or direct.arguments.get("app") or "qq"),
                        contact="",
                        message=str(res.data.get("message") or direct.arguments.get("message") or ""),
                        auto_send=bool(res.data.get("auto_send", False)),
                    )
                elif res.ok and not res.data.get("auto_send"):
                    self._pending_chat = PendingChatAction(
                        app=str(res.data.get("app") or direct.arguments.get("app") or "qq"),
                        contact=str(res.data.get("contact") or direct.arguments.get("contact") or ""),
                        message=str(res.data.get("message") or direct.arguments.get("message") or ""),
                        auto_send=False,
                        awaiting_send_confirm=True,
                    )
            reply = res.summary
            self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": reply}, turn_id=tid)
            if effective_speak and reply:
                speak_line = reply.splitlines()[0][:80]
                await self._speak_one_shot(speak_line, token=token)
            return reply, collected_sources

        # Fast-path for casual conversation: skip all tool schemas and stream TTS from token #1!
        is_clear_or_corr = match_targeted_chat_clear(user_text) or is_clear_correction(user_text)
        if not use_tools_for_turn and not is_clear_or_corr:
            self.state_machine.transition(JarvisState.THINKING, "极速思考中...", turn_id=tid)
            final_text = await self._stream_llm_with_tts(
                messages,
                tools=None,
                turn=turn,
                speak_reply=effective_speak,
            )
            return final_text, collected_sources

        tool_schemas = (
            [s for s in self.tools.openai_schemas() if s["function"]["name"] in _CONTROL_TOOL_NAMES]
            if is_direct_control_intent(user_text)
            else self.tools.openai_schemas()
        )
        max_rounds = max(1, self.config.llm.max_tool_rounds + 1)
        final_text = ""
        executed_any_tool = False
        hallucination_retried = False
        is_ctrl = is_direct_control_intent(user_text) or is_clear_or_corr

        for round_idx in range(max_rounds):
            token.raise_if_cancelled()
            self.state_machine.transition(JarvisState.THINKING, f"推理中 (Round {round_idx + 1})", turn_id=tid)
            allow_tools = round_idx < self.config.llm.max_tool_rounds
            text_out, tool_calls = await self._stream_llm_round(
                messages,
                tools=tool_schemas if allow_tools else None,
                turn=turn,
                speak_reply=False if (is_ctrl and not executed_any_tool) else effective_speak,
            )

            if not tool_calls and allow_tools and ("<tool_call>" in text_out or "```" in text_out):
                valid = set(self.tools.names()) | {"web_search", "search", "browse"}
                cleaned_text, parsed_calls = parse_react_tool_calls(text_out, valid_names=valid)
                if parsed_calls:
                    text_out = cleaned_text
                    tool_calls = parsed_calls

            if not tool_calls:
                # Hard anti-hallucination guard for desktop/browser control turns
                if is_ctrl and not executed_any_tool and _FAKE_ACTION_CLAIM_RE.search(text_out):
                    if not hallucination_retried and allow_tools:
                        hallucination_retried = True
                        self.events.log("检测到未调用工具却声称已完成操作，正在强制重试。", "WARN", turn_id=tid)
                        messages.append({"role": "assistant", "content": text_out})
                        messages.append(
                            {
                                "role": "system",
                                "content": "系统检测：你刚才没有调用任何工具，严禁声称已经完成操作！请立刻调用对应工具，或如实说明无法执行。",
                            }
                        )
                        continue
                    final_text = (
                        "未能自动执行该桌面操作（未触发实际工具调用）。"
                        "你可以换一种更明确的说法，例如：「在QQ里找到张三，输入在吗，不要发送」或「在QQ聊天框里输入你好但是不发送」。"
                    )
                    self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": final_text}, turn_id=tid)
                    break
                final_text = text_out
                break

            executed_any_tool = True

            messages.append(
                {
                    "role": "assistant",
                    "content": text_out,
                    "tool_calls": [
                        {"id": tc.id, "type": "function", "function": {"name": tc.name, "arguments": tc.arguments}}
                        for tc in tool_calls
                    ],
                }
            )
            if any(bool(self.tools.get(tc.name) and self.tools.get(tc.name).is_research) for tc in tool_calls):
                self.sfx.play("research_sweep")
                self.state_machine.transition(JarvisState.RESEARCHING, "Keenable 执行工具...", turn_id=tid)

            for tc in tool_calls:
                self.events.emit(EventType.TOOL_CALL_START, {"id": tc.id, "name": tc.name, "arguments": tc.arguments}, turn_id=tid)

            results = await asyncio.gather(*[self.tools.execute(tc, token=token) for tc in tool_calls])
            for tc, res in zip(tool_calls, results):
                self.events.emit(
                    EventType.TOOL_CALL_RESULT,
                    {"id": tc.id, "name": tc.name, "ok": res.ok, "latency_ms": round(res.latency_ms, 1), "credits": res.credits},
                    turn_id=tid,
                )
                if res.sources:
                    collected_sources.extend(res.sources)
                    self.events.emit(
                        EventType.RESEARCH_SOURCES,
                        {"query": str(tc.arguments.get("query") or tc.name), "mode": tc.name, "sources": res.sources, "latency_ms": round(res.latency_ms, 1), "credits": res.credits},
                        turn_id=tid,
                    )
                    self.events.emit(EventType.KEENABLE_USAGE, self.keenable.stats)
                messages.append({"role": "tool", "tool_call_id": tc.id, "name": tc.name, "content": res.to_llm_content()})

        return final_text, collected_sources

    async def _stream_llm_round(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None,
        turn: TurnContext,
        speak_reply: bool,
    ) -> tuple[str, list[ToolCallRequest]]:
        if not tools:
            text = await self._stream_llm_with_tts(
                messages,
                tools=None,
                turn=turn,
                speak_reply=speak_reply and not self.tts_muted,
            )
            return text, []

        chunks: list[str] = []
        calls: list[ToolCallRequest] = []
        suppress = False
        chunker = SentenceChunker(min_chars=8, max_chars=70, first_min_chars=6, first_max_chars=24)
        epoch = self._speech_epoch
        can_speak = speak_reply and not self.tts_muted and self.player.is_available and self.tts.name != "disabled"
        tts_queue: asyncio.Queue[asyncio.Task[Any] | None] = asyncio.Queue(maxsize=4)
        tts_tasks: list[asyncio.Task[Any]] = []
        tts_aborted = False

        async def _consumer() -> None:
            while True:
                task = await tts_queue.get()
                if task is None:
                    tts_queue.task_done()
                    break
                try:
                    clip = await task
                    if (
                        clip is not None
                        and not turn.token.is_cancelled
                        and not tts_aborted
                        and not self.tts_muted
                        and epoch == self._speech_epoch
                    ):
                        self.state_machine.transition(JarvisState.SPEAKING, "语音播报中", turn_id=turn.turn_id)
                        self.player.enqueue(clip)
                except CancelledError:
                    break
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    self.events.log(f"TTS 合成失败: {exc}", "WARN", turn_id=turn.turn_id)
                finally:
                    tts_queue.task_done()

        def _abort_tts() -> None:
            nonlocal tts_aborted
            if tts_aborted:
                return
            tts_aborted = True
            for t in tts_tasks:
                self._speech_tasks.discard(t)
                if not t.done():
                    t.cancel()
            self.player.stop()

        fake_tool_prose_re = re.compile(
            r"(?:正在使用|调用工具|执行工具)[^。！？\n]{0,16}(?:browser_open|browser_control|launch_app|send_chat_message|desktop_input|window_control|open_folder|shell_exec)",
            re.IGNORECASE,
        )
        consumer_task = asyncio.create_task(_consumer()) if can_speak else None
        if consumer_task is not None:
            self._speech_tasks.add(consumer_task)
        try:
            async for chunk in self.llm.stream_chat(
                messages,
                tools=tools,
                temperature=self.config.llm.temperature,
                top_p=self.config.llm.top_p,
                token=turn.token,
            ):
                turn.token.raise_if_cancelled()
                if chunk.delta_text:
                    self._record_first_token(turn)
                    chunks.append(chunk.delta_text)
                    joined = "".join(chunks)
                    if (
                        "<tool_call>" in joined
                        or "<think>" in joined
                        or fake_tool_prose_re.search(joined)
                        or ("```" in joined and ('"name"' in joined or "```python" in joined or "```json" in joined))
                    ):
                        suppress = True
                        if can_speak:
                            _abort_tts()
                    elif not suppress:
                        self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": chunk.delta_text}, turn_id=turn.turn_id)
                        if can_speak and not tts_aborted and not self.tts_muted and epoch == self._speech_epoch:
                            for sentence in chunker.push(chunk.delta_text):
                                if epoch != self._speech_epoch or self.tts_muted or turn.token.is_cancelled:
                                    break
                                t = asyncio.create_task(self.tts.synthesize(sentence, token=turn.token))
                                tts_tasks.append(t)
                                self._speech_tasks.add(t)
                                await tts_queue.put(t)
                if chunk.tool_calls:
                    calls.extend(chunk.tool_calls)
                    if can_speak:
                        _abort_tts()

            if can_speak:
                if not suppress and not calls and not tts_aborted and not self.tts_muted and epoch == self._speech_epoch:
                    tail = chunker.flush()
                    if tail:
                        t = asyncio.create_task(self.tts.synthesize(tail, token=turn.token))
                        tts_tasks.append(t)
                        self._speech_tasks.add(t)
                        await tts_queue.put(t)
                await tts_queue.put(None)
                if consumer_task is not None:
                    await consumer_task
        except Exception:
            if can_speak:
                _abort_tts()
            if consumer_task is not None:
                consumer_task.cancel()
            raise
        finally:
            for t in tts_tasks:
                self._speech_tasks.discard(t)
            if consumer_task is not None:
                self._speech_tasks.discard(consumer_task)
        return "".join(chunks).strip(), calls

    async def _stream_llm_with_tts(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None,
        turn: TurnContext,
        speak_reply: bool,
    ) -> str:
        chunker = SentenceChunker(min_chars=8, max_chars=70, first_min_chars=6, first_max_chars=24)
        epoch = self._speech_epoch
        full_parts: list[str] = []
        tts_queue: asyncio.Queue[asyncio.Task[Any] | None] = asyncio.Queue(maxsize=4)
        tts_tasks: list[asyncio.Task[Any]] = []
        can_speak = speak_reply and not self.tts_muted and self.player.is_available and self.tts.name != "disabled"

        async def _consumer() -> None:
            while True:
                task = await tts_queue.get()
                if task is None:
                    tts_queue.task_done()
                    break
                try:
                    clip = await task
                    if (
                        clip is not None
                        and not turn.token.is_cancelled
                        and not self.tts_muted
                        and epoch == self._speech_epoch
                    ):
                        self.state_machine.transition(JarvisState.SPEAKING, "语音播报中", turn_id=turn.turn_id)
                        self.player.enqueue(clip)
                except CancelledError:
                    break
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    self.events.log(f"TTS 合成失败: {exc}", "WARN", turn_id=turn.turn_id)
                finally:
                    tts_queue.task_done()

        consumer_task = asyncio.create_task(_consumer()) if can_speak else None
        if consumer_task is not None:
            self._speech_tasks.add(consumer_task)
        try:
            async for chunk in self.llm.stream_chat(
                messages,
                tools=tools,
                temperature=self.config.llm.temperature,
                top_p=self.config.llm.top_p,
                token=turn.token,
            ):
                turn.token.raise_if_cancelled()
                if not chunk.delta_text:
                    continue
                self._record_first_token(turn)
                full_parts.append(chunk.delta_text)
                self.events.emit(EventType.ASSISTANT_TOKEN, {"delta": chunk.delta_text}, turn_id=turn.turn_id)
                if can_speak and not self.tts_muted and epoch == self._speech_epoch:
                    for sentence in chunker.push(chunk.delta_text):
                        if epoch != self._speech_epoch or self.tts_muted or turn.token.is_cancelled:
                            break
                        self.player.register_text(sentence)
                        t = asyncio.create_task(self.tts.synthesize(sentence, token=turn.token))
                        tts_tasks.append(t)
                        self._speech_tasks.add(t)
                        await tts_queue.put(t)

            if can_speak:
                if not self.tts_muted and epoch == self._speech_epoch:
                    tail = chunker.flush()
                    if tail:
                        t = asyncio.create_task(self.tts.synthesize(tail, token=turn.token))
                        tts_tasks.append(t)
                        self._speech_tasks.add(t)
                        await tts_queue.put(t)
                await tts_queue.put(None)
                if consumer_task is not None:
                    await consumer_task
        except Exception:
            for t in tts_tasks:
                self._speech_tasks.discard(t)
                if not t.done():
                    t.cancel()
            if consumer_task is not None:
                consumer_task.cancel()
            raise
        finally:
            for t in tts_tasks:
                self._speech_tasks.discard(t)
            if consumer_task is not None:
                self._speech_tasks.discard(consumer_task)
        return "".join(full_parts).strip()

    async def _speak_one_shot(self, text: str, token: Any = None, *, speech_epoch: int | None = None) -> None:
        if self.tts_muted or not self.player.is_available or self.tts.name == "disabled":
            return
        epoch = self._speech_epoch if speech_epoch is None else speech_epoch
        if epoch != self._speech_epoch:
            return
        self.player.register_text(text)
        cur_task = asyncio.current_task()
        if cur_task is not None:
            self._speech_tasks.add(cur_task)
        chunker = SentenceChunker(min_chars=8, max_chars=70, first_min_chars=6, first_max_chars=24)
        sentences = chunker.push(text)
        tail = chunker.flush()
        if tail:
            sentences.append(tail)
        if not sentences:
            if cur_task is not None:
                self._speech_tasks.discard(cur_task)
            return

        tts_queue: asyncio.Queue[asyncio.Task[Any] | None] = asyncio.Queue(maxsize=4)
        tts_tasks: list[asyncio.Task[Any]] = []

        async def _consumer() -> None:
            while True:
                task = await tts_queue.get()
                if task is None:
                    tts_queue.task_done()
                    break
                try:
                    clip = await task
                    if (
                        clip is not None
                        and not self.tts_muted
                        and epoch == self._speech_epoch
                        and (token is None or not token.is_cancelled)
                    ):
                        self.state_machine.transition(JarvisState.SPEAKING, "语音播报中")
                        self.player.enqueue(clip)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    self.events.log(f"TTS 合成错误: {exc}", "WARN")
                finally:
                    tts_queue.task_done()

        consumer_task = asyncio.create_task(_consumer())
        self._speech_tasks.add(consumer_task)
        try:
            for s in sentences:
                if self.tts_muted or epoch != self._speech_epoch or (token is not None and token.is_cancelled):
                    break
                t = asyncio.create_task(self.tts.synthesize(s, token=token))
                tts_tasks.append(t)
                self._speech_tasks.add(t)
                await tts_queue.put(t)
            await tts_queue.put(None)
            await consumer_task
        except asyncio.CancelledError:
            for t in tts_tasks:
                if not t.done():
                    t.cancel()
            consumer_task.cancel()
            raise
        except Exception:
            for t in tts_tasks:
                if not t.done():
                    t.cancel()
            consumer_task.cancel()
        finally:
            for t in tts_tasks:
                self._speech_tasks.discard(t)
            self._speech_tasks.discard(consumer_task)
            if cur_task is not None:
                self._speech_tasks.discard(cur_task)

    # ---------- Diagnostics ----------
    async def run_diagnostics(self) -> dict[str, Any]:
        llm_info = await self.llm.health_check()
        keenable_info: dict[str, Any] = {
            "authenticated": self.keenable.is_authenticated,
            "mode": self.keenable.stats["mode"],
            "base_url": self.config.keenable.base_url,
            "online": None,
            "identity": None,
            "balance_usd": None,
            "error": None,
        }
        if self.keenable.is_authenticated:
            try:
                ov = await self.keenable.get_account_overview()
                keenable_info["online"] = True
                keenable_info["identity"] = ov["identity"]
                keenable_info["balance_usd"] = ov["balance_usd"]
            except Exception as exc:
                keenable_info["online"] = False
                keenable_info["error"] = str(exc)
        gpu = get_gpu_stats()
        return {
            "llm": llm_info,
            "keenable": keenable_info,
            "asr": self.asr.name,
            "tts": self.tts.name,
            "gpu": gpu.to_dict() if gpu else None,
            "audio_output": self.player.is_available,
            "audio_input": self.recorder.has_input_device(),
            "active_window": get_active_window_context().to_summary(),
        }

    def run_diagnostics_sync(self, timeout: float = 15.0) -> dict[str, Any]:
        return self.run_coro(self.run_diagnostics(), timeout=timeout)
