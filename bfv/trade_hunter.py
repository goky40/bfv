"""AI Win Hunter, Live/Pasted Listings Matcher, and Closed-Loop Self-Learning."""
from __future__ import annotations

import html
import json
import logging
import os
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .advisor import (
    _beli_limit_for_items,
    _is_special_item,
    _trade_beli_price,
    compute_beli_diff_pct,
)
from .behavior_ai import WIN_BUCKETS, TradeBehaviorAI, _bucket_for_win_pct
from .models import (
    CashBenchmark,
    FruitItem,
    compute_cash_valuation,
    format_value,
    normalize_name,
    parse_value,
)
from .scraper import PriceCatalog, _decode_rsc

MIN_ADAPTIVE_WEIGHT = 0.75
MAX_ADAPTIVE_WEIGHT = 1.25


def _clamp_weight(w: float) -> float:
    return round(max(MIN_ADAPTIVE_WEIGHT, min(MAX_ADAPTIVE_WEIGHT, float(w))), 4)


@dataclass
class HuntOpportunity:
    target_item: FruitItem
    offer_items: list[tuple[FruitItem, int]]
    offer_bfv: int
    target_bfv: int
    profit_bfv: int
    profit_pct: float
    fair_egp: float | None
    fair_usdt: float | None
    beli_diff_pct: float
    beli_ok: bool
    beli_limit_pct: float
    accept_prob: float
    ev_score: float
    ad_text: str
    reason: str
    mode: str = "physical"

    def offer_text(self) -> str:
        return " + ".join(
            (f"{cnt}x {it.name}" if cnt > 1 else it.name) for it, cnt in self.offer_items
        )


@dataclass
class TradeSlotItem:
    item: FruitItem
    qty: int = 1
    is_perm: bool = False
    value_hint: int = 0
    icon_url: str = ""

    def unit_value(self) -> int:
        val = int(self.item.perm_value or 0) if self.is_perm else int(self.item.physical_value or 0)
        if val <= 0 and self.value_hint > 0:
            val = int(self.value_hint)
        return max(0, val)

    def total_value(self) -> int:
        return self.unit_value() * max(1, int(self.qty or 1))

    def display_name(self) -> str:
        return f"Perm {self.item.name}" if self.is_perm else self.item.name


@dataclass
class ParsedTradeListing:
    they_offer: list[tuple[FruitItem, int]]
    they_want: list[tuple[FruitItem, int]]
    mode: str = "physical"
    posted_at: str = ""
    url: str = ""
    raw_text: str = ""
    offer_slots: list[TradeSlotItem] = field(default_factory=list)
    want_slots: list[TradeSlotItem] = field(default_factory=list)
    wildcards: list[str] = field(default_factory=list)
    listing_id: str = ""
    has_perm: bool = False

    def resolved_offer_slots(self) -> list[TradeSlotItem]:
        if self.offer_slots:
            return list(self.offer_slots)
        is_p = str(self.mode).lower() == "perm"
        return [TradeSlotItem(item=it, qty=max(1, int(q)), is_perm=is_p) for it, q in self.they_offer]

    def resolved_want_slots(self) -> list[TradeSlotItem]:
        if self.want_slots:
            return list(self.want_slots)
        is_p = str(self.mode).lower() == "perm"
        return [TradeSlotItem(item=it, qty=max(1, int(q)), is_perm=is_p) for it, q in self.they_want]

    def offer_text(self) -> str:
        slots = self.resolved_offer_slots()
        return " + ".join(
            (f"{s.qty}x {s.display_name()}" if s.qty > 1 else s.display_name()) for s in slots
        ) or "—"

    def want_text(self) -> str:
        slots = self.resolved_want_slots()
        parts = [
            (f"{s.qty}x {s.display_name()}" if s.qty > 1 else s.display_name()) for s in slots
        ]
        parts.extend(self.wildcards)
        return " + ".join(parts) or "—"


@dataclass
class TradeListingMatch:
    listing: ParsedTradeListing
    status: str  # "CAN_DO_NOW" | "AUTO_OFFER" | "NEAR_MATCH" | "MISSING_ITEMS"
    missing_items: list[tuple[FruitItem, int]]
    they_offer_bfv: int
    they_want_bfv: int
    profit_bfv: int
    profit_pct: float
    fair_egp: float | None
    fair_usdt: float | None
    beli_diff_pct: float
    beli_ok: bool
    beli_limit_pct: float
    trend_risk: str
    ev_score: float
    ad_text: str
    suggested_offer_slots: list[TradeSlotItem] = field(default_factory=list)


@dataclass
class SelfLearningReport:
    best_win_bucket: str
    fastest_closing_fruits: list[str] = field(default_factory=list)
    most_saturated_fruits: list[str] = field(default_factory=list)
    market_validation_summary: str = "Insufficient history yet"
    learned_samples: int = 0
    weights_summary: dict[str, float] = field(default_factory=dict)
    strict_value_targets: list[str] = field(default_factory=list)
    seat_bounces: int = 0
    repeat_skips: int = 0
    archetype_summary: str = ""
    logic_model_summary: str = ""
    live_market_summary: str = ""


