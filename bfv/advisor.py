from __future__ import annotations

import json
import math
import os
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from typing import TYPE_CHECKING

import numpy as np

from .models import DetectedFruit, FruitItem, classify_trend_risk, format_value
from .scraper import PriceCatalog

if TYPE_CHECKING:
    from .behavior_ai import RealTimeBehaviorState, TradeBehaviorAI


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


class InventoryTracker:
    """Remembers the user's owned fruits automatically as they view/scroll their Inventory."""

    def __init__(self, save_path: Path | str = "cache/my_inventory.json") -> None:
        self.save_path = Path(save_path)
        self.save_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._stock: dict[str, int] = {}
        self.account_meta: dict[str, str] = {}
        self.updated_at: float = 0.0
        self.load()

    def switch_file(
        self, new_path: Path | str, account_meta: dict[str, str] | None = None
    ) -> int:
        """Hot-swap the active account's saved Treasure bag in ~0.1ms without mixing accounts."""
        target = Path(new_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            if account_meta:
                self.account_meta = dict(account_meta)
            if target == self.save_path:
                return len(self._stock)
            self.save_path = target
            self._stock = {}
            self.updated_at = 0.0
            return self.load()

    def load(self) -> int:
        if not self.save_path.exists():
            with self._lock:
                self._stock = {}
                self.updated_at = 0.0
            return 0
        try:
            data = json.loads(self.save_path.read_text(encoding="utf-8"))
            raw = data.get("stock", {})
            with self._lock:
                self._stock = {str(k): max(1, int(v)) for k, v in raw.items() if int(v) > 0}
                self.updated_at = float(data.get("updated_at", 0.0))
                if isinstance(data.get("account"), dict) and not self.account_meta:
                    self.account_meta = {str(k): str(v) for k, v in data["account"].items()}
            return len(self._stock)
        except Exception:
            # Preserve the damaged user file for recovery; never overwrite it here.
            with self._lock:
                self._stock = {}
                self.updated_at = 0.0
            corrupt_path = self.save_path.with_suffix(self.save_path.suffix + ".corrupt")
            try:
                if self.save_path.exists() and not corrupt_path.exists():
                    self.save_path.replace(corrupt_path)
            except OSError:
                pass
            return 0

    def save(self) -> None:
        with self._lock:
            payload: dict = {
                "updated_at": self.updated_at,
                "stock": dict(sorted(self._stock.items())),
            }
            if self.account_meta:
                payload["account"] = dict(self.account_meta)
        tmp = self.save_path.with_name(f"{self.save_path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.save_path)

    def clear(self) -> None:
        with self._lock:
            self._stock.clear()
            self.updated_at = time.time()
        self.save()

    def update_from_detections(self, detections: list[DetectedFruit]) -> bool:
        """Merge strictly OCR/hybrid-verified Treasure detections into the user's remembered stock."""
        changed = False
        with self._lock:
            for d in detections:
                # ONLY trust OCR/hybrid-verified cards from the user's Treasure tab (never unverified guesses!)
                if d.method not in {"hybrid", "ocr"}:
                    continue
                if d.confidence < 0.78:
                    continue
                slug = d.item.slug
                qty = max(1, int(d.quantity))
                prev = self._stock.get(slug)
                if prev is None or prev != qty:
                    self._stock[slug] = qty
                    changed = True
            if changed:
                self.updated_at = time.time()
        if changed:
            self.save()
        return changed

    def sync_item_max_stock(self, slug: str, max_owned: int) -> bool:
        """
        Self-healing stock correction when in-trade `+ Search` proves the user owns at most
        `max_owned` copies of `slug` (e.g. 0 copies left after trading/eating it!).
        """
        cap = max(0, int(max_owned))
        changed = False
        with self._lock:
            cur = self._stock.get(slug, 0)
            if cap <= 0:
                if slug in self._stock:
                    del self._stock[slug]
                    changed = True
            elif cur > cap:
                self._stock[slug] = cap
                changed = True
            if changed:
                self.updated_at = time.time()
        if changed:
            self.save()
        return changed

    def snapshot_stock(self) -> dict[str, int]:
        with self._lock:
            return dict(self._stock)

    def count_distinct(self) -> int:
        with self._lock:
            return len(self._stock)

    def count_total_units(self) -> int:
        with self._lock:
            return sum(self._stock.values())

    def apply_completed_trade(
        self,
        given_counts: dict[str, int],
        received_counts: dict[str, int],
    ) -> bool:
        """Phase 1C: Immediately subtract given fruits & add received fruits after a completed trade."""
        changed = False
        with self._lock:
            for slug, cnt in given_counts.items():
                c = max(0, int(cnt))
                if c <= 0 or slug not in self._stock:
                    continue
                rem = self._stock[slug] - c
                if rem <= 0:
                    del self._stock[slug]
                else:
                    self._stock[slug] = rem
                changed = True
            for slug, cnt in received_counts.items():
                c = max(0, int(cnt))
                if c <= 0:
                    continue
                self._stock[slug] = self._stock.get(slug, 0) + c
                changed = True
            if changed:
                self.updated_at = time.time()
        if changed:
            self.save()
        return changed

    def reconcile_full_sweep(self, seen_stock: dict[str, int], min_distinct: int = 8) -> int:
        """
        Phase 3B: When user scrolls Treasure completely from top -> bottom in one visit,
        remove stale/traded-away slugs that were NOT seen during the complete sweep.
        Returns number of stale fruit types removed.
        """
        if len(seen_stock) < min_distinct:
            return 0
        removed = 0
        changed = False
        with self._lock:
            stale = [sl for sl in list(self._stock.keys()) if sl not in seen_stock]
            for sl in stale:
                del self._stock[sl]
                removed += 1
                changed = True
            for sl, qty in seen_stock.items():
                q = max(1, int(qty))
                if self._stock.get(sl) != q:
                    self._stock[sl] = q
                    changed = True
            if changed:
                self.updated_at = time.time()
        if changed:
            self.save()
        return removed

    def ensure_at_least_from_trade_offer(self, your_offer: list[DetectedFruit]) -> bool:
        """
        Self-healing inventory floor: if verified Left-side trade detections prove the user
        owns at least `qty` of a fruit (e.g. active bag was empty or partial), raise stock floor.
        Never shrinks existing higher stock counts.
        """
        placed: dict[str, int] = {}
        for d in your_offer:
            if d.method not in {"hybrid", "ocr"} or d.confidence < 0.80:
                continue
            sl = d.item.slug
            if sl:
                placed[sl] = placed.get(sl, 0) + max(1, int(d.quantity))
        if not placed:
            return False
        changed = False
        with self._lock:
            for sl, qty in placed.items():
                if qty > self._stock.get(sl, 0):
                    self._stock[sl] = qty
                    changed = True
            if changed:
                self.updated_at = time.time()
        if changed:
            self.save()
        return changed


# Candidate tuple:
# ([(FruitItem, cnt)], add_val, add_beli, slots_used, extras_score, hot_penalty, has_special, max_unit_val)
_Cand = tuple[list[tuple[FruitItem, int]], int, int, int, int, int, bool, int]


class TradeAdvisor:
    """Computes WIN-focused & Multi-Fruit Upgrade patterns under the 40%/100% Beli limits.

    Live special-item and permanent-trade exceptions are centralized in
    ``_beli_limit_for_items``.

    Optional per-account economy targets (`buy_targets`, `sell_targets`) are
    honoured as soft preferences: they tilt the pattern ranking but never force
    a pattern that violates Beli caps, slot limits, or the minimum profit worth.
    """

    def __init__(
        self,
        catalog: PriceCatalog,
        inventory: InventoryTracker,
        max_slots: int = 4,
        min_win_pct: float = 4.0,
        max_win_pct: float = 32.0,
        max_patterns: int = 4,
        chat_enabled: bool = False,
        min_profit_worth: int = 3_000_000,
        behavior_ai: TradeBehaviorAI | None = None,
        economy_overrides: dict[str, Any] | None = None,
        economy_targets: dict[str, Any] | None = None,
        trade_strategy: str = "balanced",
        min_demand_filter: int = 0,
        reject_declining_in_win: bool = True,
        liquidity_adjusted_win: bool = True,
        smart_quota_guard: bool = True,
        strict_beli_safety: bool = True,
        hunter_weights: Any = None,
    ) -> None:
        self.catalog = catalog
        self.inventory = inventory
        self.max_slots = max(1, min(6, max_slots))
        self.min_win_pct = min_win_pct
        self.max_win_pct = max_win_pct
        self.max_patterns = max(1, min(6, max_patterns))
        self.chat_enabled = bool(chat_enabled)
        self.min_profit_worth = max(0, int(min_profit_worth))
        self.behavior_ai = behavior_ai
        self.trade_strategy = str(trade_strategy or "balanced").strip().lower()
        self.min_demand_filter = max(0, min(10, int(min_demand_filter or 0)))
        self.reject_declining_in_win = bool(reject_declining_in_win)
        self.liquidity_adjusted_win = bool(liquidity_adjusted_win)
        self.smart_quota_guard = bool(smart_quota_guard)
        self.strict_beli_safety = bool(strict_beli_safety)
        self.hunter_weights = hunter_weights
        self.trades_left_8h: int | None = None
        self.economy_overrides: dict[str, Any] = dict(economy_overrides or {})
        self._apply_overrides_dict(self.economy_overrides)
        # Economy targets (soft preferences)
        self.buy_targets: list[str] = (
            list(dict.fromkeys(str(s).strip().lower() for s in (economy_targets or {}).get("buy_targets", []) if str(s).strip()))
            if economy_targets else []
        )
        self.sell_targets: list[str] = (
            list(dict.fromkeys(str(s).strip().lower() for s in (economy_targets or {}).get("sell_targets", []) if str(s).strip()))
            if economy_targets else []
        )
        self.upgrade_goal_slug: str = str((economy_targets or {}).get("upgrade_goal_slug", "")).strip().lower() or ""
        self._upgrade_cache_key: tuple[float, str, int] | None = None
        self._upgrade_cache_val: list[TradePattern] = []
        self._ladder_cache_key: tuple[float, str, int] | None = None
        self._ladder_cache_val: list[TradePattern] = []

    def _apply_overrides_dict(self, ov: dict[str, Any]) -> None:
        if not ov:
            return
        if "min_win_pct" in ov and ov["min_win_pct"] is not None:
            self.min_win_pct = float(ov["min_win_pct"])
        if "max_win_pct" in ov and ov["max_win_pct"] is not None:
            self.max_win_pct = float(ov["max_win_pct"])
        if "min_profit_worth" in ov and ov["min_profit_worth"] is not None:
            self.min_profit_worth = max(0, int(ov["min_profit_worth"]))
        if "trade_strategy" in ov and ov["trade_strategy"]:
            self.trade_strategy = str(ov["trade_strategy"]).strip().lower()
        if "min_demand_filter" in ov and ov["min_demand_filter"] is not None:
            self.min_demand_filter = max(0, min(10, int(ov["min_demand_filter"])))
        if "reject_declining_in_win" in ov and ov["reject_declining_in_win"] is not None:
            self.reject_declining_in_win = bool(ov["reject_declining_in_win"])
        if "liquidity_adjusted_win" in ov and ov["liquidity_adjusted_win"] is not None:
            self.liquidity_adjusted_win = bool(ov["liquidity_adjusted_win"])
        if "smart_quota_guard" in ov and ov["smart_quota_guard"] is not None:
            self.smart_quota_guard = bool(ov["smart_quota_guard"])
        if "strict_beli_safety" in ov and ov["strict_beli_safety"] is not None:
            self.strict_beli_safety = bool(ov["strict_beli_safety"])

    def _effective_min_profit_worth(self) -> int:
        base = max(0, int(self.min_profit_worth))
        if self.smart_quota_guard and self.trades_left_8h is not None and 0 < self.trades_left_8h <= 2:
            return base * 2
        return base

    def _liquidity_adjusted_their_total(
        self, their_offer: list[DetectedFruit], raw_their_total: int, mode: str
    ) -> int:
        if not self.liquidity_adjusted_win or not their_offer:
            return raw_their_total
        adj = 0.0
        for d in their_offer:
            val = float(d.total_value(mode))
            _, mult = classify_trend_risk(d.item.trend, d.item.demand)
            if self.min_demand_filter > 0 and 0 < d.item.demand < self.min_demand_filter:
                mult = min(mult, 0.90)
            adj += val * mult
        return int(round(adj))

    def _effective_min_win_pct(self, their_offer: list[DetectedFruit]) -> float:
        strat = self.trade_strategy
        if strat == "guaranteed_win":
            return max(float(self.min_win_pct), 10.0)
        if strat == "buy_accumulate" and their_offer:
            buy_set = set(self.buy_targets)
            if any((d.item.slug.lower() in buy_set) or d.item.is_hot() for d in their_offer):
                return max(1.0, float(self.min_win_pct) * 0.5)
        return float(self.min_win_pct)

    def _apply_strategy_and_targets(
        self,
        patterns: list[TradePattern],
        their_offer: list[DetectedFruit] | None = None,
        mode: str = "physical",
        stock: dict[str, int] | None = None,
    ) -> list[TradePattern]:
        """Rank and filter patterns according to active strategy, liquidity risk, and soft targets."""
        if not patterns:
            return patterns
        strat = self.trade_strategy
        their_list = list(their_offer or [])
        inv_stock = stock if stock is not None else self.inventory.snapshot_stock()
        buy_set = set(self.buy_targets)
        sell_set = set(self.sell_targets)
        goal = self.upgrade_goal_slug

        out_patterns = list(patterns)
        if strat == "guaranteed_win" and their_list:
            raw_t = sum(d.total_value(mode) for d in their_list)
            liq_t = self._liquidity_adjusted_their_total(their_list, raw_t, mode)
            eff_win_pct = self._effective_min_win_pct(their_list)
            filtered: list[TradePattern] = []
            for p in out_patterns:
                if p.direction in {"add_yours", "swap_yours"}:
                    if p.resulting_your_total >= liq_t:
                        continue
                    if p.profit_pct < eff_win_pct and any(pp.profit_pct >= eff_win_pct for pp in out_patterns):
                        continue
                    if self.reject_declining_in_win:
                        bad_theirs = any(
                            d.item.is_weak()
                            or (self.min_demand_filter > 0 and 0 < d.item.demand < self.min_demand_filter)
                            for d in their_list
                        )
                        if bad_theirs and p.profit < max(int(raw_t * 0.12), self._effective_min_profit_worth()):
                            continue
                filtered.append(p)
            if filtered:
                out_patterns = filtered

        def score(p: TradePattern) -> float:
            s = 0.0
            for it, cnt in p.items:
                slug = it.slug.lower()
                if slug in buy_set:
                    s += 2.0
                if slug in sell_set:
                    s += 2.5 if strat == "sell_liquidate" else 1.5
                if slug == goal:
                    s += 3.5 if strat == "upgrade_ladder" else 3.0
                if strat == "sell_liquidate":
                    if it.is_weak():
                        s += 2.0
                    if inv_stock.get(it.slug, 0) >= 2:
                        s += 1.2
                elif strat == "guaranteed_win":
                    if it.is_weak():
                        s += 0.6
            if strat == "sell_liquidate" and sum(c for _, c in p.items) >= 2:
                s += 1.0
            if strat == "upgrade_ladder" and p.target_item is not None and p.target_item.slug.lower() == goal:
                s += 4.0
            if strat == "buy_accumulate" and their_list:
                if any((d.item.slug.lower() in buy_set) or d.item.is_hot() for d in their_list):
                    s += 1.5
            return s

        scored = [(score(p), i, p) for i, p in enumerate(out_patterns)]
        scored.sort(key=lambda x: (x[0], -x[1]), reverse=True)
        return [p for _, _, p in scored]

    def _apply_target_preference(self, patterns: list[TradePattern]) -> list[TradePattern]:
        """Backward-compatible alias for soft target preference ranking."""
        return self._apply_strategy_and_targets(patterns)


    def _remaining_pool(
        self,
        your_offer: list[DetectedFruit],
        mode: str,
        ignore_offer: bool = False,
        blocked_slugs: set[str] | None = None,
        receiver_capacity: int | None = None,
        max_allowed_per_slug: dict[str, int] | None = None,
        exclude_slugs: set[str] | None = None,
    ) -> list[tuple[FruitItem, int, int, int]]:
        """Return list of (FruitItem, available_qty, unit_value, unit_beli)."""
        stock = self.inventory.snapshot_stock()
        blocked = set(blocked_slugs or ()) | set(exclude_slugs or ())
        slug_caps = max_allowed_per_slug or {}
        used = Counter()
        if not ignore_offer:
            for d in your_offer:
                used[d.item.slug] += max(1, d.quantity)

        pool: list[tuple[FruitItem, int, int, int]] = []
        for slug, owned in stock.items():
            if slug in blocked:
                continue
            already = used.get(slug, 0)
            avail = owned - already
            if slug in slug_caps:
                s_cap = max(0, int(slug_caps[slug]))
                avail = min(avail, s_cap if ignore_offer else max(0, s_cap - already))
            if receiver_capacity is not None and receiver_capacity >= 1:
                # Receiver cannot hold more than `receiver_capacity` total of any single fruit!
                cap_rem = receiver_capacity if ignore_offer else max(0, receiver_capacity - already)
                avail = min(avail, cap_rem)
            if avail <= 0:
                continue
            item = self.catalog.get_by_slug(slug)
            if item is None:
                continue
            val = item.value_for_mode(mode)
            if val <= 0:
                continue
            beli = _trade_beli_price(item) if mode == "physical" else 0
            pool.append((item, avail, val, beli))

        pool.sort(key=lambda t: (-t[2], t[0].name))
        return pool

    def _enumerate_combos(
        self,
        pool: list[tuple[FruitItem, int, int, int]],
        max_k: int,
        min_target: int,
        max_target: int,
        min_slots: int = 1,
        max_results: int = 900,
    ) -> list[_Cand]:
        """Branch-and-bound DFS enumerating combos within [min_target, max_target] in ~1-2ms."""
        if max_k <= 0 or not pool or max_target <= 0:
            return []

        if len(pool) > 34:
            pool = pool[:34]

        results: list[_Cand] = []
        n = len(pool)

        def dfs(
            start: int,
            slots_used: int,
            curr_val: int,
            curr_beli: int,
            chosen: list[tuple[FruitItem, int]],
            extras_score: int,
            hot_penalty: int,
            has_special: bool,
            max_unit_val: int,
        ) -> None:
            if len(results) >= max_results:
                return
            if slots_used >= min_slots and min_target <= curr_val <= max_target:
                results.append(
                    (
                        list(chosen),
                        curr_val,
                        curr_beli,
                        slots_used,
                        extras_score,
                        hot_penalty,
                        has_special,
                        max_unit_val,
                    )
                )

            rem_slots = max_k - slots_used
            if rem_slots <= 0 or start >= n:
                return
            if curr_val + rem_slots * pool[start][2] < min_target:
                return

            # Prevent one top-heavy prefix from exhausting all results with tiny junk fillers
            branch_cap = max(80, max_results // max(1, min(n, 8))) if slots_used == 0 else max_results
            start_res_len = len(results)

            for i in range(start, n):
                if len(results) >= max_results:
                    return
                if slots_used == 0:
                    start_res_len = len(results)
                elif len(results) - start_res_len >= branch_cap:
                    return
                item, avail, val, beli = pool[i]
                if curr_val + val > max_target:
                    continue
                if curr_val + rem_slots * val < min_target:
                    break

                # Protect Overpaid / high-demand fruits (prefer spending weak/stable/duplicate fruits first!)
                # Also add +1 penalty for tiny junk fillers (< 5% of max_target) so real fruit combos rank first
                item_hot = 3 if item.is_hot() else 0
                if val < max_target * 0.05:
                    item_hot += 1
                item_spec = _is_special_item(item)

                max_cnt = min(avail, rem_slots)
                for cnt in range(1, max_cnt + 1):
                    nv = curr_val + val * cnt
                    if nv > max_target:
                        break
                    # Reward using a fruit you own extras of, while preferring 1-of-each distinct fruit
                    # so Cap=1 (standard F2P storage) opponents accept on the very first try!
                    bonus = (2 if (avail - 1) >= 1 else 0) + (2 if avail >= 3 else 0)
                    dup_pen = (cnt - 1) * 3
                    chosen.append((item, cnt))
                    dfs(
                        i + 1,
                        slots_used + cnt,
                        nv,
                        curr_beli + beli * cnt,
                        chosen,
                        extras_score + bonus,
                        hot_penalty + item_hot * cnt + dup_pen,
                        has_special or item_spec,
                        max(max_unit_val, val),
                    )
                    chosen.pop()

        dfs(0, 0, 0, 0, [], 0, 0, False, 0)
        return results

    def _select_diverse_patterns(
        self,
        candidates: list[_Cand],
        your_total: int,
        their_total: int,
        your_beli: int,
        their_beli: int,
        base_has_special: bool = False,
        their_top_unit: int = 0,
        their_top_slug: str = "",
        your_existing_top_unit: int = 0,
        direction: str = "add_yours",
        limit_patterns: int | None = None,
        their_offer: list[DetectedFruit] | None = None,
        their_slots: int = 0,
        mode: str = "physical",
    ) -> list[TradePattern]:
        """Pick diverse upgrade patterns under the 40%/100% Beli limits."""
        if not candidates:
            return []

        cap = limit_patterns if limit_patterns is not None else self.max_patterns

        def beli_eval(c: _Cand) -> tuple[float, bool, float]:
            lim = 100.0 if (base_has_special or c[6]) else 40.0
            pct, ok = compute_beli_diff_pct(your_beli + c[2], their_beli, max_diff_pct=lim)
            return pct, ok, lim

        # STRICT RULE: NEVER suggest a combo that fails Roblox's Accept Value-Difference lock!
        if their_total > 0:
            candidates = [c for c in candidates if beli_eval(c)[1]]
            if not candidates:
                return []

        def has_stack_dup(c: _Cand) -> int:
            """0 if all fruits in combo are 1-each (works on default 1-storage F2P players!), 1 if 2x+ stack."""
            return 0 if all(cnt <= 1 for _, cnt in c[0]) else 1

        ai = self.behavior_ai

        def ev_score(c: _Cand) -> float:
            """Expected Realized WIN Value combining Profit × P(Human Accepts) × Appeal × NoSpace."""
            prof = their_total - (your_total + c[1])
            if ai is None:
                return float(prof)
            return ai.combo_conversion_ev(
                c[0],
                prof,
                their_total,
                target_slug=their_top_slug,
                their_offer=their_offer,
                their_slots=their_slots,
                mode=mode,
            )

        def to_pattern(tag: str, c: _Cand) -> TradePattern:
            items, add_val, add_beli, _, _, _, _, _ = c
            res_total = your_total + add_val
            res_beli = your_beli + add_beli
            profit = their_total - res_total
            pct = (profit / float(max(1, their_total))) * 100.0
            b_pct, b_ok, lim = beli_eval(c)
            p_acc = (
                ai.predict_offer_accept_prob(
                    items,
                    profit,
                    their_total,
                    target_slug=their_top_slug,
                    their_offer=their_offer,
                    their_slots=their_slots if their_slots > 0 else None,
                )
                if (ai is not None and pct > 0.0 and direction in {"add_yours", "swap_yours"})
                else 0.0
            )
            return TradePattern(
                tag=tag,
                items=items,
                add_value=add_val,
                resulting_your_total=res_total,
                their_total=their_total,
                profit=profit,
                profit_pct=pct,
                resulting_your_beli=res_beli,
                their_beli=their_beli,
                beli_diff_pct=b_pct,
                beli_ok=b_ok,
                beli_limit_pct=lim,
                direction=direction,
                accept_prob=p_acc,
            )

        def sig(c: _Cand) -> tuple:
            return (direction, tuple(sorted((it.slug, cnt) for it, cnt in c[0])))

        picked: list[TradePattern] = []
        used_sigs: set[tuple] = set()

        def try_pick(tag: str, ordered: list[_Cand]) -> None:
            if len(picked) >= cap:
                return
            for c in ordered:
                s = sig(c)
                if s not in used_sigs:
                    used_sigs.add(s)
                    picked.append(to_pattern(tag, c))
                    return

        # Pattern 1: BUNDLE UP (Trade 2-4 smaller/duplicate fruits for their stronger fruit at a WIN!)
        if their_top_unit > 0:
            # True upgrade bundle: each item is meaningfully weaker (<= 65% of their top fruit),
            # falling back to strictly weaker (< their_top_unit) if needed
            bundle_pool = [
                c
                for c in candidates
                if c[3] >= 2 and max(your_existing_top_unit, c[7]) <= int(their_top_unit * 0.65)
            ] or [
                c
                for c in candidates
                if c[3] >= 2 and max(your_existing_top_unit, c[7]) < their_top_unit
            ]
            if bundle_pool:
                raw_r = ai.learned_pay_ratio(their_top_slug, mode=mode) if ai is not None else 0.93
                pay_r = max(0.88, min(0.96, raw_r))
                bundle_target = int(their_total * pay_r) - your_total
                bundle_sorted = sorted(
                    bundle_pool,
                    key=lambda c: (
                        0 if beli_eval(c)[1] else 1,
                        has_stack_dup(c),  # prefer 1-each distinct fruits (fits default 1-storage F2P players!)
                        0 if (your_total + c[1]) >= int(their_total * 0.85) else 1,
                        -min(c[3], 4),     # prefer giving MORE fruits (3-4) for their fewer (1-2) fruits!
                        c[5] // 3 if ai is not None else c[5],
                        abs(c[1] - bundle_target),
                        -c[4],
                    ),
                )
                b_tag = "SWAP WIN" if direction == "swap_yours" else "BUNDLE UP"
                try_pick(b_tag, bundle_sorted)

        # Pattern 2: SAFE WIN (~91% of their value + Beli valid + 1-storage friendly + AI conversion)
        safe_target_add = int(their_total * 0.91) - your_total
        safe_sorted = sorted(
            candidates,
            key=lambda c: (
                0 if beli_eval(c)[1] else 1,
                has_stack_dup(c),
                abs(c[1] - safe_target_add) if ai is None else (abs(c[1] - safe_target_add) - int(ev_score(c) * 0.25)),
                c[5],
                -c[4],
            ),
        )
        try_pick("SWAP WIN" if direction == "swap_yours" else "SAFE WIN", safe_sorted)

        # Pattern 3: MAX WIN (highest profit >= 68% of their value + Beli valid)
        max_win_pool = [
            c for c in candidates if (your_total + c[1]) >= int(their_total * 0.68)
        ] or candidates
        max_win_sorted = sorted(
            max_win_pool,
            key=lambda c: (0 if beli_eval(c)[1] else 1, c[1], c[5], -c[4]),
        )
        try_pick("MAX WIN", max_win_sorted)

        # Pattern 4: USE EXTRAS (burns duplicates & low-demand fruits, saves Overpaid fruits!)
        extras_target = int(their_total * 0.88) - your_total
        extras_sorted = sorted(
            candidates,
            key=lambda c: (0 if beli_eval(c)[1] else 1, c[5], -c[4], abs(c[1] - extras_target)),
        )
        try_pick("USE EXTRAS", extras_sorted)

        # Pattern 5 (fallback): FEW SLOTS
        if len(picked) < cap:
            few_target = int(their_total * 0.88) - your_total
            few_sorted = sorted(
                candidates,
                key=lambda c: (0 if beli_eval(c)[1] else 1, c[3], abs(c[1] - few_target)),
            )
            try_pick("FEW SLOTS", few_sorted)

        if len(picked) < cap:
            for c in safe_sorted:
                if len(picked) >= cap:
                    break
                s = sig(c)
                if s not in used_sigs:
                    used_sigs.add(s)
                    picked.append(to_pattern(f"ALT #{len(picked) + 1}", c))

        return picked

    def _suggest_ask_upgrade_for_offer(
        self,
        your_offer: list[DetectedFruit],
        mode: str,
        max_targets: int = 4,
    ) -> list[TradePattern]:
        """When you put fruits on the Left first (Right empty), suggest stronger single fruits to ask for."""
        your_total = sum(d.total_value(mode) for d in your_offer)
        if your_total <= 0:
            return []
        your_beli = (
            sum(_trade_beli_price(d.item) * max(1, d.quantity) for d in your_offer)
            if mode == "physical"
            else 0
        )
        your_has_special = any(_is_special_item(d.item) for d in your_offer)
        your_top_unit = max((d.item.value_for_mode(mode) for d in your_offer), default=0)

        min_t = int(your_total * 1.05)
        max_t = int(your_total * 2.20)

        scored: list[tuple[tuple, TradePattern]] = []
        for it in self.catalog.all_items():
            if it.category != "Fruits":
                continue
            tv = it.value_for_mode(mode)
            if not (min_t <= tv <= max_t):
                continue
            t_beli = _trade_beli_price(it) if mode == "physical" else 0
            lim = 100.0 if (your_has_special or _is_special_item(it)) else 40.0
            b_pct, b_ok = compute_beli_diff_pct(your_beli, t_beli, max_diff_pct=lim)
            if not b_ok:
                continue
            prof = tv - your_total
            pct = (prof / float(max(1, tv))) * 100.0
            is_strict_up = tv > your_top_unit
            # Prefer strict upgrades, non-weak high-demand fruits, realistic +10..+35% profit
            rank = (
                0 if is_strict_up else 1,
                0 if it.is_hot() else (2 if it.is_weak() else 1),
                -it.demand,
                abs(pct - 22.0),
            )
            scored.append(
                (
                    rank,
                    TradePattern(
                        tag="ASK UPGR",
                        items=[(it, 1)],
                        add_value=tv,
                        resulting_your_total=your_total,
                        their_total=tv,
                        profit=prof,
                        profit_pct=pct,
                        resulting_your_beli=your_beli,
                        their_beli=t_beli,
                        beli_diff_pct=b_pct,
                        beli_ok=b_ok,
                        beli_limit_pct=lim,
                        direction="ask_them",
                        target_item=it,
                    ),
                )
            )
        scored.sort(key=lambda pair: pair[0])
        return [p for _, p in scored[:max_targets]]

    def suggest_upgrade_targets(
        self,
        mode: str = "physical",
        max_targets: int = 4,
    ) -> list[TradePattern]:
        """
        Proactively scan the user's saved Inventory and find the best
        `2-4 fruits -> 1 Stronger Fruit (WIN)` upgrade trades that pass Roblox's 40%/100% Beli rule.
        Cached per (inventory.updated_at, mode) so repeated frames cost 0ms.
        """
        cache_key = (self.inventory.updated_at, mode, max_targets)
        if self._upgrade_cache_key == cache_key:
            return list(self._upgrade_cache_val)

        pool = self._remaining_pool([], mode, ignore_offer=True)
        if not pool:
            self._upgrade_cache_key = cache_key
            self._upgrade_cache_val = []
            return []

        # Candidate target fruits: tradable Fruits worth >= 20M (real upgrade milestones)
        targets = [
            it
            for it in self.catalog.all_items()
            if it.category == "Fruits" and it.value_for_mode(mode) >= 20_000_000
        ]
        targets.sort(key=lambda it: -it.value_for_mode(mode))

        best_per_target: list[tuple[tuple, int, TradePattern]] = []
        for target in targets:
            t_val = target.value_for_mode(mode)
            t_beli = _trade_beli_price(target) if mode == "physical" else 0
            t_special = _is_special_item(target)

            # Strict multi-fruit upgrade: prefer bundles where each fruit is <= 65% of target
            # (so we genuinely bundle 2-4 weaker fruits -> 1 stronger fruit, not 1 big + junk!)
            mid_pool = [entry for entry in pool if entry[2] <= int(t_val * 0.65)]
            sub_pool = [entry for entry in pool if entry[2] < t_val]
            if not sub_pool:
                continue

            min_bundle = int(t_val * 0.52)
            max_bundle = int(t_val * 0.94)
            if sum(e[2] * min(e[1], self.max_slots) for e in sub_pool[: self.max_slots]) < min_bundle:
                continue

            # Search mid-tier multi-fruit bundles first, then fall back to full sub_pool
            cands = self._enumerate_combos(
                mid_pool,
                max_k=self.max_slots,
                min_target=min_bundle,
                max_target=max_bundle,
                min_slots=2,
                max_results=500,
            )
            if len(cands) < 40:
                cands.extend(
                    self._enumerate_combos(
                        sub_pool,
                        max_k=self.max_slots,
                        min_target=min_bundle,
                        max_target=max_bundle,
                        min_slots=2,
                        max_results=400,
                    )
                )

            valid: list[tuple[tuple, _Cand, float, float]] = []
            for c in cands:
                lim = 100.0 if (t_special or c[6]) else 40.0
                b_pct, b_ok = compute_beli_diff_pct(c[2], t_beli, max_diff_pct=lim)
                if not b_ok:
                    continue
                prof = t_val - c[1]
                if prof <= 0:
                    continue
                pct = (prof / float(t_val)) * 100.0
                # Ideal trade: uses duplicates/non-hot fruits, 2-4 slots, realistic +12..+32% profit
                uses_lowering = any(
                    (it.trend or "").lower() in {"lowering", "dropping", "underpaid"}
                    for it, _ in c[0]
                )
                score = (
                    0 if c[5] <= 2 else (1 if c[5] <= 4 else 2),  # protect Overpaid fruits!
                    0 if uses_lowering else 1,
                    -c[4],                                         # burn duplicates first!
                    0 if 10.0 <= pct <= 35.0 else 1,               # realistic profit window
                    -min(c[3], 4),                                 # consolidate more slots
                    abs(pct - 22.0),
                )
                valid.append((score, c, b_pct, lim))

            if not valid:
                continue
            valid.sort(key=lambda x: x[0])
            best_score, best_c, b_pct, lim = valid[0]
            items, b_val, b_beli, slots_used, extras_sc, hot_pen, _, _ = best_c
            prof = t_val - b_val
            pct = (prof / float(t_val)) * 100.0

            pat = TradePattern(
                tag="UPGRADE",
                items=items,
                add_value=b_val,
                resulting_your_total=b_val,
                their_total=t_val,
                profit=prof,
                profit_pct=pct,
                resulting_your_beli=b_beli,
                their_beli=t_beli,
                beli_diff_pct=b_pct,
                beli_ok=True,
                beli_limit_pct=lim,
                direction="upgrade_plan",
                target_item=target,
            )
            # Target ranking: prefer high-demand / non-weak targets with high value & clean bundle
            tier = 3 if t_val >= 350_000_000 else (2 if t_val >= 85_000_000 else (1 if t_val >= 45_000_000 else 0))
            target_rank = (
                0 if not target.is_weak() else 1,
                0 if target.is_hot() or target.demand >= 8 else 1,
                best_score[0],
                -target.demand,
                -prof,
            )
            best_per_target.append((target_rank, tier, pat))

        # Pick diverse targets across value tiers so user sees Top-tier + High-tier + Mid-tier upgrades!
        best_per_target.sort(key=lambda x: x[0])
        picked: list[TradePattern] = []
        used_tiers: set[int] = set()
        used_slugs: set[str] = set()

        for _, tier, pat in best_per_target:
            if len(picked) >= max_targets:
                break
            slug = pat.target_item.slug if pat.target_item else ""
            if tier not in used_tiers and slug not in used_slugs:
                used_tiers.add(tier)
                used_slugs.add(slug)
                picked.append(pat)

        for _, _, pat in best_per_target:
            if len(picked) >= max_targets:
                break
            slug = pat.target_item.slug if pat.target_item else ""
            if slug not in used_slugs:
                used_slugs.add(slug)
                picked.append(pat)

        # Order cleanly from strongest target down to mid-tier target
        picked.sort(key=lambda p: -p.their_total)
        self._upgrade_cache_key = cache_key
        self._upgrade_cache_val = list(picked)
        return picked

    def suggest_trade_ladder(
        self,
        mode: str = "physical",
        max_steps: int = 4,
    ) -> list[TradePattern]:
        """
        Phase 2B: Multi-Step Trade Ladder (`STEP 1` -> `STEP 2` -> `STEP 3` -> `STEP 4`)
        Simulates climbing from your current mid/duplicate fruits up to top-tier powerhouses
        (each step spends your virtual stock + receives the previous step's stronger fruit!).
        Every step strictly passes the 40%/100% Beli rule and prefers 1-storage-friendly combos.
        Live special-item exceptions are decided by `_beli_limit_for_items`.
        """
        cache_key = (self.inventory.updated_at, mode, max_steps)
        if self._ladder_cache_key == cache_key:
            return list(self._ladder_cache_val)

        virtual_stock = Counter(self.inventory.snapshot_stock())
        if not virtual_stock:
            self._ladder_cache_key = cache_key
            self._ladder_cache_val = []
            return []

        # Ascending ladder milestones (real Blox Fruits value tiers: 30M -> 60M -> 90M -> 330M -> 480M -> 2.4B+)
        all_targets = sorted(
            [
                it
                for it in self.catalog.all_items()
                if it.category == "Fruits"
                and it.value_for_mode(mode) >= 30_000_000
                and not it.is_weak()
            ],
            key=lambda it: it.value_for_mode(mode),
        )

        steps: list[TradePattern] = []
        used_targets: set[str] = set()
        last_target_val = 0

        for step_idx in range(1, max_steps + 1):
            # Build virtual pool from remaining virtual_stock
            v_pool: list[tuple[FruitItem, int, int, int]] = []
            for sl, qty in virtual_stock.items():
                if qty <= 0:
                    continue
                it = self.catalog.get_by_slug(sl)
                if it is None:
                    continue
                val = it.value_for_mode(mode)
                if val <= 0:
                    continue
                beli = _trade_beli_price(it) if mode == "physical" else 0
                v_pool.append((it, qty, val, beli))
            v_pool.sort(key=lambda t: (-t[2], t[0].name))
            if not v_pool:
                break

            chosen_step: TradePattern | None = None
            best_step_rank: tuple | None = None

            for target in all_targets:
                t_val = target.value_for_mode(mode)
                if target.slug in used_targets or t_val <= last_target_val:
                    continue
                t_beli = _trade_beli_price(target) if mode == "physical" else 0
                sub_pool = [e for e in v_pool if e[2] < t_val]
                if not sub_pool:
                    continue

                min_b = int(t_val * 0.56)
                max_b = int(t_val * 0.94)
                if sum(e[2] * min(e[1], self.max_slots) for e in sub_pool[: self.max_slots]) < min_b:
                    continue

                cands = self._enumerate_combos(
                    sub_pool,
                    max_k=self.max_slots,
                    min_target=min_b,
                    max_target=max_b,
                    min_slots=2,
                    max_results=320,
                )
                for c in cands:
                    items_c, b_val, b_beli, slots_u, ext_sc, hot_p, _, _ = c
                    lim = _beli_limit_for_items([it for it, _ in items_c] + [target], mode=mode)
                    b_pct, b_ok = compute_beli_diff_pct(b_beli, t_beli, max_diff_pct=lim)
                    if not b_ok:
                        continue
                    prof = t_val - b_val
                    if prof <= 0:
                        continue
                    pct = (prof / float(t_val)) * 100.0
                    is_distinct = 0 if all(cnt <= 1 for _, cnt in items_c) else 1
                    # For step 1-2 prefer stepping up smoothly (next reachable tier); later steps go higher!
                    rank = (
                        0 if target.is_hot() or target.demand >= 7 else 1,
                        is_distinct,
                        0 if hot_p <= 3 else 1,
                        t_val if step_idx <= 2 else -t_val,
                        -ext_sc,
                        abs(pct - 22.0),
                    )
                    if best_step_rank is None or rank < best_step_rank:
                        best_step_rank = rank
                        chosen_step = TradePattern(
                            tag=f"STEP {step_idx}",
                            items=items_c,
                            add_value=b_val,
                            resulting_your_total=b_val,
                            their_total=t_val,
                            profit=prof,
                            profit_pct=pct,
                            resulting_your_beli=b_beli,
                            their_beli=t_beli,
                            beli_diff_pct=b_pct,
                            beli_ok=True,
                            beli_limit_pct=lim,
                            direction="upgrade_plan",
                            target_item=target,
                        )

            if chosen_step is None or chosen_step.target_item is None:
                break

            steps.append(chosen_step)
            used_targets.add(chosen_step.target_item.slug)
            last_target_val = chosen_step.their_total
            # Apply step virtually: spend given items and receive target fruit for the next rung!
            for it, cnt in chosen_step.items:
                virtual_stock[it.slug] = max(0, virtual_stock[it.slug] - cnt)
            virtual_stock[chosen_step.target_item.slug] += 1

        self._ladder_cache_key = cache_key
        self._ladder_cache_val = list(steps)
        return steps

    def build_goal_roadmap(
        self,
        goal_slug: str,
        *,
        mode: str = "physical",
        strategy: str | None = None,
        max_steps: int = 8,
        max_trades_8h: int = 5,
        other_account_bags: dict[str, dict[str, int]] | None = None,
    ) -> GoalRoadmap:
        """
        Compute a concrete multi-step trade roadmap from the active bag toward `goal_slug`
        while earning positive BFV profit on intermediate steps and passing Beli limits.
        """
        strat = (strategy or self.trade_strategy or "balanced").strip().lower()
        slug_norm = str(goal_slug or "").strip().lower()
        goal_item = self.catalog.get_by_slug(slug_norm) if slug_norm else None
        stock_now = self.inventory.snapshot_stock()
        bag_total = 0
        for sl, qty in stock_now.items():
            it = self.catalog.get_by_slug(sl)
            if it is not None and qty > 0:
                bag_total += it.value_for_mode(mode) * int(qty)

        if goal_item is None:
            return GoalRoadmap(
                goal_item=None,
                mode=mode,
                strategy=strat,
                reached=False,
                already_owned_qty=0,
                bag_total_bfv=bag_total,
                goal_bfv=0,
                gap_bfv=0,
                summary_text="Select a Target Fruit / Gamepass to generate your trade roadmap.",
            )

        goal_val = goal_item.value_for_mode(mode)
        already_qty = int(stock_now.get(goal_item.slug, 0) or 0)
        if not stock_now:
            return GoalRoadmap(
                goal_item=goal_item,
                mode=mode,
                strategy=strat,
                reached=False,
                already_owned_qty=already_qty,
                bag_total_bfv=0,
                goal_bfv=goal_val,
                gap_bfv=goal_val,
                summary_text=f"Bag is empty — open Treasure tab in Roblox to scan your fruits toward {goal_item.name}.",
            )

        min_win_req = max(float(self.min_win_pct), 10.0) if strat == "guaranteed_win" else max(0.0, float(self.min_win_pct))
        virtual_stock = Counter({k: int(v) for k, v in stock_now.items() if int(v) > 0})
        steps: list[TradePattern] = []
        used_targets: set[str] = set()
        reached = False

        # Candidate intermediate fruits (sorted ascending by value)
        inter_targets = sorted(
            [
                it
                for it in self.catalog.all_items()
                if it.slug != goal_item.slug
                and it.category == "Fruits"
                and it.value_for_mode(mode) > 0
                and not it.is_weak()
            ],
            key=lambda it: it.value_for_mode(mode),
        )

        def _build_vpool(vs: Counter) -> list[tuple[FruitItem, int, int, int]]:
            pool: list[tuple[FruitItem, int, int, int]] = []
            for sl, qty in vs.items():
                if qty <= 0:
                    continue
                it = self.catalog.get_by_slug(sl)
                if it is None:
                    continue
                val = it.value_for_mode(mode)
                if val <= 0:
                    continue
                beli = _trade_beli_price(it) if mode == "physical" else 0
                pool.append((it, int(qty), val, beli))
            pool.sort(key=lambda t: (-t[2], t[0].name))
            return pool

        def _best_combo_for_target(
            v_pool: list[tuple[FruitItem, int, int, int]],
            target: FruitItem,
            *,
            is_final_goal: bool,
            step_idx: int,
        ) -> tuple[tuple, TradePattern] | None:
            t_val = target.value_for_mode(mode)
            if t_val <= 0:
                return None
            t_beli = _trade_beli_price(target) if mode == "physical" else 0
            sub_pool = [e for e in v_pool if e[0].slug != target.slug and (e[2] < t_val or is_final_goal)]
            if not sub_pool:
                return None

            min_b = int(t_val * 0.50)
            max_b = int(t_val * (0.94 if strat == "guaranteed_win" else (1.03 if is_final_goal else 0.96)))
            if sum(e[2] * min(e[1], self.max_slots) for e in sub_pool[: self.max_slots]) < min_b:
                return None

            cands = self._enumerate_combos(
                sub_pool,
                max_k=self.max_slots,
                min_target=min_b,
                max_target=max_b,
                min_slots=1 if is_final_goal else 2,
                max_results=280,
            )
            best_pair: tuple[tuple, TradePattern] | None = None
            for c in cands:
                items_c, b_val, b_beli, slots_u, ext_sc, hot_p, _, _ = c
                lim = _beli_limit_for_items([it for it, _ in items_c] + [target], mode=mode)
                b_pct, b_ok = compute_beli_diff_pct(b_beli, t_beli, max_diff_pct=lim)
                if not b_ok:
                    continue
                prof = t_val - b_val
                pct = (prof / float(t_val)) * 100.0 if t_val > 0 else 0.0
                if not is_final_goal:
                    if prof <= 0 or pct < min_win_req:
                        continue
                else:
                    if strat == "guaranteed_win" and prof <= 0:
                        continue
                is_distinct = 0 if all(cnt <= 1 for _, cnt in items_c) else 1
                dist_to_goal = abs(goal_val - t_val)
                rank = (
                    0 if is_final_goal else (0 if (target.is_hot() or target.demand >= 7) else 1),
                    is_distinct,
                    0 if hot_p <= 3 else 1,
                    dist_to_goal if not is_final_goal else 0,
                    -prof,
                    slots_u,
                )
                if best_pair is None or rank < best_pair[0]:
                    pat = TradePattern(
                        tag="GOAL 🎯" if is_final_goal else f"STEP {step_idx}",
                        items=items_c,
                        add_value=b_val,
                        resulting_your_total=b_val,
                        their_total=t_val,
                        profit=prof,
                        profit_pct=pct,
                        resulting_your_beli=b_beli,
                        their_beli=t_beli,
                        beli_diff_pct=b_pct,
                        beli_ok=True,
                        beli_limit_pct=lim,
                        direction="upgrade_plan",
                        target_item=target,
                    )
                    best_pair = (rank, pat)
            return best_pair

        for step_idx in range(1, max_steps + 1):
            v_pool = _build_vpool(virtual_stock)
            if not v_pool:
                break

            # 1) Check if Goal is directly reachable right now!
            direct = _best_combo_for_target(v_pool, goal_item, is_final_goal=True, step_idx=step_idx)
            if direct is not None:
                steps.append(direct[1])
                reached = True
                break

            # 2) Otherwise pick the best intermediate profitable upgrade toward Goal
            best_inter: tuple[tuple, TradePattern] | None = None
            for cand_t in inter_targets:
                if cand_t.slug in used_targets:
                    continue
                if cand_t.value_for_mode(mode) > goal_val * 1.15:
                    continue
                res = _best_combo_for_target(v_pool, cand_t, is_final_goal=False, step_idx=step_idx)
                if res is not None and (best_inter is None or res[0] < best_inter[0]):
                    best_inter = res

            if best_inter is None:
                break

            chosen = best_inter[1]
            steps.append(chosen)
            if chosen.target_item is not None:
                used_targets.add(chosen.target_item.slug)
                for it, cnt in chosen.items:
                    virtual_stock[it.slug] = max(0, virtual_stock[it.slug] - cnt)
                virtual_stock[chosen.target_item.slug] += 1

        tot_prof = sum(max(0, s.profit) for s in steps)
        quota = max(1, int(max_trades_8h))
        sessions = max(1, (len(steps) + quota - 1) // quota) if steps else 1
        daily_prof = (tot_prof // sessions) if steps else 0
        gap = max(0, goal_val - bag_total)

        # Optional Cross-Account Check (Read-Only): see if transferring 1 item from another saved account
        # (costing 1 trade from the 5/8h quota + Beli 40%/90% check) reaches Goal in strictly fewer steps!
        if other_account_bags and not (reached and len(steps) <= 1):
            base_len = len(steps) if reached else (max_steps + 99)
            best_xfer: tuple[int, str, FruitItem, GoalRoadmap] | None = None
            for acc_lbl, other_bag in other_account_bags.items():
                if not other_bag:
                    continue
                for o_slug, o_qty in other_bag.items():
                    if int(o_qty or 0) <= 0:
                        continue
                    o_item = self.catalog.get_by_slug(o_slug)
                    if o_item is None or o_item.value_for_mode(mode) <= 0:
                        continue
                    # Skip items we already have plenty of unless it's the goal itself
                    if o_slug != goal_item.slug and virtual_stock.get(o_slug, 0) >= 2:
                        continue
                    # Verify Beli 40%/90% transfer feasibility using a cheap filler from our bag (or 1-for-1)
                    o_beli = _trade_beli_price(o_item) if mode == "physical" else 0
                    filler_ok = o_beli == 0
                    if not filler_ok:
                        for f_sl, f_q in stock_now.items():
                            if int(f_q or 0) <= 0:
                                continue
                            f_it = self.catalog.get_by_slug(f_sl)
                            if f_it is None:
                                continue
                            f_beli = _trade_beli_price(f_it)
                            lim = _beli_limit_for_items([f_it, o_item], mode=mode)
                            _, b_ok = compute_beli_diff_pct(f_beli, o_beli, max_diff_pct=lim)
                            if b_ok:
                                filler_ok = True
                                break
                    if not filler_ok:
                        continue

                    if o_slug == goal_item.slug:
                        # 1 transfer trade brings Goal directly!
                        cand_total_steps = 1
                        if cand_total_steps < base_len:
                            xfer_step = TradePattern(
                                tag=f"XFER ({acc_lbl})",
                                items=[],
                                add_value=0,
                                resulting_your_total=0,
                                their_total=goal_val,
                                profit=goal_val,
                                profit_pct=100.0,
                                resulting_your_beli=0,
                                their_beli=o_beli,
                                beli_diff_pct=0.0,
                                beli_ok=True,
                                beli_limit_pct=_beli_limit_for_items([o_item], mode=mode),
                                direction="upgrade_plan",
                                target_item=o_item,
                            )
                            rm_x = GoalRoadmap(
                                goal_item=goal_item,
                                mode=mode,
                                strategy=strat,
                                reached=True,
                                already_owned_qty=already_qty,
                                bag_total_bfv=bag_total,
                                goal_bfv=goal_val,
                                gap_bfv=gap,
                                steps=[xfer_step],
                                total_profit_bfv=goal_val,
                                estimated_sessions_8h=1,
                                daily_profit_bfv=goal_val,
                                summary_text=(
                                    f"⇄ Transfer {o_item.name} from {acc_lbl} (costs 1/{quota} 8h trade, Beli ✓) "
                                    f"→ reaches Goal in 1 trade!"
                                ),
                            )
                            best_xfer = (cand_total_steps, acc_lbl, o_item, rm_x)
                            break
                    else:
                        # Simulate active bag + 1 transferred item from other account
                        aug_stock = dict(stock_now)
                        aug_stock[o_slug] = int(aug_stock.get(o_slug, 0) or 0) + 1
                        old_stock = self.inventory.snapshot_stock()
                        try:
                            with self.inventory._lock:
                                self.inventory._stock = aug_stock
                            sub_rm = self.build_goal_roadmap(
                                goal_slug,
                                mode=mode,
                                strategy=strat,
                                max_steps=max(1, max_steps - 1),
                                max_trades_8h=max_trades_8h,
                                other_account_bags=None,
                            )
                        finally:
                            with self.inventory._lock:
                                self.inventory._stock = old_stock
                        if sub_rm.reached and (1 + len(sub_rm.steps)) < base_len:
                            cand_total_steps = 1 + len(sub_rm.steps)
                            if best_xfer is None or cand_total_steps < best_xfer[0]:
                                xfer_step = TradePattern(
                                    tag=f"XFER ({acc_lbl})",
                                    items=[],
                                    add_value=0,
                                    resulting_your_total=0,
                                    their_total=o_item.value_for_mode(mode),
                                    profit=0,
                                    profit_pct=0.0,
                                    resulting_your_beli=0,
                                    their_beli=o_beli,
                                    beli_diff_pct=0.0,
                                    beli_ok=True,
                                    beli_limit_pct=_beli_limit_for_items([o_item], mode=mode),
                                    direction="upgrade_plan",
                                    target_item=o_item,
                                )
                                all_x_steps = [xfer_step] + sub_rm.steps
                                x_sessions = max(1, (len(all_x_steps) + quota - 1) // quota)
                                x_prof = sum(max(0, s.profit) for s in all_x_steps)
                                rm_x = GoalRoadmap(
                                    goal_item=goal_item,
                                    mode=mode,
                                    strategy=strat,
                                    reached=True,
                                    already_owned_qty=already_qty,
                                    bag_total_bfv=bag_total,
                                    goal_bfv=goal_val,
                                    gap_bfv=gap,
                                    steps=all_x_steps,
                                    total_profit_bfv=x_prof,
                                    estimated_sessions_8h=x_sessions,
                                    daily_profit_bfv=(x_prof // x_sessions),
                                    summary_text=(
                                        f"⇄ Transfer {o_item.name} from {acc_lbl} (costs 1/{quota} 8h trade) "
                                        f"+ {len(sub_rm.steps)} trade(s) → {goal_item.name} in {len(all_x_steps)} total!"
                                    ),
                                )
                                best_xfer = (cand_total_steps, acc_lbl, o_item, rm_x)
                if best_xfer is not None and best_xfer[0] == 1:
                    break
            if best_xfer is not None:
                return best_xfer[3]

        if reached:
            summary = (
                f"🎯 Goal {goal_item.name} ({format_value(goal_val)}) reachable in {len(steps)} trade(s) "
                f"(~{sessions}× 8h session) • Total Profit +{format_value(tot_prof)}"
            )
        elif steps:
            summary = (
                f"📈 {len(steps)} profitable step(s) planned toward {goal_item.name} (+{format_value(tot_prof)} BFV); "
                f"keep flipping daily to bridge remaining gap"
            )
        else:
            summary = (
                f"💡 Bag ({format_value(bag_total)}) needs more tradable mid/high fruits for a 40%-Beli path to "
                f"{goal_item.name} ({format_value(goal_val)})."
            )

        return GoalRoadmap(
            goal_item=goal_item,
            mode=mode,
            strategy=strat,
            reached=reached,
            already_owned_qty=already_qty,
            bag_total_bfv=bag_total,
            goal_bfv=goal_val,
            gap_bfv=gap,
            steps=steps,
            total_profit_bfv=tot_prof,
            estimated_sessions_8h=sessions,
            daily_profit_bfv=daily_prof,
            summary_text=summary,
        )

    def build_upgrade_planner_advice(self, mode: str = "physical") -> TradeAdvice:
        """Standalone Multi-Step Trade Ladder & Upgrade Planner card (F2 hotkey)."""
        inv_count = self.inventory.count_distinct()
        plans = self.suggest_trade_ladder(mode=mode, max_steps=self.max_patterns)
        if not plans:
            plans = self.suggest_upgrade_targets(mode=mode, max_targets=self.max_patterns)
        if plans:
            top_goal = plans[-1].target_item.name if plans[-1].target_item else "Top Tier"
            headline = f"TRADE LADDER ({inv_count} fruits) — Climb Step-by-Step → {top_goal}:"
        elif inv_count == 0:
            headline = "TRADE LADDER — Open Treasure tab first so I learn your fruits!"
        else:
            headline = f"TRADE LADDER — No 40%-Beli upgrade steps found ({inv_count} fruits)"
        return TradeAdvice(
            your_total=0,
            their_total=0,
            your_beli=0,
            their_beli=0,
            beli_diff_pct=0.0,
            beli_ok=True,
            your_slots_used=0,
            their_slots_used=0,
            slots_left=self.max_slots,
            inventory_count=inv_count,
            status_headline=headline,
            trap_warnings=[],
            patterns=plans,
        )

    def _find_best_win_candidates(
        self,
        pool: list[tuple[FruitItem, int, int, int]],
        max_k: int,
        base_your_total: int,
        base_your_beli: int,
        their_total: int,
        their_beli: int,
        base_has_special: bool,
        realistic_only: bool = False,
    ) -> list[_Cand]:
        """Multi-stage candidate search (with `realistic_only=True` requiring >=65% value for Target Sniping)."""
        if max_k <= 0 or not pool or their_total <= base_your_total:
            return []

        def is_beli_ok(c: _Cand) -> bool:
            lim = 100.0 if (base_has_special or c[6]) else 40.0
            return compute_beli_diff_pct(base_your_beli + c[2], their_beli, max_diff_pct=lim)[1]

        def _beli_guided_rescue(min_add_v: int, max_add_v: int) -> list[_Cand]:
            """
            Dedicated Beli-Window Search when high-BFV fruits violate Roblox's 40% Beli rule:
              - Low-Beli targets (e.g. Buddha $1.2M -> max your_beli $2.0M): filters out >$2.0M Beli fruits!
              - High-Beli targets (e.g. Control $9.0M -> min your_beli $5.4M): prioritizes high-Beli bridge fruits!
            """
            if max_add_v < min_add_v or max_add_v <= 0:
                return []
            if their_beli <= 0 or base_has_special:
                return []
            max_tot_beli = int(their_beli / 0.60)
            min_tot_beli = int(math.ceil(their_beli * 0.60))
            out_g: list[_Cand] = []
            # If base_your_beli ALREADY exceeds max_tot_beli (e.g. Shadow $2.9M vs Buddha $1.2M),
            # ONLY adding a Special item (which raises cap to 100%) can pass add_yours; else Full-Swap handles it!
            if base_your_beli > max_tot_beli:
                spec_pool = [e for e in pool if _is_special_item(e[0])]
                if spec_pool:
                    out_g.extend(self._enumerate_combos(spec_pool, max_k, min_add_v, max_add_v, max_results=120))
                return [c for c in out_g if is_beli_ok(c)]

            rem_beli_room = max_tot_beli - base_your_beli
            need_beli_add = max(0, min_tot_beli - base_your_beli)
            low_beli_pool = [e for e in pool if _is_special_item(e[0]) or e[3] <= rem_beli_room]
            if low_beli_pool:
                out_g.extend(self._enumerate_combos(low_beli_pool, max_k, min_add_v, max_add_v, max_results=500))
            if need_beli_add > 0:
                hi_beli_pool = sorted(pool, key=lambda e: (-e[3], -e[2]))
                out_g.extend(self._enumerate_combos(hi_beli_pool, max_k, min_add_v, max_add_v, max_results=500))
            return [c for c in out_g if is_beli_ok(c)]

        # Stage 1: Tight realistic WIN window (e.g. 68%..96% of their_total)
        min_tot = max(base_your_total + 1, int(their_total * (1.0 - self.max_win_pct / 100.0)))
        max_tot = max(min_tot, int(their_total * (1.0 - self.min_win_pct / 100.0)))
        add_lo = max(1, min_tot - base_your_total)
        add_hi = max(1, max_tot - base_your_total)
        cands = self._enumerate_combos(pool, max_k, add_lo, add_hi, max_results=600)
        mid_pool = [e for e in pool if e[2] <= int(their_total * 0.65)]
        if mid_pool and max_k >= 2:
            cands.extend(
                self._enumerate_combos(mid_pool, max_k, add_lo, add_hi, min_slots=2, max_results=450)
            )
        valid_s1 = [c for c in cands if is_beli_ok(c)]
        if len(valid_s1) < 2:
            valid_s1.extend(_beli_guided_rescue(add_lo, add_hi))
        if len(valid_s1) >= 2:
            return valid_s1

        # Stage 2: Realistic wider WIN window (65%..99% when realistic_only else 50%..99%)
        floor_r = 0.65 if realistic_only else 0.50
        wide_min = max(1, int(their_total * floor_r) - base_your_total)
        wide_max = max(wide_min, int(their_total * 0.99) - base_your_total)
        if wide_min > wide_max:
            return valid_s1
        cands2 = self._enumerate_combos(pool, max_k, wide_min, wide_max, max_results=600)
        if mid_pool and max_k >= 2:
            cands2.extend(
                self._enumerate_combos(mid_pool, max_k, wide_min, wide_max, min_slots=2, max_results=450)
            )
        valid_s2 = [c for c in cands2 if is_beli_ok(c)]
        if len(valid_s2) < 2:
            valid_s2.extend(_beli_guided_rescue(wide_min, wide_max))
        if realistic_only:
            return valid_s2 or valid_s1
        if len(valid_s2) >= 2:
            return valid_s2

        # Stage 3: Stronger-Offer / Beli-Constrained Rescue (15%..99%)
        deep_min = max(1, int(their_total * 0.15) - base_your_total)
        deep_max = max(deep_min, their_total - base_your_total - 1)
        valid_s3: list[_Cand] = []
        if deep_max >= 1:
            cands3 = self._enumerate_combos(pool, max_k, deep_min, deep_max, max_results=500)
            valid_s3 = [c for c in cands3 if is_beli_ok(c)]
            if len(valid_s3) < 2:
                valid_s3.extend(_beli_guided_rescue(deep_min, deep_max))
            if valid_s3:
                return valid_s3

        # Stage 4: Absolute strongest Beli-valid 1-4 fruit bundle under their_total (even if < 15%)
        best_max = max(1, their_total - base_your_total - 1)
        cands4 = self._enumerate_combos(pool, max_k, 1, best_max, max_results=450)
        valid_s4 = [c for c in cands4 if is_beli_ok(c)]
        if len(valid_s4) < 2:
            valid_s4.extend(_beli_guided_rescue(1, best_max))
        if valid_s4:
            valid_s4.sort(key=lambda c: (-c[1], c[5], -c[4]))
            return valid_s4[:60]
        return valid_s2 or valid_s1

    def _suggest_opening_offers(
        self,
        your_offer: list[DetectedFruit],
        mode: str,
        max_offers: int = 4,
        blocked_slugs: set[str] | None = None,
        receiver_capacity: int | None = None,
        max_allowed_per_slug: dict[str, int] | None = None,
    ) -> list[TradePattern]:
        """
        For Chat-OFF mode when the other player hasn't placed anything yet:
        Suggest smart OPENING OFFERS built 100% from YOUR OWN inventory (no chat/asking needed!),
        so you can put fruits up first using the Trade Search bar and see what they offer back.
        """
        your_total = sum(d.total_value(mode) for d in your_offer)
        your_beli = (
            sum(_trade_beli_price(d.item) * max(1, d.quantity) for d in your_offer)
            if mode == "physical"
            else 0
        )
        your_slots = sum(max(1, d.quantity) for d in your_offer)
        slots_left = max(0, self.max_slots - your_slots)
        if slots_left <= 0:
            return []

        pool = self._remaining_pool(
            your_offer,
            mode,
            ignore_offer=False,
            blocked_slugs=blocked_slugs,
            receiver_capacity=receiver_capacity,
            max_allowed_per_slug=max_allowed_per_slug,
        )
        if not pool:
            return []

        # Prefer meaningful tradable fruits (>= 2M) when available so openers aren't junk commons
        good_pool = [e for e in pool if e[2] >= 2_000_000] or pool

        def build_bundle(
            tag: str,
            ordered: list[tuple[FruitItem, int, int, int]],
            max_take: int,
            distinct_only: bool = True,
        ) -> TradePattern | None:
            k = min(slots_left, max_take)
            if k <= 0 or not ordered:
                return None
            chosen: list[tuple[FruitItem, int]] = []
            used_slots = 0
            add_val = 0
            add_beli = 0
            has_spec = False
            for it, avail, val, beli in ordered:
                if used_slots >= k:
                    break
                # Default to 1-of-each distinct fruit so every Ctrl+V paste advances to a DIFFERENT fruit
                # and works on 1-storage F2P players without repeating the same fruit twice!
                per_item_cap = 1 if distinct_only else min(2, k - used_slots)
                cap_this = min(avail, k - used_slots, per_item_cap)
                if cap_this <= 0:
                    continue
                chosen.append((it, cap_this))
                used_slots += cap_this
                add_val += val * cap_this
                add_beli += beli * cap_this
                if _is_special_item(it):
                    has_spec = True
            if not chosen:
                return None
            return TradePattern(
                tag=tag,
                items=chosen,
                add_value=add_val,
                resulting_your_total=your_total + add_val,
                their_total=0,
                profit=0,
                profit_pct=0.0,
                resulting_your_beli=your_beli + add_beli,
                their_beli=0,
                beli_diff_pct=0.0,
                beli_ok=True,
                beli_limit_pct=_beli_limit_for_items([it for it, _ in chosen], mode=mode),
                direction="add_yours",
            )

        picked: list[TradePattern] = []
        used_sigs: set[tuple] = set()

        def try_add(pat: TradePattern | None) -> None:
            if pat is None or len(picked) >= max_offers:
                return
            sig = tuple(sorted((it.slug, cnt) for it, cnt in pat.items))
            if sig not in used_sigs:
                used_sigs.add(sig)
                picked.append(pat)

        # #1 HIGH OFFER FIRST (highest-value distinct fruits weighted by learned Opener Magnetism & low No-Space!)
        ai = self.behavior_ai
        high_ord = sorted(
            [e for e in good_pool if e[0].category == "Fruits"] or good_pool,
            key=lambda e: (-(e[2] * (ai.opener_magnetism_bonus(e[0]) if ai is not None else 1.0)), -e[1]),
        )
        try_add(build_bundle("HIGH OFFER", high_ord, min(4, slots_left), distinct_only=True))

        # #2 SAFE START (1-2 solid distinct fruits so you keep slots free to react!)
        mid_items = [e for e in good_pool if 10_000_000 <= e[2] <= 120_000_000] or good_pool
        safe_ord = sorted(mid_items, key=lambda e: (0 if not e[0].is_hot() else 1, -min(e[1], 3), -e[2]))
        try_add(build_bundle("SAFE START", safe_ord, min(2, slots_left), distinct_only=True))

        # #3 MID BUNDLE (3-4 distinct mid/duplicate fruits to attract strong Mythicals!)
        mid_bundle_ord = sorted(
            [e for e in good_pool if e[2] <= 80_000_000] or good_pool,
            key=lambda e: (0 if e[1] >= 2 else 1, 0 if not e[0].is_hot() else 1, -e[2]),
        )
        try_add(build_bundle("MID BUNDLE", mid_bundle_ord, min(4, slots_left), distinct_only=True))

        # #4 USE EXTRAS (1 each of your highest-count extra fruits!)
        dup_pool = [e for e in good_pool if e[1] >= 2]
        if dup_pool:
            dup_ord = sorted(dup_pool, key=lambda e: (-e[1], -e[2]))
            try_add(build_bundle("USE EXTRAS", dup_ord, min(4, slots_left), distinct_only=True))

        return picked

    def _snipe_affordable_targets(
        self,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        mode: str,
        blocked: set[str],
        receiver_capacity: int | None,
        slug_caps: dict[str, int],
    ) -> tuple[list[TradePattern], str]:
        """
        When the opponent dumps multiple high-value fruits whose COMBINED total exceeds our 4-slot bag,
        automatically pick the BEST individual fruit(s) ON THEIR SIDE that we CAN afford at a WIN,
        making it our explicit `TARGET` so Ctrl+V offers cleanly for that item!
        """
        total_their = sum(d.total_value(mode) for d in their_offer)
        your_total = sum(d.total_value(mode) for d in your_offer)
        your_beli = (
            sum(_trade_beli_price(d.item) * max(1, d.quantity) for d in your_offer)
            if mode == "physical"
            else 0
        )
        your_slots = sum(max(1, d.quantity) for d in your_offer)
        slots_left = max(0, self.max_slots - your_slots)
        your_top_unit = max((d.item.value_for_mode(mode) for d in your_offer), default=0)
        your_has_spec = any(_is_special_item(d.item) for d in your_offer)

        # Distinct individual items on their side strictly smaller than the full unreachable table
        seen_t: set[str] = set()
        target_items: list[FruitItem] = []
        for d in their_offer:
            it = d.item
            v = it.value_for_mode(mode)
            if v <= 0 or v >= total_their or it.slug in seen_t:
                continue
            seen_t.add(it.slug)
            target_items.append(it)

        if not target_items:
            return [], ""

        # Rank clean high-value, high-demand items on their side FIRST (push trap/weak items last)
        target_items.sort(key=lambda it: (1 if it.is_weak() else 0, -it.value_for_mode(mode), -it.demand))

        their_slugs = {d.item.slug for d in their_offer if d.item.slug}
        add_pool = (
            self._remaining_pool(
                your_offer,
                mode,
                ignore_offer=False,
                blocked_slugs=blocked,
                receiver_capacity=receiver_capacity,
                max_allowed_per_slug=slug_caps,
                exclude_slugs=their_slugs,
            )
            if slots_left > 0
            else []
        )
        full_pool = self._remaining_pool(
            your_offer,
            mode,
            ignore_offer=True,
            blocked_slugs=blocked,
            receiver_capacity=receiver_capacity,
            max_allowed_per_slug=slug_caps,
            exclude_slugs=their_slugs,
        )

        sniped: list[TradePattern] = []
        best_reachable_item: FruitItem | None = None
        already_set_win: tuple[FruitItem, int] | None = None

        for t_item in target_items:
            t_val = t_item.value_for_mode(mode)
            t_beli = _trade_beli_price(t_item) if mode == "physical" else 0
            t_spec = _is_special_item(t_item)
            target_det_list = [
                DetectedFruit(item=t_item, bbox=(0, 0, 0, 0), confidence=1.0, method="target")
            ]

            # Check if user's ALREADY placed offer sits right in the sweet-spot WIN zone (82%..98%) for this target!
            if your_total > 0 and int(t_val * 0.82) <= your_total < t_val:
                lim_now = _beli_limit_for_items([d.item for d in your_offer] + [t_item], mode=mode)
                _, ok_now = compute_beli_diff_pct(your_beli, t_beli, max_diff_pct=lim_now)
                if ok_now and already_set_win is None and best_reachable_item is None:
                    already_set_win = (t_item, t_val - your_total)

            local_pats: list[TradePattern] = []
            if slots_left > 0 and your_total < t_val and add_pool:
                cands = self._find_best_win_candidates(
                    pool=add_pool,
                    max_k=slots_left,
                    base_your_total=your_total,
                    base_your_beli=your_beli,
                    their_total=t_val,
                    their_beli=t_beli,
                    base_has_special=(your_has_spec or t_spec),
                    realistic_only=True,
                )
                pats = self._select_diverse_patterns(
                    cands,
                    your_total,
                    t_val,
                    your_beli,
                    t_beli,
                    base_has_special=(your_has_spec or t_spec),
                    their_top_unit=t_val,
                    their_top_slug=t_item.slug,
                    your_existing_top_unit=your_top_unit,
                    direction="add_yours",
                    limit_patterns=2,
                    their_offer=target_det_list,
                    their_slots=1,
                    mode=mode,
                )
                local_pats.extend([p for p in pats if p.beli_ok])

            if not local_pats and your_offer and full_pool:
                swap_cands = self._find_best_win_candidates(
                    pool=full_pool,
                    max_k=self.max_slots,
                    base_your_total=0,
                    base_your_beli=0,
                    their_total=t_val,
                    their_beli=t_beli,
                    base_has_special=t_spec,
                    realistic_only=True,
                )
                spats = self._select_diverse_patterns(
                    swap_cands,
                    0,
                    t_val,
                    0,
                    t_beli,
                    base_has_special=t_spec,
                    their_top_unit=t_val,
                    their_top_slug=t_item.slug,
                    your_existing_top_unit=0,
                    direction="swap_yours",
                    limit_patterns=2,
                    their_offer=target_det_list,
                    their_slots=1,
                    mode=mode,
                )
                local_pats.extend([p for p in spats if p.beli_ok])

            if local_pats:
                if best_reachable_item is None:
                    best_reachable_item = t_item
                for lp in local_pats:
                    lp.tag = "TARGET"
                    lp.target_item = t_item
                    sniped.append(lp)
                    if len(sniped) >= self.max_patterns:
                        break
            if len(sniped) >= self.max_patterns:
                break

        if already_set_win is not None:
            t_it, prof_now = already_set_win
            return (
                sniped[:2],
                f"🎯 OFFER SET FOR THEIR {t_it.name} (+{format_value(prof_now)} WIN) — Wait for them to drop others!",
            )

        if sniped and best_reachable_item is not None:
            t_v = best_reachable_item.value_for_mode(mode)
            return (
                sniped,
                f"🎯 TARGET THEIR {best_reachable_item.name} ({format_value(t_v)}) — Full {format_value(total_their)} > Bag:",
            )
        return [], ""

    def _compute_target_reachability(
        self,
        top_item: FruitItem,
        mode: str,
        your_offer: list[DetectedFruit],
        patterns: list[TradePattern],
        blocked_slugs: set[str] | None = None,
        receiver_capacity: int | None = None,
        max_allowed_per_slug: dict[str, int] | None = None,
        exclude_slugs: set[str] | None = None,
    ) -> str:
        """Return a concise 1-line Target Reachability Check for `top_item` against the active bag."""
        t_val = top_item.value_for_mode(mode)
        if t_val <= 0:
            return ""
        t_beli = _trade_beli_price(top_item) if mode == "physical" else 0
        t_spec = _is_special_item(top_item)

        excl = {top_item.slug} | set(exclude_slugs or ())
        pool = self._remaining_pool(
            your_offer,
            mode,
            ignore_offer=True,
            blocked_slugs=set(blocked_slugs or ()),
            receiver_capacity=receiver_capacity,
            max_allowed_per_slug=dict(max_allowed_per_slug or {}),
            exclude_slugs=excl,
        )
        # Flatten top `max_slots` units by value
        units: list[tuple[int, int, bool]] = []
        for it, cnt, uv, ub in pool:
            us = _is_special_item(it)
            for _ in range(min(cnt, self.max_slots)):
                units.append((uv, ub, us))
        units.sort(key=lambda u: (-u[0], -u[1]))
        top_units = units[: self.max_slots]
        bag_top_val = sum(u[0] for u in top_units)
        bag_top_beli = sum(u[1] for u in top_units)
        bag_has_spec = any(u[2] for u in top_units)

        # Check if any realistic Beli-valid pattern already reaches `top_item` (>= 62% of target value)
        for p in patterns:
            if not p.beli_ok:
                continue
            if (p.target_item is None or p.target_item.slug == top_item.slug) and p.resulting_your_total >= int(t_val * 0.62):
                return (
                    f"🎯 Reachable: {top_item.name} ({format_value(t_val)}) • "
                    f"Bag top-{self.max_slots}: {format_value(bag_top_val)} (WIN + Beli OK)"
                )

        # Not reachable — diagnose exact reason (Value gap vs 40% Beli limit)
        snipe_alt = ""
        for p in patterns:
            if p.beli_ok and p.target_item is not None and p.target_item.slug != top_item.slug:
                snipe_alt = f" • Try TARGET {p.target_item.name}"
                break

        if bag_top_val < int(t_val * 0.65):
            gap = max(0, t_val - bag_top_val)
            reason_sfx = snipe_alt or " • Only if unaware"
            return (
                f"❌ Can't reach {top_item.name} ({format_value(t_val)}) — "
                f"Bag top-{self.max_slots}: {format_value(bag_top_val)} (Need +{format_value(gap)}){reason_sfx}"
            )

        if mode == "physical" and not (bag_has_spec or t_spec):
            _, b_ok_top = compute_beli_diff_pct(bag_top_beli, t_beli, max_diff_pct=40.0)
            if not b_ok_top:
                return (
                    f"🔒 Can't reach {top_item.name} ({format_value(t_val)}) — "
                    f"Bag {format_value(bag_top_val)} OK, blocked by 40% Beli{snipe_alt}"
                )

        gap = max(0, t_val - bag_top_val)
        suffix = f" (Need +{format_value(gap)})" if gap > 0 else " (No Beli/WIN combo)"
        return (
            f"❌ Can't reach {top_item.name} ({format_value(t_val)}) — "
            f"Bag top-{self.max_slots}: {format_value(bag_top_val)}{suffix}{snipe_alt}"
        )

    def _estimate_bag_top4_bfv(
        self, mode: str, exclude_slugs: set[str] | None = None
    ) -> int:
        """Sum BFV values of top `max_slots` fruit units currently in the active bag."""
        stock = self.inventory.snapshot_stock()
        if not stock:
            return 0
        excl = set(exclude_slugs or ())
        units: list[int] = []
        for slug, qty in stock.items():
            if slug in excl:
                continue
            it = self.catalog.get_by_slug(slug)
            if it is None:
                continue
            v = it.value_for_mode(mode)
            if v <= 0:
                continue
            units.extend([v] * min(max(1, int(qty)), self.max_slots))
        units.sort(reverse=True)
        return sum(units[: self.max_slots])

    def _deduce_opponent_intent(
        self,
        their_offer: list[DetectedFruit],
        mode: str,
        bag_top4_excl: int,
        rt_behavior: RealTimeBehaviorState | None = None,
    ) -> tuple[str, str]:
        """Deduce opponent's strategic trading objective from their table composition."""
        if not their_offer:
            return "", ""
        their_total = sum(d.total_value(mode) for d in their_offer)
        their_slots = sum(max(1, int(d.quantity)) for d in their_offer)
        if their_total <= 0:
            return "", ""
        weak_val = sum(d.total_value(mode) for d in their_offer if d.item.is_weak())

        if their_slots >= 2 and weak_val * 2 >= their_total:
            return (
                "MULTI_DUMP",
                "Opponent dumping weak/low-demand bundle — require high margin",
            )
        if their_slots >= 2 and their_total >= 120_000_000:
            if bag_top4_excl < int(their_total * 0.65):
                return (
                    "BUNDLE_UPGRADE",
                    f"Opponent bundling for ~{format_value(their_total)}+ Upgrade (Bag excl. theirs: {format_value(bag_top4_excl)})",
                )
            return (
                "BUNDLE_UPGRADE",
                f"Opponent bundling {their_slots} items for a ~{format_value(their_total)}+ Upgrade",
            )
        top_t = max(their_offer, key=lambda d: d.unit_value(mode))
        if their_slots == 1 and their_total >= 100_000_000 and top_t.item.demand >= 7:
            return (
                "HIGH_TIER_SINGLE",
                "High-demand single target — expects fair/consolidation bundle",
            )
        return "", ""

    def _detect_downgrade_trap(
        self,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        mode: str,
        diff: int,
    ) -> str:
        """Detect illiquid 1->N downgrade traps where raw profit doesn't cover splitting a single high-tier item."""
        if diff <= 0 or not your_offer or not their_offer:
            return ""
        your_slots = sum(max(1, int(d.quantity)) for d in your_offer)
        their_slots = sum(max(1, int(d.quantity)) for d in their_offer)
        if your_slots <= 0 or their_slots <= your_slots:
            return ""
        top_your = max(your_offer, key=lambda d: d.unit_value(mode))
        top_their = max(their_offer, key=lambda d: d.unit_value(mode))
        your_top_u = top_your.unit_value(mode)
        their_top_u = top_their.unit_value(mode)
        if your_top_u < int(their_top_u * 1.5):
            return ""

        their_total = sum(d.total_value(mode) for d in their_offer)
        if their_total <= 0:
            return ""
        win_pct = (float(diff) / float(their_total)) * 100.0
        y_dems = [d.item.demand for d in your_offer if d.item.demand > 0]
        t_dems = [d.item.demand for d in their_offer if d.item.demand > 0]
        y_avg = sum(y_dems) / len(y_dems) if y_dems else 5.0
        t_avg = sum(t_dems) / len(t_dems) if t_dems else 5.0
        has_weak_theirs = any(d.item.is_weak() for d in their_offer)

        required_margin = 15.0 if (t_avg < y_avg - 1.0 or has_weak_theirs) else 8.0
        if win_pct < required_margin:
            return (
                f"Downgrade Trap ({your_slots}→{their_slots}): "
                f"+{win_pct:.0f}% too small for splitting {top_your.item.name} (need ≥{required_margin:.0f}%)"
            )
        return ""

    def _attach_tactical_ai(
        self,
        advice: TradeAdvice,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        mode: str,
        awareness_snap: Any = None,
        bench: CashBenchmark | None = None,
        blocked_slugs: set[str] | None = None,
        receiver_capacity: int | None = None,
        max_allowed_per_slug: dict[str, int] | None = None,
        rt_behavior: RealTimeBehaviorState | None = None,
    ) -> TradeAdvice:
        """Populate `live_ai_verdict` & `take_recommendation` on `advice` with strict safety invariants."""
        opp_sig = str(getattr(awareness_snap, "opponent_signal", "") or "")
        suspend_adv = bool(getattr(awareness_snap, "suspend_aggressive_advice", False))
        if suspend_adv:
            advice.live_ai_verdict = str(getattr(awareness_snap, "short_hud_status", "") or "⚠ Reading uncertain — recalibrating")
            advice.take_recommendation = "Wait 1-2s for a stable card & Beli read before acting."
            return advice

        rt_arch = rt_behavior.archetype if rt_behavior is not None else ""
        your_t = advice.your_total
        their_t = advice.their_total
        diff = their_t - your_t
        cash_tag = ""
        if bench is not None and bench.is_ready and diff != 0:
            cv = compute_cash_valuation(abs(diff), bench)
            cash_tag = f" ({'+' if diff > 0 else '-'}{cv.fair_egp:.1f} EGP)"

        top_their = max(their_offer, key=lambda d: d.unit_value(mode)) if their_offer else None
        top_your = max(your_offer, key=lambda d: d.unit_value(mode)) if your_offer else None
        their_slugs = {d.item.slug for d in their_offer if d.item.slug}
        bag_top4_excl = self._estimate_bag_top4_bfv(mode, exclude_slugs=their_slugs)
        intent_code, intent_msg = self._deduce_opponent_intent(
            their_offer, mode, bag_top4_excl, rt_behavior
        )
        advice.opponent_intent = intent_msg

        downgrade_trap = self._detect_downgrade_trap(your_offer, their_offer, mode, diff)
        your_slots = advice.your_slots_used
        their_slots = advice.their_slots_used
        opp_ready = bool(self.behavior_ai and self.behavior_ai.is_opponent_ready_on_win())
        win_pct = (diff / float(max(1, their_t))) * 100.0 if (their_t > 0 and diff > 0) else 0.0

        if opp_sig == "BAIT_REMOVE":
            advice.live_ai_verdict = "⛔ BAIT DETECTED — Opponent pulled high-value fruit! Re-check before Ready."
        elif rt_arch == "BAIT_PRESSURE" and diff <= 0:
            advice.live_ai_verdict = "🐍 BAIT / PRESSURE TRICK — Do NOT overpay! Pull back or cancel"
        elif rt_arch == "FLEXER" and diff > 0 and your_t < int(their_t * 0.25):
            advice.live_ai_verdict = "🎭 FLEX / SHOWCASE — Opponent showing off; don't waste time"
        elif opp_sig == "OVERPAY_TRAP" or (advice.trap_warnings and diff <= 0):
            if diff < 0:
                advice.live_ai_verdict = f"⛔ LOW-DEMAND OVERPAY -{format_value(abs(diff))}{cash_tag} — Weak liquidity on their side!"
            else:
                advice.live_ai_verdict = "⚠ LOW-DEMAND TRAP — Weak liquidity on their side; ask for better!"
        elif not your_offer and not their_offer:
            advice.live_ai_verdict = "⏳ Waiting for opponent offer (or pick an Opener [1..9])"
        elif downgrade_trap and not (opp_ready and win_pct >= 20.0):
            nm_split = top_your.item.name if top_your else "high-tier fruit"
            advice.live_ai_verdict = (
                f"⚠ DOWNGRADE TRAP ({your_slots}→{their_slots}) — "
                f"+{format_value(diff)}{cash_tag} too small for splitting {nm_split}!"
            )
        elif their_t > 0 and diff > 0 and your_t > 0 and advice.beli_ok:
            pay_ratio_pct = int(round((your_t / float(max(1, their_t))) * 100.0))
            t_slug = top_their.item.slug if top_their else ""
            if self.behavior_ai is not None:
                p_acc = self.behavior_ai.predict_offer_accept_prob(
                    [(d.item, max(1, d.quantity)) for d in your_offer],
                    diff,
                    their_t,
                    target_slug=t_slug,
                    their_offer=their_offer,
                    your_slots=your_slots,
                    their_slots=their_slots,
                )
            else:
                p_acc = 0.04 if win_pct >= 40.0 else 0.50
            liq_note = "Fast Sell" if (top_their and (top_their.item.is_hot() or top_their.item.demand >= 8)) else "WIN"
            conc_sfx = " • 📈 Conceding!" if rt_arch == "CONCEDING" else ""
            if your_t >= int(their_t * 0.65) or opp_ready:
                acc_sfx = (
                    f" • ~{int(round(p_acc * 100))}%"
                    if (self.behavior_ai is not None and not opp_ready)
                    else ""
                )
                advice.live_ai_verdict = f"✅ ACCEPT WIN +{format_value(diff)}{cash_tag} ({liq_note}{acc_sfx}){conc_sfx}"
            else:
                advice.live_ai_verdict = (
                    f"⚡ HUGE WIN IF ACCEPTED +{format_value(diff)}{cash_tag} "
                    f"({pay_ratio_pct}% of value • ~{int(round(p_acc * 100))}% accept, only if unaware){conc_sfx}"
                )
        elif their_t > 0 and diff > 0 and advice.patterns and advice.patterns[0].tag != "LOWBALL" and (
            advice.patterns[0].target_item is not None
            or advice.patterns[0].resulting_your_total >= int(their_t * 0.62)
        ):
            p0 = advice.patterns[0]
            t_nm = (p0.target_item.name if p0.target_item else (top_their.item.name if top_their else "THEM"))
            advice.live_ai_verdict = f"🎯 TAKE THEIR {t_nm} → OFFER {p0.compact_items_text()}"
        elif their_t > 0 and diff < 0:
            rm_nm = top_your.item.name if top_your else "excess fruit"
            if self.chat_enabled:
                advice.live_ai_verdict = f"⛔ OVERPAY -{format_value(abs(diff))}{cash_tag} → REMOVE {rm_nm} OR ASK ADD"
            else:
                advice.live_ai_verdict = f"⛔ OVERPAY -{format_value(abs(diff))}{cash_tag} → REMOVE {rm_nm} OR DECLINE"
        elif their_t > 0 and your_t > 0 and not advice.beli_ok:
            b_lim = _beli_limit_for_items([d.item for d in (your_offer + their_offer)], mode=mode)
            advice.live_ai_verdict = f"🔒 BELI {advice.beli_diff_pct:.0f}% > {b_lim:.0f}% — Swap 1 fruit to unlock Accept"
        elif their_t > 0 and top_their is not None:
            reach_msg = self._compute_target_reachability(
                top_their.item,
                mode,
                your_offer,
                advice.patterns,
                blocked_slugs=blocked_slugs,
                receiver_capacity=receiver_capacity,
                max_allowed_per_slug=max_allowed_per_slug,
                exclude_slugs=their_slugs,
            )
            advice.live_ai_verdict = reach_msg or advice.status_headline
        else:
            advice.live_ai_verdict = advice.status_headline

        # Explicit take_recommendation (respecting chat_enabled=False)
        if rt_behavior is not None and (
            (rt_arch == "BAIT_PRESSURE" and diff <= 0)
            or (rt_arch == "FLEXER" and diff > 0 and your_t < int(their_t * 0.25))
        ):
            advice.take_recommendation = rt_behavior.tactic_hint
        elif downgrade_trap and not (opp_ready and win_pct >= 20.0):
            advice.take_recommendation = downgrade_trap
        elif top_their is not None and their_t > 0:
            t_it = top_their.item
            if diff > 0 and your_t > 0 and advice.beli_ok:
                if your_t >= int(their_t * 0.65) or opp_ready:
                    advice.take_recommendation = (
                        f"Target: {t_it.name} ({format_value(t_it.value_for_mode(mode))}, D{t_it.demand}/10 {t_it.trend})"
                        + f" • Net +{format_value(diff)}{cash_tag}"
                    )
                else:
                    pay_ratio_pct = int(round((your_t / float(max(1, their_t))) * 100.0))
                    if rt_arch == "UNAWARE_CASUAL" and rt_behavior is not None:
                        advice.take_recommendation = (
                            f"Lowball vs {t_it.name} ({format_value(t_it.value_for_mode(mode))}) "
                            f"• 💡 Opponent looks unaware ({rt_behavior.price_awareness_pct}% calc) — worth testing!"
                        )
                    else:
                        advice.take_recommendation = (
                            f"Lowball vs {t_it.name} ({format_value(t_it.value_for_mode(mode))}) "
                            f"• Beli OK ({pay_ratio_pct}% of fair value) — likely declines unless unaware"
                        )
            elif diff < 0:
                gap_s = format_value(abs(diff))
                if self.chat_enabled:
                    advice.take_recommendation = (
                        f"Ask +{gap_s}{cash_tag} in liquid fruit (or swap {top_your.item.name if top_your else 'offer'} down)"
                    )
                else:
                    advice.take_recommendation = (
                        f"Overpaying {gap_s}{cash_tag} vs {t_it.name} — remove/swap down (Chat OFF)"
                    )
            else:
                reach_msg = self._compute_target_reachability(
                    t_it,
                    mode,
                    your_offer,
                    advice.patterns,
                    blocked_slugs=blocked_slugs,
                    receiver_capacity=receiver_capacity,
                    max_allowed_per_slug=max_allowed_per_slug,
                    exclude_slugs=their_slugs,
                )
                advice.take_recommendation = reach_msg or (
                    f"Target: {t_it.name} ({format_value(t_it.value_for_mode(mode))}, D{t_it.demand}/10 {t_it.trend})"
                )
        elif top_your is not None and their_t == 0:
            advice.take_recommendation = f"Wait for opponent to match {format_value(your_t)} (+WIN target)"
        else:
            advice.take_recommendation = ""

        # 2-Step Adaptive Negotiation Plan
        plan_str = ""
        has_reachable_pat = any(
            p.beli_ok and (p.target_item is not None or p.resulting_your_total >= int(their_t * 0.62))
            for p in advice.patterns
        )
        if rt_arch == "BAIT_PRESSURE" or opp_sig == "BAIT_REMOVE":
            plan_str = "Plan: Walk away / re-verify — opponent baiting"
        elif rt_arch == "FLEXER":
            plan_str = "Plan: Skip — flex/showcase wastes trade time"
        elif rt_arch == "CONCEDING" and diff > 0:
            plan_str = "Plan: HOLD FIRM — opponent conceding, wait 4s for Ready!"
        elif rt_arch == "CALC_STRICT" and len(advice.patterns) >= 2:
            base_y = advice.patterns[0].resulting_your_total
            p_bump = next(
                (
                    pp
                    for pp in advice.patterns[1:]
                    if pp.beli_ok and pp.resulting_your_total > base_y and pp.profit > 0
                ),
                None,
            )
            if p_bump is not None:
                plan_str = (
                    f"Plan: Hold 5s → if no Ready, bump to {p_bump.compact_items_text()} "
                    f"(~{int(round(p_bump.accept_prob * 100))}%)"
                )
        elif rt_arch == "UNAWARE_CASUAL" and diff > 0:
            plan_str = "Plan: Test low anchor first — low price awareness"
        elif intent_code == "BUNDLE_UPGRADE" and not has_reachable_pat and intent_msg:
            plan_str = f"Plan: {intent_msg}"
        elif (
            your_slots > their_slots > 0
            and diff > 0
            and top_their is not None
            and top_your is not None
            and top_their.unit_value(mode) > top_your.unit_value(mode)
        ):
            plan_str = f"Plan: ⬆ Consolidation Bonus ({your_slots}→{their_slots} slot upgrade!)"

        advice.negotiation_plan = plan_str
        if plan_str:
            if intent_code == "BUNDLE_UPGRADE" and not has_reachable_pat and intent_msg:
                if intent_msg not in advice.take_recommendation:
                    advice.take_recommendation = (
                        f"{advice.take_recommendation} • {intent_msg}"
                        if advice.take_recommendation
                        else intent_msg
                    )
            elif plan_str not in advice.take_recommendation:
                advice.take_recommendation = (
                    f"{advice.take_recommendation} • {plan_str}"
                    if advice.take_recommendation
                    else plan_str
                )
        return advice

    def advise(
        self,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        mode: str = "physical",
        blocked_slugs: set[str] | None = None,
        receiver_capacity: int | None = None,
        max_allowed_per_slug: dict[str, int] | None = None,
        server_dumping_slugs: set[str] | None = None,
        cross_account_tip: str = "",
        awareness_snap: Any = None,
        bench: CashBenchmark | None = None,
    ) -> TradeAdvice:
        adv = self._advise_core(
            your_offer=your_offer,
            their_offer=their_offer,
            mode=mode,
            blocked_slugs=blocked_slugs,
            receiver_capacity=receiver_capacity,
            max_allowed_per_slug=max_allowed_per_slug,
            server_dumping_slugs=server_dumping_slugs,
            cross_account_tip=cross_account_tip,
        )
        their_slugs = {d.item.slug for d in their_offer if d.item.slug}
        rt_beh = (
            self.behavior_ai.infer_realtime_behavior(
                max_bag_top4_bfv=self._estimate_bag_top4_bfv(mode, exclude_slugs=their_slugs)
            )
            if self.behavior_ai is not None
            else None
        )
        if rt_beh is not None and rt_beh.badge and not adv.opponent_mood:
            adv.opponent_mood = rt_beh.badge
        return self._attach_tactical_ai(
            adv,
            your_offer,
            their_offer,
            mode,
            awareness_snap=awareness_snap,
            bench=bench,
            blocked_slugs=blocked_slugs,
            receiver_capacity=receiver_capacity,
            max_allowed_per_slug=max_allowed_per_slug,
            rt_behavior=rt_beh,
        )

    def _advise_core(
        self,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        mode: str = "physical",
        blocked_slugs: set[str] | None = None,
        receiver_capacity: int | None = None,
        max_allowed_per_slug: dict[str, int] | None = None,
        server_dumping_slugs: set[str] | None = None,
        cross_account_tip: str = "",
    ) -> TradeAdvice:
        blocked = set(blocked_slugs) if blocked_slugs else set()
        slug_caps = dict(max_allowed_per_slug) if max_allowed_per_slug else {}
        for s, c in slug_caps.items():
            if c <= 0:
                blocked.add(s)
        blocked_names: list[str] = []
        for s in sorted(set(blocked) | set(slug_caps.keys())):
            it_b = self.catalog.get_by_slug(s)
            nm = it_b.name if it_b is not None else s
            if s in slug_caps and slug_caps[s] > 0:
                blocked_names.append(f"{nm} (max {slug_caps[s]})")
            else:
                blocked_names.append(nm)
        your_total = sum(d.total_value(mode) for d in your_offer)
        their_total = sum(d.total_value(mode) for d in their_offer)

        has_special = any(_is_special_item(d.item) for d in (your_offer + their_offer))
        max_beli_diff = _beli_limit_for_items([d.item for d in (your_offer + their_offer)], mode=mode)

        # Calculate Beli totals (Limited/Special skins = $0 Beli; Perms bypass Beli rule)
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
        slots_left = max(0, self.max_slots - your_slots)
        inv_count = self.inventory.count_distinct()

        # Detect TRAP / Low-Demand / Underpaid + Server Meta Radar Oversupplied + Mirror/Downgrade Traps!
        dump_set = server_dumping_slugs or set()
        their_slugs = {d.item.slug for d in their_offer if d.item.slug}
        trap_warnings: list[str] = []
        seen_traps: set[str] = set()
        for d in their_offer:
            if d.item.slug in seen_traps:
                continue
            if d.item.is_weak():
                seen_traps.add(d.item.slug)
                reason = d.item.trend or f"D{d.item.demand}/10"
                trap_warnings.append(f"{d.item.name} ({reason})")
            elif d.item.slug in dump_set:
                seen_traps.add(d.item.slug)
                trap_warnings.append(f"{d.item.name} (📉 High Server Supply)")
            elif (
                self.behavior_ai is not None
                and getattr(self.behavior_ai, "market_learner", None) is not None
                and self.behavior_ai.market_learner.is_live_oversupplied(
                    d.item.slug, is_perm=(mode == "perm")
                )
            ):
                seen_traps.add(d.item.slug)
                trap_warnings.append(f"{d.item.name} (🌐 Live Market Oversupply)")

        mirror_slugs = sorted({d.item.slug for d in your_offer if d.item.slug} & their_slugs)
        if mirror_slugs:
            m_names: list[str] = []
            for ms in mirror_slugs:
                it_m = self.catalog.get_by_slug(ms)
                m_names.append(it_m.name if it_m is not None else ms)
            trap_warnings.append(f"Mirror: {', '.join(m_names)} on both sides (cancels out!)")

        downgrade_trap_core = self._detect_downgrade_trap(your_offer, their_offer, mode, their_total - your_total)
        if downgrade_trap_core:
            trap_warnings.append(downgrade_trap_core)

        # Live Opponent Body-Language tag from BehaviorAI (active in Case 0 & live trades)
        opp_mood = ""
        if self.behavior_ai is not None:
            opp_mood, _ = self.behavior_ai.live_opponent_profile(
                max_bag_top4_bfv=self._estimate_bag_top4_bfv(mode, exclude_slugs=their_slugs)
            )

        # Case 0: Nothing on their side yet
        if their_total <= 0:
            # When Roblox chat is disabled (chat_enabled=False in config.json), NEVER tell the user
            # to ask for specific fruits — instead suggest smart OPENING OFFERS from THEIR OWN inventory
            # so they can put fruits first (via Search) and react once the other player puts their offer!
            if not self.chat_enabled:
                openers = (
                    self._suggest_opening_offers(
                        your_offer,
                        mode,
                        max_offers=self.max_patterns,
                        blocked_slugs=blocked,
                        receiver_capacity=receiver_capacity,
                        max_allowed_per_slug=slug_caps,
                    )
                    if inv_count > 0
                    else []
                )
                if openers:
                    headline = (
                        f"YOUR OPENING OFFERS (Chat OFF • Put first, see theirs):"
                        if your_total == 0
                        else f"ADD TO YOUR OFFER ({format_value(your_total)} • Chat OFF):"
                    )
                else:
                    headline = (
                        f"Waiting for their offer... (Your side: {format_value(your_total)} • Chat OFF)"
                        if your_total > 0
                        else (
                            f"Waiting for their offer... (Chat OFF • {inv_count} fruits ready)"
                            if inv_count > 0
                            else "Open Treasure tab first (F5) so I learn your fruits!"
                        )
                    )
                return TradeAdvice(
                    your_total=your_total,
                    their_total=0,
                    your_beli=your_beli,
                    their_beli=0,
                    beli_diff_pct=0.0,
                    beli_ok=True,
                    your_slots_used=your_slots,
                    their_slots_used=0,
                    slots_left=slots_left,
                    inventory_count=inv_count,
                    status_headline=headline,
                    trap_warnings=[],
                    blocked_fruits=blocked_names,
                    receiver_capacity=receiver_capacity,
                    opponent_mood=opp_mood,
                    patterns=openers,
                )

            if your_total > 0:
                ask_upgr = self._suggest_ask_upgrade_for_offer(your_offer, mode, max_targets=self.max_patterns)
                headline = (
                    f"ASK FOR STRONGER FRUIT (vs your {format_value(your_total)}):"
                    if ask_upgr
                    else f"Waiting for their offer... (Your side: {format_value(your_total)})"
                )
                return TradeAdvice(
                    your_total=your_total,
                    their_total=0,
                    your_beli=your_beli,
                    their_beli=0,
                    beli_diff_pct=0.0,
                    beli_ok=True,
                    your_slots_used=your_slots,
                    their_slots_used=0,
                    slots_left=slots_left,
                    inventory_count=inv_count,
                    status_headline=headline,
                    trap_warnings=[],
                    opponent_mood=opp_mood,
                    patterns=ask_upgr,
                )

            plans = self.suggest_upgrade_targets(mode=mode, max_targets=self.max_patterns) if inv_count > 0 else []
            return TradeAdvice(
                your_total=0,
                their_total=0,
                your_beli=0,
                their_beli=0,
                beli_diff_pct=0.0,
                beli_ok=True,
                your_slots_used=0,
                their_slots_used=0,
                slots_left=slots_left,
                inventory_count=inv_count,
                status_headline=(
                    "UPGRADE TARGETS — Trade 2-4 fruits → 1 Stronger (WIN):"
                    if plans
                    else (
                        f"Waiting for their offer...  (Saved Inventory: {inv_count} fruits)"
                        if inv_count > 0
                        else "Open Treasure tab first so I learn your fruits!"
                    )
                ),
                trap_warnings=[],
                opponent_mood=opp_mood,
                patterns=plans,
            )

        diff = their_total - your_total
        their_top_det = max(their_offer, key=lambda d: d.item.value_for_mode(mode), default=None)
        their_top_unit = their_top_det.item.value_for_mode(mode) if their_top_det is not None else 0
        their_top_slug = their_top_det.item.slug if their_top_det is not None else ""
        your_top_unit = max((d.item.value_for_mode(mode) for d in your_offer), default=0)
        their_has_special = any(_is_special_item(d.item) for d in their_offer)

        # Case 1: THEIR value > YOUR value -> Multi-Fruit Bundle WIN + Full-Swap Upgrade Rescue!
        if diff > 0:
            if inv_count == 0:
                return TradeAdvice(
                    your_total=your_total,
                    their_total=their_total,
                    your_beli=your_beli,
                    their_beli=their_beli,
                    beli_diff_pct=b_pct,
                    beli_ok=b_ok,
                    your_slots_used=your_slots,
                    their_slots_used=their_slots,
                    slots_left=slots_left,
                    inventory_count=0,
                    status_headline=(
                        f"Gap: {format_value(diff)} — Open Treasure tab briefly so I scan your fruits!"
                    ),
                    trap_warnings=trap_warnings,
                    patterns=[],
                )

            patterns: list[TradePattern] = []

            # A) Add to current slots (if slots remain)
            if slots_left > 0:
                pool = self._remaining_pool(
                    your_offer,
                    mode,
                    ignore_offer=False,
                    blocked_slugs=blocked,
                    receiver_capacity=receiver_capacity,
                    max_allowed_per_slug=slug_caps,
                    exclude_slugs=their_slugs,
                )
                cands = self._find_best_win_candidates(
                    pool=pool,
                    max_k=slots_left,
                    base_your_total=your_total,
                    base_your_beli=your_beli,
                    their_total=their_total,
                    their_beli=their_beli,
                    base_has_special=has_special,
                )
                patterns = self._select_diverse_patterns(
                    cands,
                    your_total,
                    their_total,
                    your_beli,
                    their_beli,
                    base_has_special=has_special,
                    their_top_unit=their_top_unit,
                    their_top_slug=their_top_slug,
                    your_existing_top_unit=your_top_unit,
                    direction="add_yours",
                    their_offer=their_offer,
                    their_slots=their_slots,
                    mode=mode,
                )

            # B) Full-Swap Upgrade Rescue: if you already put items on Left and either
            # slots are full (or Beli fails) or we got < 2 Beli-valid add combos, suggest
            # replacing your side with your best 2-4 fruit bundle from FULL inventory!
            valid_add_count = sum(1 for p in patterns if p.beli_ok)
            if your_offer and (slots_left == 0 or valid_add_count < 2):
                full_pool = self._remaining_pool(
                    your_offer,
                    mode,
                    ignore_offer=True,
                    blocked_slugs=blocked,
                    receiver_capacity=receiver_capacity,
                    max_allowed_per_slug=slug_caps,
                    exclude_slugs=their_slugs,
                )
                swap_cands = self._find_best_win_candidates(
                    pool=full_pool,
                    max_k=self.max_slots,
                    base_your_total=0,
                    base_your_beli=0,
                    their_total=their_total,
                    their_beli=their_beli,
                    base_has_special=their_has_special,
                )
                swap_limit = self.max_patterns if slots_left == 0 else max(1, self.max_patterns - valid_add_count)
                swap_pats = self._select_diverse_patterns(
                    swap_cands,
                    0,
                    their_total,
                    0,
                    their_beli,
                    base_has_special=their_has_special,
                    their_top_unit=their_top_unit,
                    their_top_slug=their_top_slug,
                    your_existing_top_unit=0,
                    direction="swap_yours",
                    limit_patterns=swap_limit,
                    their_offer=their_offer,
                    their_slots=their_slots,
                    mode=mode,
                )
                # STRICT: Only return Beli-valid (Accept-ready) adds & swaps — NEVER suggest locked combos!
                good_adds = [p for p in patterns if p.beli_ok]
                good_swaps = [p for p in swap_pats if p.beli_ok]
                patterns = (good_adds + good_swaps)[: self.max_patterns]

            # C) Smart Partial-Offer Target Sniping:
            #    When opponent offers MORE total value than our bag can realistically reach (<62% of their total),
            #    automatically lock onto the BEST realistically affordable fruit on THEIR side as our TARGET!
            has_realistic_full = any(
                p.beli_ok and p.resulting_your_total >= int(their_total * 0.62)
                for p in patterns
            )
            snipe_headline = ""
            if not has_realistic_full and len(their_offer) >= 1:
                snipe_pats, snipe_hdr = self._snipe_affordable_targets(
                    your_offer=your_offer,
                    their_offer=their_offer,
                    mode=mode,
                    blocked=blocked,
                    receiver_capacity=receiver_capacity,
                    slug_caps=slug_caps,
                )
                if snipe_hdr:
                    snipe_headline = snipe_hdr
                if snipe_pats:
                    patterns = snipe_pats
                elif patterns:
                    lowball_pats: list[TradePattern] = []
                    for p in patterns:
                        if p.beli_ok:
                            p.tag = "LOWBALL"
                            lowball_pats.append(p)
                    patterns = lowball_pats[:2]

            bfv_hdr = (
                f"BFV +{format_value(diff)}"
                if b_ok
                else f"⚠ {max_beli_diff:.0f}% Game Lock"
            )

            if snipe_headline:
                headline = snipe_headline
            elif slots_left <= 0 and b_ok and not any(p.direction == "swap_yours" for p in patterns):
                headline = f"BIG WIN +{format_value(diff)} BFV! All {self.max_slots} slots full"
            elif patterns and all(p.tag == "LOWBALL" for p in patterns) and your_total < int(their_total * 0.65):
                headline = f"❌ Bag < fair value ({format_value(their_total)}) — Lowball only if unaware:"
            elif patterns:
                if slots_left <= 0:
                    headline = f"FULL — Swap to WIN vs {format_value(their_total)} BFV:"
                else:
                    headline = (
                        f"WIN BUNDLES ({slots_left} slots • {bfv_hdr}) vs {format_value(their_total)} BFV:"
                    )
            elif your_total >= int(their_total * 0.70) and b_ok:
                headline = f"ALREADY A WIN (+{format_value(diff)} BFV) — Ready to Accept!"
            elif not b_ok and your_total > 0:
                headline = (
                    f"⚠ {max_beli_diff:.0f}% ACCEPT LOCK (Beli {b_pct:.0f}%) — "
                    f"Remove high-Beli fruit or ask them for Beli filler!"
                )
            else:
                headline = f"Strong offer ({format_value(their_total)} BFV) — Need matching Beli/stock ({inv_count} fruits)"

            # Phase 2A + Smart Quota Guard: Warn before burning last 1-2 of your 5 trades/8h!
            eff_worth = self._effective_min_profit_worth()
            worth_warn = ""
            if eff_worth > 0 and their_total > 0:
                best_p = max((p.profit for p in patterns if p.beli_ok), default=diff)
                if 0 < best_p < eff_worth and their_total < eff_worth * 4:
                    q_tag = " [SMART QUOTA GUARD]" if (self.smart_quota_guard and self.trades_left_8h is not None and self.trades_left_8h <= 2) else ""
                    worth_warn = (
                        f"LOW PROFIT (+{format_value(best_p)}){q_tag} — Save your 5/8h trade slot!"
                    )

            return TradeAdvice(
                your_total=your_total,
                their_total=their_total,
                your_beli=your_beli,
                their_beli=their_beli,
                beli_diff_pct=b_pct,
                beli_ok=b_ok,
                your_slots_used=your_slots,
                their_slots_used=their_slots,
                slots_left=slots_left,
                inventory_count=inv_count,
                status_headline=headline,
                trap_warnings=trap_warnings,
                blocked_fruits=blocked_names,
                receiver_capacity=receiver_capacity,
                worth_warning=worth_warn,
                opponent_mood=opp_mood,
                cross_account_tip=cross_account_tip if not has_realistic_full else "",
                patterns=self._apply_strategy_and_targets(patterns, their_offer=their_offer, mode=mode),
            )

        # Case 2: YOUR value >= THEIR value (overpaying or fair)
        overpay = abs(diff)
        if overpay <= max(their_total, 1) * 0.03:
            return TradeAdvice(
                your_total=your_total,
                their_total=their_total,
                your_beli=your_beli,
                their_beli=their_beli,
                beli_diff_pct=b_pct,
                beli_ok=b_ok,
                your_slots_used=your_slots,
                their_slots_used=their_slots,
                slots_left=slots_left,
                inventory_count=inv_count,
                status_headline=(
                    "FAIR TRADE — Equal BFV Value! ✓"
                    if b_ok
                    else f"FAIR BFV VALUE (⚠ {max_beli_diff:.0f}% Game Lock)"
                ),
                trap_warnings=trap_warnings,
                blocked_fruits=blocked_names,
                receiver_capacity=receiver_capacity,
                opponent_mood=opp_mood,
                patterns=[],
            )

        # First check if a cheaper multi-fruit SWAP from your inventory turns this LOSE into a WIN!
        rescue_patterns: list[TradePattern] = []
        swap_cap = self.max_patterns if not self.chat_enabled else 2
        if inv_count > 0:
            full_pool = self._remaining_pool(
                your_offer,
                mode,
                ignore_offer=True,
                blocked_slugs=blocked,
                receiver_capacity=receiver_capacity,
                exclude_slugs=their_slugs,
            )
            swap_cands = self._find_best_win_candidates(
                pool=full_pool,
                max_k=self.max_slots,
                base_your_total=0,
                base_your_beli=0,
                their_total=their_total,
                their_beli=their_beli,
                base_has_special=their_has_special,
            )
            swap_pats = self._select_diverse_patterns(
                swap_cands,
                0,
                their_total,
                0,
                their_beli,
                base_has_special=their_has_special,
                their_top_unit=their_top_unit,
                their_top_slug=their_top_slug,
                your_existing_top_unit=0,
                direction="swap_yours",
                limit_patterns=swap_cap,
                their_offer=their_offer,
                their_slots=their_slots,
                mode=mode,
            )
            rescue_patterns.extend([p for p in swap_pats if p.beli_ok][:swap_cap])

        # Also check if removing 1 fruit from your current side fixes the overpay (works with Chat OFF!)
        if len(your_offer) >= 2:
            seen_rem: set[str] = set()
            for idx_r, d in enumerate(your_offer):
                if d.item.slug in seen_rem:
                    continue
                seen_rem.add(d.item.slug)
                rem_list = your_offer[:idx_r] + your_offer[idx_r + 1 :]
                new_y = sum(x.total_value(mode) for x in rem_list)
                if new_y <= their_total:
                    new_yb = (
                        sum(_trade_beli_price(x.item) * max(1, x.quantity) for x in rem_list)
                        if mode == "physical"
                        else 0
                    )
                    rem_special = any(_is_special_item(x.item) for x in (rem_list + their_offer))
                    lim = 100.0 if rem_special else 40.0
                    rb_pct, rb_ok = compute_beli_diff_pct(new_yb, their_beli, max_diff_pct=lim)
                    if rb_ok:
                        prof = their_total - new_y
                        rescue_patterns.insert(
                            0,
                            TradePattern(
                                tag="REMOVE",
                                items=[(d.item, 1)],
                                add_value=d.item.value_for_mode(mode),
                                resulting_your_total=new_y,
                                their_total=their_total,
                                profit=prof,
                                profit_pct=(prof / float(max(1, their_total))) * 100.0,
                                resulting_your_beli=new_yb,
                                their_beli=their_beli,
                                beli_diff_pct=rb_pct,
                                beli_ok=True,
                                beli_limit_pct=lim,
                                direction="remove_yours",
                            ),
                        )
                        break

        ask_patterns: list[TradePattern] = []
        want_min = int(overpay * 1.05)
        if self.chat_enabled:
            want_max = int(overpay * 1.35)
            all_fruits = [
                it for it in self.catalog.all_items()
                if it.category == "Fruits" and it.value_for_mode(mode) > 0
            ]
            # Prefer high-demand / non-trap fruits to ask from them!
            all_fruits.sort(key=lambda x: (0 if x.is_hot() else (2 if x.is_weak() else 1), -x.value_for_mode(mode)))
            ask_slots = max(1, self.max_patterns - len(rescue_patterns))
            for it in all_fruits:
                v = it.value_for_mode(mode)
                if want_min <= v <= want_max and len(ask_patterns) < ask_slots:
                    new_their = their_total + v
                    new_their_beli = their_beli + (_trade_beli_price(it) if mode == "physical" else 0)
                    lim = 100.0 if (has_special or _is_special_item(it)) else 40.0
                    prof = new_their - your_total
                    ab_pct, ab_ok = compute_beli_diff_pct(your_beli, new_their_beli, max_diff_pct=lim)
                    ask_patterns.append(
                        TradePattern(
                            tag="ASK ADD",
                            items=[(it, 1)],
                            add_value=v,
                            resulting_your_total=your_total,
                            their_total=new_their,
                            profit=prof,
                            profit_pct=(prof / float(max(1, new_their))) * 100.0,
                            resulting_your_beli=your_beli,
                            their_beli=new_their_beli,
                            beli_diff_pct=ab_pct,
                            beli_ok=ab_ok,
                            beli_limit_pct=lim,
                            direction="ask_them",
                            target_item=it,
                        )
                    )

        combined = (rescue_patterns + ask_patterns)[: self.max_patterns]
        if self.chat_enabled:
            overpay_hdr = f"OVERPAYING -{format_value(overpay)}! Swap bundle or ask +{format_value(want_min)}:"
        elif combined:
            overpay_hdr = f"OVERPAYING -{format_value(overpay)}! Swap / remove to WIN (Chat OFF):"
        else:
            overpay_hdr = f"OVERPAYING -{format_value(overpay)}! Remove fruit or DECLINE (Chat OFF)"

        return TradeAdvice(
            your_total=your_total,
            their_total=their_total,
            your_beli=your_beli,
            their_beli=their_beli,
            beli_diff_pct=b_pct,
            beli_ok=b_ok,
            your_slots_used=your_slots,
            their_slots_used=their_slots,
            slots_left=slots_left,
            inventory_count=inv_count,
            status_headline=overpay_hdr,
            trap_warnings=trap_warnings,
            blocked_fruits=blocked_names,
            receiver_capacity=receiver_capacity,
            opponent_mood=opp_mood,
            patterns=combined,
        )


def build_negotiation_message(
    verdict: TradeVerdict | None,
    advice: TradeAdvice | None,
    your_offer: list[DetectedFruit],
    their_offer: list[DetectedFruit],
    *,
    mode: str = "physical",
    chat_enabled: bool = True,
) -> str:
    """
    Generate a short, polite English negotiation reply for manual clipboard copy.
    Returns "" immediately if `chat_enabled` is False or no active trade offer exists.
    """
    if not chat_enabled:
        return ""
    if not their_offer and not your_offer:
        return ""

    their_names = ", ".join(
        (f"{d.quantity}x {d.item.name}" if d.quantity > 1 else d.item.name) for d in their_offer
    ) or "your offer"

    if advice is not None and advice.patterns:
        top = advice.patterns[0]
        if top.tag in {"BUNDLE UP", "SWAP WIN"} and top.items:
            return (
                f"Hey! Would you take {top.compact_items_text()} for {their_names}? "
                f"Close BFV value, great demand, and passes 40% Beli!"
            )
        if top.direction == "ask_them" and top.items:
            return (
                f"Hey! Could you add {top.compact_items_text()} to balance the value? "
                f"Then I'm ready!"
            )
        if top.direction == "add_yours" and top.items:
            return (
                f"Hey! Adding {top.compact_items_text()} to match your {their_names} — "
                f"fair & Beli-safe!"
            )

    if verdict is not None and verdict.their_total > 0:
        if verdict.diff < 0:
            gap = format_value(abs(verdict.diff))
            return (
                f"Hey! I'm overpaying by ~{gap} BFV — could you add a small fruit to make it fair?"
            )
        if not verdict.beli_ok:
            return (
                "Hey! Roblox's 40% Beli limit is blocking Accept — let's swap 1 fruit to unlock!"
            )
        return f"Hey! Offer looks solid for {their_names} — ready when you are!"

    if their_offer:
        return f"Hey! Interested in {their_names} — let's make a fair trade!"

    return ""
