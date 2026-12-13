from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .models import DetectedFruit, FruitItem

# Profit-% buckets for learning human acceptance elasticity (never below >0% WIN!)
# (bucket_id, min_win_pct, max_win_pct, prior_accept_prob, midpoint_pay_ratio)
WIN_BUCKETS: tuple[tuple[str, float, float, float, float], ...] = (
    ("tight_4_10", 0.1, 10.0, 0.72, 0.92),
    ("sweet_10_17", 10.0, 17.0, 0.56, 0.86),
    ("strong_17_25", 17.0, 25.0, 0.30, 0.80),
    ("greedy_25_plus", 25.0, 99.0, 0.14, 0.73),
)


def _bucket_for_win_pct(win_pct: float) -> tuple[str, float, float]:
    for bid, lo, hi, prior_p, pay_r in WIN_BUCKETS:
        if win_pct < hi:
            return bid, prior_p, pay_r
    bid, _, _, prior_p, pay_r = WIN_BUCKETS[-1]
    return bid, prior_p, pay_r


@dataclass
class _PitchSnapshot:
    sig: tuple
    your_slugs: list[str]
    their_slugs: list[str]
    their_top_slug: str
    your_total: int
    their_total: int
    win_pct: float
    beli_ok: bool
    first_seen_mono: float
    last_seen_mono: float
    their_clicked_ready: bool = False


@dataclass
class ActiveSessionState:
    in_trade: bool = False
    started_mono: float = 0.0
    first_their_offer_mono: float = 0.0
    last_table_change_mono: float = 0.0
    last_table_sig: tuple = ()
    last_their_sig: tuple = ()
    their_change_count: int = 0
    last_their_slots: int = 0
    last_your_total: int = 0
    last_their_total: int = 0
    last_beli_ok: bool = True
    last_their_ready: bool = False
    opener_slugs: list[str] = field(default_factory=list)
    opener_total: int = 0
    their_peak_total: int = 0
    offered_slugs_ever: set[str] = field(default_factory=set)
    full_slugs_this_trade: set[str] = field(default_factory=set)
    pitches: dict[tuple, _PitchSnapshot] = field(default_factory=dict)
    current_pitch_sig: tuple | None = None