class AIHunterWeightsStore:
    """Atomic local store (`cache/ai_hunter_weights.json`) with hard [0.75..1.25] safety bounds."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.target_weights: dict[str, float] = {}
        self.trend_weights: dict[str, float] = {}
        self.bucket_weights: dict[str, float] = {}
        self.samples: int = 0
        self.last_validation_note: str = "Insufficient history yet"
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            with self._lock:
                self.target_weights = {
                    str(k): _clamp_weight(v)
                    for k, v in (raw.get("target_weights") or {}).items()
                }
                self.trend_weights = {
                    str(k): _clamp_weight(v)
                    for k, v in (raw.get("trend_weights") or {}).items()
                }
                self.bucket_weights = {
                    str(k): _clamp_weight(v)
                    for k, v in (raw.get("bucket_weights") or {}).items()
                }
                if "greedy_25_plus" in self.bucket_weights and "greedy_25_40" not in self.bucket_weights:
                    self.bucket_weights["greedy_25_40"] = self.bucket_weights.pop("greedy_25_plus")
                else:
                    self.bucket_weights.pop("greedy_25_plus", None)
                self.samples = max(0, int(raw.get("samples", 0) or 0))
                self.last_validation_note = str(raw.get("last_validation_note") or "Insufficient history yet")
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
            logging.getLogger(__name__).debug("Trade hunter weights load skipped: %s", exc)

    def save(self) -> None:
        with self._lock:
            payload = {
                "target_weights": dict(self.target_weights),
                "trend_weights": dict(self.trend_weights),
                "bucket_weights": dict(self.bucket_weights),
                "samples": int(self.samples),
                "last_validation_note": self.last_validation_note,
                "updated_at": time.time(),
            }
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(str(tmp), str(self.path))
        except OSError as exc:
            logging.getLogger(__name__).debug("Trade hunter weights save failed: %s", exc)
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    def reset_weights(self) -> None:
        with self._lock:
            self.target_weights.clear()
            self.trend_weights.clear()
            self.bucket_weights.clear()
            self.last_validation_note = "Weights reset to neutral (1.0)"
        self.save()

    def weight_for(self, target_slug: str, trend: str, win_pct: float) -> float:
        bid, _, _ = _bucket_for_win_pct(win_pct)
        with self._lock:
            tw = self.target_weights.get(target_slug, 1.0)
            trw = self.trend_weights.get(trend, 1.0)
            bw = self.bucket_weights.get(bid, 1.0)
        return _clamp_weight((tw + trw + bw) / 3.0)

    def record_feedback(self, target_slug: str, win_pct: float, trend: str, accepted: bool) -> None:
        delta = 0.04 if accepted else -0.04
        bid, _, _ = _bucket_for_win_pct(win_pct)
        with self._lock:
            if target_slug:
                self.target_weights[target_slug] = _clamp_weight(
                    self.target_weights.get(target_slug, 1.0) + delta
                )
            if trend:
                self.trend_weights[trend] = _clamp_weight(
                    self.trend_weights.get(trend, 1.0) + delta
                )
            self.bucket_weights[bid] = _clamp_weight(
                self.bucket_weights.get(bid, 1.0) + delta
            )
            self.samples += 1
        self.save()

    def evaluate_post_trade_outcomes(
        self,
        trades_records: list[dict[str, Any]],
        price_snapshots: list[dict[str, Any]],
        catalog: PriceCatalog,
        mode: str = "physical",
    ) -> str:
        """
        Compare received items in completed trades (last 1-14 days) against latest price_history
        snapshots. Never fabricates data when history is missing.
        """
        if not price_snapshots or not trades_records:
            note = "Insufficient history yet (need completed trades + price snapshots)"
            with self._lock:
                self.last_validation_note = note
            self.save()
            return note

        latest_snap = price_snapshots[-1]
        snap_items = latest_snap.get("items") if isinstance(latest_snap, dict) else None
        if not isinstance(snap_items, dict) or not snap_items:
            note = "Insufficient history yet (no snapshot items)"
            with self._lock:
                self.last_validation_note = note
            self.save()
            return note

        now_ts = time.time()
        cutoff_min = now_ts - 14 * 86400.0
        trend_deltas: dict[str, list[float]] = {}
        evaluated = 0

        for rec in trades_records:
            ts = float(rec.get("ts") or 0.0)
            if ts < cutoff_min or str(rec.get("mode") or "physical").lower() != mode:
                continue
            for it_rec in rec.get("received_items") or []:
                slug = str(it_rec.get("slug") or "")
                old_v = int(it_rec.get("unit_bfv") or 0)
                if not slug or old_v <= 0:
                    continue
                cur_entry = snap_items.get(slug)
                if not isinstance(cur_entry, dict):
                    continue
                cur_v = int(cur_entry.get("perm_value" if mode == "perm" else "physical_value") or 0)
                if cur_v <= 0:
                    continue
                cat_it = catalog.get_by_slug(slug)
                tr = str(it_rec.get("trend") or (cat_it.trend if cat_it else "Stable"))
                pct_chg = (cur_v - old_v) / float(old_v)
                trend_deltas.setdefault(tr, []).append(pct_chg)
                evaluated += 1

        if evaluated == 0:
            note = "Insufficient history yet (no matched post-trade items in last 14d)"
            with self._lock:
                self.last_validation_note = note
            self.save()
            return note

        parts: list[str] = []
        with self._lock:
            for tr, changes in trend_deltas.items():
                avg_chg = sum(changes) / float(len(changes))
                step = 0.03 if avg_chg >= 0.03 else (-0.03 if avg_chg <= -0.03 else 0.0)
                if step != 0.0:
                    self.trend_weights[tr] = _clamp_weight(self.trend_weights.get(tr, 1.0) + step)
                parts.append(f"{tr}: {avg_chg * 100:+.1f}% ({len(changes)})")
            note = f"Validated {evaluated} item(s) over 14d: " + ", ".join(parts[:4])
            self.last_validation_note = note
        self.save()
        return note


def _liquidity_factor(item: FruitItem) -> float:
    if item.is_hot() or item.demand >= 8:
        return 1.0
    if item.is_weak() or item.demand <= 3:
        return 0.72
    return 0.88


def _trend_multiplier(item: FruitItem) -> float:
    t = (item.trend or "").strip().lower()
    if t in {"overpaid", "doing well"}:
        return 1.12
    if t == "recovering":
        return 1.05
    if t in {"declining", "lowering"}:
        return 0.78
    if t == "underpaid":
        return 0.84
    return 1.0


class AITradeHunter:
    """Proactive Bag Opportunity Hunter, Live/Pasted Listing Matcher, and Self-Learning Coordinator."""

    def __init__(self, weights_path: Path | str, market_learner: Any = None) -> None:
        self.weights = AIHunterWeightsStore(weights_path)
        self.market_learner = market_learner
        self._live_cache_ts: float = 0.0
        self._live_cache_listings: list[ParsedTradeListing] = []
        self._live_cache_status: str = "Not scanned yet"
        self._lock = threading.RLock()

    def hunt_bag_opportunities(
        self,
        *,
        stock: dict[str, int],
        catalog: PriceCatalog,
        behavior_ai: TradeBehaviorAI | None = None,
        mode: str = "physical",
        strategy: str = "balanced",
        buy_targets: list[str] | None = None,
        sell_targets: list[str] | None = None,
        upgrade_goal_slug: str = "",
        min_win_pct: float = 4.0,
        min_profit_worth: int = 3_000_000,
        min_demand_filter: int = 0,
        liquidity_adjusted_win: bool = True,
        bench: CashBenchmark | None = None,
        max_slots: int = 4,
        limit: int = 15,
    ) -> list[HuntOpportunity]:
        """
        Find top 10-15 realistic, Beli-valid WIN opportunities from the active bag (1-4 fruits -> 1 target).
        Bounded complexity so 35+ fruit bags execute in milliseconds without UI freeze.
        """
        pool: list[tuple[FruitItem, int, int, int]] = []
        sell_set = {s.lower() for s in (sell_targets or [])}
        buy_set = {s.lower() for s in (buy_targets or [])}
        goal_norm = (upgrade_goal_slug or "").strip().lower()

        for slug, qty in (stock or {}).items():
            q = int(qty or 0)
            if q <= 0:
                continue
            it = catalog.get_by_slug(slug)
            if it is None:
                continue
            val = it.value_for_mode(mode)
            if val <= 0:
                continue
            beli = _trade_beli_price(it) if mode == "physical" else 0
            pool.append((it, min(q, max_slots), val, beli))

        if not pool:
            return []

        # Bound pool to top 24 items (prioritizing sell_targets, duplicates, and high value)
        pool.sort(
            key=lambda e: (
                0 if e[0].slug in sell_set else 1,
                -e[2],
                -e[1],
            )
        )
        pool = pool[:24]

        eff_min_win = max(float(min_win_pct), 10.0) if strategy == "guaranteed_win" else max(0.5, float(min_win_pct))
        eff_min_worth = max(1, int(min_profit_worth))

        # Candidate targets: tradable items >= 5M (or >= min_profit_worth * 2) sorted by demand & value
        targets = [
            it
            for it in catalog.all_items()
            if it.value_for_mode(mode) >= max(5_000_000, eff_min_worth * 2)
            and (strategy != "guaranteed_win" or not it.is_weak())
            and it.demand >= int(min_demand_filter)
        ]
        targets.sort(
            key=lambda it: (
                0 if it.slug == goal_norm else (0 if it.slug in buy_set else 1),
                0 if it.is_hot() else 1,
                -it.demand,
                -it.value_for_mode(mode),
            )
        )
        targets = targets[:26]

        results: list[HuntOpportunity] = []
        seen_sigs: set[tuple] = set()

        for target in targets:
            t_val = target.value_for_mode(mode)
            t_beli = _trade_beli_price(target) if mode == "physical" else 0
            sub = [e for e in pool if e[0].slug != target.slug and e[2] < t_val]
            if not sub:
                continue
            min_offer = max(1, int(t_val * 0.55))
            max_offer = int(t_val * (1.0 - eff_min_win / 100.0))
            if max_offer < min_offer:
                continue
            if sum(e[2] * e[1] for e in sub[:max_slots]) < min_offer:
                continue

            # Bounded DFS (up to 180 combos per target) — explicit args avoid loop-closure capture (B023)
            found_cands: list[tuple[list[tuple[FruitItem, int]], int, int]] = []

            def _dfs(
                idx: int,
                slots_left: int,
                cur_val: int,
                cur_beli: int,
                chosen: list[tuple[FruitItem, int]],
                _sub=sub,
                _found=found_cands,
                _min_o=min_offer,
                _max_o=max_offer,
            ) -> None:
                if len(_found) >= 180:
                    return
                if chosen and _min_o <= cur_val <= _max_o:
                    _found.append((list(chosen), cur_val, cur_beli))
                if slots_left <= 0 or idx >= len(_sub):
                    return
                it, max_q, val, beli = _sub[idx]
                max_take = min(max_q, slots_left)
                for cnt in range(max_take, 0, -1):
                    nv = cur_val + val * cnt
                    if nv > _max_o:
                        continue
                    chosen.append((it, cnt))
                    _dfs(idx + 1, slots_left - cnt, nv, cur_beli + beli * cnt, chosen)
                    chosen.pop()
                _dfs(idx + 1, slots_left, cur_val, cur_beli, chosen)

            _dfs(0, max_slots, 0, 0, [])

            for offer_items, o_val, o_beli in found_cands:
                prof = t_val - o_val
                if prof <= 0 or prof < eff_min_worth:
                    continue
                prof_pct = (prof / float(t_val)) * 100.0
                if prof_pct < eff_min_win:
                    continue
                lim = _beli_limit_for_items([it for it, _ in offer_items] + [target], mode=mode)
                b_pct, b_ok = compute_beli_diff_pct(o_beli, t_beli, max_diff_pct=lim)
                if not b_ok:
                    continue

                sig = (target.slug, tuple(sorted((it.slug, cnt) for it, cnt in offer_items)))
                if sig in seen_sigs:
                    continue
                seen_sigs.add(sig)

                liq_mult = _liquidity_factor(target) if liquidity_adjusted_win else 1.0
                liq_prof = prof * liq_mult
                acc_p = (
                    behavior_ai.bucket_accept_prob(prof_pct, target.slug)
                    if behavior_ai is not None
                    else max(0.15, min(0.85, 0.85 - (prof_pct / 45.0)))
                )
                sat_pen = (
                    max((behavior_ai.fruit_full_prob(it.slug) for it, _ in offer_items), default=0.0) * 0.55
                    if behavior_ai is not None
                    else 0.0
                )
                tr_mult = _trend_multiplier(target)
                goal_boost = 1.35 if target.slug == goal_norm else (1.22 if target.slug in buy_set else 1.0)
                if strategy == "sell_liquidate" and any(it.slug in sell_set for it, _ in offer_items):
                    goal_boost *= 1.18
                self_w = self.weights.weight_for(target.slug, target.trend, prof_pct)

                ev = liq_prof * acc_p * (1.0 - sat_pen) * tr_mult * goal_boost * self_w
                fair_egp = None
                fair_usdt = None
                if bench is not None and bench.is_ready:
                    cv = compute_cash_valuation(prof, bench)
                    fair_egp = cv.fair_egp
                    fair_usdt = cv.fair_usdt

                offer_txt = " + ".join(
                    (f"{cnt}x {it.name}" if cnt > 1 else it.name) for it, cnt in offer_items
                )
                ad_text = f"Trading {offer_txt} for {target.name}"
                cash_note = f" (~{fair_egp:.1f} EGP)" if fair_egp is not None else ""
                reason = (
                    f"+{format_value(prof)}{cash_note} ({prof_pct:.1f}% WIN) • "
                    f"Accept {acc_p * 100:.0f}% • D{target.demand}/10 {target.trend} • Beli ✓"
                )
                results.append(
                    HuntOpportunity(
                        target_item=target,
                        offer_items=offer_items,
                        offer_bfv=o_val,
                        target_bfv=t_val,
                        profit_bfv=prof,
                        profit_pct=prof_pct,
                        fair_egp=fair_egp,
                        fair_usdt=fair_usdt,
                        beli_diff_pct=b_pct,
                        beli_ok=True,
                        beli_limit_pct=lim,
                        accept_prob=acc_p,
                        ev_score=ev,
                        ad_text=ad_text,
                        reason=reason,
                        mode=mode,
                    )
                )

        # Keep best combo per target first, then top overall by EV
        best_by_target: dict[str, HuntOpportunity] = {}
        for opp in sorted(results, key=lambda r: -r.ev_score):
            if opp.target_item.slug not in best_by_target:
                best_by_target[opp.target_item.slug] = opp
        ranked = sorted(best_by_target.values(), key=lambda r: -r.ev_score)
        return ranked[: max(1, int(limit))]

    # ------------------------------------------------------------------
    # Live /trades Fetcher + Quick Paste Parser + Bag Matcher
    # ------------------------------------------------------------------

    @staticmethod
    def _build_lookup_maps(catalog: PriceCatalog) -> dict[str, FruitItem]:
        lookup: dict[str, FruitItem] = {}
        for k, it in (catalog.alias_map() or {}).items():
            lookup[str(k).lower()] = it
        for it in catalog.all_items():
            lookup[it.name.lower()] = it
            lookup[it.slug.lower()] = it
            lookup[normalize_name(it.name)] = it
        return lookup

    @staticmethod
    def _parse_slot_tile(
        tile_html: str, catalog: PriceCatalog, lookup: dict[str, FruitItem]
    ) -> TradeSlotItem | None:
        is_perm = bool(re.search(r"\bPermanent\b|>P<", tile_html))
        href_m = re.search(r'href="/bloxfruits/items/([a-z0-9-]+)"', tile_html, re.I)
        href_slug = href_m.group(1).lower() if href_m else ""
        data_item_m = re.search(r'data-item="([^"]+)"', tile_html, re.I)
        data_item_name = html.unescape(data_item_m.group(1)).strip() if data_item_m else ""
        img_m = re.search(r'<img[^>]+src="([^"]+)"', tile_html, re.I)
        raw_src = html.unescape(img_m.group(1)).strip() if img_m else ""
        if raw_src.startswith("/"):
            icon_url = f"https://bloxfruitsvalues.com{raw_src}"
        else:
            icon_url = raw_src

        txt = html.unescape(re.sub(r"<[^>]+>", " ", tile_html))
        txt = re.sub(r"\s+", " ", txt).strip()
        if not txt and not data_item_name:
            return None

        qty = 1
        m_q = re.search(r"(?:^|\s)[×x]\s*(\d+)\b|\bCount\s+(\d+)\b", txt)
        if m_q:
            qty = max(1, min(10, int(m_q.group(1) or m_q.group(2) or 1)))

        clean = re.sub(r",?\s*\bCount\s+\d+\b", "", txt)
        clean = re.sub(r"\b[×x]\s*\d+\b", " ", clean)
        clean = re.sub(r"\s+", " ", clean).strip()

        val_hint = 0
        m_val = re.search(r"\b(\d+(?:\.\d+)?[KMBT])\s*$", clean, re.I)
        if m_val:
            val_hint = parse_value(m_val.group(1))
            clean = clean[: m_val.start()].strip()

        # Strip site badge prefixes: 'P Permanent', 'R Regular', 'Regular', 'Permanent', 'Pumped'
        clean = re.sub(r"^(?:[PR]\s+)?(?:Permanent|Regular)\s+", "", clean, flags=re.I)
        clean = re.sub(r"^Pumped\s+", "", clean, flags=re.I).strip(" ,-")

        target_name = data_item_name or clean
        if not target_name:
            return None

        it: FruitItem | None = None
        if href_slug and not href_slug.isdigit():
            it = catalog.get_by_slug(href_slug)
        if it is None:
            it = (
                lookup.get(target_name.lower())
                or lookup.get(normalize_name(target_name))
                or catalog.get_by_slug(re.sub(r"[^a-z0-9]+", "-", target_name.lower()).strip("-"))
            )
        if it is None and clean and clean.lower() != target_name.lower():
            it = lookup.get(clean.lower()) or lookup.get(normalize_name(clean))
        if it is None:
            fallback_slug = (
                href_slug
                if (href_slug and not href_slug.isdigit())
                else re.sub(r"[^a-z0-9]+", "-", target_name.lower()).strip("-")
            )
            it = FruitItem(
                name=target_name,
                slug=fallback_slug,
                category="Fruits",
                physical_value=0 if is_perm else val_hint,
                perm_value=val_hint if is_perm else 0,
                image_url=icon_url,
                demand=6,
                trend="Stable",
            )
        return TradeSlotItem(item=it, qty=qty, is_perm=is_perm, value_hint=val_hint, icon_url=icon_url)

    def parse_live_trades_payload(self, html_or_rsc: str, catalog: PriceCatalog) -> list[ParsedTradeListing]:
        """Extract trade listings from live `/trades` HTML cards (with Perm/Physical split) or RSC fallback."""
        if not html_or_rsc:
            return []

        listings: list[ParsedTradeListing] = []
        lookup = self._build_lookup_maps(catalog)

        # Pass 1: Live `<article data-card="listing">` HTML parser
        articles = re.findall(r'<article[^>]*data-card="listing"[^>]*>.*?</article>', html_or_rsc, re.S)
        for art in articles:
            sides = re.split(r'data-slot="ad-side"', art)
            if len(sides) < 3:
                continue

            m_id = re.search(r"/trades/([a-zA-Z0-9_-]{8,})", art)
            listing_id = m_id.group(1) if m_id else ""
            m_time = re.search(r"(\d+\s+(?:second|minute|hour)s?\s+ago|just now)", art, re.I)
            posted_at = m_time.group(1) if m_time else "live"

            off_tiles = re.findall(r'<a[^>]*data-testid="slot-tile"[^>]*>.*?</a>', sides[1], re.S)
            want_tiles = re.findall(r'<a[^>]*data-testid="slot-tile"[^>]*>.*?</a>', sides[2], re.S)

            off_slots: list[TradeSlotItem] = []
            for th in off_tiles:
                sl = self._parse_slot_tile(th, catalog, lookup)
                if sl is not None:
                    off_slots.append(sl)

            want_slots: list[TradeSlotItem] = []
            for th in want_tiles:
                sl = self._parse_slot_tile(th, catalog, lookup)
                if sl is not None:
                    want_slots.append(sl)

            side2_no_tiles = re.sub(r'<a[^>]*data-testid="slot-tile"[^>]*>.*?</a>', " ", sides[2], flags=re.S)
            side2_txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", side2_no_tiles)).strip()
            wildcards: list[str] = []
            for wc in ("Offers", "Upgrade", "Downgrade", "Overpay", "Adds", "Any Fruits"):
                if re.search(rf"\b{re.escape(wc)}\b", side2_txt, re.I):
                    wildcards.append(wc)

            if not off_slots or (not want_slots and not wildcards):
                continue

            all_perms = [s.is_perm for s in (off_slots + want_slots)]
            has_perm = any(all_perms)
            if has_perm and any(not p for p in all_perms):
                mode = "mixed"
            elif has_perm:
                mode = "perm"
            else:
                mode = "physical"

            listings.append(
                ParsedTradeListing(
                    they_offer=[(s.item, s.qty) for s in off_slots],
                    they_want=[(s.item, s.qty) for s in want_slots],
                    mode=mode,
                    posted_at=posted_at,
                    url=f"https://bloxfruitsvalues.com/trades/{listing_id}" if listing_id else "https://bloxfruitsvalues.com/trades",
                    raw_text="",
                    offer_slots=off_slots,
                    want_slots=want_slots,
                    wildcards=wildcards,
                    listing_id=listing_id,
                    has_perm=has_perm,
                )
            )

        if listings:
            return listings

        # Pass 2: Legacy decoded-RSC JSON fallback
        rsc = _decode_rsc(html_or_rsc)
        blob = rsc if rsc else html_or_rsc
        # Look for JSON objects containing both offer and want arrays
        for m in re.finditer(r'\{[^{}]{0,400}"(?:offer|they_offer|have)"\s*:\s*\[([^\]]+)\][^{}]{0,200}"(?:want|they_want|need)"\s*:\s*\[([^\]]+)\]', blob):
            off_raw, want_raw = m.group(1), m.group(2)
            off_items = _resolve_items_from_fragment(off_raw, catalog)
            want_items = _resolve_items_from_fragment(want_raw, catalog)
            if off_items and want_items:
                listings.append(
                    ParsedTradeListing(
                        they_offer=off_items,
                        they_want=want_items,
                        mode="physical",
                        posted_at="live",
                        url="https://bloxfruitsvalues.com/trades",
                        raw_text=m.group(0)[:180],
                        offer_slots=[TradeSlotItem(item=it, qty=q, is_perm=False) for it, q in off_items],
                        want_slots=[TradeSlotItem(item=it, qty=q, is_perm=False) for it, q in want_items],
                    )
                )
        return listings

    def fetch_live_trade_listings(
        self,
        catalog: PriceCatalog,
        *,
        cooldown_sec: float = 60.0,
        timeout_sec: float = 15.0,
        force: bool = False,
    ) -> tuple[list[ParsedTradeListing], str]:
        """
        Read-only fetch of https://bloxfruitsvalues.com/trades with >= 12s cooldown and no cookies.
        Automatically ingests listings into `market_learner` (Perm vs Physical separated) when attached.
        """
        eff_cd = max(12.0, float(cooldown_sec))
        now = time.monotonic()
        with self._lock:
            if not force and self._live_cache_ts > 0 and (now - self._live_cache_ts) < eff_cd:
                rem = int(max(1.0, eff_cd - (now - self._live_cache_ts)))
                return list(self._live_cache_listings), f"{self._live_cache_status} (cooldown {rem}s)"

        try:
            import httpx

            resp = httpx.get(
                "https://bloxfruitsvalues.com/trades",
                timeout=timeout_sec,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"},
            )
            if resp.status_code != 200:
                status = f"Live /trades returned HTTP {resp.status_code} — Quick Paste & Bag Hunter still active."
                with self._lock:
                    self._live_cache_ts = now
                    self._live_cache_listings = []
                    self._live_cache_status = status
                return [], status
            txt = resp.text
            if "Just a moment" in txt or "cf-browser-verification" in txt:
                status = "Live /trades protected by anti-bot challenge — Quick Paste & Bag Hunter still active."
                with self._lock:
                    self._live_cache_ts = now
                    self._live_cache_listings = []
                    self._live_cache_status = status
                return [], status
            parsed = self.parse_live_trades_payload(txt, catalog)
            if not parsed:
                status = "Live /trades uses client-side JS loading — Quick Paste & Bag Hunter still active."
            else:
                if self.market_learner is not None:
                    ing = self.market_learner.ingest_listings(parsed)
                    status = (
                        f"Loaded {len(parsed)} live trade(s) "
                        f"(+{ing.get('added', 0)} new • {ing.get('total_unique', 0)} traced)"
                    )
                else:
                    status = f"Loaded {len(parsed)} live trade listing(s) from /trades."
            with self._lock:
                self._live_cache_ts = now
                self._live_cache_listings = parsed
                self._live_cache_status = status
            return list(parsed), status
        except Exception as exc:
            status = f"Live /trades unavailable ({type(exc).__name__}) — Quick Paste & Bag Hunter still active."
            with self._lock:
                self._live_cache_ts = now
                self._live_cache_listings = []
                self._live_cache_status = status
            return [], status

    def parse_pasted_trade_ads(self, text: str, catalog: PriceCatalog) -> list[ParsedTradeListing]:
        """
        Parse pasted Discord/web trade ads into structured listings:
          - "Trading Dough for T-Rex + Portal"  (poster offers Dough, wants T-Rex + Portal)
          - "LF Kitsune offering Yeti + Gas"    (poster offers Yeti + Gas, wants Kitsune)
          - "H: 2x Shadow + Mammoth W: Dough"   (poster offers 2x Shadow + Mammoth, wants Dough)
        """
        return _parse_pasted_trade_ads_regex(text, catalog)

    @staticmethod
    def _solve_bag_offer_for_target(
        target_bfv: int,
        target_beli: int,
        any_special_or_perm: bool,
        exclude_slugs: set[str],
        bag: Counter,
        catalog: PriceCatalog,
        max_slots: int = 4,
        allow_fair: bool = False,
    ) -> tuple[list[TradeSlotItem], int, int, float, bool] | None:
        """
        Find the best Beli-valid WIN (or WIN/Fair) bundle (up to `max_slots` items)
        from `bag` for open-wildcard (`Offers` / `Upgrade` / `Adds`) live listings.
        """
        if target_bfv <= 0:
            return None
        pool: list[tuple[FruitItem, int, int, int]] = []
        for sl, owned in bag.items():
            if owned <= 0 or ":" in sl or sl in exclude_slugs:
                continue
            it = catalog.get_by_slug(sl)
            if it is None:
                continue
            v = int(it.physical_value or 0)
            if v <= 0:
                continue
            b = _trade_beli_price(it)
            pool.append((it, min(max_slots, int(owned)), v, b))
        if not pool:
            return None
        pool.sort(key=lambda t: (-t[2], t[0].name))
        if len(pool) > 28:
            pool = pool[:28]

        lo_v = max(1, int(target_bfv * 0.72))
        hi_v = max(lo_v, int(target_bfv * (1.04 if allow_fair else 0.96)))
        max_possible = sum(v for _, cnt, v, _ in pool for _ in range(cnt))
        # Fast bound check on top `max_slots` units
        top_u = sorted((v for _, cnt, v, _ in pool for _ in range(cnt)), reverse=True)[:max_slots]
        if sum(top_u) < lo_v or max_possible <= 0:
            return None

        best: tuple[tuple[int, int, int, int], list[tuple[FruitItem, int]], int, int, float] | None = None
        target_sweet = int(target_bfv * 0.87)
        n = len(pool)
        nodes = [0]

        def dfs(idx: int, slots_used: int, cur_v: int, cur_b: int, chosen: list[tuple[FruitItem, int]], has_spec: bool, hot_pen: int, dup_bonus: int) -> None:
            nonlocal best
            nodes[0] += 1
            if nodes[0] > 900:
                return
            if slots_used > 0 and lo_v <= cur_v <= hi_v:
                lim = 100.0 if (any_special_or_perm or has_spec) else 40.0
                b_pct, b_ok = compute_beli_diff_pct(cur_b, target_beli, max_diff_pct=lim)
                if b_ok:
                    # Prefer distinct non-hot duplicates near sweet-spot (~87%)
                    dup_stacks = sum(1 for _, c in chosen if c > 1)
                    score = (dup_stacks, hot_pen, abs(cur_v - target_sweet) // 1_000_000, -dup_bonus)
                    if best is None or score < best[0]:
                        best = (score, list(chosen), cur_v, cur_b, b_pct)
            rem = max_slots - slots_used
            if rem <= 0 or idx >= n:
                return
            if cur_v + rem * pool[idx][2] < lo_v:
                return
            for i in range(idx, n):
                if nodes[0] > 900:
                    return
                it, avail, v, b = pool[i]
                if cur_v + v > hi_v:
                    continue
                if cur_v + rem * v < lo_v:
                    break
                h_pen = 2 if it.is_hot() else 0
                s_spec = _is_special_item(it)
                for cnt in range(1, min(avail, rem) + 1):
                    nv = cur_v + v * cnt
                    if nv > hi_v:
                        break
                    bonus = 1 if avail >= 2 else 0
                    chosen.append((it, cnt))
                    dfs(i + 1, slots_used + cnt, nv, cur_b + b * cnt, chosen, has_spec or s_spec, hot_pen + h_pen * cnt, dup_bonus + bonus)
                    chosen.pop()

        dfs(0, 0, 0, 0, [], False, 0, 0)
        if best is None:
            return None
        _, chosen_items, off_val, off_beli, b_pct = best
        slots = [TradeSlotItem(item=it, qty=q, is_perm=False) for it, q in chosen_items]
        return slots, off_val, off_beli, b_pct, True

    def match_listings_to_bag(
        self,
        listings: list[ParsedTradeListing],
        *,
        stock: dict[str, int],
        bench: CashBenchmark | None = None,
        behavior_ai: TradeBehaviorAI | None = None,
        win_only: bool = True,
        allow_fair: bool = False,
        can_do_only: bool = False,
        beli_ok_only: bool = False,
        catalog: PriceCatalog | None = None,
    ) -> list[TradeListingMatch]:
        """Match parsed listings against the active account's bag and solve open Offers automatically."""
        bag = Counter({str(k): max(0, int(v or 0)) for k, v in (stock or {}).items() if int(v or 0) > 0})
        matches: list[TradeListingMatch] = []

        for lst in listings:
            off_slots = lst.resolved_offer_slots()
            want_slots = lst.resolved_want_slots()
            they_offer_bfv = sum(s.total_value() for s in off_slots)
            they_offer_beli = sum((0 if s.is_perm else _trade_beli_price(s.item)) * s.qty for s in off_slots)
            any_perm = lst.has_perm or any(s.is_perm for s in (off_slots + want_slots))

            # Automatic Bag Counter-Offer Matching for open 'Offers' / 'Upgrade' / 'Adds' listings!
            is_open_wildcard = bool(
                not want_slots
                and lst.wildcards
                and any(w.lower() in {"offers", "upgrade", "adds", "any fruits", "overpay"} for w in lst.wildcards)
            )
            if is_open_wildcard and catalog is not None and bag and they_offer_bfv > 0:
                excl_slugs = {s.item.slug for s in off_slots if s.item.slug}
                any_spec = any_perm or any(_is_special_item(s.item) for s in off_slots)
                solved = self._solve_bag_offer_for_target(
                    target_bfv=they_offer_bfv,
                    target_beli=they_offer_beli,
                    any_special_or_perm=any_spec,
                    exclude_slugs=excl_slugs,
                    bag=bag,
                    catalog=catalog,
                    allow_fair=allow_fair,
                )
                if solved is not None:
                    sug_slots, sug_val, sug_beli, b_pct, b_ok = solved
                    prof = they_offer_bfv - sug_val
                    min_allow = -max(1_500_000, int(they_offer_bfv * 0.05)) if allow_fair else 1
                    if prof >= min_allow:
                        prof_pct = (prof / float(they_offer_bfv)) * 100.0
                        all_it = [s.item for s in (off_slots + sug_slots)]
                        lim = 100.0 if (any_spec or any(_is_special_item(it) for it in all_it)) else _beli_limit_for_items(all_it, mode="physical")
                        weak_items = [s.display_name() for s in off_slots if s.item.is_weak()]
                        trend_risk = f"⚠ Weak: {', '.join(weak_items[:2])}" if weak_items else "OK"
                        fair_egp = None
                        fair_usdt = None
                        if bench is not None and bench.is_ready and prof != 0:
                            cv = compute_cash_valuation(abs(prof), bench)
                            sign = 1.0 if prof >= 0 else -1.0
                            fair_egp = sign * cv.fair_egp
                            fair_usdt = sign * cv.fair_usdt
                        acc_p = (
                            behavior_ai.bucket_accept_prob(max(1.0, prof_pct), off_slots[0].item.slug)
                            if (behavior_ai is not None and off_slots)
                            else 0.60
                        )
                        ev = (float(prof) if prof > 0 else max(1.0, float(they_offer_bfv) * 0.005)) * 0.90 * acc_p
                        sug_txt = " + ".join(
                            (f"{s.qty}x {s.item.name}" if s.qty > 1 else s.item.name) for s in sug_slots
                        )
                        matches.append(
                            TradeListingMatch(
                                listing=lst,
                                status="AUTO_OFFER",
                                missing_items=[],
                                they_offer_bfv=they_offer_bfv,
                                they_want_bfv=sug_val,
                                profit_bfv=prof,
                                profit_pct=prof_pct,
                                fair_egp=fair_egp,
                                fair_usdt=fair_usdt,
                                beli_diff_pct=b_pct,
                                beli_ok=b_ok,
                                beli_limit_pct=lim,
                                trend_risk=trend_risk,
                                ev_score=ev,
                                ad_text=f"Offer {sug_txt} for their {lst.offer_text()}",
                                suggested_offer_slots=sug_slots,
                            )
                        )
                continue

            if win_only and not want_slots:
                continue

            need_counts: Counter = Counter()
            item_by_key: dict[tuple[str, bool], FruitItem] = {}
            for s in want_slots:
                key = (s.item.slug, bool(s.is_perm))
                need_counts[key] += max(1, s.qty)
                item_by_key[key] = s.item

            missing: list[tuple[FruitItem, int]] = []
            missing_units = 0
            for (sl, is_p), req in need_counts.items():
                have = bag.get(f"perm:{sl}", 0) if is_p else bag.get(sl, 0)
                if have < req:
                    diff_q = req - have
                    missing_units += diff_q
                    missing.append((item_by_key[(sl, is_p)], diff_q))

            if missing_units == 0 and want_slots:
                status = "CAN_DO_NOW"
            elif missing_units == 1 and want_slots:
                status = "NEAR_MATCH"
            else:
                status = "MISSING_ITEMS"

            if can_do_only and status not in {"CAN_DO_NOW", "AUTO_OFFER"}:
                continue

            they_want_bfv = sum(s.total_value() for s in want_slots)
            prof = they_offer_bfv - they_want_bfv
            if win_only:
                if they_want_bfv <= 0 or they_offer_bfv <= 0:
                    continue
                if allow_fair:
                    if prof < -max(1_500_000, int(they_offer_bfv * 0.05)):
                        continue
                elif prof <= 0:
                    continue

            prof_pct = (prof / float(they_offer_bfv)) * 100.0 if they_offer_bfv > 0 else 0.0
            they_want_beli = sum((0 if s.is_perm else _trade_beli_price(s.item)) * s.qty for s in want_slots)
            all_items = [s.item for s in (off_slots + want_slots)]
            lim = 100.0 if (any_perm or any(_is_special_item(it) for it in all_items)) else _beli_limit_for_items(all_items, mode="physical")
            b_pct, b_ok = compute_beli_diff_pct(they_want_beli, they_offer_beli, max_diff_pct=lim)
            if beli_ok_only and not b_ok:
                continue

            weak_items = [s.display_name() for s in off_slots if s.item.is_weak()]
            trend_risk = f"⚠ Weak: {', '.join(weak_items[:2])}" if weak_items else "OK"

            fair_egp = None
            fair_usdt = None
            if bench is not None and bench.is_ready and prof != 0:
                cv = compute_cash_valuation(abs(prof), bench)
                sign = 1.0 if prof >= 0 else -1.0
                fair_egp = sign * cv.fair_egp
                fair_usdt = sign * cv.fair_usdt

            status_mult = 1.0 if status == "CAN_DO_NOW" else (0.55 if status == "NEAR_MATCH" else 0.2)
            beli_mult = 1.0 if b_ok else 0.25
            acc_p = (
                behavior_ai.bucket_accept_prob(max(1.0, prof_pct), off_slots[0].item.slug)
                if (behavior_ai is not None and off_slots)
                else 0.65
            )
            ev = max(0.0, float(prof)) * status_mult * beli_mult * acc_p
            ad_text = f"Accepting: {lst.want_text()} for your {lst.offer_text()}"

            matches.append(
                TradeListingMatch(
                    listing=lst,
                    status=status,
                    missing_items=missing,
                    they_offer_bfv=they_offer_bfv,
                    they_want_bfv=they_want_bfv,
                    profit_bfv=prof,
                    profit_pct=prof_pct,
                    fair_egp=fair_egp,
                    fair_usdt=fair_usdt,
                    beli_diff_pct=b_pct,
                    beli_ok=b_ok,
                    beli_limit_pct=lim,
                    trend_risk=trend_risk,
                    ev_score=ev,
                    ad_text=ad_text,
                )
            )

        rank_order = {"CAN_DO_NOW": 0, "AUTO_OFFER": 1, "NEAR_MATCH": 2, "MISSING_ITEMS": 3}
        matches.sort(key=lambda m: (rank_order.get(m.status, 9), 0 if m.profit_bfv > 0 else 1, -m.ev_score))
        return matches

    def build_self_learning_report(
        self,
        behavior_ai: TradeBehaviorAI | None,
        catalog: PriceCatalog,
    ) -> SelfLearningReport:
        if behavior_ai is None:
            return SelfLearningReport(
                best_win_bucket="N/A",
                market_validation_summary=self.weights.last_validation_note,
                learned_samples=self.weights.samples,
            )
        best_b = "sweet_10_17"
        best_p = -1.0
        for bid, _lo, _hi, prior_p, _ in WIN_BUCKETS:
            if bid == "lowball_40_plus":
                continue
            st = behavior_ai.bucket_stats.get(bid) or {}
            pos, neg = float(st.get("pos", 0.0)), float(st.get("neg", 0.0))
            p = (pos + prior_p * 4.0) / (pos + neg + 4.0)
            if p > best_p:
                best_p = p
                best_b = f"{bid} ({p * 100:.0f}%)"

        fast_fruits: list[tuple[float, str]] = []
        for sl, st in behavior_ai.fruit_appeal.items():
            pos, neg = float(st.get("pos", 0.0)), float(st.get("neg", 0.0))
            if (pos + neg) >= 1.0:
                it = catalog.get_by_slug(sl)
                fast_fruits.append(((pos + 1.0) / (pos + neg + 2.0), it.name if it else sl))
        fast_fruits.sort(reverse=True)

        sat_fruits: list[tuple[float, str]] = []
        for sl, st in behavior_ai.no_space_stats.items():
            full, tries = float(st.get("full", 0.0)), float(st.get("tries", 0.0))
            if full >= 1.0:
                it = catalog.get_by_slug(sl)
                sat_fruits.append((full / max(1.0, tries), it.name if it else sl))
        sat_fruits.sort(reverse=True)

        strict_names = [
            (catalog.get_by_slug(sl).name if catalog.get_by_slug(sl) else sl)
            for sl in behavior_ai.strict_value_targets(limit=4)
        ]

        arch_counts = getattr(behavior_ai, "archetype_counts", None) or {}
        top_arch = sorted(
            ((k, int(v)) for k, v in arch_counts.items() if int(v) > 0),
            key=lambda kv: -kv[1],
        )[:3]
        arch_summary = ", ".join(f"{k}: {v}" for k, v in top_arch)

        return SelfLearningReport(
            best_win_bucket=best_b,
            fastest_closing_fruits=[n for _, n in fast_fruits[:5]],
            most_saturated_fruits=[n for _, n in sat_fruits[:5]],
            market_validation_summary=self.weights.last_validation_note,
            learned_samples=behavior_ai.total_sessions + self.weights.samples,
            weights_summary={
                **{f"trend:{k}": v for k, v in list(self.weights.trend_weights.items())[:4]},
                **{f"bucket:{k}": v for k, v in list(self.weights.bucket_weights.items())[:4]},
            },
            strict_value_targets=strict_names,
            seat_bounces=int(getattr(behavior_ai, "seat_bounces", 0)),
            repeat_skips=int(getattr(behavior_ai, "repeat_skips", 0)),
            archetype_summary=arch_summary,
            logic_model_summary=(
                behavior_ai.logic_model_summary()
                if hasattr(behavior_ai, "logic_model_summary")
                else ""
            ),
            live_market_summary=(
                self._format_live_market_summary(self.market_learner, catalog)
                if self.market_learner is not None
                else ""
            ),
        )

    @staticmethod
    def _format_live_market_summary(learner: Any, catalog: PriceCatalog) -> str:
        rep = learner.summary_report(catalog)
        line = str(rep.get("summary_line") or "")
        beh = str(rep.get("behavior_summary") or "")
        return f"{line}\n  {beh}".strip() if beh else line


