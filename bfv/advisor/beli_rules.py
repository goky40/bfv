from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..models import DetectedFruit, FruitItem, format_value

def _is_gamepass_or_robux(item: FruitItem) -> bool:
    return item.category == "Gamepasses" or item.rarity == "Gamepass"


def _is_limited_skin(item: FruitItem) -> bool:
    return item.category in {"Limiteds", "Skins"} or item.rarity == "Limited"


def _is_special_item(item: FruitItem) -> bool:
    return _is_limited_skin(item) or _is_gamepass_or_robux(item)


def _trade_beli_price(item: FruitItem) -> int:
    """In Blox Fruits TREASURE TRADE, Limited/Special skins and Gamepasses have $0 in-game Beli."""
    if _is_special_item(item):
        return 0
    return item.beli_price


def _beli_limit_for_items(items: list[FruitItem], mode: str = "physical") -> float:
    """
    Exact Roblox Blox Fruits Value-Difference Cap (verified from live TREASURE TRADE UI):
      - Permanent Fruits / Robux Gamepasses / Any Special Limited Skin -> 100% ('Special items are auto-redeemed.')
      - Standard Physical Fruits                                       -> 40%
    """
    if mode == "perm" or any(_is_special_item(it) for it in items):
        return 100.0
    return 40.0


def compute_beli_diff_pct(
    your_beli: int, their_beli: int, max_diff_pct: float = 40.0
) -> tuple[float, bool]:
    """
    Exact Roblox Blox Fruits Value-Difference Rule:
      - Roblox displays `math.ceil(|your_beli - their_beli| / max(your_beli, their_beli) * 100)%`
      - Normal physical fruits: must be <= 40% (both sides > $0)
      - Special Limited skins / Gamepasses / Perms: Max. 100% (always passes!)
    """
    if your_beli <= 0 and their_beli <= 0:
        return 0.0, True
    if max_diff_pct >= 100.0:
        if your_beli <= 0 or their_beli <= 0:
            return 100.0, True
        hi = max(your_beli, their_beli)
        raw = (abs(your_beli - their_beli) / float(hi)) * 100.0
        disp = float(math.ceil(raw - 1e-9)) if raw > 0.0 else 0.0
        return disp, True
    if your_beli <= 0 or their_beli <= 0:
        return 100.0, False
    hi = max(your_beli, their_beli)
    raw = (abs(your_beli - their_beli) / float(hi)) * 100.0
    disp = float(math.ceil(raw - 1e-9)) if raw > 0.0 else 0.0
    return disp, disp <= max_diff_pct


@dataclass
class TradePattern:
    tag: str                            # "BUNDLE UP", "SAFE WIN", "MAX WIN", "SWAP WIN", "UPGRADE", "ASK UPGR", "ASK ADD"
    items: list[tuple[FruitItem, int]]  # (FruitItem, count_to_add)
    add_value: int
    resulting_your_total: int
    their_total: int
    profit: int                         # their_total - resulting_your_total (>0 means WIN!)
    profit_pct: float
    resulting_your_beli: int = 0
    their_beli: int = 0
    beli_diff_pct: float = 0.0
    beli_ok: bool = True
    beli_limit_pct: float = 40.0
    direction: str = "add_yours"        # "add_yours", "swap_yours", "ask_them", "upgrade_plan"
    target_item: FruitItem | None = None
    accept_prob: float = 0.0

    def items_text(self) -> str:
        parts = []
        for it, cnt in self.items:
            if cnt > 1:
                parts.append(f"{cnt}× {it.name} ({format_value(it.physical_value * cnt)})")
            else:
                parts.append(f"{it.name} ({format_value(it.physical_value)})")
        return " + ".join(parts)

    def compact_items_text(self) -> str:
        parts = []
        for it, cnt in self.items:
            parts.append(f"{cnt}× {it.name}" if cnt > 1 else it.name)
        return " + ".join(parts)


@dataclass
class GoalRoadmap:
    goal_item: FruitItem | None
    mode: str
    strategy: str
    reached: bool
    already_owned_qty: int
    bag_total_bfv: int
    goal_bfv: int
    gap_bfv: int
    steps: list[TradePattern] = field(default_factory=list)
    total_profit_bfv: int = 0
    estimated_sessions_8h: int = 1
    daily_profit_bfv: int = 0
    summary_text: str = ""


