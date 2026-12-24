"""Tests for Requirements A (strict exe resolution), B (explorer.exe folders), and C (15s timeout + screenshot)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from jarvis.config import AppConfig
from jarvis.core.events import EventBus
from jarvis.core.state import StateMachine
from jarvis.gui_agent.executor._wait import DEFAULT_WAIT_TIMEOUT_S, wait_for_condition
from jarvis.gui_agent.executor.action_executor import ActionExecutor
from jarvis.gui_agent.models import ActionType, GUIAction, WindowMeta
from jarvis.gui_agent.safety import AppWhitelistGuard, EmergencyStopController
from jarvis.gui_agent.task_manager import GUITaskManager
from jarvis.os_control import windows as win_mod
from jarvis.os_control.desktop import DesktopController
from jarvis.os_control.windows import AppLauncher, resolve_app_executable


# ---- Requirement A: No ms-settings:, no os.startfile, strict App Paths -> where/which -> whitelist ----
def test_a_no_uri_or_ms_settings_in_launcher() -> None:
    assert "ms-settings:" not in win_mod._BUILTIN_APPS.values()
    assert resolve_app_executable("ms-settings:display") is None
    assert resolve_app_executable("about:blank") is None
    assert resolve_app_executable("http://example.com") is None

    launcher = AppLauncher()
    with patch("os.startfile", create=True) as sf_mock, patch("subprocess.Popen") as popen_mock:
        ok, msg = launcher.launch("设置")
    assert not ok
    assert "请告诉我安装路径" in msg
    sf_mock.assert_not_called()
    # Any Popen during launch("设置") must ONLY be read-only where.exe lookup, never launching an app!
    for call in popen_mock.call_args_list:
        cmd = call.args[0] if call.args else []
        assert isinstance(cmd, list) and cmd and Path(cmd[0]).name.lower() == "where.exe"


def test_a_resolution_order_registry_then_which_then_whitelist(tmp_path: Path) -> None:
    p_reg = tmp_path / "reg" / "mytool.exe"
    p_which = tmp_path / "which" / "mytool.exe"
    p_wl = tmp_path / "wl" / "mytool.exe"
    for p in (p_reg, p_which, p_wl):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"MZ" + b"\x00" * 32)

    # 1. Registry wins over which & whitelist
    with (
        patch("jarvis.os_control.windows._lookup_registry_app_paths", return_value=p_reg),
        patch("jarvis.os_control.windows._lookup_where_or_which", return_value=p_which),
        patch("jarvis.os_control.windows._lookup_common_whitelist", return_value=p_wl),
    ):
        assert resolve_app_executable("mytool") == p_reg.resolve()

    # 2. where/which wins over whitelist when registry misses
    with (
        patch("jarvis.os_control.windows._lookup_registry_app_paths", return_value=None),
        patch("jarvis.os_control.windows._lookup_where_or_which", return_value=p_which),
        patch("jarvis.os_control.windows._lookup_common_whitelist", return_value=p_wl),
    ):
        assert resolve_app_executable("mytool") == p_which.resolve()

    # 3. Whitelist used when registry & where/which miss
    with (
        patch("jarvis.os_control.windows._lookup_registry_app_paths", return_value=None),
        patch("jarvis.os_control.windows._lookup_where_or_which", return_value=None),
        patch("jarvis.os_control.windows._lookup_common_whitelist", return_value=p_wl),
    ):
        assert resolve_app_executable("mytool") == p_wl.resolve()

    # 4. Missing app returns exact Chinese prompt with ZERO app-launch Popen / startfile
    launcher = AppLauncher()
    with patch("subprocess.Popen") as popen_mock, patch("os.startfile", create=True) as sf_mock:
        ok, msg = launcher.launch("未知神奇应用X")
    assert not ok
    assert msg == "没找到未知神奇应用X，请告诉我安装路径"
    sf_mock.assert_not_called()
    for call in popen_mock.call_args_list:
        cmd = call.args[0] if call.args else []
        assert isinstance(cmd, list) and cmd and Path(cmd[0]).name.lower() == "where.exe"


def test_a_missing_app_fails_without_retry_in_task_manager(tmp_path: Path) -> None:
    cfg = AppConfig()
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    cfg.gui_agent.allowed_apps.append("未知神奇软件")
    mgr = GUITaskManager(cfg, events=EventBus(), state_machine=StateMachine())
    mgr.sensor.observe = lambda **kw: None  # type: ignore[method-assign]
    mgr.sensor.check_sensitive_block = lambda: (False, "")  # type: ignore[method-assign]
    mgr.sensor.get_active_window_meta = lambda: WindowMeta(hwnd=1, title="桌面", process="explorer.exe")  # type: ignore[method-assign]
    mgr.desktop.find_window = lambda q: None  # type: ignore[method-assign]
    calls: list[str] = []
    mgr.launcher.launch = lambda q: (calls.append(q), (False, f"没找到{q}，请告诉我安装路径"))[1]  # type: ignore[method-assign]

    from jarvis.gui_agent.models import ActionPlan

    plan = ActionPlan(goal="打开未知神奇软件", steps=[GUIAction(action=ActionType.OPEN_APP, target="未知神奇软件")], source="deterministic")
    out = asyncio.run(mgr._run_steps_plan(plan))
    assert "请告诉我安装路径" in out
    assert len(calls) == 1  # Immediate fail, 0 retries!


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only real install path verification")
def test_a_real_windows_exe_resolution() -> None:
    for app in ("edge", "chrome", "微信", "qq", "抖音", "记事本", "计算器", "explorer"):
        p = resolve_app_executable(app)
        assert p is not None, f"expected real exe for {app}"
        assert p.is_absolute() and p.suffix.lower() == ".exe" and p.is_file()
    for uninstalled in ("飞书", "钉钉", "企业微信", "快手"):
        assert resolve_app_executable(uninstalled) is None, f"unexpected hit for {uninstalled}"


# ---- Requirement B: Folders ALWAYS opened via explorer.exe "<abs_path>", never os.startfile ----
@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only explorer.exe folder launch test")
def test_b_open_folder_uses_explorer_exe_never_startfile() -> None:
    d = DesktopController()
    with patch("subprocess.Popen") as popen_mock, patch("os.startfile", create=True) as sf_mock:
        ok, msg = d.open_folder("桌面")
    assert ok, msg
    sf_mock.assert_not_called()
    popen_mock.assert_called_once()
    args, kwargs = popen_mock.call_args
    assert kwargs.get("shell") is False
    cmd = args[0]
    assert Path(cmd[0]).name.lower() == "explorer.exe"
    assert Path(cmd[0]).is_absolute()
    assert Path(cmd[1]).is_absolute() and Path(cmd[1]).is_dir()

    # URI protocol rejected
    ok_uri, msg_uri = d.open_folder("ms-settings:display")
    assert not ok_uri and "协议" in msg_uri


# ---- Requirement C: Mandatory timeout (default 15s) + immediate fail + saved screenshot ----
def test_c_wait_default_15s_and_timeout_saves_screenshot(tmp_path: Path) -> None:
    assert DEFAULT_WAIT_TIMEOUT_S == 15.0
    assert GUIAction(action=ActionType.WAIT, until="window_title_contains", value="abc").timeout_s == 15.0

    with pytest.raises(ValueError, match="positive timeout_s"):
        asyncio.run(wait_for_condition(lambda: False, timeout_s=0))

    desktop = MagicMock()
    desktop.find_window.return_value = None
    sensor = MagicMock()
    sensor.screenshot_dir = tmp_path / "shots"
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=1, title="桌面", process="explorer.exe")
    sensor.capture_screen_pil.return_value = Image.new("RGB", (64, 48), (20, 40, 60))

    ex = ActionExecutor(
        desktop=desktop,
        sensor=sensor,
        browser=MagicMock(),
        chat=MagicMock(),
        video=MagicMock(),
        files=MagicMock(),
        whitelist=AppWhitelistGuard(["explorer"]),
        emergency_stop=EmergencyStopController(),
    )
    res = asyncio.run(ex.execute(GUIAction(action=ActionType.WAIT, until="window_title_contains", value="绝不存在999", timeout_s=0.3)))
    assert not res.ok
    assert "等待超时" in res.error
    shot_path = Path(str(res.data.get("screenshot_path", "")))
    assert shot_path.is_file() and shot_path.suffix == ".png"
    assert shot_path.name.startswith("timeout_wait_window_title_contains_")