def _resolve_items_from_fragment(fragment: str, catalog: PriceCatalog) -> list[tuple[FruitItem, int]]:
    """Resolve fruit/skin/gamepass names + optional '2x' quantities from a text fragment."""
    if not fragment:
        return []
    alias_map = dict(catalog.alias_map())
    if not alias_map:
        for it in catalog.all_items():
            alias_map[it.name.lower()] = it
            alias_map[it.slug.lower()] = it
    if not alias_map:
        return []
    # Sort aliases longest-first so 'hellfire gas' matches before 'gas', 'west dragon' before 'dragon'
    sorted_aliases = sorted(alias_map.keys(), key=len, reverse=True)
    parts = re.split(r"[,+/&]|\band\b", fragment, flags=re.I)
    found: Counter = Counter()
    by_slug: dict[str, FruitItem] = {}

    for part in parts:
        p_clean = part.strip().lower()
        if not p_clean:
            continue
        qty = 1
        m_qty = re.search(r"\b(\d+)\s*[x×]\b|\b[x×]\s*(\d+)\b", p_clean)
        if m_qty:
            qty = max(1, min(10, int(m_qty.group(1) or m_qty.group(2) or 1)))
        for al in sorted_aliases:
            if len(al) < 3:
                continue
            if re.search(rf"(?<![a-z0-9]){re.escape(al)}(?![a-z0-9])", p_clean):
                it = alias_map[al]
                found[it.slug] += qty
                by_slug[it.slug] = it
                p_clean = re.sub(rf"(?<![a-z0-9]){re.escape(al)}(?![a-z0-9])", " ", p_clean)
    return [(by_slug[sl], cnt) for sl, cnt in found.items()]


