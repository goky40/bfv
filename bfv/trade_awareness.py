"""Context-Aware Trade State Machine & Self-Awareness Engine (< 1ms per frame, 100% local)."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

from .advisor import TradeVerdict, _trade_beli_price
from .models import DetectedFruit, FrameAnalysis
from .search_helper import FillQueueSnapshot


@dataclass
class AwarenessSnapshot:
    phase: str = "IDLE_WORLD"
    user_intent: str = "WAITING_OPPONENT"
    opponent_signal: str = ""
    confidence_pct: int = 100
    short_hud_status: str = ""
    suspend_stuck_checks: bool = False
    suspend_aggressive_advice: bool = False
    beli_drift: int = 0


class TradeAwarenessEngine:
    """
    4-Layer Local Context-Aware State Machine (< 0.05ms/tick, zero network/Ollama):
      1) Phase Awareness: IDLE_WORLD | TREASURE_SCAN | TRADE_WAITING | TRADE_PICKER_SEARCHING |
         TRADE_PICKER_SCROLLING | TRADE_NEGOTIATING | TRADE_READY_LOCKED | TRADE_UNCERTAIN_READ
      2) User Intent Awareness: MANUAL_OVERRIDE | OUT_OF_ORDER_FILL | SCROLLING_PICKER |
         FOLLOWING_QUEUE | WAITING_OPPONENT
      3) Opponent Tactical Awareness: BAIT_REMOVE | HESITATING | OVERPAY_TRAP | READY_ON_WIN
      4) Self-Awareness Confidence (0..100%)
    """

    def __init__(self) -> None:
        self._their_peak_val: int = 0
        self._last_their_val: int = 0
        self._last_their_ready: bool | None = None
        self._ready_flips: deque[float] = deque(maxlen=10)
        self._last_scroll_ts: float = 0.0
        self._last_out_of_order_ts: float = 0.0
        self._last_manual_override_ts: float = 0.0
        self.last_snapshot: AwarenessSnapshot = AwarenessSnapshot()

    def reset_trade(self) -> None:
        self._their_peak_val = 0
        self._last_their_val = 0
        self._last_their_ready = None
        self._ready_flips.clear()
        self._last_scroll_ts = 0.0
        self._last_out_of_order_ts = 0.0
        self._last_manual_override_ts = 0.0

    def note_out_of_order(self) -> None:
        self._last_out_of_order_ts = time.monotonic()

    def note_manual_override(self) -> None:
        self._last_manual_override_ts = time.monotonic()

    def update(
        self,
        *,
        in_trade: bool,
        active_tab: str,
        analysis: FrameAnalysis | None,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        verdict: TradeVerdict | None,
        fill_snap: FillQueueSnapshot | None,
        their_offer_uncertain: bool = False,
        mode: str = "physical",
        now_mono: float | None = None,
    ) -> AwarenessSnapshot:
        now = time.monotonic() if now_mono is None else float(now_mono)

        if not in_trade:
            self.reset_trade()
            phase = "TREASURE_SCAN" if active_tab == "treasure" else "IDLE_WORLD"
            snap = AwarenessSnapshot(
                phase=phase,
                user_intent="WAITING_OPPONENT",
                opponent_signal="",
                confidence_pct=100,
                short_hud_status="📦 Scanning Treasure" if phase == "TREASURE_SCAN" else "",
            )
            self.last_snapshot = snap
            return snap

        picker_open = bool(analysis.left_picker_open) if analysis is not None else False
        picker_scrolling = bool(getattr(analysis, "picker_scrolling", False)) if analysis is not None else False
        if picker_scrolling:
            self._last_scroll_ts = now
        scroll_grace = (now - self._last_scroll_ts) <= 1.2 if self._last_scroll_ts > 0.0 else False

        your_ready = bool(analysis.your_ready) if analysis is not None else False
        their_ready = bool(analysis.their_ready) if analysis is not None else False
        live_beli = analysis.your_live_beli if analysis is not None else None

        # 4) Self-Awareness Confidence (0..100%)
        conf = 100
        beli_drift = 0
        if their_offer_uncertain:
            conf -= 48
        if any(d.is_retained for d in their_offer) or any(d.is_retained for d in your_offer):
            conf -= 20
        if (
            not picker_open
            and mode == "physical"
            and live_beli is not None
            and your_offer
            and all(d.method in {"hybrid", "ocr"} and not d.is_retained for d in your_offer)
        ):
            calc_beli = sum(_trade_beli_price(d.item) * max(1, d.quantity) for d in your_offer)
            has_special = any(
                d.item.category in {"Limiteds", "Skins", "Gamepasses"}
                or d.item.rarity in {"Limited", "Gamepass"}
                for d in your_offer
            )
            if not has_special:
                beli_drift = abs(live_beli - calc_beli)
                if beli_drift > 150_000:
                    conf -= 42
        conf = max(0, min(100, conf))

        # 1) Phase Awareness
        if conf < 60 or their_offer_uncertain:
            phase = "TRADE_UNCERTAIN_READ"
        elif your_ready and their_ready:
            phase = "TRADE_READY_LOCKED"
        elif picker_open and (picker_scrolling or scroll_grace):
            phase = "TRADE_PICKER_SCROLLING"
        elif picker_open:
            phase = "TRADE_PICKER_SEARCHING"
        elif not your_offer and not their_offer:
            phase = "TRADE_WAITING"
        else:
            phase = "TRADE_NEGOTIATING"

        # 2) User Intent Awareness
        if picker_scrolling or scroll_grace:
            intent = "SCROLLING_PICKER"
        elif (now - self._last_out_of_order_ts) <= 3.0:
            intent = "OUT_OF_ORDER_FILL"
        elif (now - self._last_manual_override_ts) <= 3.0:
            intent = "MANUAL_OVERRIDE"
        elif fill_snap is not None and fill_snap.active and not fill_snap.done:
            intent = "FOLLOWING_QUEUE"
        else:
            intent = "WAITING_OPPONENT"

        # 3) Opponent Tactical Awareness
        their_val = verdict.their_total if verdict is not None else sum(d.total_value(mode) for d in their_offer)
        if their_val > self._their_peak_val:
            self._their_peak_val = their_val
        if self._last_their_ready is not None and their_ready != self._last_their_ready:
            self._ready_flips.append(now)
        self._last_their_ready = their_ready

        recent_flips = sum(1 for t in self._ready_flips if (now - t) <= 5.0)
        opp_signal = ""
        if self._their_peak_val > 0 and their_val < int(self._their_peak_val * 0.72) and (your_offer or their_val > 0):
            opp_signal = "BAIT_REMOVE"
        elif recent_flips >= 3:
            opp_signal = "HESITATING"
        elif (
            verdict is not None
            and their_offer
            and all(d.item.is_weak() or d.item.demand <= 4 for d in their_offer)
            and any(d.item.is_hot() or d.item.demand >= 8 for d in your_offer)
        ):
            opp_signal = "OVERPAY_TRAP"
        elif (
            their_ready
            and verdict is not None
            and verdict.diff > 0
            and verdict.beli_ok
            and conf >= 70
        ):
            opp_signal = "READY_ON_WIN"
        self._last_their_val = their_val

        suspend_stuck = phase in {"TRADE_PICKER_SCROLLING", "TRADE_UNCERTAIN_READ", "TRADE_READY_LOCKED"}
        suspend_adv = phase == "TRADE_UNCERTAIN_READ"

        if phase == "TRADE_UNCERTAIN_READ":
            hud_line = f"⚠ Reading uncertain ({conf}%) — recalibrating"
        elif phase == "TRADE_PICKER_SCROLLING":
            nxt_nm = fill_snap.next_step.item.name if (fill_snap and fill_snap.next_step) else "fruit"
            hud_line = f"📜 Scrolling picker — looking for {nxt_nm}"
        elif opp_signal == "BAIT_REMOVE":
            hud_line = "🚨 Opponent pulled high-value fruit (BAIT)"
        elif opp_signal == "OVERPAY_TRAP":
            hud_line = "⚠ Low-demand trap — check liquidity"
        elif opp_signal == "READY_ON_WIN":
            hud_line = f"✅ Opponent READY on WIN ({conf}% conf)"
        elif opp_signal == "HESITATING":
            hud_line = "⏳ Opponent hesitating (Ready flicker)"
        else:
            hud_line = f"AI {phase.replace('TRADE_', '')} • {conf}%"

        snap = AwarenessSnapshot(
            phase=phase,
            user_intent=intent,
            opponent_signal=opp_signal,
            confidence_pct=conf,
            short_hud_status=hud_line,
            suspend_stuck_checks=suspend_stuck,
            suspend_aggressive_advice=suspend_adv,
            beli_drift=beli_drift,
        )
        self.last_snapshot = snap
        return snap