class TradeBehaviorAI:
    """
    Online Behavioral Contextual-Bandit & Bayesian Conversion Learner (`cache/trade_behavior_ai.json`).

    Learns directly from real human opponent reactions & trade sessions:
      1) Opponent Acceptance Curve (by Win% bucket & target fruit): learns the exact sweet-spot
         discount where real players click `Ready!` / complete trades instead of jumping/cancelling!
      2) Fruit Psychological Appeal (`appeal`): which offered fruits trigger human `Ready!` fastest.
      3) Server Storage Saturation (`no_space`): which fruits most players already hold at max capacity,
         automatically pushing high-collision fruits down so combos enter on the first click!
      4) Opener Magnetism: which opening fruits attract the biggest counter-offers when Chat is OFF.
      5) Personal Keep/Spend Preference: adapts when you press Alt+X or pick another pattern.

    HARD SAFETY INVARIANT:
      Never overrides W/F/L math or Beli caps — ONLY optimizes conversion & EV strictly among WIN combos!
    """

    DECAY = 0.985  # Gentle recency weighting so market meta shifts adapt naturally over weeks

    def __init__(self, save_path: Path | str) -> None:
        self.save_path = Path(save_path)
        self.save_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

        # Aggregated compact Bayesian stats (< 25 KB on disk forever!)
        self.total_sessions: int = 0
        self.ready_wins: int = 0
        self.completed_wins: int = 0
        self.rejected_pitches: int = 0

        # Global bucket stats: bucket_id -> {"pos": float, "neg": float}
        self.bucket_stats: dict[str, dict[str, float]] = {}
        # Per-target bucket stats: target_slug -> {bucket_id: {"pos": float, "neg": float}}
        self.target_buckets: dict[str, dict[str, dict[str, float]]] = {}
        # Per-fruit appeal when YOU offer it: slug -> {"pos": float, "neg": float}
        self.fruit_appeal: dict[str, dict[str, float]] = {}
        # Per-fruit opponent storage-full collision rate: slug -> {"full": float, "tries": float}
        self.no_space_stats: dict[str, dict[str, float]] = {}
        # Opener magnetism: slug -> {"ratio_sum": float, "count": float}
        self.opener_stats: dict[str, dict[str, float]] = {}
        # User personal keep bias (>0 means user prefers keeping it, <0 prefers spending it)
        self.user_keep_bias: dict[str, float] = {}
        # Rolling compact log of last 120 episodes for diagnostics/audit
        self.recent_episodes: list[dict] = []

        self._session = ActiveSessionState()
        self.load()

    # ------------------------------------------------------------------
    # Persistence (Atomic, bounded < 25 KB)
    # ------------------------------------------------------------------

    def load(self) -> None:
        if not self.save_path.exists():
            return
        try:
            raw = json.loads(self.save_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            with self._lock:
                self.total_sessions = int(raw.get("total_sessions", 0))
                self.ready_wins = int(raw.get("ready_wins", 0))
                self.completed_wins = int(raw.get("completed_wins", 0))
                self.rejected_pitches = int(raw.get("rejected_pitches", 0))
                self.bucket_stats = dict(raw.get("bucket_stats", {}))
                self.target_buckets = dict(raw.get("target_buckets", {}))
                self.fruit_appeal = dict(raw.get("fruit_appeal", {}))
                self.no_space_stats = dict(raw.get("no_space_stats", {}))
                self.opener_stats = dict(raw.get("opener_stats", {}))
                self.user_keep_bias = {
                    str(k): float(v) for k, v in raw.get("user_keep_bias", {}).items()
                }
                self.recent_episodes = list(raw.get("recent_episodes", []))[-120:]
        except Exception:
            pass

    def save(self) -> None:
        with self._lock:
            payload = {
                "updated_at": round(time.time(), 2),
                "total_sessions": self.total_sessions,
                "ready_wins": self.ready_wins,
                "completed_wins": self.completed_wins,
                "rejected_pitches": self.rejected_pitches,
                "bucket_stats": self.bucket_stats,
                "target_buckets": self.target_buckets,
                "fruit_appeal": self.fruit_appeal,
                "no_space_stats": self.no_space_stats,
                "opener_stats": self.opener_stats,
                "user_keep_bias": {
                    k: round(v, 4) for k, v in self.user_keep_bias.items() if abs(v) >= 0.03
                },
                "recent_episodes": self.recent_episodes[-120:],
            }
        try:
            tmp = self.save_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.save_path)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Live Trade Observation Hooks (0.02ms per frame!)
    # ------------------------------------------------------------------

    def observe_trade_tick(
        self,
        your_offer: list[DetectedFruit],
        their_offer: list[DetectedFruit],
        mode: str,
        beli_ok: bool,
        their_ready: bool,
    ) -> None:
        now = time.monotonic()
        with self._lock:
            if not self._session.in_trade:
                self._session = ActiveSessionState(in_trade=True, started_mono=now)

            y_ver = [
                d for d in your_offer
                if d.method in {"hybrid", "ocr", "picker-verified"} or d.confidence >= 0.80
            ]
            t_ver = [
                d for d in their_offer
                if d.method in {"hybrid", "ocr"} or d.confidence >= 0.80
            ]

            y_tot = sum(d.total_value(mode) for d in y_ver)
            t_tot = sum(d.total_value(mode) for d in t_ver)
            y_s = tuple(sorted((d.item.slug, max(1, d.quantity)) for d in y_ver))
            t_s = tuple(sorted((d.item.slug, max(1, d.quantity)) for d in t_ver))

            if t_tot > 0 and self._session.first_their_offer_mono <= 0.0:
                self._session.first_their_offer_mono = now
            if t_s != self._session.last_their_sig:
                if t_s:
                    self._session.their_change_count += 1
                self._session.last_their_sig = t_s
            table_sig = (y_s, t_s)
            if table_sig != self._session.last_table_sig:
                self._session.last_table_sig = table_sig
                self._session.last_table_change_mono = now

            self._session.last_their_slots = sum(max(1, d.quantity) for d in t_ver)
            self._session.last_your_total = y_tot
            self._session.last_their_total = t_tot
            self._session.last_beli_ok = beli_ok
            self._session.last_their_ready = their_ready

            for d in y_ver:
                self._session.offered_slugs_ever.add(d.item.slug)

            if t_tot > self._session.their_peak_total:
                self._session.their_peak_total = t_tot

            # Track opening offer if user placed fruits BEFORE opponent placed anything
            if y_tot > 0 and t_tot == 0 and not self._session.opener_slugs:
                self._session.opener_slugs = sorted({d.item.slug for d in y_ver})
                self._session.opener_total = y_tot

            # Track concrete WIN/FAIR pitch where both sides have offers on the table
            if y_tot > 0 and t_tot > 0 and t_tot >= y_tot:
                y_slugs = sorted(d.item.slug for d in y_ver)
                t_slugs = sorted(d.item.slug for d in t_ver)
                top_their = max(t_ver, key=lambda d: d.unit_value(mode)).item.slug
                sig = (tuple(y_slugs), tuple(t_slugs))
                win_pct = ((t_tot - y_tot) / float(max(1, t_tot))) * 100.0

                ps = self._session.pitches.get(sig)
                if ps is None:
                    ps = _PitchSnapshot(
                        sig=sig,
                        your_slugs=list(set(y_slugs)),
                        their_slugs=list(set(t_slugs)),
                        their_top_slug=top_their,
                        your_total=y_tot,
                        their_total=t_tot,
                        win_pct=win_pct,
                        beli_ok=beli_ok,
                        first_seen_mono=now,
                        last_seen_mono=now,
                        their_clicked_ready=their_ready,
                    )
                    self._session.pitches[sig] = ps
                else:
                    ps.last_seen_mono = now
                    ps.beli_ok = ps.beli_ok or beli_ok
                    if their_ready:
                        ps.their_clicked_ready = True
                self._session.current_pitch_sig = sig

    def record_no_space(self, slug: str) -> None:
        """Called when opponent lacks storage for `slug` ('Receiver cannot receive...')."""
        if not slug:
            return
        with self._lock:
            if slug in self._session.full_slugs_this_trade:
                return
            self._session.full_slugs_this_trade.add(slug)
            self._session.offered_slugs_ever.add(slug)
            st = self.no_space_stats.setdefault(slug, {"full": 0.0, "tries": 0.0})
            st["full"] = round(st["full"] * self.DECAY + 1.0, 4)
            st["tries"] = round(st["tries"] * self.DECAY + 1.0, 4)
        self.save()

    def record_user_skip_preference(self, slug: str) -> None:
        """Called when user presses Alt+X manually (learns user prefers keeping/skipping this fruit)."""
        if not slug:
            return
        with self._lock:
            cur = self.user_keep_bias.get(slug, 0.0)
            self.user_keep_bias[slug] = max(-1.5, min(2.5, cur + 0.35))
        self.save()

    def record_user_pattern_choice(self, chosen_slugs: list[str], skipped_top_slugs: list[str]) -> None:
        """Called when user presses Alt+2..4 instead of #1 (learns personal combo preference)."""
        with self._lock:
            for s in chosen_slugs:
                self.user_keep_bias[s] = max(-1.5, min(2.5, self.user_keep_bias.get(s, 0.0) - 0.20))
            for s in skipped_top_slugs:
                if s not in chosen_slugs:
                    self.user_keep_bias[s] = max(-1.5, min(2.5, self.user_keep_bias.get(s, 0.0) + 0.15))
        self.save()

    def finalize_session(self, outcome: str = "") -> str | None:
        """
        Called when a trade finishes or closes (`outcome` in {'completed', 'cancelled', ''}).
        Updates Bayesian conversion curves, fruit appeal, no-space denominators, and opener stats!
        Returns a brief summary string if meaningful learning occurred.
        """
        with self._lock:
            sess = self._session
            if not sess.in_trade:
                return None
            self._session = ActiveSessionState(in_trade=False)

            had_activity = bool(sess.pitches or sess.offered_slugs_ever or sess.opener_slugs)
            if not had_activity:
                return None

            self.total_sessions += 1

            # 1) Update no-space denominators for fruits that entered cleanly WITHOUT hitting full!
            for slug in sess.offered_slugs_ever:
                if slug not in sess.full_slugs_this_trade:
                    st = self.no_space_stats.setdefault(slug, {"full": 0.0, "tries": 0.0})
                    st["full"] = round(st["full"] * self.DECAY, 4)
                    st["tries"] = round(st["tries"] * self.DECAY + 1.0, 4)

            # 2) Update Opener Magnetism if we opened first and opponent responded!
            if sess.opener_slugs and sess.opener_total > 0 and sess.their_peak_total > 0:
                ratio = min(3.0, sess.their_peak_total / float(max(1, sess.opener_total)))
                for slug in sess.opener_slugs:
                    ost = self.opener_stats.setdefault(slug, {"ratio_sum": 0.0, "count": 0.0})
                    ost["ratio_sum"] = round(ost["ratio_sum"] * self.DECAY + ratio, 4)
                    ost["count"] = round(ost["count"] * self.DECAY + 1.0, 4)

            # 3) Decay user keep biases gently so old habits don't freeze forever
            for k in list(self.user_keep_bias.keys()):
                self.user_keep_bias[k] *= 0.985

            # 4) Learn from human opponent reactions to concrete WIN pitches!
            learned_note: str | None = None
            is_completed = outcome == "completed"

            for ps in sess.pitches.values():
                dwell = ps.last_seen_mono - ps.first_seen_mono
                # Ignore transient 1-frame flickers unless opponent actually clicked Ready or trade completed
                if not ps.their_clicked_ready and not is_completed and dwell < 2.2:
                    continue
                if not ps.beli_ok and not ps.their_clicked_ready and not is_completed:
                    # Don't blame psychological appeal if Roblox's 40% Beli lock prevented clicking Accept!
                    continue

                bid, _, _ = _bucket_for_win_pct(ps.win_pct)
                tb_map = self.target_buckets.setdefault(ps.their_top_slug, {})

                if is_completed or ps.their_clicked_ready:
                    # Fast human Ready! (< 3.2s) earns an extra +0.35 instant-appeal bonus!
                    fast_bonus = 0.35 if (ps.last_seen_mono - ps.first_seen_mono) <= 3.2 else 0.0
                    weight = (2.0 if is_completed else 1.0) + fast_bonus
                    # Monotonic Bayesian update: if opponent accepted `win_pct`, they would ALSO accept
                    # even fairer/tighter offers (<= win_pct) with 0.5x spillover confidence!
                    for b_name, b_lo, b_hi, _, _ in WIN_BUCKETS:
                        gb = self.bucket_stats.setdefault(b_name, {"pos": 0.0, "neg": 0.0})
                        tb = tb_map.setdefault(b_name, {"pos": 0.0, "neg": 0.0})
                        if b_name == bid:
                            w_eff = weight
                        elif b_hi <= ps.win_pct:
                            w_eff = weight * 0.5
                        else:
                            continue
                        gb["pos"] = round(gb["pos"] * self.DECAY + w_eff, 4)
                        gb["neg"] = round(gb["neg"] * self.DECAY, 4)
                        tb["pos"] = round(tb["pos"] * self.DECAY + w_eff, 4)
                        tb["neg"] = round(tb["neg"] * self.DECAY, 4)
                    for s in ps.your_slugs:
                        fa = self.fruit_appeal.setdefault(s, {"pos": 0.0, "neg": 0.0})
                        fa["pos"] = round(fa["pos"] * self.DECAY + weight, 4)
                        fa["neg"] = round(fa["neg"] * self.DECAY, 4)
                    if is_completed:
                        self.completed_wins += 1
                    else:
                        self.ready_wins += 1
                    learned_note = (
                        f"🧠 AI Learned WIN Reaction ({ps.win_pct:.0f}% vs {ps.their_top_slug})"
                    )
                    self.recent_episodes.append(
                        {
                            "ts": int(time.time()),
                            "res": "completed" if is_completed else "their_ready",
                            "target": ps.their_top_slug,
                            "yours": ps.your_slugs,
                            "win_pct": round(ps.win_pct, 1),
                        }
                    )
                elif dwell >= 2.8:
                    # Monotonic Bayesian update: if opponent DECLINED `win_pct`, they would ALSO decline
                    # any greedier discount (>= win_pct)!
                    for b_name, b_lo, _, _, _ in WIN_BUCKETS:
                        gb = self.bucket_stats.setdefault(b_name, {"pos": 0.0, "neg": 0.0})
                        tb = tb_map.setdefault(b_name, {"pos": 0.0, "neg": 0.0})
                        if b_name == bid:
                            w_neg = 1.0
                        elif b_lo >= ps.win_pct:
                            w_neg = 0.65
                        else:
                            continue
                        gb["pos"] = round(gb["pos"] * self.DECAY, 4)
                        gb["neg"] = round(gb["neg"] * self.DECAY + w_neg, 4)
                        tb["pos"] = round(tb["pos"] * self.DECAY, 4)
                        tb["neg"] = round(tb["neg"] * self.DECAY + w_neg, 4)
                    for s in ps.your_slugs:
                        fa = self.fruit_appeal.setdefault(s, {"pos": 0.0, "neg": 0.0})
                        fa["pos"] = round(fa["pos"] * self.DECAY, 4)
                        fa["neg"] = round(fa["neg"] * self.DECAY + 0.65, 4)
                    self.rejected_pitches += 1
                    learned_note = (
                        f"🧠 AI Adjusted Strategy (opponent declined {ps.win_pct:.0f}% on {ps.their_top_slug})"
                    )
                    self.recent_episodes.append(
                        {
                            "ts": int(time.time()),
                            "res": "declined",
                            "target": ps.their_top_slug,
                            "yours": ps.your_slugs,
                            "win_pct": round(ps.win_pct, 1),
                        }
                    )

        self.save()
        return learned_note

    # ------------------------------------------------------------------
    # Fast Inference (< 0.04ms per candidate!) for TradeAdvisor
    # ------------------------------------------------------------------

    def fruit_full_prob(self, slug: str) -> float:
        """Estimated probability [0.0..0.85] that a random opponent is ALREADY full on `slug`."""
        with self._lock:
            st = self.no_space_stats.get(slug)
            if not st:
                return 0.08
            full_c = float(st.get("full", 0.0))
            tries_c = float(st.get("tries", 0.0))
            return min(0.85, (full_c + 0.30) / (tries_c + 3.8))

    def fruit_appeal_prob(self, slug: str, item: FruitItem | None = None) -> float:
        """Bayesian probability [0.15..0.92] that humans like receiving `slug` in a bundle."""
        prior_pos = 2.2
        prior_neg = 2.0
        if item is not None:
            if item.demand >= 8:
                prior_pos += 0.8
            elif 0 < item.demand <= 4:
                prior_neg += 0.6
        with self._lock:
            st = self.fruit_appeal.get(slug)
            pos = prior_pos + (float(st.get("pos", 0.0)) if st else 0.0)
            neg = prior_neg + (float(st.get("neg", 0.0)) if st else 0.0)
            return max(0.15, min(0.92, pos / (pos + neg)))

    def bucket_accept_prob(self, win_pct: float, target_slug: str = "") -> float:
        """Posterior probability that a human opponent clicks Ready! at `win_pct` profit for us."""
        bid, prior_p, _ = _bucket_for_win_pct(win_pct)
        prior_strength = 4.0
        p0 = prior_p * prior_strength
        n0 = (1.0 - prior_p) * prior_strength

        with self._lock:
            gb = self.bucket_stats.get(bid, {})
            g_pos = float(gb.get("pos", 0.0))
            g_neg = float(gb.get("neg", 0.0))

            t_pos = 0.0
            t_neg = 0.0
            if target_slug and target_slug in self.target_buckets:
                tb = self.target_buckets[target_slug].get(bid, {})
                t_pos = float(tb.get("pos", 0.0))
                t_neg = float(tb.get("neg", 0.0))

        # Blend global human psychology (0.5x) + target-specific psychology (1.5x)!
        pos = p0 + 0.5 * g_pos + 1.5 * t_pos
        neg = n0 + 0.5 * g_neg + 1.5 * t_neg
        return max(0.08, min(0.95, pos / (pos + neg)))

    def learned_pay_ratio(self, target_slug: str = "") -> float:
        """
        Return the optimal `your_total / their_total` WIN target ratio in [0.76, 0.93]
        maximizing Conversion-Weighted WIN Utility: `((1 - pay_r) + 0.06) * (P_accept ** 1.35)`.
        Starts at `0.86` (14% WIN sweet-spot) on cold start, then adapts per target fruit + live mood!
        """
        best_ratio = 0.86
        best_util = -1.0
        for _, lo, hi, _, pay_r in WIN_BUCKETS:
            mid_win_pct = (lo + min(hi, 34.0)) * 0.5
            p_acc = self.bucket_accept_prob(mid_win_pct, target_slug=target_slug)
            util = ((1.0 - pay_r) + 0.06) * (p_acc ** 1.35)
            if util > best_util:
                best_util = util
                best_ratio = pay_r
        _, mood_delta = self.live_opponent_profile()
        return max(0.75, min(0.94, best_ratio + mood_delta))

    def combo_conversion_ev(
        self,
        items: list[tuple[FruitItem, int]],
        profit: int,
        their_total: int,
        target_slug: str = "",
    ) -> float:
        """
        Compute Conversion-Weighted WIN Utility for a candidate bundle:
          Score = (Profit + 0.06 * TheirTotal) * (P_accept ** 1.35) * AppealFactor * SmoothEntry * UserPref
        Strictly > 0 ONLY for WIN trades (`profit > 0`); balances profit size against closing rate!
        """
        if profit <= 0 or their_total <= 0 or not items:
            return 0.0
        win_pct = (profit / float(their_total)) * 100.0
        p_acc = self.bucket_accept_prob(win_pct, target_slug=target_slug)

        appeals: list[float] = []
        smooth_no_space = 1.0
        pref_mult = 1.0
        with self._lock:
            keep_map = dict(self.user_keep_bias)

        for it, cnt in items:
            appeals.append(self.fruit_appeal_prob(it.slug, item=it))
            p_full = self.fruit_full_prob(it.slug)
            smooth_no_space *= (1.0 - 0.50 * p_full)
            kb = keep_map.get(it.slug, 0.0)
            if kb != 0.0:
                pref_mult *= max(0.55, min(1.35, 1.0 - 0.16 * kb * cnt))

        mean_appeal = sum(appeals) / len(appeals) if appeals else 0.5
        appeal_factor = 0.65 + 0.70 * mean_appeal  # ~[0.75 .. 1.29]
        effective_gain = float(profit) + 0.06 * float(their_total)
        return effective_gain * (p_acc ** 1.35) * appeal_factor * smooth_no_space * pref_mult

    def opener_magnetism_bonus(self, item: FruitItem) -> float:
        """Multiplier [0.80..1.35] for opening-offer fruit selection based on learned counter-offers."""
        p_full = self.fruit_full_prob(item.slug)
        with self._lock:
            ost = self.opener_stats.get(item.slug)
            kb = self.user_keep_bias.get(item.slug, 0.0)
        mag = 1.0
        if ost and float(ost.get("count", 0.0)) >= 1.0:
            avg_ratio = float(ost["ratio_sum"]) / float(ost["count"])
            mag = max(0.85, min(1.30, 0.85 + 0.30 * avg_ratio))
        pref = max(0.75, min(1.20, 1.0 - 0.12 * kb))
        return mag * (1.0 - 0.35 * p_full) * pref

    def live_opponent_profile(self, max_bag_top4_bfv: int = 0) -> tuple[str, float]:
        """
        Real-time Opponent Body-Language & Negotiation Profiler!
        Returns `(mood_badge_text, pay_ratio_delta)`:
          - `🔥 Eager Buyer`       -> `pay_ratio_delta = -0.03` (push for bigger +17..21% BFV WIN!)
          - `🧮 Calculator Check`  -> `pay_ratio_delta = +0.03` (nudge toward SAFE WIN before they leave!)
          - `🎭 Flexer / Showcase` -> warns not to waste time waiting
          - `🔄 Negotiator`        -> active multi-swap trader
        """
        now = time.monotonic()
        with self._lock:
            s = self._session
            if not s.in_trade or s.last_their_total <= 0:
                return "", 0.0

            stare_sec = (
                (now - s.last_table_change_mono)
                if s.last_table_change_mono > 0.0
                else 0.0
            )
            since_their_first = (
                (now - s.first_their_offer_mono)
                if s.first_their_offer_mono > 0.0
                else 0.0
            )
            first_delay = (
                (s.first_their_offer_mono - s.started_mono)
                if s.first_their_offer_mono > 0.0
                else 99.0
            )

            if s.last_their_ready and s.last_their_total > s.last_your_total > 0:
                return "✅ Ready on WIN!", 0.0

            # 1) Flexer: dumped 3-4 huge fruits (>=750M or >=3x your max 4-slot bag) & motionless >=9s
            unreach_thresh = max(600_000_000, max_bag_top4_bfv * 3) if max_bag_top4_bfv > 0 else 750_000_000
            if (
                s.last_their_slots >= 3
                and s.last_their_total >= unreach_thresh
                and s.their_change_count <= 1
                and since_their_first >= 9.0
                and not s.last_their_ready
            ):
                return "🎭 Likely Flexer", 0.0

            # 2) Calculator Checker: both offers on table, valid lock, staring motionless >= 8s without Ready!
            if (
                s.last_your_total > 0
                and s.last_their_total > 0
                and s.last_beli_ok
                and not s.last_their_ready
                and stare_sec >= 8.0
            ):
                return f"🧮 Checking Calc ({int(stare_sec)}s) → AI: safer offer", 0.03

            # 3) Active Negotiator: swapped fruits >= 3 times
            if s.their_change_count >= 3:
                return "🔄 Negotiator", 0.0

            # 4) Eager Buyer: dropped 1-2 clean fruits within 5.5s of trade opening & waiting!
            if first_delay <= 5.5 and s.last_their_slots <= 2 and stare_sec < 8.0:
                return "🔥 Eager Buyer", -0.03

            return "", 0.0

    def status_summary(self) -> str:
        with self._lock:
            tot_pos = self.completed_wins + self.ready_wins
            tot_pitches = tot_pos + self.rejected_pitches
            if self.total_sessions <= 0 and tot_pitches <= 0:
                return "AI Learning Ready (0 trades yet)"
            acc_s = f" • Accept {int(round(100.0 * tot_pos / tot_pitches))}%" if tot_pitches > 0 else ""
            return (
                f"Sessions: {self.total_sessions} • Wins/Ready: {tot_pos} • "
                f"Declines: {self.rejected_pitches}{acc_s}"
            )

    def record_hunter_feedback(
        self,
        target_slug: str,
        win_pct: float,
        offered_slugs: list[str],
        accepted: bool,
    ) -> None:
        """Record manual AI Hunter feedback ('✓ Worked' / '✕ Rejected') into TradeBehaviorAI."""
        bid, _, _ = _bucket_for_win_pct(win_pct)
        key_pos = "pos" if accepted else "neg"
        with self._lock:
            b = self.bucket_stats.setdefault(bid, {"pos": 0.0, "neg": 0.0})
            b[key_pos] = float(b.get(key_pos, 0.0)) + 1.0
            if target_slug:
                tb = self.target_buckets.setdefault(target_slug, {}).setdefault(
                    bid, {"pos": 0.0, "neg": 0.0}
                )
                tb[key_pos] = float(tb.get(key_pos, 0.0)) + 1.0
            for sl in offered_slugs:
                if sl:
                    fa = self.fruit_appeal.setdefault(sl, {"pos": 0.0, "neg": 0.0})
                    fa[key_pos] = float(fa.get(key_pos, 0.0)) + 0.5
            if accepted:
                self.completed_wins += 1
            else:
                self.rejected_pitches += 1
        self.save()
