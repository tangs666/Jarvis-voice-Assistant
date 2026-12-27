"""Verification layer: post-action re-observation, domain success criteria & retry capping."""

from __future__ import annotations

from jarvis.gui_agent.models import (
    ActionType,
    GUIAction,
    ScreenObservation,
    StepExecutionResult,
    VerificationResult,
)
from jarvis.os_control.sky_context import text_matches_expected


_APP_WINDOW_ALIASES: dict[str, tuple[str, ...]] = {
    "抖音": ("抖音", "douyin"),
    "douyin": ("抖音", "douyin"),
    "快手": ("快手", "kuaishou"),
    "kuaishou": ("快手", "kuaishou"),
    "微信": ("微信", "wechat", "weixin"),
    "wechat": ("微信", "wechat", "weixin"),
    "qq": ("qq",),
    "钉钉": ("钉钉", "dingtalk"),
    "飞书": ("飞书", "feishu", "lark"),
    "企业微信": ("企业微信", "wxwork"),
    "记事本": ("记事本", "notepad"),
    "计算器": ("计算器", "calc", "calculator"),
    "画图": ("画图", "mspaint", "paint"),
    "任务管理器": ("任务管理器", "taskmgr"),
    "浏览器": ("edge", "msedge", "chrome", "firefox", "浏览器"),
    "哔哩哔哩": ("哔哩哔哩", "bilibili", "b站"),
    "b站": ("哔哩哔哩", "bilibili", "b站"),
}


_ACTION_CN_LABELS: dict[ActionType, str] = {
    ActionType.OPEN_APP: "打开软件",
    ActionType.FOCUS_WINDOW: "切换窗口",
    ActionType.CLICK: "点击控件",
    ActionType.TYPE: "输入文字",
    ActionType.HOTKEY: "快捷键",
    ActionType.SCROLL: "滚动页面",
    ActionType.WAIT: "等待界面",
    ActionType.SPEAK: "语音播报",
    ActionType.ASK_USER: "询问确认",
    ActionType.OPEN_URL: "打开网页",
    ActionType.BROWSER_TAB: "标签页操作",
    ActionType.BROWSER_READ_TOP: "读取搜索结果",
    ActionType.OPEN_FILE: "打开文件",
    ActionType.OPEN_FOLDER: "打开文件夹",
    ActionType.CLOSE_WINDOW: "关闭窗口",
    ActionType.WINDOW_CONTROL: "窗口控制",
    ActionType.CLIPBOARD: "剪贴板操作",
    ActionType.SCREENSHOT: "截图",
    ActionType.VIDEO_SWIPE: "切换视频",
    ActionType.CHAT_DRAFT: "填写聊天草稿",
    ActionType.CHAT_SEND: "发送消息",
    ActionType.CHAT_CLEAR: "清空输入框",
    ActionType.CHAT_READ_DRAFT: "朗读草稿",
}


