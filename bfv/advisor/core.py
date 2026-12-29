from __future__ import annotations

import math
from collections import Counter
from typing import TYPE_CHECKING, Any

from ..models import CashBenchmark, DetectedFruit, FruitItem, classify_trend_risk, format_value
from ..scraper import PriceCatalog
from .beli_rules import (
    TradeAdvice,
    TradePattern,
    _beli_limit_for_items,
    _is_special_item,
    _trade_beli_price,
    compute_beli_diff_pct,
)
from .inventory import InventoryTracker
from .roadmap import RoadmapMixin
from .tactical_ai import TacticalAIMixin

if TYPE_CHECKING:
    from ..behavior_ai import TradeBehaviorAI

# Candidate tuple:
# ([(FruitItem, cnt)], add_val, add_beli, slots_used, extras_score, hot_penalty, has_special, max_unit_val)
_Cand = tuple[list[tuple[FruitItem, int]], int, int, int, int, int, bool, int]


class TradeAdvisor(RoadmapMixin, TacticalAIMixin):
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
            for it, _cnt in p.items:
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
                elif strat == "guaranteed_win" and it.is_weak():
                    s += 0.6
            if strat == "sell_liquidate" and sum(c for _, c in p.items) >= 2:
                s += 1.0
            if strat == "upgrade_ladder" and p.target_item is not None and p.target_item.slug.lower() == goal:
                s += 4.0
            if strat == "buy_accumulate" and their_list and any((d.item.slug.lower() in buy_set) or d.item.is_hot() for d in their_list):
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
                        "YOUR OPENING OFFERS (Chat OFF • Put first, see theirs):"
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
