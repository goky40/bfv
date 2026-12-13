from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np


def _rects_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return not (ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay)


class OverlayRecorder:
    """
    Live Overlay Diagnostics & Action Recorder:
      - Logs every overlay SHOW / HIDE / GEOM_CHANGE / REPAINT / HUD_JUMP / OVERLAP event
        with exact changed fields and drawn rectangles to `overlay_events.jsonl`.
      - Saves composited visual snapshots (Roblox frame + actual rendered Overlay!) into
        `debug_frames/` automatically on anomalies/mode switches OR manually via F3,
        so layout/flicker/resize bugs can be visually inspected even when WDA_EXCLUDEFROMCAPTURE is ON!
    """

    def __init__(
        self,
        base_dir: Path | str,
        max_events: int = 800,
        max_snapshots: int = 24,
        min_auto_snap_interval: float = 1.8,
    ) -> None:
        self.base_dir = Path(base_dir)
        self.log_path = self.base_dir / "overlay_events.jsonl"
        self.frames_dir = self.base_dir / "debug_frames"
        self.frames_dir.mkdir(parents=True, exist_ok=True)

        self.max_events = max_events
        self.max_snapshots = max_snapshots
        self.min_auto_snap_interval = min_auto_snap_interval

        self._lock = threading.Lock()
        self._event_count = 0
        self._last_auto_snap_ts = 0.0
        self._last_hud_rect: tuple[int, int, int, int] | None = None
        self._last_adv_rect: tuple[int, int, int, int] | None = None
        self._last_tab: str = ""
        self._pending_manual_snap = False

        # Start fresh JSONL session log on startup
        self._write_line(
            {
                "ts": time.strftime("%H:%M:%S"),
                "event": "SESSION_START",
                "note": "Overlay action & layout recorder active (press F3 for manual snapshot)",
            },
            truncate=True,
        )

    def _write_line(self, payload: dict[str, Any], truncate: bool = False) -> None:
        try:
            mode = "w" if truncate else "a"
            with self._lock:
                if not truncate and self._event_count >= self.max_events:
                    # Keep log compact by trimming older half
                    if self.log_path.exists():
                        lines = self.log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                        keep = lines[-(self.max_events // 2) :]
                        self.log_path.write_text("\n".join(keep) + "\n", encoding="utf-8")
                        self._event_count = len(keep)
                with self.log_path.open(mode, encoding="utf-8") as f:
                    f.write(json.dumps(payload, ensure_ascii=False) + "\n")
                self._event_count = 1 if truncate else (self._event_count + 1)
        except Exception:
            pass

    def request_manual_snapshot(self) -> None:
        with self._lock:
            self._pending_manual_snap = True

    def log_action(self, event: str, **details: Any) -> None:
        rec: dict[str, Any] = {
            "ts": time.strftime("%H:%M:%S.") + f"{int((time.time() % 1) * 1000):03d}",
            "event": event,
        }
        rec.update(details)
        self._write_line(rec)

    def inspect_paint_layout(
        self,
        win_size: tuple[int, int],
        active_tab: str,
        in_trade: bool,
        hud_rect: tuple[int, int, int, int] | None,
        advisor_rect: tuple[int, int, int, int] | None,
        badge_rects: list[tuple[int, int, int, int]],
        trade_box: tuple[int, int, int, int] | None,
    ) -> str:
        """
        Inspect rendered widget rectangles for anomalies (HUD grow/shrink, jump, badge overlap).
        Returns a non-empty snapshot reason if a visual snapshot should be captured!
        """
        reasons: list[str] = []

        # 1) Check manual F3 request
        with self._lock:
            if self._pending_manual_snap:
                self._pending_manual_snap = False
                reasons.append("manual_F3")

        # 2) Detect HUD grow / shrink / jump (> 8px change)
        if hud_rect is not None and self._last_hud_rect is not None:
            ox, oy, ow, oh = self._last_hud_rect
            nx, ny, nw, nh = hud_rect
            dw, dh = abs(nw - ow), abs(nh - oh)
            dx, dy = abs(nx - ox), abs(ny - oy)
            if dw > 8 or dh > 8 or dx > 12 or dy > 12:
                self.log_action(
                    "HUD_RESIZE_OR_JUMP",
                    old=list(self._last_hud_rect),
                    new=list(hud_rect),
                    delta=[nx - ox, ny - oy, nw - ow, nh - oh],
                    tab=active_tab,
                    in_trade=in_trade,
                )
                reasons.append("hud_jump")

        # 3) Detect Advisor panel resize/jump
        if advisor_rect is not None and self._last_adv_rect is not None:
            ox, oy, ow, oh = self._last_adv_rect
            nx, ny, nw, nh = advisor_rect
            if abs(nw - ow) > 8 or abs(nh - oh) > 12 or abs(nx - ox) > 12 or abs(ny - oy) > 12:
                self.log_action(
                    "ADVISOR_RESIZE_OR_JUMP",
                    old=list(self._last_adv_rect),
                    new=list(advisor_rect),
                    tab=active_tab,
                )
                reasons.append("advisor_jump")

        # 4) Detect badge-to-badge or badge-to-HUD overlap!
        overlaps: list[str] = []
        for i in range(len(badge_rects)):
            if hud_rect is not None and _rects_overlap(badge_rects[i], hud_rect):
                overlaps.append(f"badge{i}_vs_hud")
            for j in range(i + 1, len(badge_rects)):
                if _rects_overlap(badge_rects[i], badge_rects[j]):
                    overlaps.append(f"badge{i}_vs_badge{j}")
        if overlaps:
            self.log_action(
                "LAYOUT_OVERLAP",
                overlaps=overlaps[:6],
                hud=list(hud_rect) if hud_rect else None,
                badges=[list(b) for b in badge_rects[:8]],
                tab=active_tab,
            )
            reasons.append("overlap")

        # 5) Detect mode/tab transition (first time entering trade/treasure/wardrobe)
        if active_tab != self._last_tab and active_tab in {"trade", "treasure", "wardrobe"}:
            self.log_action(
                "TAB_TRANSITION",
                old_tab=self._last_tab,
                new_tab=active_tab,
                win=list(win_size),
                hud=list(hud_rect) if hud_rect else None,
                advisor=list(advisor_rect) if advisor_rect else None,
                trade_box=list(trade_box) if trade_box else None,
                n_badges=len(badge_rects),
            )
            reasons.append(f"tab_{active_tab}")

        self._last_hud_rect = hud_rect
        self._last_adv_rect = advisor_rect
        self._last_tab = active_tab

        if not reasons:
            return ""
        if "manual_F3" in reasons:
            return "manual_F3"
        now = time.monotonic()
        if (now - self._last_auto_snap_ts) >= self.min_auto_snap_interval:
            self._last_auto_snap_ts = now
            return reasons[0]
        return ""

    def save_composite_snapshot(
        self,
        roblox_bgr: np.ndarray | None,
        overlay_rgba: np.ndarray,
        colorkey_rgb: tuple[int, int, int],
        reason: str,
    ) -> Path | None:
        """Composite actual rendered Qt overlay pixels onto the captured Roblox frame and save JPEG."""
        try:
            oh, ow = overlay_rgba.shape[:2]
            if oh < 20 or ow < 20:
                return None

            # Scale down to <= 1280px wide so snapshots stay crisp & fast (<3ms)
            if ow > 1280:
                sc = 1280.0 / float(ow)
                tw, th = 1280, max(1, int(round(oh * sc)))
                ov = cv2.resize(overlay_rgba, (tw, th), interpolation=cv2.INTER_NEAREST)
            else:
                tw, th = ow, oh
                ov = overlay_rgba

            kr, kg, kb = colorkey_rgb
            opaque = ~((ov[:, :, 0] == kr) & (ov[:, :, 1] == kg) & (ov[:, :, 2] == kb))
            ov_bgr = cv2.cvtColor(ov[:, :, :3], cv2.COLOR_RGB2BGR)

            if roblox_bgr is not None and roblox_bgr.size > 0:
                comp = cv2.resize(roblox_bgr, (tw, th), interpolation=cv2.INTER_AREA)
            else:
                comp = np.full((th, tw, 3), 24, dtype=np.uint8)
            comp[opaque] = ov_bgr[opaque]

            ts = time.strftime("%H%M%S") + f"_{int((time.time() % 1) * 100):02d}"
            safe_reason = "".join(c if c.isalnum() or c in "_-" else "_" for c in reason)[:24]
            out_path = self.frames_dir / f"snap_{ts}_{safe_reason}.jpg"
            cv2.imwrite(str(out_path), comp, [cv2.IMWRITE_JPEG_QUALITY, 86])

            # Keep ring buffer compact
            snaps = sorted(self.frames_dir.glob("snap_*.jpg"))
            while len(snaps) > self.max_snapshots:
                try:
                    snaps.pop(0).unlink()
                except Exception:
                    break

            self.log_action("SNAPSHOT_SAVED", file=out_path.name, reason=reason, size=[tw, th])
            return out_path
        except Exception:
            return None
