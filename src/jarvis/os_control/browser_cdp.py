"""Zero-bloat real Microsoft Edge controller via Chrome DevTools Protocol (CDP)."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import aiohttp

from jarvis.config import PROJECT_ROOT
from jarvis.core.cancellation import CancellationToken
from jarvis.os_control.guard import ActionGuard, RiskLevel

SITE_ALIASES: dict[str, tuple[str, str]] = {
    "b站": ("https://www.bilibili.com/", "https://search.bilibili.com/all?keyword={q}"),
    "bilibili": ("https://www.bilibili.com/", "https://search.bilibili.com/all?keyword={q}"),
    "哔哩哔哩": ("https://www.bilibili.com/", "https://search.bilibili.com/all?keyword={q}"),
    "知乎": ("https://www.zhihu.com/", "https://www.zhihu.com/search?type=content&q={q}"),
    "zhihu": ("https://www.zhihu.com/", "https://www.zhihu.com/search?type=content&q={q}"),
    "百度": ("https://www.baidu.com/", "https://www.baidu.com/s?wd={q}"),
    "baidu": ("https://www.baidu.com/", "https://www.baidu.com/s?wd={q}"),
    "必应": ("https://www.bing.com/", "https://www.bing.com/search?q={q}"),
    "bing": ("https://www.bing.com/", "https://www.bing.com/search?q={q}"),
    "github": ("https://github.com/", "https://github.com/search?q={q}"),
    "淘宝": ("https://www.taobao.com/", "https://s.taobao.com/search?q={q}"),
    "taobao": ("https://www.taobao.com/", "https://s.taobao.com/search?q={q}"),
    "京东": ("https://www.jd.com/", "https://search.jd.com/Search?keyword={q}"),
    "jd": ("https://www.jd.com/", "https://search.jd.com/Search?keyword={q}"),
    "小红书": ("https://www.xiaohongshu.com/", "https://www.xiaohongshu.com/search_result?keyword={q}"),
    "抖音": ("https://www.douyin.com/", "https://www.douyin.com/search/{q}"),
    "douyin": ("https://www.douyin.com/", "https://www.douyin.com/search/{q}"),
    "快手": ("https://www.kuaishou.com/", "https://www.kuaishou.com/search/video?searchKey={q}"),
    "kuaishou": ("https://www.kuaishou.com/", "https://www.kuaishou.com/search/video?searchKey={q}"),
    "微博": ("https://weibo.com/", "https://s.weibo.com/weibo?q={q}"),
    "豆瓣": ("https://www.douban.com/", "https://www.douban.com/search?q={q}"),
    "youtube": ("https://www.youtube.com/", "https://www.youtube.com/results?search_query={q}"),
    "google": ("https://www.google.com/", "https://www.google.com/search?q={q}"),
    "谷歌": ("https://www.google.com/", "https://www.google.com/search?q={q}"),
    "csdn": ("https://www.csdn.net/", "https://so.csdn.net/so/search?q={q}"),
    "gitee": ("https://gitee.com/", "https://so.gitee.com/?q={q}"),
}

_DOMAIN_RE = re.compile(r"^[a-zA-Z0-9-]+(\.[a-zA-Z0-9-]+)+(/.*)?$")
_SENSITIVE_ACTION_RE = re.compile(
    r"(支付|付款|下单|立即购买|确认购买|结算|转账|充值|删除账号|注销|提交订单|确认删除|"
    r"pay\b|checkout\b|purchase\b|delete\s+account|transfer\b|buy\s+now|place\s+order)",
    re.IGNORECASE,
)
_SENSITIVE_INPUT_RE = re.compile(
    r"(password|passwd|密码|验证码|captcha|otp|银行卡|cvv|支付密码|card\s*number)",
    re.IGNORECASE,
)


def resolve_browser_target(target: str, search_query: str = "") -> str:
    """Resolve a site alias, raw URL, domain, or plain query into a concrete http(s) URL."""
    raw = (target or "").strip()
    q = (search_query or "").strip()
    if raw.lower().startswith(("http://", "https://")):
        return raw

    low = raw.lower()
    # Exact alias match
    if low in SITE_ALIASES:
        home, tmpl = SITE_ALIASES[low]
        if q and tmpl:
            return tmpl.format(q=quote_plus(q))
        return home

    # Prefix / suffix alias match (e.g. "b站搜索", "打开知乎")
    cleaned = re.sub(r"(搜索|搜一下|搜|网站|官网|首页)$", "", low).strip()
    if cleaned in SITE_ALIASES:
        home, tmpl = SITE_ALIASES[cleaned]
        if q and tmpl:
            return tmpl.format(q=quote_plus(q))
        return home

    # Looks like a bare domain (e.g. "example.com" or "docs.python.org/3/")
    if _DOMAIN_RE.match(raw) and " " not in raw:
        return f"https://{raw}"

    # Fallback: Bing search combining target + search_query
    combined = " ".join(p for p in (raw, q) if p).strip()
    if not combined:
        return "https://www.bing.com/"
    return f"https://www.bing.com/search?q={quote_plus(combined)}"


def is_sensitive_browser_action(text: str, url: str = "") -> tuple[bool, str]:
    """Return (True, matched_term) if clicking an element looks like a payment/destructive action."""
    haystack = f"{text or ''} {url or ''}"
    m = _SENSITIVE_ACTION_RE.search(haystack)
    if m:
        return True, m.group(0)
    return False, ""


def is_sensitive_input_field(field_desc: str) -> bool:
    """Return True if an input field requests passwords, OTP/CAPTCHAs, or banking info."""
    return bool(_SENSITIVE_INPUT_RE.search(field_desc or ""))


def _find_edge_exe() -> str | None:
    from jarvis.os_control.windows import resolve_app_executable

    for name in ("edge", "chrome", "firefox"):
        hit = resolve_app_executable(name)
        if hit is not None:
            return str(hit)
    return None


def _is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            return s.connect_ex((host, port)) == 0
    except OSError:
        return False


def _pick_free_port(preferred: int = 9222) -> int:
    if not _is_port_in_use(preferred):
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _focus_edge_window() -> None:
    if sys.platform != "win32":
        return
    try:
        from jarvis.os_control.desktop import DesktopController

        DesktopController().focus_window("edge")
    except Exception:
        pass


_INSPECT_JS = """
(() => {
  const maxEls = %d;
  const maxText = %d;
  const selector = 'a[href], button, input, textarea, select, [role="button"], [role="link"], [role="searchbox"]';
  const nodes = Array.from(document.querySelectorAll(selector));
  const picked = [];
  window.__jarvisEls = [];
  for (const el of nodes) {
    if (picked.length >= maxEls) break;
    const rect = el.getBoundingClientRect();
    if (!rect || rect.width < 4 || rect.height < 4) continue;
    const st = window.getComputedStyle(el);
    if (!st || st.visibility === 'hidden' || st.display === 'none' || st.opacity === '0') continue;
    const tag = (el.tagName || '').toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const rawLabel = (
      el.innerText ||
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      el.getAttribute('title') ||
      el.value ||
      ''
    ).replace(/\\s+/g, ' ').trim();
    const href = tag === 'a' ? (el.href || el.getAttribute('href') || '') : '';
    if (!rawLabel && tag !== 'input' && tag !== 'textarea') continue;
    const idx = window.__jarvisEls.length + 1;
    window.__jarvisEls.push(el);
    picked.push({
      idx,
      tag,
      type,
      label: rawLabel.slice(0, 80),
      href: String(href).slice(0, 140)
    });
  }
  const root = document.querySelector('main, article') || document.body;
  const bodyText = root ? (root.innerText || '').replace(/\\n{3,}/g, '\\n\\n').trim().slice(0, maxText) : '';
  return {
    title: document.title || '',
    url: location.href || '',
    text: bodyText,
    elements: picked
  };
})()
"""


class EdgeCDPController:
    """Drives the user's local Microsoft Edge directly over CDP with zero extra binaries."""

    def __init__(
        self,
        *,
        port: int = 9222,
        profile_dir: Path | None = None,
        edge_path: str | None = None,
    ) -> None:
        self.port = int(port)
        self.profile_dir = Path(profile_dir) if profile_dir else (PROJECT_ROOT / "data" / "edge_cdp_profile")
        self._edge_path = edge_path
        self._session: aiohttp.ClientSession | None = None
        self._launched_pid: int | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15.0))
        return self._session

    async def aclose(self) -> None:
        """Close HTTP client cleanly without killing the user's open Edge window."""
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _probe_cdp(self) -> bool:
        try:
            sess = await self._get_session()
            async with sess.get(f"{self.base_url}/json/version", timeout=aiohttp.ClientTimeout(total=1.5)) as resp:
                return resp.status == 200
        except Exception:
            return False

    async def _list_targets(self) -> list[dict[str, Any]]:
        try:
            sess = await self._get_session()
            async with sess.get(f"{self.base_url}/json/list", timeout=aiohttp.ClientTimeout(total=2.5)) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
                return data if isinstance(data, list) else []
        except Exception:
            return []

    async def _active_page_target(self) -> dict[str, Any] | None:
        targets = await self._list_targets()
        pages = [
            t
            for t in targets
            if t.get("type") == "page"
            and t.get("webSocketDebuggerUrl")
            and not str(t.get("url", "")).startswith(("devtools://", "chrome-extension://", "edge://extensions"))
        ]
        if not pages:
            return None
        for p in pages:
            url = str(p.get("url", ""))
            if url and url != "about:blank":
                return p
        return pages[0]

    async def ensure_browser(self, token: CancellationToken | None = None) -> tuple[bool, str]:
        """Ensure an Edge instance with remote debugging enabled is reachable."""
        if token is not None and token.is_cancelled:
            return False, "操作已取消。"
        if await self._probe_cdp():
            return True, f"已连接现有 Edge ({self.base_url})"

        exe = self._edge_path or _find_edge_exe()
        if not exe:
            return False, "未找到本机 Microsoft Edge 或 Chrome 可执行文件。"

        self.port = _pick_free_port(self.port)
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        args = [
            exe,
            f"--remote-debugging-port={self.port}",
            f"--user-data-dir={self.profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disk-cache-size=10485760",
            "--media-cache-size=10485760",
            "about:blank",
        ]
        try:
            proc = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
            )
            self._launched_pid = proc.pid
        except Exception as exc:
            return False, f"启动 Edge 失败: {exc}"

        deadline = asyncio.get_running_loop().time() + 8.0
        while asyncio.get_running_loop().time() < deadline:
            if token is not None and token.is_cancelled:
                return False, "操作已取消。"
            target = await self._active_page_target()
            if target is not None:
                return True, f"已启动并连接本机 Edge ({self.base_url})"
            await asyncio.sleep(0.25)
        return False, "Edge 已启动，但未能连接调试端口。"

    async def _cdp_command(
        self,
        ws_url: str,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        sess = await self._get_session()
        cmd_id = 1
        async with sess.ws_connect(ws_url, heartbeat=15.0, max_msg_size=8 * 1024 * 1024) as ws:
            payload = {"id": cmd_id, "method": method, "params": params or {}}
            await ws.send_str(json.dumps(payload))
            deadline = asyncio.get_running_loop().time() + timeout
            while asyncio.get_running_loop().time() < deadline:
                rem = max(0.2, deadline - asyncio.get_running_loop().time())
                msg = await ws.receive(timeout=rem)
                if msg.type == aiohttp.WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    if data.get("id") == cmd_id:
                        return data
                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                    break
        return {}

    async def _cdp_eval(
        self,
        ws_url: str,
        expression: str,
        *,
        await_promise: bool = True,
        timeout: float = 12.0,
    ) -> Any:
        res = await self._cdp_command(
            ws_url,
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
            timeout=timeout,
        )
        return res.get("result", {}).get("result", {}).get("value")

    async def _wait_for_ready(self, ws_url: str, *, max_wait: float = 6.0, token: CancellationToken | None = None) -> None:
        deadline = asyncio.get_running_loop().time() + max_wait
        while asyncio.get_running_loop().time() < deadline:
            if token is not None and token.is_cancelled:
                return
            try:
                state = await self._cdp_eval(ws_url, "document.readyState", await_promise=False, timeout=2.0)
                if state in ("interactive", "complete"):
                    return
            except Exception:
                pass
            await asyncio.sleep(0.25)

    async def _require_target(self, token: CancellationToken | None = None) -> tuple[dict[str, Any] | None, str]:
        ok, msg = await self.ensure_browser(token=token)
        if not ok:
            return None, msg
        target = await self._active_page_target()
        if target is None:
            return None, "未找到可用的浏览器标签页。"
        return target, ""

    async def open_page(
        self,
        target: str,
        search_query: str = "",
        *,
        token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        """Open a site alias, URL, or search query directly in real Microsoft Edge."""
        url = resolve_browser_target(target, search_query=search_query)
        page, err = await self._require_target(token=token)
        if page is None:
            return {"ok": False, "error": err, "url": url}

        ws_url = str(page["webSocketDebuggerUrl"])
        await self._cdp_command(ws_url, "Page.navigate", {"url": url})
        await self._wait_for_ready(ws_url, max_wait=6.0, token=token)
        _focus_edge_window()
        await asyncio.sleep(0.35)
        snap = await self.inspect_page(token=token)
        snap["navigated_to"] = url
        return snap

    async def inspect_page(
        self,
        max_elements: int = 25,
        max_text: int = 2200,
        *,
        token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        """Extract title, URL, visible body excerpt, and indexed interactive elements."""
        page, err = await self._require_target(token=token)
        if page is None:
            return {"ok": False, "error": err}
        ws_url = str(page["webSocketDebuggerUrl"])
        data = await self._cdp_eval(ws_url, _INSPECT_JS % (int(max_elements), int(max_text)), await_promise=False)
        if not isinstance(data, dict):
            return {"ok": True, "title": str(page.get("title", "")), "url": str(page.get("url", "")), "text": "", "elements": []}
        return {"ok": True, **data}

    async def click(
        self,
        target: str,
        *,
        guard: ActionGuard | None = None,
        token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        """Click an element by numeric index or visible text, with sensitive-action guard."""
        raw = str(target or "").strip()
        if not raw:
            return {"ok": False, "error": "请指定要点击的序号或文字。"}
        page, err = await self._require_target(token=token)
        if page is None:
            return {"ok": False, "error": err}
        ws_url = str(page["webSocketDebuggerUrl"])

        find_js = f"""
        (() => {{
          const q = {json.dumps(raw, ensure_ascii=False)};
          let el = null;
          if (/^\\d+$/.test(q) && Array.isArray(window.__jarvisEls)) {{
            el = window.__jarvisEls[parseInt(q, 10) - 1] || null;
          }}
          if (!el && Array.isArray(window.__jarvisEls)) {{
            const ql = q.toLowerCase();
            el = window.__jarvisEls.find(e => ((e.innerText || e.getAttribute('aria-label') || e.getAttribute('title') || e.value || '').toLowerCase().includes(ql))) || null;
          }}
          if (!el) {{
            const ql = q.toLowerCase();
            const cands = Array.from(document.querySelectorAll('a, button, [role="button"], input[type="submit"]'));
            el = cands.find(e => ((e.innerText || e.getAttribute('aria-label') || e.getAttribute('title') || e.value || '').toLowerCase().includes(ql))) || null;
          }}
          if (!el) return {{found: false}};
          window.__jarvisClickEl = el;
          return {{
            found: true,
            tag: (el.tagName || '').toLowerCase(),
            label: ((el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || el.value || '').replace(/\\s+/g, ' ').trim()).slice(0, 100),
            href: String(el.href || el.getAttribute('href') || '').slice(0, 200)
          }};
        }})()
        """
        meta = await self._cdp_eval(ws_url, find_js, await_promise=False)
        if not isinstance(meta, dict) or not meta.get("found"):
            return {"ok": False, "error": f"未在当前页面找到匹配「{raw}」的可点击元素。"}

        label = str(meta.get("label", ""))
        href = str(meta.get("href", ""))
        sensitive, matched = is_sensitive_browser_action(label, href)
        if sensitive:
            if guard is None:
                return {"ok": False, "blocked": True, "error": f"安全拦截：检测到敏感操作「{matched}」，需要人工确认。"}
            approved = await guard.request_approval(
                f"浏览器敏感点击：{matched}",
                f"即将点击「{label or raw}」\n链接：{href or '当前页面按钮'}",
                risk=RiskLevel.HIGH,
            )
            if not approved:
                return {"ok": False, "blocked": True, "error": f"已取消敏感点击操作「{label or raw}」。"}

        click_js = """
        (() => {
          const el = window.__jarvisClickEl;
          if (!el) return false;
          el.scrollIntoView({block: 'center', behavior: 'instant'});
          if (el.tagName && el.tagName.toLowerCase() === 'a') {
            el.removeAttribute('target');
          }
          el.click();
          return true;
        })()
        """
        clicked = await self._cdp_eval(ws_url, click_js, await_promise=False)
        if not clicked:
            return {"ok": False, "error": "元素点击失败。"}
        _focus_edge_window()
        await asyncio.sleep(1.2)
        if token is not None and token.is_cancelled:
            return {"ok": False, "error": "操作已取消。"}
        snap = await self.inspect_page(token=token)
        snap["clicked"] = label or raw
        return snap

    async def type_text(
        self,
        text: str,
        target: str = "",
        *,
        press_enter: bool = True,
        guard: ActionGuard | None = None,
        token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        """Type into an input/searchbox (with password/OTP guardrail) and optionally press Enter."""
        value = str(text or "")
        page, err = await self._require_target(token=token)
        if page is None:
            return {"ok": False, "error": err}
        ws_url = str(page["webSocketDebuggerUrl"])

        find_js = f"""
        (() => {{
          const q = {json.dumps((target or "").strip(), ensure_ascii=False)};
          let el = null;
          if (q && /^\\d+$/.test(q) && Array.isArray(window.__jarvisEls)) {{
            el = window.__jarvisEls[parseInt(q, 10) - 1] || null;
          }}
          if (!el && q) {{
            const ql = q.toLowerCase();
            const inputs = Array.from(document.querySelectorAll('input, textarea, [contenteditable="true"]'));
            el = inputs.find(e => ((e.getAttribute('placeholder') || e.getAttribute('aria-label') || e.name || e.id || '').toLowerCase().includes(ql))) || null;
          }}
          if (!el) {{
            el = document.querySelector(
              'input.nav-search-input, #kw, #chat-textarea, #sb_form_q, '
              + 'input[type="search"], input[name="q"], input[name="wd"], input[name="keyword"], '
              + 'input[placeholder*="搜索"], textarea[placeholder*="搜索"], [role="searchbox"], [role="textbox"]'
            )
              || (document.activeElement && ['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName) ? document.activeElement : null)
              || Array.from(document.querySelectorAll('input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]):not([type="submit"]):not([type="button"]), textarea, [contenteditable="true"]'))
                  .find(e => {{ const r = e.getBoundingClientRect(); return r && r.width > 40 && r.height > 12; }})
              || null;
          }}
          if (!el) return {{found: false}};
          window.__jarvisInputEl = el;
          const desc = [el.type, el.name, el.id, el.getAttribute('placeholder'), el.getAttribute('aria-label')].filter(Boolean).join(' ');
          return {{found: true, tag: (el.tagName || '').toLowerCase(), type: (el.type || '').toLowerCase(), desc}};
        }})()
        """
        meta = await self._cdp_eval(ws_url, find_js, await_promise=False)
        if not isinstance(meta, dict) or not meta.get("found"):
            return {"ok": False, "error": "未找到可输入的输入框。"}

        desc = str(meta.get("desc", ""))
        if is_sensitive_input_field(desc):
            if guard is None:
                return {"ok": False, "blocked": True, "error": f"安全拦截：检测到敏感输入框（{desc}），请手动输入。"}
            approved = await guard.request_approval(
                "敏感输入框确认",
                f"检测到密码/验证码/支付类输入框：{desc}\n确定允许填入吗？",
                risk=RiskLevel.HIGH,
            )
            if not approved:
                return {"ok": False, "blocked": True, "error": "已拒绝向敏感输入框自动输入。"}

        fill_js = f"""
        (() => {{
          const el = window.__jarvisInputEl;
          if (!el) return false;
          el.focus();
          const val = {json.dumps(value, ensure_ascii=False)};
          if (el.isContentEditable) {{
            el.textContent = val;
          }} else {{
            const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
            const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
            if (setter) setter.call(el, val); else el.value = val;
          }}
          el.dispatchEvent(new Event('input', {{bubbles: true}}));
          el.dispatchEvent(new Event('change', {{bubbles: true}}));
          return true;
        }})()
        """
        ok_fill = await self._cdp_eval(ws_url, fill_js, await_promise=False)
        if not ok_fill:
            return {"ok": False, "error": "向输入框填入文字失败。"}

        if press_enter:
            await self._cdp_command(
                ws_url,
                "Input.dispatchKeyEvent",
                {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13},
            )
            await self._cdp_command(
                ws_url,
                "Input.dispatchKeyEvent",
                {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13},
            )
            await self._cdp_eval(
                ws_url,
                """(() => {
                  const el = window.__jarvisInputEl;
                  if (el && el.form && typeof el.form.requestSubmit === 'function') {
                    try { el.form.requestSubmit(); } catch {}
                  }
                  return true;
                })()""",
                await_promise=False,
            )
            await asyncio.sleep(1.2)
        _focus_edge_window()
        snap = await self.inspect_page(token=token)
        snap["typed"] = value
        return snap

    async def open_and_type(
        self,
        site_or_url: str,
        text: str,
        *,
        target: str = "",
        press_enter: bool = False,
        guard: ActionGuard | None = None,
        token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        """Type into the active Edge tab, or navigate to the named site first if needed."""
        raw_site = (site_or_url or "").strip()
        if not raw_site or raw_site in ("当前网页", "当前页面", "这个网页", "这个页面", "网页", "浏览器"):
            return await self.type_text(text, target=target, press_enter=press_enter, guard=guard, token=token)

        from urllib.parse import urlparse

        desired_url = resolve_browser_target(raw_site)
        desired_host = (urlparse(desired_url).hostname or "").lower().removeprefix("www.")
        cur_host = ""
        if await self._probe_cdp():
            page = await self._active_page_target()
            if page is not None:
                cur_host = (urlparse(str(page.get("url", ""))).hostname or "").lower().removeprefix("www.")
        if not cur_host or (desired_host and desired_host not in cur_host and cur_host not in desired_host):
            opened = await self.open_page(raw_site, token=token)
            if not opened.get("ok"):
                return opened
            await asyncio.sleep(0.8)
        return await self.type_text(text, target=target, press_enter=press_enter, guard=guard, token=token)

    async def scroll(
        self,
        direction: str = "down",
        amount: int = 650,
        *,
        token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        page, err = await self._require_target(token=token)
        if page is None:
            return {"ok": False, "error": err}
        ws_url = str(page["webSocketDebuggerUrl"])
        d = (direction or "down").strip().lower()
        amt = max(100, min(int(amount), 3000))
        if d == "top":
            js = "window.scrollTo(0, 0); true"
        elif d == "bottom":
            js = "window.scrollTo(0, document.body.scrollHeight); true"
        elif d == "up":
            js = f"window.scrollBy(0, -{amt}); true"
        else:
            js = f"window.scrollBy(0, {amt}); true"
        await self._cdp_eval(ws_url, js, await_promise=False)
        _focus_edge_window()
        await asyncio.sleep(0.25)
        return await self.inspect_page(token=token)

    async def go_back(self, *, token: CancellationToken | None = None) -> dict[str, Any]:
        page, err = await self._require_target(token=token)
        if page is None:
            return {"ok": False, "error": err}
        ws_url = str(page["webSocketDebuggerUrl"])
        await self._cdp_eval(ws_url, "history.back(); true", await_promise=False)
        await asyncio.sleep(0.8)
        return await self.inspect_page(token=token)

    async def read_page(self, max_chars: int = 6000, *, token: CancellationToken | None = None) -> dict[str, Any]:
        page, err = await self._require_target(token=token)
        if page is None:
            return {"ok": False, "error": err}
        ws_url = str(page["webSocketDebuggerUrl"])
        js = f"""
        (() => {{
          const root = document.querySelector('article, main') || document.body;
          const text = root ? (root.innerText || '').replace(/\\n{{3,}}/g, '\\n\\n').trim().slice(0, {int(max_chars)}) : '';
          return {{title: document.title || '', url: location.href || '', text}};
        }})()
        """
        data = await self._cdp_eval(ws_url, js, await_promise=False)
        if not isinstance(data, dict):
            return {"ok": False, "error": "未能读取当前网页正文。"}
        return {"ok": True, **data}

    async def close_tab(self, *, token: CancellationToken | None = None) -> dict[str, Any]:
        if not await self._probe_cdp():
            return {"ok": False, "error": "当前未连接可操控的 Edge 实例。"}
        targets = [t for t in await self._list_targets() if t.get("type") == "page"]
        if len(targets) <= 1:
            return {"ok": False, "error": "仅剩最后一个标签页，未自动关闭整个窗口。"}
        target = await self._active_page_target()
        if target is None or not target.get("id"):
            return {"ok": False, "error": "未找到要关闭的标签页。"}
        sess = await self._get_session()
        async with sess.get(f"{self.base_url}/json/close/{target['id']}", timeout=aiohttp.ClientTimeout(total=3.0)) as resp:
            if resp.status == 200:
                return {"ok": True, "closed": target.get("title") or target.get("url") or "tab"}
            return {"ok": False, "error": f"关闭标签页失败 ({resp.status})。"}

    async def new_tab(self, url: str = "about:blank", *, token: CancellationToken | None = None) -> dict[str, Any]:
        ok, msg = await self.ensure_browser(token=token)
        if not ok:
            return {"ok": False, "error": msg}
        sess = await self._get_session()
        target_url = resolve_browser_target(url) if url and url != "about:blank" else "about:blank"
        async with sess.put(f"{self.base_url}/json/new?{quote_plus(target_url)}", timeout=aiohttp.ClientTimeout(total=5.0)) as resp:
            if resp.status == 200:
                data = await resp.json()
                return {"ok": True, "tab_id": data.get("id"), "url": data.get("url") or target_url}
            return {"ok": False, "error": f"新建标签页失败 ({resp.status})。"}

    async def switch_tab(self, index: int = 0, *, token: CancellationToken | None = None) -> dict[str, Any]:
        if not await self._probe_cdp():
            return {"ok": False, "error": "当前未连接托管 Edge 实例。"}
        targets = [t for t in await self._list_targets() if t.get("type") == "page"]
        if not targets:
            return {"ok": False, "error": "没有可切换的标签页。"}
        idx = int(index) % len(targets)
        target = targets[idx]
        sess = await self._get_session()
        async with sess.get(f"{self.base_url}/json/activate/{target['id']}", timeout=aiohttp.ClientTimeout(total=3.0)) as resp:
            if resp.status == 200:
                return {"ok": True, "title": target.get("title", ""), "url": target.get("url", ""), "index": idx}
            return {"ok": False, "error": f"切换标签页失败 ({resp.status})。"}

    async def refresh(self, *, token: CancellationToken | None = None) -> dict[str, Any]:
        page, err = await self._require_target(token=token)
        if page is None:
            return {"ok": False, "error": err}
        ws_url = str(page["webSocketDebuggerUrl"])
        await self._cdp_command(ws_url, "Page.reload", {})
        await self._wait_for_ready(ws_url, max_wait=6.0, token=token)
        return await self.inspect_page(token=token)

    async def extract_top_titles(self, count: int = 3, *, token: CancellationToken | None = None) -> dict[str, Any]:
        page, err = await self._require_target(token=token)
        if page is None:
            return {"ok": False, "error": err, "titles": []}
        ws_url = str(page["webSocketDebuggerUrl"])
        js = f"""
        (() => {{
          const limit = {max(1, min(int(count), 10))};
          const sels = ['h3.bili-video-card__info--tit', 'h3 a', '.video-list h3', '.result h3', 'a[title]', 'h2 a', 'h3'];
          const seen = new Set();
          const out = [];
          for (const sel of sels) {{
            for (const el of document.querySelectorAll(sel)) {{
              const t = (el.innerText || el.getAttribute('title') || '').replace(/\\s+/g, ' ').trim();
              if (!t || t.length < 4 || t.length > 80) continue;
              if (seen.has(t)) continue;
              seen.add(t);
              out.push(t);
              if (out.length >= limit) return out;
            }}
          }}
          return out;
        }})()
        """
        titles = await self._cdp_eval(ws_url, js, await_promise=False)
        items = [str(t).strip() for t in (titles or []) if str(t).strip()]
        return {"ok": bool(items), "titles": items[:count], "url": str(page.get("url", "")), "title": str(page.get("title", ""))}