def _ollama_first_model(timeout_sec: float = 2.5) -> str | None:
    """Return the preferred installed Ollama model name (or None if unavailable)."""
    import httpx

    tags_r = httpx.get("http://127.0.0.1:11434/api/tags", timeout=timeout_sec)
    if tags_r.status_code != 200:
        return None
    models = (tags_r.json() or {}).get("models") or []
    if not models:
        return None
    names = [str(m.get("name") or "").strip() for m in models if m.get("name")]
    if not names:
        return None
    for nm in names:
        if "coder" in nm.lower():
            return nm
    return names[0]


def build_sanitized_coach_prompt(
    opportunities: list[HuntOpportunity],
    report: SelfLearningReport,
    strategy: str = "balanced",
) -> str:
    """
    Build a 100% privacy-sanitized JSON-mode prompt for Local Ollama (127.0.0.1:11434).
    Strictly excludes usernames, player handles, account IDs, and file paths.
    """
    top_lines = [
        f"- {o.ad_text}"
        for o in opportunities[:3]
    ]
    return (
        "You are a Blox Fruits (Roblox game) trade copywriter. All fruit names are in-game items, NOT real food.\n"
        "RULES:\n"
        "- Use ONLY the exact trades from 'Trades to advertise' below; DO NOT invent other fruit pairs.\n"
        "- NEVER include internal percentages, EGP, WIN%, or Accept% inside the ads or chat messages.\n"
        "- DO NOT suggest offering DO-NOT-OFFER (No-Space) items or underpaying DO-NOT-LOWBALL targets.\n"
        "- Never output usernames, player handles, account IDs, or file paths.\n\n"
        f"Strategy: {strategy}\n"
        f"Best offer appeal items: {', '.join(report.fastest_closing_fruits) or 'N/A'}\n"
        f"DO NOT OFFER (Opponent No-Space): {', '.join(report.most_saturated_fruits) or 'None'}\n"
        f"DO NOT LOWBALL targets: {', '.join(report.strict_value_targets) or 'None'}\n"
        "Trades to advertise:\n"
        + ("\n".join(top_lines) if top_lines else "- None yet (scan Treasure bag with F5 first).")
        + '\n\nReturn ONLY valid JSON matching:\n'
        '{"discord_ads": ["ad 1", "ad 2"], "chat_replies": ["friendly opener in roblox", "polite firm counter in roblox"], "focus_note": "one concise tip"}'
    )


