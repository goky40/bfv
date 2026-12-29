from __future__ import annotations

import ctypes
import json
import threading
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .models import DetectedFruit, format_value

ROLLING_WINDOW_SEC = 8 * 3600  # Blox Fruits 5-trades-per-8-hours rolling cooldown


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


_user32 = ctypes.WinDLL("user32", use_last_error=True)


def get_cursor_screen_pos() -> tuple[int, int] | None:
    """Read current Windows mouse cursor position in physical screen pixels (read-only, ~0.01ms)."""
    pt = _POINT()
    try:
        if _user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


def is_cursor_over_accept(
    trade_box_frame: tuple[int, int, int, int] | None,
    frame_size: tuple[int, int],
    region_left: int,
    region_top: int,
    region_w: int,
    region_h: int,
) -> bool:
    """
    Return True if the user's mouse cursor is currently hovering near Roblox's yellow 'Accept'
    button inside the golden TREASURE TRADE window (x=41%..59%, y=71%..84% of trade_box).
    """
    if trade_box_frame is None or frame_size[0] <= 0 or frame_size[1] <= 0 or region_w <= 0 or region_h <= 0:
        return False
    cur = get_cursor_screen_pos()
    if cur is None:
        return False
    cx, cy = cur
    sx = region_w / float(frame_size[0])
    sy = region_h / float(frame_size[1])
    tx, ty, tw, th = trade_box_frame
    # Map trade_box to physical desktop coordinates
    bx0 = region_left + (tx + tw * 0.40) * sx
    bx1 = region_left + (tx + tw * 0.60) * sx
    by0 = region_top + (ty + th * 0.71) * sy
    by1 = region_top + (ty + th * 0.85) * sy
    return (bx0 <= cx <= bx1) and (by0 <= cy <= by1)


@dataclass
class QuotaStatus:
    trades_used_8h: int = 0
    max_trades_8h: int = 5
    trades_left: int = 5
    next_reset_sec: int = 0
    today_trades: int = 0
    today_profit: int = 0
    today_profit_physical: int = 0
    today_profit_perm: int = 0

    def reset_str(self) -> str:
        if self.next_reset_sec <= 0:
            return ""
        h = self.next_reset_sec // 3600
        m = (self.next_reset_sec % 3600) // 60
        return f"{h}h {m:02d}m" if h > 0 else f"{m}m"

    def hud_pill_text(self) -> str:
        sign = "+" if self.today_profit > 0 else ("-" if self.today_profit < 0 else "")
        prof_s = f"{sign}{format_value(abs(self.today_profit))}" if self.today_profit != 0 else "0"
        rst = f" • +1 in {self.reset_str()}" if (self.trades_left < self.max_trades_8h and self.next_reset_sec > 0) else ""
        return f"Trades: {self.trades_left}/{self.max_trades_8h}{rst} • Today: {prof_s}"


@dataclass
class ShieldAlert:
    active: bool = False
    level: str = ""        # "SCAM_SWAP", "ACCEPT_DANGER", "LOW_WORTH"
    headline: str = ""
    detail: str = ""


class AntiSwapGuard:
    """
    Focused Anti-Scam Shield:
      Triggers ONLY when the other player puts an offer whose value is WAY lower than yours
      (completely unequal value: >= 25% & >= 3M loss) AND clicks Accept ('Ready!') trying to
      bait/pressure you into clicking Accept too — nothing else!
    """

    def __init__(self) -> None:
        self._ready_streak: int = 0

    def reset(self) -> None:
        self._ready_streak = 0

    def update(
        self,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        mode: str = "physical",
        their_ready: bool = False,
    ) -> ShieldAlert:
        your_verified = [d for d in your_offer if d.method in {"hybrid", "ocr"} or d.confidence >= 0.80]
        their_verified = [d for d in their_offer if d.method in {"hybrid", "ocr"} or d.confidence >= 0.80]
        your_total = sum(d.total_value(mode) for d in your_verified)
        their_total = sum(d.total_value(mode) for d in their_verified)

        if their_ready:
            self._ready_streak += 1
        else:
            self._ready_streak = 0
            return ShieldAlert(active=False)

        if your_total <= 0:
            return ShieldAlert(active=False)

        loss = your_total - their_total
        min_unequal_gap = max(3_000_000, int(your_total * 0.25))
        if loss >= min_unequal_gap:
            loss_pct = (loss / float(max(1, your_total))) * 100.0
            return ShieldAlert(
                active=True,
                level="SCAM_READY",
                headline=f"🚨 SCAM ALERT! THEY CLICKED ACCEPT ON -{format_value(loss)} LOSS!",
                detail=(
                    f"You: {format_value(your_total)} vs Them: {format_value(their_total)} [READY!] "
                    f"(-{loss_pct:.0f}% unequal value) — DO NOT ACCEPT!"
                ),
            )

        return ShieldAlert(active=False)


