from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..models import CashBenchmark, DetectedFruit, FruitItem, compute_cash_valuation, format_value
from .beli_rules import (
    TradeAdvice,
    TradePattern,
    TradeVerdict,
    _beli_limit_for_items,
    _is_special_item,
    _trade_beli_price,
    compute_beli_diff_pct,
)

if TYPE_CHECKING:
    from ..behavior_ai import RealTimeBehaviorState


class TacticalAIMixin:
    """Target reachability, opponent intent, downgrade trap detection, and tactical AI scoring."""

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