def generate_built_in_coach_plan(
    opportunities: list[HuntOpportunity],
    report: SelfLearningReport,
    strategy: str = "balanced",
) -> str:
    """Instant, zero-latency built-in strategic plan grounded in live market & behavioral stats."""
    lines: list[str] = [f"🧠 Built-In AI Trading Plan (Strategy: {strategy})"]
    if opportunities:
        top = opportunities[0]
        egp_s = f" (~+{top.fair_egp:.1f} EGP)" if top.fair_egp is not None else ""
        lines.append(
            f"1) Best Immediate Play: {top.ad_text} -> +{format_value(top.profit_bfv)} "
            f"({top.profit_pct:.0f}% WIN{egp_s} • {top.accept_prob * 100:.0f}% Accept)"
        )
        if len(opportunities) >= 2:
            alts = "; ".join(
                f"{o.ad_text} (+{format_value(o.profit_bfv)})" for o in opportunities[1:3]
            )
            lines.append(f"2) Backup Targets: {alts}")
    else:
        lines.append("1) Best Immediate Play: Scan your Treasure bag (F5) or switch to your stocked profile.")

    lines.append(
        f"3) Closing Edge: Sweet-spot WIN bucket is {report.best_win_bucket}. "
        + (
            f"Offer {', '.join(report.fastest_closing_fruits[:3])} first (highest Ready! appeal)."
            if report.fastest_closing_fruits
            else ""
        )
    )
    avoids: list[str] = []
    if report.most_saturated_fruits:
        avoids.append(f"No-Space prone: {', '.join(report.most_saturated_fruits[:3])}")
    if report.strict_value_targets:
        avoids.append(f"Never lowball: {', '.join(report.strict_value_targets[:3])}")
    if avoids:
        lines.append(f"4) Trap Avoidance: {' • '.join(avoids)}")
    if report.live_market_summary:
        lines.append(f"5) Live Crowd Intel: {report.live_market_summary}")
    return "\n".join(lines)