@dataclass
class TradeVerdict:
    your_total: int
    their_total: int
    diff: int                   # their_total - your_total (>0 means YOU win!)
    diff_pct: float             # signed % advantage for YOU
    your_beli: int
    their_beli: int
    beli_diff_pct: float
    beli_ok: bool
    your_slots: int
    their_slots: int
    your_avg_demand: float
    their_avg_demand: float
    code: str                   # "BIG_WIN", "WIN", "FAIR", "LOSE", "BIG_LOSE", "EMPTY"
    headline: str               # Clear "YOU WIN!" / "THEY WIN!" / "FAIR TRADE" headline
    beli_limit_pct: float = 40.0


def detect_trade_layout(
    detections: list[DetectedFruit], frame_w: float, frame_h: float = 0.0
) -> tuple[bool, float]:
    """
    Auto-detect a Blox Fruits Trade screen (Left = YOU, Right = THEM separated by a wide center gap)
    WITHOUT false-triggering on Inventory grids or random 3D world gameplay.
    """
    default_mid = frame_w / 2.0 if frame_w > 0 else 960.0
    n = len(detections)
    if n < 2 or n > 8 or frame_w <= 0:
        return False, default_mid

    # Every auto-detected trade card MUST be OCR/hybrid verified (prevents 3D world walls/buttons
    # from ever popping up the Trade Calculator while standing still!).
    if any(d.method not in {"hybrid", "ocr"} for d in detections):
        return False, default_mid

    # Trade slots always hold 1 fruit per card (stacked qty > 1 only exists in Inventory!)
    if any(d.quantity > 1 for d in detections):
        return False, default_mid

    med_w = float(np.median([d.bbox[2] for d in detections])) if detections else 0.0
    med_h = float(np.median([d.bbox[3] for d in detections])) if detections else 0.0
    if med_w <= 10.0 or med_h <= 10.0:
        return False, default_mid

    # All cards must have consistent size and sit in the central trade-table vertical band
    for d in detections:
        if not (0.72 * med_w <= d.bbox[2] <= 1.32 * med_w):
            return False, default_mid
        if frame_h > 0:
            cy = d.bbox[1] + d.bbox[3] / 2.0
            if cy < 0.12 * frame_h or cy > 0.86 * frame_h:
                return False, default_mid

    # Sort horizontal intervals by x-left and find the widest clean horizontal gap
    intervals = sorted((d.bbox[0], d.bbox[0] + d.bbox[2]) for d in detections)
    merged: list[list[float]] = []
    for x0, x1 in intervals:
        if not merged or x0 > merged[-1][1]:
            merged.append([float(x0), float(x1)])
        else:
            merged[-1][1] = max(merged[-1][1], float(x1))

    if len(merged) < 2:
        return False, default_mid

    best_gap = -1.0
    best_split = default_mid
    for i in range(len(merged) - 1):
        gap = merged[i + 1][0] - merged[i][1]
        mid = (merged[i][1] + merged[i + 1][0]) / 2.0
        if gap > best_gap and (0.28 * frame_w <= mid <= 0.72 * frame_w):
            best_gap = gap
            best_split = mid

    # Trade center divider is at least ~0.65 card widths wide (Inventory gutters are ~0.04-0.15)
    if best_gap < 0.65 * med_w:
        return False, default_mid

    left_cards = [d for d in detections if (d.bbox[0] + d.bbox[2] / 2.0) < best_split]
    right_cards = [d for d in detections if (d.bbox[0] + d.bbox[2] / 2.0) >= best_split]
    if not (1 <= len(left_cards) <= 4 and 1 <= len(right_cards) <= 4):
        return False, default_mid

    # Left and Right trade sides must be vertically aligned on the same trade table
    left_cy = float(np.mean([d.bbox[1] + d.bbox[3] / 2.0 for d in left_cards]))
    right_cy = float(np.mean([d.bbox[1] + d.bbox[3] / 2.0 for d in right_cards]))
    if abs(left_cy - right_cy) > 1.35 * med_h:
        return False, default_mid

    return True, best_split


