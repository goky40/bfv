from __future__ import annotations

from collections import Counter

from ..models import DetectedFruit, FruitItem, format_value
from .beli_rules import (
    GoalRoadmap,
    TradeAdvice,
    TradePattern,
    _beli_limit_for_items,
    _is_special_item,
    _trade_beli_price,
    compute_beli_diff_pct,
)

_Cand = tuple[list[tuple[FruitItem, int]], int, int, int, int, int, bool, int]


class RoadmapMixin:
    """Upgrade target discovery, trade ladders, and goal roadmap methods for TradeAdvisor."""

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