def _build_arabic_tactical_tip(report: SelfLearningReport) -> str:
    """Deterministic Egyptian Arabic tactical tip grounded strictly in telemetry (zero hallucination)."""
    parts: list[str] = []
    if report.fastest_closing_fruits:
        parts.append(f"ابدأ بعرض {', '.join(report.fastest_closing_fruits[:2])} لأن قبولهم أسرع في نطاق {report.best_win_bucket}.")
    if report.most_saturated_fruits:
        parts.append(f"تجنّب عرض {', '.join(report.most_saturated_fruits[:3])} (مرفوضة غالباً بسبب No Space).")
    if report.strict_value_targets:
        parts.append(f"أصحاب {', '.join(report.strict_value_targets[:2])} فاهمين السعر — لا تبعث لهم عروض منخفضة.")
    if report.seat_bounces >= 2:
        parts.append(f"تم رصد {report.seat_bounces} نطّات سريعة: قرّب قيمة عرضك أولاً قبل الضغط.")
    return " ".join(parts) or f"التزم بنطاق {report.best_win_bucket} للوصول لأسرع قبول."


def ask_local_ai_coach_ollama(
    opportunities: list[HuntOpportunity],
    report: SelfLearningReport,
    strategy: str = "balanced",
    timeout_sec: float = 45.0,
) -> tuple[bool, str]:
    """Query local Ollama at 127.0.0.1:11434 for ready trade ads, chat replies & Arabic coaching."""
    built_in = generate_built_in_coach_plan(opportunities, report, strategy=strategy)
    ar_tip = _build_arabic_tactical_tip(report)
    try:
        import httpx

        model_name = _ollama_first_model(timeout_sec=2.5)
        if not model_name:
            return False, f"{built_in}\n• نصيحة سريعة: {ar_tip}\n\n[Ollama offline or no models — built-in engine active]"
        prompt = build_sanitized_coach_prompt(opportunities, report, strategy=strategy)
        gen_r = httpx.post(
            "http://127.0.0.1:11434/api/generate",
            json={
                "model": model_name,
                "prompt": prompt,
                "format": "json",
                "stream": False,
                "think": False,
                "options": {"num_predict": 260, "temperature": 0.2},
            },
            timeout=timeout_sec,
        )
        if gen_r.status_code != 200:
            return False, f"{built_in}\n• نصيحة سريعة: {ar_tip}\n\n[Ollama HTTP {gen_r.status_code} — built-in engine active]"
        raw = str((gen_r.json() or {}).get("response") or "").strip()
        if not raw:
            return False, f"{built_in}\n• نصيحة سريعة: {ar_tip}\n\n[Ollama empty response — built-in engine active]"

        formatted_lines: list[str] = []
        try:
            obj = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            obj = None
        if isinstance(obj, dict):
            ads = [str(x).strip() for x in (obj.get("discord_ads") or []) if str(x).strip()]
            chats = [str(x).strip() for x in (obj.get("chat_replies") or []) if str(x).strip()]
            note = str(obj.get("focus_note") or "").strip()
            if ads:
                formatted_lines.append("1) Discord / BFV Hub Trade Ads (Copy-Paste):")
                for a in ads[:2]:
                    formatted_lines.append(f"   • {a}")
            if chats:
                formatted_lines.append("2) In-Game Roblox Chat Replies:")
                for c in chats[:2]:
                    formatted_lines.append(f"   • {c}")
            if note:
                formatted_lines.append(f"3) Focus Note: {note}")
            formatted_lines.append(f"4) نصيحة سريعة: {ar_tip}")
        else:
            formatted_lines.append(raw)
            formatted_lines.append(f"نصيحة سريعة: {ar_tip}")

        return True, f"{built_in}\n\n--- 🤖 Local Ollama ({model_name}): Ads & Chat Replies ---\n" + "\n".join(formatted_lines)
    except Exception as exc:
        return False, f"{built_in}\n• نصيحة سريعة: {ar_tip}\n\n[Ollama skipped ({type(exc).__name__}) — built-in engine active]"