def evaluate_trade(
    your_offer: list[DetectedFruit],
    their_offer: list[DetectedFruit],
    mode: str = "physical",
) -> TradeVerdict:
    """Compute a bloxfruitsvalues.com/calculator-style W / F / L trade evaluation."""
    your_total = sum(d.total_value(mode) for d in your_offer)
    their_total = sum(d.total_value(mode) for d in their_offer)
    diff = their_total - your_total

    max_beli_diff = _beli_limit_for_items([d.item for d in (your_offer + their_offer)], mode=mode)

    your_beli = (
        sum(_trade_beli_price(d.item) * max(1, d.quantity) for d in your_offer)
        if mode == "physical"
        else 0
    )
    their_beli = (
        sum(_trade_beli_price(d.item) * max(1, d.quantity) for d in their_offer)
        if mode == "physical"
        else 0
    )
    b_pct, b_ok = compute_beli_diff_pct(your_beli, their_beli, max_diff_pct=max_beli_diff)

    your_slots = sum(max(1, d.quantity) for d in your_offer)
    their_slots = sum(max(1, d.quantity) for d in their_offer)

    y_dems = [d.item.demand for d in your_offer if d.item.demand > 0]
    t_dems = [d.item.demand for d in their_offer if d.item.demand > 0]
    y_dem_avg = sum(y_dems) / len(y_dems) if y_dems else 0.0
    t_dem_avg = sum(t_dems) / len(t_dems) if t_dems else 0.0

    if your_total <= 0 and their_total <= 0:
        return TradeVerdict(
            your_total=0,
            their_total=0,
            diff=0,
            diff_pct=0.0,
            your_beli=0,
            their_beli=0,
            beli_diff_pct=0.0,
            beli_ok=True,
            your_slots=0,
            their_slots=0,
            your_avg_demand=0.0,
            their_avg_demand=0.0,
            code="EMPTY",
            headline="TRADE CALCULATOR  •  Put fruits on either side to see who wins",
        )

    base = max(your_total, their_total, 1)
    rel_pct = (abs(diff) / float(base)) * 100.0
    # Signed % profit/loss relative to your offer (or 100% if one side is empty)
    if your_total > 0 and their_total > 0:
        signed_pct = (diff / float(your_total)) * 100.0
    elif their_total > 0:
        signed_pct = 100.0
    else:
        signed_pct = -100.0

    if rel_pct <= 5.0 and your_total > 0 and their_total > 0:
        code = "FAIR"
        sign_s = "+" if diff > 0 else ("-" if diff < 0 else "")
        delta_s = f" ({sign_s}{format_value(abs(diff))})" if diff != 0 else ""
        headline = f"═  FAIR TRADE  —  EVEN{delta_s}"
    elif diff > 0:
        if rel_pct >= 15.0 or your_total == 0:
            code = "BIG_WIN"
            headline = f"★  BIG WIN  —  YOU WIN!   +{format_value(diff)}  (+{abs(signed_pct):.0f}%)"
        else:
            code = "WIN"
            headline = f"▲  WIN  —  YOU WIN!   +{format_value(diff)}  (+{abs(signed_pct):.0f}%)"
    else:
        if rel_pct >= 15.0 or their_total == 0:
            code = "BIG_LOSE"
            headline = f"✖  BIG LOSE  —  THEY WIN!   -{format_value(abs(diff))}  (-{abs(signed_pct):.0f}%)"
        else:
            code = "LOSE"
            headline = f"▼  LOSE  —  THEY WIN!   -{format_value(abs(diff))}  (-{abs(signed_pct):.0f}%)"

    return TradeVerdict(
        your_total=your_total,
        their_total=their_total,
        diff=diff,
        diff_pct=signed_pct,
        your_beli=your_beli,
        their_beli=their_beli,
        beli_diff_pct=b_pct,
        beli_ok=b_ok,
        your_slots=your_slots,
        their_slots=their_slots,
        your_avg_demand=y_dem_avg,
        their_avg_demand=t_dem_avg,
        code=code,
        headline=headline,
        beli_limit_pct=max_beli_diff,
    )


@dataclass
class TradeAdvice:
    your_total: int
    their_total: int
    your_beli: int
    their_beli: int
    beli_diff_pct: float
    beli_ok: bool
    your_slots_used: int
    their_slots_used: int
    slots_left: int
    inventory_count: int
    status_headline: str
    trap_warnings: list[str] = field(default_factory=list)
    blocked_fruits: list[str] = field(default_factory=list)
    receiver_capacity: int | None = None
    worth_warning: str = ""      # Warns when profit < min_profit_worth (save 5/8h trade slot!)
    opponent_mood: str = ""      # Live Opponent Body-Language tag (Eager / Calc Check / Flexer / Negotiator)
    cross_account_tip: str = ""  # Cross-Account Smart Stock tip when another bag unlocks the trade!
    live_ai_verdict: str = ""    # Tactical live decision line (ACCEPT WIN / TAKE X -> OFFER Y / REMOVE / TRAP)
    take_recommendation: str = ""  # Explicit "what to take / ask from opponent" guidance
    opponent_intent: str = ""    # Strategic deduction (BUNDLE_UPGRADE / MULTI_DUMP / HIGH_TIER_SINGLE)
    negotiation_plan: str = ""   # 2-step adaptive counter-play / hold / walk-away plan
    patterns: list[TradePattern] = field(default_factory=list)
