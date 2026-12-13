"""AI Win Hunter, Live/Pasted Listings Matcher, and Closed-Loop Self-Learning."""
from __future__ import annotations

import json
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
from .models import CashBenchmark, FruitItem, compute_cash_valuation, format_value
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
class ParsedTradeListing:
    they_offer: list[tuple[FruitItem, int]]
    they_want: list[tuple[FruitItem, int]]
    mode: str = "physical"
    posted_at: str = ""
    url: str = ""
    raw_text: str = ""

    def offer_text(self) -> str:
        return " + ".join(
            (f"{cnt}x {it.name}" if cnt > 1 else it.name) for it, cnt in self.they_offer
        ) or "—"

    def want_text(self) -> str:
        return " + ".join(
            (f"{cnt}x {it.name}" if cnt > 1 else it.name) for it, cnt in self.they_want
        ) or "—"


@dataclass
class TradeListingMatch:
    listing: ParsedTradeListing
    status: str  # "CAN_DO_NOW" | "NEAR_MATCH" | "MISSING_ITEMS"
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


@dataclass
class SelfLearningReport:
    best_win_bucket: str
    fastest_closing_fruits: list[str] = field(default_factory=list)
    most_saturated_fruits: list[str] = field(default_factory=list)
    market_validation_summary: str = "Insufficient history yet"
    learned_samples: int = 0
    weights_summary: dict[str, float] = field(default_factory=dict)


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
                self.samples = max(0, int(raw.get("samples", 0) or 0))
                self.last_validation_note = str(raw.get("last_validation_note") or "Insufficient history yet")
        except Exception:
            pass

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
        except Exception:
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

    def __init__(self, weights_path: Path | str) -> None:
        self.weights = AIHunterWeightsStore(weights_path)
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

            # Bounded DFS (up to 180 combos per target)
            found_cands: list[tuple[list[tuple[FruitItem, int]], int, int]] = []

            def _dfs(idx: int, slots_left: int, cur_val: int, cur_beli: int, chosen: list[tuple[FruitItem, int]]) -> None:
                if len(found_cands) >= 180:
                    return
                if chosen and min_offer <= cur_val <= max_offer:
                    found_cands.append((list(chosen), cur_val, cur_beli))
                if slots_left <= 0 or idx >= len(sub):
                    return
                it, max_q, val, beli = sub[idx]
                max_take = min(max_q, slots_left)
                for cnt in range(max_take, 0, -1):
                    nv = cur_val + val * cnt
                    if nv > max_offer:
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

    def parse_live_trades_payload(self, html_or_rsc: str, catalog: PriceCatalog) -> list[ParsedTradeListing]:
        """Extract trade listings from decoded RSC or HTML text if present."""
        if not html_or_rsc:
            return []
        rsc = _decode_rsc(html_or_rsc)
        blob = rsc if rsc else html_or_rsc
        listings: list[ParsedTradeListing] = []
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
                    )
                )
        return listings

    def fetch_live_trade_listings(
        self,
        catalog: PriceCatalog,
        *,
        cooldown_sec: float = 60.0,
        timeout_sec: float = 8.0,
        force: bool = False,
    ) -> tuple[list[ParsedTradeListing], str]:
        """
        Read-only fetch of https://bloxfruitsvalues.com/trades with >= 60s cooldown and no cookies.
        Gracefully degrades to Quick Paste + Bag Hunter if /trades is JS-rendered or rate-limited.
        """
        now = time.monotonic()
        with self._lock:
            if not force and self._live_cache_ts > 0 and (now - self._live_cache_ts) < max(60.0, cooldown_sec):
                rem = int(max(1.0, max(60.0, cooldown_sec) - (now - self._live_cache_ts)))
                return list(self._live_cache_listings), f"{self._live_cache_status} (cooldown {rem}s)"

        try:
            import httpx

            resp = httpx.get(
                "https://bloxfruitsvalues.com/trades",
                timeout=timeout_sec,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0"},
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

    def match_listings_to_bag(
        self,
        listings: list[ParsedTradeListing],
        *,
        stock: dict[str, int],
        bench: CashBenchmark | None = None,
        behavior_ai: TradeBehaviorAI | None = None,
        win_only: bool = True,
        can_do_only: bool = False,
        beli_ok_only: bool = False,
    ) -> list[TradeListingMatch]:
        """Match parsed listings against the active account's bag and rank by EV."""
        bag = Counter({str(k): max(0, int(v or 0)) for k, v in (stock or {}).items() if int(v or 0) > 0})
        matches: list[TradeListingMatch] = []

        for lst in listings:
            mode = lst.mode
            need_counts = Counter()
            for it, cnt in lst.they_want:
                need_counts[it.slug] += max(1, cnt)

            missing: list[tuple[FruitItem, int]] = []
            missing_units = 0
            item_by_slug = {it.slug: it for it, _ in lst.they_want}
            for sl, req in need_counts.items():
                have = bag.get(sl, 0)
                if have < req:
                    diff_q = req - have
                    missing_units += diff_q
                    missing.append((item_by_slug[sl], diff_q))

            if missing_units == 0:
                status = "CAN_DO_NOW"
            elif missing_units == 1:
                status = "NEAR_MATCH"
            else:
                status = "MISSING_ITEMS"

            if can_do_only and status != "CAN_DO_NOW":
                continue

            they_offer_bfv = sum(it.value_for_mode(mode) * cnt for it, cnt in lst.they_offer)
            they_want_bfv = sum(it.value_for_mode(mode) * cnt for it, cnt in lst.they_want)
            prof = they_offer_bfv - they_want_bfv
            if win_only and prof <= 0:
                continue

            prof_pct = (prof / float(they_offer_bfv)) * 100.0 if they_offer_bfv > 0 else 0.0
            they_offer_beli = sum((_trade_beli_price(it) if mode == "physical" else 0) * cnt for it, cnt in lst.they_offer)
            they_want_beli = sum((_trade_beli_price(it) if mode == "physical" else 0) * cnt for it, cnt in lst.they_want)
            all_items = [it for it, _ in lst.they_offer] + [it for it, _ in lst.they_want]
            lim = _beli_limit_for_items(all_items, mode=mode)
            b_pct, b_ok = compute_beli_diff_pct(they_want_beli, they_offer_beli, max_diff_pct=lim)
            if beli_ok_only and not b_ok:
                continue

            weak_items = [it.name for it, _ in lst.they_offer if it.is_weak()]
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
                behavior_ai.bucket_accept_prob(max(1.0, prof_pct), lst.they_offer[0][0].slug)
                if (behavior_ai is not None and lst.they_offer)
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

        matches.sort(key=lambda m: (0 if m.status == "CAN_DO_NOW" else (1 if m.status == "NEAR_MATCH" else 2), -m.ev_score))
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
        )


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