def _parse_pasted_trade_ads_regex(text: str, catalog: PriceCatalog) -> list[ParsedTradeListing]:
    listings: list[ParsedTradeListing] = []
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or len(line) < 4:
            continue
        low = line.lower()
        offer_part = ""
        want_part = ""

        m_lf = re.search(r"\b(?:lf|looking\s+for|want(?:ing)?|w\s*:)\s+(.+?)\s+\b(?:offering|have|h\s*:|for)\s+(.+)", line, re.I)
        m_tr = re.search(r"^(?:trading|offering|have|h\s*:|my)\s+(.+?)\s+(?:for|lf|want(?:ing)?|w\s*:|->|=>)\s+(.+)", line, re.I)
        m_arrow = re.split(r"\s*(?:->|=>|\bfor\b)\s*", line, maxsplit=1, flags=re.I)

        if m_lf and ("offering" in low or "have" in low or "h:" in low):
            want_part, offer_part = m_lf.group(1), m_lf.group(2)
        elif m_tr:
            offer_part, want_part = m_tr.group(1), m_tr.group(2)
        elif len(m_arrow) == 2:
            offer_part, want_part = m_arrow[0], m_arrow[1]
        else:
            continue

        they_offer = _resolve_items_from_fragment(offer_part, catalog)
        they_want = _resolve_items_from_fragment(want_part, catalog)
        if they_offer and they_want:
            listings.append(
                ParsedTradeListing(
                    they_offer=they_offer,
                    they_want=they_want,
                    mode="perm" if "perm" in low else "physical",
                    posted_at="pasted",
                    raw_text=line,
                )
            )
    return listings