class TradeLedger:
    """
    Persists completed Blox Fruits trades to `cache/trade_history.jsonl`, tracks the
    rolling 5-trades / 8-hours quota + daily net profit, and auto-syncs `my_inventory.json`.
    """

    def __init__(
        self,
        history_path: Path | str = "cache/trade_history.jsonl",
        max_trades_8h: int = 5,
    ) -> None:
        self.history_path = Path(history_path)
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        self.max_trades_8h = max(1, int(max_trades_8h))
        self._lock = threading.RLock()
        self._records: list[dict] = []
        self._load()

    @property
    def total_trades(self) -> int:
        """Total number of recorded trades loaded in this ledger."""
        with self._lock:
            return len(self._records)

    def switch_file(self, new_path: Path | str) -> None:
        """Hot-swap the active account's 5/8h trade ledger in ~0.1ms."""
        target = Path(new_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            if target == self.history_path:
                return
            self.history_path = target
            self._records = []
            self._load()

    def _load(self) -> None:
        if not self.history_path.exists():
            return
        recs: list[dict] = []
        try:
            for ln in self.history_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    recs.append(json.loads(ln))
                except Exception:
                    continue
        except Exception:
            pass
        with self._lock:
            self._records = recs[-500:]

    def record_trade(
        self,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        mode: str = "physical",
        inventory=None,
        source: str = "auto",
        catalog_updated_at: float | None = None,
    ) -> tuple[dict, str]:
        """Log a completed trade, update InventoryTracker immediately, and return (record, summary_msg)."""
        now = time.time()
        your_total = sum(d.total_value(mode) for d in your_offer)
        their_total = sum(d.total_value(mode) for d in their_offer)
        profit = their_total - your_total

        given_counts: Counter = Counter()
        for d in your_offer:
            given_counts[d.item.slug] += max(1, d.quantity)
        recv_counts: Counter = Counter()
        for d in their_offer:
            recv_counts[d.item.slug] += max(1, d.quantity)

        def item_snapshots(offer: list[DetectedFruit]) -> list[dict]:
            return [{
                "slug": d.item.slug,
                "qty": max(1, int(d.quantity)),
                "unit_bfv": int(d.unit_value(mode)),
                "demand": int(d.item.demand),
                "trend": str(d.item.trend),
            } for d in offer]

        rec = {
            "schema_version": 2,
            "trade_id": uuid.uuid4().hex,
            "catalog_updated_at": float(catalog_updated_at or 0.0),
            "ts": round(now, 3),
            "time_str": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
            "mode": mode,
            "source": source,
            "given": dict(given_counts),
            "received": dict(recv_counts),
            "your_total": int(your_total),
            "their_total": int(their_total),
            "profit": int(profit),
            "given_items": item_snapshots(your_offer),
            "received_items": item_snapshots(their_offer),
        }

        with self._lock:
            try:
                with self.history_path.open("a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
                    f.flush()
            except OSError as exc:
                rec["persisted"] = False
                msg = f"TRADE NOT SAVED: history file write failed ({type(exc).__name__}); inventory unchanged."
                return rec, msg
            rec["persisted"] = True
            self._records.append(rec)

        if inventory is not None and hasattr(inventory, "apply_completed_trade"):
            inventory.apply_completed_trade(dict(given_counts), dict(recv_counts))

        qs = self.quota_status(mode=mode)
        sign = "+" if profit >= 0 else "-"
        verdict_s = "WIN" if profit > 0 else ("FAIR" if profit == 0 else "LOSE")
        msg = (
            f"✓ TRADE LOGGED ({sign}{format_value(abs(profit))} {verdict_s}) • "
            f"Quota: {qs.trades_left}/{qs.max_trades_8h} left • Inventory auto-updated!"
        )
        return rec, msg

    def quota_status(self, now: float | None = None, mode: str = "physical") -> QuotaStatus:
        t_now = time.time() if now is None else float(now)
        today_prefix = datetime.fromtimestamp(t_now).strftime("%Y-%m-%d")
        cutoff_8h = t_now - ROLLING_WINDOW_SEC

        with self._lock:
            recent_8h = [r for r in self._records if float(r.get("ts", 0.0)) >= cutoff_8h]
            today_recs = [
                r for r in self._records
                if str(r.get("time_str", "")).startswith(today_prefix)
            ]

        used = len(recent_8h)
        left = max(0, self.max_trades_8h - used)
        next_reset = 0
        if recent_8h:
            oldest = min(float(r.get("ts", t_now)) for r in recent_8h)
            next_reset = max(0, int(round((oldest + ROLLING_WINDOW_SEC) - t_now)))

        today_physical = sum(
            int(r.get("profit", 0)) for r in today_recs
            if str(r.get("mode", "physical")) != "perm"
        )
        today_perm = sum(
            int(r.get("profit", 0)) for r in today_recs
            if str(r.get("mode", "physical")) == "perm"
        )
        today_prof = today_perm if mode == "perm" else today_physical
        return QuotaStatus(
            trades_used_8h=used,
            max_trades_8h=self.max_trades_8h,
            trades_left=left,
            next_reset_sec=next_reset,
            today_trades=len(today_recs),
            today_profit=today_prof,
            today_profit_physical=today_physical,
            today_profit_perm=today_perm,
        )


class TradeCompletionTracker:
    """
    Logs a trade & updates inventory ONLY when Roblox's actual 'Trade completed!' confirmation
    message is detected on screen (NEVER guesses just from window close / Ready!):
      1. Captures the last valid verified `(your_offer, their_offer)` during an active trade.
      2. Watches for Roblox's 'Trade completed!' message while both sides are Ready AND for 7.5s
         right after the TREASURE TRADE window closes.
      3. Disarms immediately on 'Trade cancelled!' or timeout -> ZERO false inventory edits!
    """

    def __init__(self) -> None:
        self._armed_your: list[DetectedFruit] = []
        self._armed_their: list[DetectedFruit] = []
        self._watch_until: float = 0.0
        self._last_logged_ts: float = 0.0

    def reset(self) -> None:
        self._armed_your = []
        self._armed_their = []
        self._watch_until = 0.0

    def observe_in_trade(
        self,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        beli_ok: bool,
        your_ready: bool,
        their_ready: bool,
    ) -> None:
        your_v = [d for d in your_offer if d.method in {"hybrid", "ocr", "picker-verified"} or d.confidence >= 0.80]
        their_v = [d for d in their_offer if d.method in {"hybrid", "ocr"} or d.confidence >= 0.80]
        now = time.monotonic()
        if your_v and their_v and beli_ok:
            self._armed_your = list(your_v)
            self._armed_their = list(their_v)
            # Hold across full 10-second Blox Fruits Ready! countdown + animation (up to 28s!)
            hold_sec = 28.0 if (your_ready or their_ready) else 6.0
            self._watch_until = max(self._watch_until, now + hold_sec)
        elif (your_ready or their_ready) and self._armed_your and self._armed_their and now < self._watch_until:
            # Keep extending watch during countdown even if a giant digit momentarily overlaps a slot
            self._watch_until = max(self._watch_until, now + 20.0)

    def on_trade_closed(self) -> None:
        """Keep watching top screen for up to 9.5s after trade closes to catch 'Trade completed!'."""
        now = time.monotonic()
        if self._armed_your and self._armed_their and now < self._watch_until:
            self._watch_until = max(self._watch_until, now + 9.5)
        else:
            self.reset()

    def extend_watch_if_armed(self, your_ready: bool, their_ready: bool) -> bool:
        """Keep the outcome window alive through a Ready countdown during offer uncertainty."""
        if not (your_ready or their_ready) or not (self._armed_your and self._armed_their):
            return False
        self._watch_until = max(self._watch_until, time.monotonic() + 20.0)
        return True

    def is_watching_outcome(self) -> bool:
        now = time.monotonic()
        if self._watch_until > 0.0 and now >= self._watch_until:
            self.reset()
            return False
        return bool(self._armed_your and self._armed_their and now < self._watch_until)

    def confirm_from_message(
        self, outcome: str
    ) -> tuple[list[DetectedFruit], list[DetectedFruit]] | None:
        """
        Process outcome string ('completed' or 'cancelled') from `detect_trade_outcome_toast`.
        Returns `(your_offer, their_offer)` ONLY on confirmed `'completed'`!
        """
        if not outcome:
            return None
        if outcome == "cancelled":
            self.reset()
            return None
        now = time.monotonic()
        if (
            outcome == "completed"
            and self._armed_your
            and self._armed_their
            and (now - self._last_logged_ts) >= 5.0
        ):
            y_out, t_out = list(self._armed_your), list(self._armed_their)
            self._last_logged_ts = now
            self.reset()
            return y_out, t_out
        return None