class ActionVerifier:
    """Verifies every executed GUI action against real post-action observations.

    Enforces retry cap (default max 2 retries -> stop on 3rd failure with clear state report).
    """

    def __init__(self, *, max_retries: int = 2) -> None:
        self.max_retries = max(0, int(max_retries))

    def verify(
        self,
        action: GUIAction,
        result: StepExecutionResult,
        *,
        attempt: int = 1,
        observation: ScreenObservation | None = None,
    ) -> VerificationResult:
        obs_summary = observation.active_window.title if observation is not None else ""

        # Sensitive blocks & user pauses MUST NOT be retried
        if result.sensitive_blocked:
            return VerificationResult(
                passed=False,
                reason=result.error or "这个页面我不碰",
                should_retry=False,
                observed_summary=obs_summary,
            )
        if result.paused:
            return VerificationResult(
                passed=False,
                reason=result.error or "已暂停",
                should_retry=False,
                observed_summary=obs_summary,
            )
        can_retry = attempt <= self.max_retries

        # Validate CHAT_DRAFT strictly BEFORE accepting needs_confirm (never fake success when verified=False!)
        if action.action == ActionType.CHAT_DRAFT:
            if result.data.get("sent"):
                return VerificationResult(
                    passed=False,
                    reason="安全违规：草稿动作意外发送了消息",
                    should_retry=False,
                    observed_summary=obs_summary,
                )
            if not result.ok:
                if result.needs_confirm:
                    return VerificationResult(
                        passed=True,
                        reason="等待用户确认",
                        should_retry=False,
                        observed_summary=obs_summary,
                    )
                no_retry = bool(result.data.get("no_retry")) or any(
                    k in (result.error or "") for k in ("收在托盘里", "停在登录窗口", "会话没切换过去", "消息内容不能为空")
                )
                return VerificationResult(
                    passed=False,
                    reason=result.error or "草稿填入失败",
                    should_retry=False if no_retry else can_retry,
                    observed_summary=obs_summary,
                )
            if not bool(result.data.get("verified")):
                return VerificationResult(
                    passed=False,
                    reason="未检测到文字落入输入框",
                    should_retry=can_retry,
                    retry_hint="重新聚焦输入框并粘贴",
                    observed_summary=obs_summary,
                    metrics={"verified": False},
                )
            return VerificationResult(
                passed=True,
                reason="文字已填好未发送（已校验）",
                observed_summary=obs_summary,
                metrics={"verified": True},
            )

        if action.action == ActionType.CHAT_CLEAR and not (action.text or "").strip():
            if (
                not result.ok
                or result.data.get("cleared") is False
                or result.data.get("verified") is False
            ):
                return VerificationResult(
                    passed=False,
                    reason=result.error or result.summary or "未确认输入框已清空",
                    should_retry=False if result.data.get("no_retry") else can_retry,
                    observed_summary=obs_summary,
                    metrics=dict(result.data),
                )
            return VerificationResult(
                passed=True,
                reason=result.summary or "输入框已清空",
                observed_summary=obs_summary,
                metrics=dict(result.data),
            )

        if result.needs_confirm:
            # Waiting for user confirmation is a valid stopping state, not a failure
            return VerificationResult(
                passed=True,
                reason="等待用户确认",
                should_retry=False,
                observed_summary=obs_summary,
            )

        # Short-video stuck or uncertain-scene condition: stop immediately, do NOT retry blindly
        if action.action == ActionType.VIDEO_SWIPE and not result.ok:
            if "滑不动了" in result.error or "当前不确定是不是短视频流" in result.error:
                return VerificationResult(
                    passed=False,
                    reason=result.error,
                    should_retry=False,
                    observed_summary=obs_summary,
                    metrics=dict(result.data),
                )

        if not result.ok:
            no_retry = bool(result.data.get("no_retry")) or any(
                k in (result.error or "") for k in ("收在托盘里", "停在登录窗口", "会话没切换过去")
            )
            if (
                no_retry
                or action.action == ActionType.WAIT
                or "等待超时" in result.error
                or "请告诉我安装路径" in result.error
                or "管理员权限开的" in result.error
                or "手动输入" in result.error
                or "输入校验不一致（已重试1次" in result.error
            ):
                return VerificationResult(
                    passed=False,
                    reason=result.error or f"{action.action.value} 执行失败",
                    should_retry=False,
                    observed_summary=obs_summary,
                )
            return VerificationResult(
                passed=False,
                reason=result.error or f"{action.action.value} 执行失败",
                should_retry=can_retry,
                retry_hint="重新观察当前窗口后重试",
                observed_summary=obs_summary,
            )

        # Domain-specific post-checks
        act = action.action
        if act == ActionType.OPEN_URL:
            if result.method_used == "native_video_search":
                plat = str(result.data.get("platform") or action.target or "").strip().lower()
                aliases = _APP_WINDOW_ALIASES.get(plat, (plat,)) if plat else ()
                if aliases and observation is not None and observation.windows:
                    found = any(
                        any(a in (w.title + " " + w.process).lower() for a in aliases)
                        for w in observation.windows
                    )
                    active_hay = (observation.active_window.title + " " + observation.active_window.process).lower()
                    if not found and not any(a in active_hay for a in aliases):
                        return VerificationResult(
                            passed=False,
                            reason=f"未检测到「{action.target}」客户端窗口",
                            should_retry=can_retry,
                            observed_summary=obs_summary,
                        )
                return VerificationResult(passed=True, reason=result.summary or "已在客户端搜索", observed_summary=obs_summary)
            expected = str(action.verify_expect or action.text or action.value or "").strip()
            if expected and observation is not None:
                haystack = f"{observation.active_window.title} {observation.clipboard_text}"
                ocr_txt = " ".join(str(x.get("text", "")) for x in observation.ocr_lines)
                full = f"{haystack} {ocr_txt}"
                if not text_matches_expected(full, expected) and expected.lower() not in str(result.data.get("url", "")).lower():
                    return VerificationResult(
                        passed=False,
                        reason=f"页面没加载出来或未出现「{expected}」",
                        should_retry=can_retry,
                        retry_hint="等待加载后重试",
                        observed_summary=obs_summary,
                    )
            return VerificationResult(passed=True, reason="网页已就绪", observed_summary=obs_summary)

        if act == ActionType.BROWSER_READ_TOP:
            titles = result.data.get("titles") or []
            if not titles:
                return VerificationResult(
                    passed=False,
                    reason="找不到搜索结果标题",
                    should_retry=can_retry,
                    observed_summary=obs_summary,
                )
            return VerificationResult(
                passed=True,
                reason=f"已读取 {len(titles)} 条结果标题",
                observed_summary=obs_summary,
                metrics={"title_count": len(titles)},
            )

        if act in (ActionType.OPEN_APP, ActionType.FOCUS_WINDOW):
            raw_target = (action.match or action.target or action.app or "").strip()
            target = raw_target.lower()
            aliases = _APP_WINDOW_ALIASES.get(target, (target,)) if target else ()
            if result.method_used == "browser_fallback" or result.data.get("url"):
                aliases = (*aliases, "msedge", "chrome", "firefox", "edge")
            if target and observation is not None and observation.windows:
                found = any(
                    any(a in (w.title + " " + w.process).lower() for a in aliases)
                    for w in observation.windows
                )
                active_hay = (observation.active_window.title + " " + observation.active_window.process).lower()
                if not found and not any(a in active_hay for a in aliases):
                    return VerificationResult(
                        passed=False,
                        reason=f"未检测到「{raw_target}」窗口",
                        should_retry=can_retry,
                        observed_summary=obs_summary,
                    )
            return VerificationResult(passed=True, reason=result.summary or "窗口已就绪", observed_summary=obs_summary)

        if act == ActionType.CLICK and action.verify_expect and observation is not None:
            ocr_txt = " ".join(str(x.get("text", "")) for x in observation.ocr_lines)
            haystack = f"{observation.active_window.title} {observation.clipboard_text} {ocr_txt}"
            if not text_matches_expected(haystack, action.verify_expect):
                return VerificationResult(
                    passed=False,
                    reason=f"点击后未出现预期变化「{action.verify_expect}」",
                    should_retry=can_retry,
                    observed_summary=obs_summary,
                )

        if act == ActionType.VIDEO_SWIPE:
            diffs = result.data.get("diffs") or []
            return VerificationResult(
                passed=True,
                reason=f"画面已切换（{len(diffs)} 次）",
                observed_summary=obs_summary,
                metrics={"diffs": diffs},
            )

        return VerificationResult(passed=True, reason=result.summary or "已执行", observed_summary=obs_summary)

    def format_stuck_report(self, action: GUIAction, ver: VerificationResult, observation: ScreenObservation | None = None) -> str:
        act_label = _ACTION_CN_LABELS.get(action.action, action.action.value)
        if observation is not None and observation.active_window.title:
            proc = observation.active_window.process
            win = f"{observation.active_window.title}（{proc}）" if proc else observation.active_window.title
        else:
            win = "未知窗口"
        hints: list[str] = []
        if observation is not None:
            for c in observation.controls:
                name = (c.name or "").strip()
                if name and not c.is_password and name not in hints:
                    hints.append(name[:16])
                if len(hints) >= 4:
                    break
            if len(hints) < 4:
                for ln in observation.ocr_lines:
                    txt = str(ln.get("text", "")).strip()
                    if txt and txt not in hints:
                        hints.append(txt[:16])
                    if len(hints) >= 4:
                        break
        suffix = f"，可见内容：{' / '.join(hints)}" if hints else ""
        return f"卡在「{act_label}」，{ver.reason}，当前窗口：{win}{suffix}"