def parse_pasted_trade_ads_with_ollama(
    text: str,
    catalog: PriceCatalog,
    timeout_sec: float = 14.0,
) -> tuple[list[ParsedTradeListing], str]:
    """
    Hybrid Trade Ad Parser:
      1) Fast 0ms Regex parser
      2) Local Ollama JSON fallback when Regex finds 0 listings (handles Arabic, Franco-Arabic,
         abbreviations & casual Discord/chat phrasing), strictly validating every fruit against `catalog`.
    """
    clean_text = (text or "").strip()
    if not clean_text or len(clean_text) < 4:
        return [], "empty"

    fast = _parse_pasted_trade_ads_regex(clean_text, catalog)
    if fast:
        return fast, "regex"

    try:
        import httpx

        model_name = _ollama_first_model(timeout_sec=2.0)
        if not model_name:
            return [], "offline"

        names_sample = ", ".join(it.name for it in catalog.all_items()[:80])
        prompt = (
            "Extract Blox Fruits trade listings from the text below (may be Arabic, Franco-Arabic, or slang).\n"
            "Normalize fruit/gamepass names to official English names (e.g. 'فينوم'->'Venom', 'دوج'->'Dough', "
            "'بودا'->'Buddha', 'كيتسوني'/'كيت'->'Kitsune', 'تريكس'->'T-Rex', 'جاس'->'Gas', 'بورتال'->'Portal', "
            "'دراجون'->'West Dragon', 'leo'/'تيجر'->'Tiger', 'perm'/'دائم' sets mode='perm').\n"
            f"Valid item names include: {names_sample}\n"
            'Return ONLY valid JSON: {"listings": [{"offer": ["Name"], "want": ["Name"], "mode": "physical"}]}.\n'
            "Use 'offer' for what the poster HAS/GIVES, and 'want' for what the poster WANTS/LF.\n"
            "If text contains no trade, return {\"listings\": []}.\n\n"
            f"Text:\n{clean_text[:900]}"
        )
        gen_r = httpx.post(
            "http://127.0.0.1:11434/api/generate",
            json={
                "model": model_name,
                "prompt": prompt,
                "format": "json",
                "stream": False,
                "think": False,
                "options": {"num_predict": 260, "temperature": 0.1},
            },
            timeout=timeout_sec,
        )
        if gen_r.status_code != 200:
            return [], f"http_{gen_r.status_code}"

        raw_resp = str((gen_r.json() or {}).get("response") or "").strip()
        data = json.loads(raw_resp)
        raw_rows = data.get("listings") if isinstance(data, dict) else None
        if not isinstance(raw_rows, list):
            return [], f"ollama:{model_name}:empty"

        out: list[ParsedTradeListing] = []
        for row in raw_rows[:12]:
            if not isinstance(row, dict):
                continue
            off_raw = row.get("offer") or []
            want_raw = row.get("want") or []
            if not isinstance(off_raw, list) or not isinstance(want_raw, list):
                continue
            off_frag = " + ".join(str(x) for x in off_raw if x)
            want_frag = " + ".join(str(x) for x in want_raw if x)
            they_offer = _resolve_items_from_fragment(off_frag, catalog)
            they_want = _resolve_items_from_fragment(want_frag, catalog)
            if they_offer and they_want:
                m_str = "perm" if str(row.get("mode") or "").lower().startswith("perm") else "physical"
                out.append(
                    ParsedTradeListing(
                        they_offer=they_offer,
                        they_want=they_want,
                        mode=m_str,
                        posted_at="ollama-parsed",
                        raw_text=clean_text[:120],
                    )
                )
        return out, f"ollama:{model_name}"
    except Exception as exc:
        return [], f"error:{type(exc).__name__}"
