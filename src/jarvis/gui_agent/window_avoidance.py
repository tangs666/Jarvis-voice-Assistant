"""Self-window avoidance controller for collapsing HUD to an Orb, dodging target rects, or hiding in demo mode."""

from __future__ import annotations

from typing import Any

from jarvis.core.events import EventBus, EventType


def rects_intersect(
    a: tuple[int, int, int, int],
    b: tuple[int, int, int, int],
    margin: int = 0,
) -> bool:
    """Return True if rect `a` intersects rect `b` expanded by `margin` pixels."""
    return not (
        a[2] <= b[0] - margin
        or a[0] >= b[2] + margin
        or a[3] <= b[1] - margin
        or a[1] >= b[3] + margin
    )


def compute_avoidance_position(
    screen_rect: tuple[int, int, int, int],
    orb_size: tuple[int, int],
    target_rect: tuple[int, int, int, int],
    *,
    margin_px: int = 120,
    occupied_rects: list[tuple[int, int, int, int]] | tuple[tuple[int, int, int, int], ...] = (),
    edge_pad: int = 16,
) -> tuple[int, int] | None:
    """Place the Orb on the diagonally opposite side of `target_rect`, keeping >= `margin_px` clear."""
    if not (isinstance(screen_rect, (tuple, list)) and len(screen_rect) == 4):
        return None
    if not (isinstance(target_rect, (tuple, list)) and len(target_rect) == 4):
        return None
    sl, st, sr, sb = (int(v) for v in screen_rect)
    ow, oh = max(1, int(orb_size[0])), max(1, int(orb_size[1]))
    tl, tt, tr, tb = (int(v) for v in target_rect)
    tcx = (tl + tr) / 2.0
    tcy = (tt + tb) / 2.0
    scx = (sl + sr) / 2.0
    scy = (st + sb) / 2.0

    # Preferred horizontal & vertical side = diagonally opposite to target center
    pref_right = tcx < scx
    pref_bottom = tcy < scy
    taskbar_pad = 48

    left_x = sl + edge_pad
    right_x = max(sl, sr - ow - edge_pad)
    top_y = st + edge_pad
    bottom_y = max(st, sb - oh - edge_pad - taskbar_pad)
    mid_y = st + max(edge_pad, (sb - st - oh) // 2)

    px = right_x if pref_right else left_x
    ox = left_x if pref_right else right_x
    py = bottom_y if pref_bottom else top_y
    oy = top_y if pref_bottom else bottom_y

    # Diagonal opposite corner first, then same-side alternate, opposite-side alternate, side middles
    candidates: list[tuple[int, int]] = [
        (px, py),
        (px, mid_y),
        (px, oy),
        (ox, py),
        (ox, mid_y),
        (ox, oy),
    ]

    for cx, cy in candidates:
        cx_c = max(sl, min(cx, sr - ow))
        cy_c = max(st, min(cy, sb - oh))
        orb_box = (cx_c, cy_c, cx_c + ow, cy_c + oh)
        if rects_intersect(orb_box, target_rect, margin=margin_px):
            continue
        if any(rects_intersect(orb_box, occ, margin=12) for occ in occupied_rects):
            continue
        return (cx_c, cy_c)

    # Relaxed pass: ignore margin_px if screen is small, still avoid direct target overlap
    for cx, cy in candidates:
        cx_c = max(sl, min(cx, sr - ow))
        cy_c = max(st, min(cy, sb - oh))
        orb_box = (cx_c, cy_c, cx_c + ow, cy_c + oh)
        if not rects_intersect(orb_box, target_rect, margin=0) and not any(
            rects_intersect(orb_box, occ, margin=8) for occ in occupied_rects
        ):
            return (cx_c, cy_c)
    return None


class SelfWindowAvoidanceController:
    """Emits `GUI_SELF_WINDOW_MODE` events so UI layers collapse/dodge/hide cleanly without coupling."""

    def __init__(
        self,
        *,
        events: EventBus,
        margin_px: int = 120,
        demo_test_mode: bool = False,
        orb_size: tuple[int, int] = (160, 160),
    ) -> None:
        self.events = events
        self.margin_px = max(40, int(margin_px))
        self.demo_test_mode = bool(demo_test_mode)
        self.orb_size = orb_size
        self._active = False

    def _emit(
        self,
        mode: str,
        *,
        target_rect: tuple[int, int, int, int] | None = None,
        suggested_pos: tuple[int, int] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "mode": mode,
            "demo_test_mode": self.demo_test_mode,
            "margin_px": self.margin_px,
            "avoid_rect": list(target_rect) if target_rect is not None else None,
            "suggested_pos": list(suggested_pos) if suggested_pos is not None else None,
        }
        self.events.emit(EventType.GUI_SELF_WINDOW_MODE, payload)

    def begin_task(
        self,
        *,
        target_rect: tuple[int, int, int, int] | None = None,
        screen_rect: tuple[int, int, int, int] | None = None,
        occupied_rects: list[tuple[int, int, int, int]] | tuple[tuple[int, int, int, int], ...] = (),
    ) -> str:
        self._active = True
        if self.demo_test_mode:
            self._emit("hidden", target_rect=target_rect, suggested_pos=None)
            return "hidden"
        suggested: tuple[int, int] | None = None
        if target_rect is not None and screen_rect is not None:
            suggested = compute_avoidance_position(
                screen_rect,
                self.orb_size,
                target_rect,
                margin_px=self.margin_px,
                occupied_rects=occupied_rects,
            )
        self._emit("collapsed_orb", target_rect=target_rect, suggested_pos=suggested)
        return "collapsed_orb"

    def update_target(
        self,
        target_rect: tuple[int, int, int, int],
        *,
        screen_rect: tuple[int, int, int, int] | None = None,
        occupied_rects: list[tuple[int, int, int, int]] | tuple[tuple[int, int, int, int], ...] = (),
    ) -> tuple[int, int] | None:
        if self.demo_test_mode:
            return None
        suggested: tuple[int, int] | None = None
        if screen_rect is not None:
            suggested = compute_avoidance_position(
                screen_rect,
                self.orb_size,
                target_rect,
                margin_px=self.margin_px,
                occupied_rects=occupied_rects,
            )
        self._emit("collapsed_orb", target_rect=target_rect, suggested_pos=suggested)
        return suggested

    def end_task(self) -> None:
        if not self._active:
            return
        self._active = False
        self._emit("restore")