def build_sanitized_coach_prompt(
    opportunities: list[HuntOpportunity],
    report: SelfLearningReport,
    strategy: str = "balanced",
) -> str:
    """
    Build a 100% privacy-sanitized summary prompt for optional Local Ollama (127.0.0.1:11434).
    Strictly excludes usernames, user_ids, file paths, and secrets.
    """
    top_lines = [
        f"- {o.ad_text} (WIN +{format_value(o.profit_bfv)}, {o.profit_pct:.1f}%, Accept {o.accept_prob * 100:.0f}%)"
        for o in opportunities[:5]
    ]
    return (
        "You are a concise Blox Fruits trading strategist. Give a short 4-bullet daily trading plan.\n"
        f"Strategy: {strategy}\n"
        f"Best WIN bucket: {report.best_win_bucket}\n"
        f"Fastest closing fruits: {', '.join(report.fastest_closing_fruits) or 'N/A'}\n"
        f"Most saturated (No Space) fruits: {', '.join(report.most_saturated_fruits) or 'N/A'}\n"
        "Top 5 bag opportunities:\n"
        + ("\n".join(top_lines) if top_lines else "- No opportunities scanned yet.")
    )


def ask_local_ai_coach_ollama(
    opportunities: list[HuntOpportunity],
    report: SelfLearningReport,
    strategy: str = "balanced",
    timeout_sec: float = 12.0,
) -> tuple[bool, str]:
    """Query local Ollama at 127.0.0.1:11434 with a sanitized summary only."""
    try:
        import httpx

        tags_r = httpx.get("http://127.0.0.1:11434/api/tags", timeout=2.5)
        if tags_r.status_code != 200:
            return False, "Local Ollama is not running on 127.0.0.1:11434."
        models = (tags_r.json() or {}).get("models") or []
        if not models:
            return False, "Local Ollama has no installed models."
        model_name = str(models[0].get("name") or "")
        prompt = build_sanitized_coach_prompt(opportunities, report, strategy=strategy)
        gen_r = httpx.post(
            "http://127.0.0.1:11434/api/generate",
            json={"model": model_name, "prompt": prompt, "stream": False},
            timeout=timeout_sec,
        )
        if gen_r.status_code != 200:
            return False, f"Ollama returned HTTP {gen_r.status_code}."
        reply = str((gen_r.json() or {}).get("response") or "").strip()
        return (True, reply) if reply else (False, "Ollama returned an empty response.")
    except Exception as exc:
        return False, f"Local Ollama unavailable ({type(exc).__name__})."
