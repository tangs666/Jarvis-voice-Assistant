"""Risk-tiered action confirmation guard for OS/shell/Python execution."""

from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any


class RiskLevel(str, Enum):
    SAFE = "SAFE"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


@dataclass
class PendingAction:
    id: str
    title: str
    detail: str
    risk: RiskLevel
    approved: bool | None = None


class ActionGuard:
    """Pauses MEDIUM/HIGH risk agent actions until user approves or denies via HUD."""

    def __init__(
        self,
        *,
        on_request: Callable[[dict[str, Any]], None] | None = None,
        auto_approve: bool = False,
    ) -> None:
        self._on_request = on_request
        self._auto_approve = auto_approve
        self._lock = threading.Lock()
        self._waiters: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Future[bool]]] = {}

    async def request_approval(
        self,
        title: str,
        detail: str,
        *,
        risk: RiskLevel = RiskLevel.MEDIUM,
        timeout_seconds: float = 45.0,
    ) -> bool:
        if risk == RiskLevel.SAFE or self._auto_approve:
            return True
        if self._on_request is None:
            return False

        action_id = uuid.uuid4().hex[:10]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        with self._lock:
            self._waiters[action_id] = (loop, fut)

        self._on_request(
            {
                "id": action_id,
                "title": title,
                "detail": detail,
                "risk": risk.value,
            }
        )
        try:
            return bool(await asyncio.wait_for(fut, timeout=timeout_seconds))
        except TimeoutError:
            return False
        finally:
            with self._lock:
                self._waiters.pop(action_id, None)

    def resolve(self, action_id: str, approved: bool) -> bool:
        with self._lock:
            entry = self._waiters.pop(action_id, None)
        if entry is None:
            return False
        loop, fut = entry
        if not fut.done():
            loop.call_soon_threadsafe(fut.set_result, bool(approved))
        return True
