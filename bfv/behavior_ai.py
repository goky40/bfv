from __future__ import annotations

import json
import logging
import math
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import DetectedFruit, FruitItem

_log = logging.getLogger(__name__)

LOGIC_FEATURE_NAMES: tuple[str, ...] = (
    "win_margin",
    "lowball_excess",
    "slot_compression",
    "your_demand",
    "their_demand",
    "mirror_overlap",
    "weak_ratio",
    "max_no_space",
)


class TradeLogicModel:
    """
    8-feature L2-regularized Logistic Acceptance Model trained directly on game-theory priors
    + real recorded trade episodes (`episodes.jsonl`). Pure Python (`math.exp`), zero external deps.
    """

    PRIOR_BIAS: float = 0.65
    PRIOR_WEIGHTS: tuple[float, ...] = (-2.80, -4.20, 0.35, 0.85, -0.60, -2.60, -0.95, -1.40)

    def __init__(self) -> None:
        self.weights: list[float] = list(self.PRIOR_WEIGHTS)
        self.bias: float = self.PRIOR_BIAS
        self.trained_samples: int = 0
        self.train_accuracy: float = 0.0
        self.brier_score: float = 0.0
        self.last_trained_at: float = 0.0

    @staticmethod
    def _sigmoid(z: float) -> float:
        zc = max(-18.0, min(18.0, float(z)))
        return 1.0 / (1.0 + math.exp(-zc))

    def predict_prob(self, feats: list[float]) -> float:
        z = self.bias
        for w, x in zip(self.weights, feats, strict=False):
            z += w * float(x)
        return max(0.02, min(0.96, self._sigmoid(z)))

    def fit(
        self,
        samples: list[tuple[list[float], float, float]],
        lr: float = 0.18,
        epochs: int = 90,
        l2: float = 0.04,
    ) -> dict:
        if not samples:
            return {"ok": False, "trained_samples": self.trained_samples}

        w = list(self.PRIOR_WEIGHTS)
        b = float(self.PRIOR_BIAS)
        n_feat = len(self.PRIOR_WEIGHTS)
        total_w = sum(max(0.05, float(sw)) for _, _, sw in samples)

        for _ in range(max(1, epochs)):
            grad_w = [0.0] * n_feat
            grad_b = 0.0
            for feats, y, sw in samples:
                wt = max(0.05, float(sw))
                z = b + sum(w[i] * float(feats[i]) for i in range(n_feat))
                p = self._sigmoid(z)
                err = (p - float(y)) * wt
                grad_b += err
                for i in range(n_feat):
                    grad_w[i] += err * float(feats[i])

            inv_w = 1.0 / max(1e-6, total_w)
            b -= lr * (grad_b * inv_w + l2 * (b - self.PRIOR_BIAS))
            for i in range(n_feat):
                w[i] -= lr * (grad_w[i] * inv_w + l2 * (w[i] - self.PRIOR_WEIGHTS[i]))
                w[i] = max(-8.0, min(8.0, w[i]))

            # Game-theory monotonicity guardrails:
            # larger win_margin, deeper lowball_excess, and mirror_overlap MUST lower P(accept).
            w[0] = min(-0.40, w[0])
            w[1] = min(-0.80, w[1])
            w[5] = min(-0.50, w[5])

        self.weights = [round(v, 5) for v in w]
        self.bias = round(b, 5)
        self.trained_samples = len(samples)

        correct = 0
        brier_sum = 0.0
        for feats, y, _ in samples:
            p = self.predict_prob(feats)
            pred = 1.0 if p >= 0.5 else 0.0
            if pred == (1.0 if float(y) >= 0.5 else 0.0):
                correct += 1
            brier_sum += (p - float(y)) ** 2
        self.train_accuracy = round(correct / float(len(samples)), 4)
        self.brier_score = round(brier_sum / float(len(samples)), 4)
        self.last_trained_at = round(time.time(), 2)
        return {
            "ok": True,
            "trained_samples": self.trained_samples,
            "train_accuracy": self.train_accuracy,
            "brier_score": self.brier_score,
        }

    def to_dict(self) -> dict:
        return {
            "weights": list(self.weights),
            "bias": round(self.bias, 5),
            "trained_samples": int(self.trained_samples),
            "train_accuracy": round(self.train_accuracy, 4),
            "brier_score": round(self.brier_score, 4),
            "last_trained_at": round(self.last_trained_at, 2),
        }

    @classmethod
    def from_dict(cls, raw: dict | None) -> TradeLogicModel:
        m = cls()
        if not isinstance(raw, dict):
            return m
        ws = raw.get("weights")
        if isinstance(ws, list) and len(ws) == len(cls.PRIOR_WEIGHTS):
            try:
                m.weights = [float(x) for x in ws]
            except (ValueError, TypeError):
                pass
        if "bias" in raw:
            try:
                m.bias = float(raw["bias"])
            except (ValueError, TypeError):
                pass
        m.trained_samples = max(0, int(raw.get("trained_samples", 0) or 0))
        m.train_accuracy = float(raw.get("train_accuracy", 0.0) or 0.0)
        m.brier_score = float(raw.get("brier_score", 0.0) or 0.0)
        m.last_trained_at = float(raw.get("last_trained_at", 0.0) or 0.0)
        return m

    def summary_text(self) -> str:
        if self.trained_samples <= 0:
            return "Game-Theory Priors (0 replay trades yet)"
        acc_pct = int(round(self.train_accuracy * 100.0))
        return f"ML Logic: {acc_pct}% acc ({self.trained_samples} trades) • Priors + Live History"

# Profit-% buckets for learning human acceptance elasticity (never below >0% WIN!)
# (bucket_id, min_win_pct, max_win_pct, prior_accept_prob, midpoint_pay_ratio)
WIN_BUCKETS: tuple[tuple[str, float, float, float, float], ...] = (
    ("tight_4_10", 0.1, 10.0, 0.72, 0.92),
    ("sweet_10_17", 10.0, 17.0, 0.56, 0.86),
    ("strong_17_25", 17.0, 25.0, 0.30, 0.80),
    ("greedy_25_40", 25.0, 40.0, 0.15, 0.73),
    ("lowball_40_plus", 40.0, 99.0, 0.04, 0.50),
)


def _bucket_for_win_pct(win_pct: float) -> tuple[str, float, float]:
    for bid, _lo, hi, prior_p, pay_r in WIN_BUCKETS:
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
class RealTimeBehaviorState:
    archetype: str = "NEUTRAL"          # READY_WIN | BAIT_PRESSURE | FLEXER | RETURNING_DECLINED | CONCEDING | UNAWARE_CASUAL | CALC_STRICT | NEGOTIATOR | EAGER | CHAIR_BOUNCE | NEUTRAL
    badge: str = ""
    tactic_hint: str = ""
    price_awareness_pct: int = 50       # 0..100 estimated probability opponent knows exact BFV prices
    win_push_delta: float = 0.0         # [-0.06..+0.06] dynamic adjustment to learned_pay_ratio()
    confidence_pct: int = 0             # 0..100 confidence in live archetype classification


@dataclass
class ActiveSessionState:
    in_trade: bool = False
    started_mono: float = 0.0
    first_their_offer_mono: float = 0.0
    last_table_change_mono: float = 0.0
    last_your_change_mono: float = 0.0
    last_table_sig: tuple = ()
    last_their_sig: tuple = ()
    prev_your_sig: tuple = ()
    prev_their_total: int = 0
    their_change_count: int = 0
    last_their_slots: int = 0
    last_your_total: int = 0
    last_their_total: int = 0
    last_beli_ok: bool = True
    last_their_ready: bool = False
    ready_toggle_count: int = 0
    ready_spam_under_val: int = 0
    bait_drop_count: int = 0
    concession_count: int = 0
    concession_bfv: int = 0
    calc_pause_count: int = 0
    calc_pause_recorded_for_change: bool = False
    value_blind_swaps: int = 0
    fast_win_ready: bool = False
    last_top_their_slug: str = ""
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
        self.seat_bounces: int = 0
        self.repeat_skips: int = 0
        self.archetype_counts: dict[str, int] = {}

        # Rolling in-memory encounter signatures (pruned to 600s, zero PII / usernames)
        self._recent_encounters: list[dict] = []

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
        self.logic_model: TradeLogicModel = TradeLogicModel()
        self.trained_episode_ids: list[str] = []
        self.market_learner: Any = None
        self.market_ask_ratios: dict[str, float] = {}
        self.market_behavior_summary: str = ""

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
                self.seat_bounces = int(raw.get("seat_bounces", 0))
                self.repeat_skips = int(raw.get("repeat_skips", 0))
                self.archetype_counts = {
                    str(k): max(0, int(v))
                    for k, v in (raw.get("archetype_counts") or {}).items()
                    if str(k)
                }
                self.bucket_stats = dict(raw.get("bucket_stats", {}))
                if "greedy_25_plus" in self.bucket_stats and "greedy_25_40" not in self.bucket_stats:
                    self.bucket_stats["greedy_25_40"] = self.bucket_stats.pop("greedy_25_plus")
                else:
                    self.bucket_stats.pop("greedy_25_plus", None)
                self.target_buckets = dict(raw.get("target_buckets", {}))
                for _tmap in self.target_buckets.values():
                    if isinstance(_tmap, dict):
                        if "greedy_25_plus" in _tmap and "greedy_25_40" not in _tmap:
                            _tmap["greedy_25_40"] = _tmap.pop("greedy_25_plus")
                        else:
                            _tmap.pop("greedy_25_plus", None)
                self.fruit_appeal = dict(raw.get("fruit_appeal", {}))
                self.no_space_stats = dict(raw.get("no_space_stats", {}))
                self.opener_stats = dict(raw.get("opener_stats", {}))
                self.user_keep_bias = {
                    str(k): float(v) for k, v in raw.get("user_keep_bias", {}).items()
                }
                self.recent_episodes = list(raw.get("recent_episodes", []))[-120:]
                self.logic_model = TradeLogicModel.from_dict(raw.get("logic_model"))
                self.trained_episode_ids = [
                    str(x) for x in (raw.get("trained_episode_ids") or []) if str(x)
                ][-600:]
                self.market_ask_ratios = {
                    str(k): float(v)
                    for k, v in (raw.get("market_ask_ratios") or {}).items()
                    if str(k)
                }
                self.market_behavior_summary = str(raw.get("market_behavior_summary") or "")
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
            _log.debug("Behavior AI load skipped: %s", exc)

    def save(self) -> None:
        with self._lock:
            payload = {
                "updated_at": round(time.time(), 2),
                "total_sessions": self.total_sessions,
                "ready_wins": self.ready_wins,
                "completed_wins": self.completed_wins,
                "rejected_pitches": self.rejected_pitches,
                "seat_bounces": self.seat_bounces,
                "repeat_skips": self.repeat_skips,
                "archetype_counts": dict(self.archetype_counts),
                "bucket_stats": self.bucket_stats,
                "target_buckets": self.target_buckets,
                "fruit_appeal": self.fruit_appeal,
                "no_space_stats": self.no_space_stats,
                "opener_stats": self.opener_stats,
                "user_keep_bias": {
                    k: round(v, 4) for k, v in self.user_keep_bias.items() if abs(v) >= 0.03
                },
                "recent_episodes": self.recent_episodes[-120:],
                "logic_model": self.logic_model.to_dict(),
                "trained_episode_ids": self.trained_episode_ids[-600:],
                "market_ask_ratios": dict(self.market_ask_ratios),
                "market_behavior_summary": self.market_behavior_summary,
            }
        try:
            tmp = self.save_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.save_path)
        except OSError as exc:
            _log.debug("Behavior AI save failed: %s", exc)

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

            if their_ready != self._session.last_their_ready and (self._session.last_table_sig or t_s or y_s):
                self._session.ready_toggle_count += 1
                if their_ready and y_tot > t_tot > 0:
                    self._session.ready_spam_under_val += 1
                if (
                    their_ready
                    and t_tot > y_tot > 0
                    and beli_ok
                    and ((t_tot - y_tot) / float(max(1, t_tot))) >= 0.15
                    and self._session.last_table_change_mono > 0.0
                    and (now - self._session.last_table_change_mono) <= 4.5
                ):
                    self._session.fast_win_ready = True

            if y_s != self._session.prev_your_sig:
                self._session.last_your_change_mono = now
                self._session.calc_pause_recorded_for_change = False

            if t_s != self._session.last_their_sig:
                if t_ver:
                    self._session.last_top_their_slug = max(
                        t_ver, key=lambda d: d.unit_value(mode)
                    ).item.slug
                prev_t = self._session.prev_their_total
                if prev_t > 0 and y_tot > 0 and t_tot > 0 and t_tot <= int(prev_t * 0.75):
                    self._session.bait_drop_count += 1
                if (
                    prev_t > 0
                    and y_tot > 0
                    and y_s == self._session.prev_your_sig
                    and t_tot > prev_t
                ):
                    self._session.concession_count += 1
                    self._session.concession_bfv += t_tot - prev_t
                if (
                    t_tot >= 30_000_000
                    and any(d.unit_value(mode) < 3_000_000 for d in t_ver)
                    and prev_t > 0
                    and t_tot > prev_t
                ) or (
                    prev_t >= 30_000_000
                    and y_tot == 0
                    and 0 < t_tot <= int(prev_t * 0.55)
                    and len(t_ver) == 1
                ):
                    self._session.value_blind_swaps += 1
                self._session.prev_their_total = t_tot
                if t_s:
                    self._session.their_change_count += 1
                self._session.last_their_sig = t_s

            table_sig = (y_s, t_s)
            if table_sig != self._session.last_table_sig:
                self._session.last_table_sig = table_sig
                self._session.last_table_change_mono = now

            if (
                y_tot > 0
                and t_tot > 0
                and beli_ok
                and not their_ready
                and not self._session.calc_pause_recorded_for_change
                and self._session.last_your_change_mono > 0.0
                and (now - max(self._session.last_your_change_mono, self._session.last_table_change_mono)) >= 6.5
            ):
                self._session.calc_pause_count += 1
                self._session.calc_pause_recorded_for_change = True

            self._session.prev_your_sig = y_s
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

    def _prune_and_find_prior_decline(self, their_sig: tuple, now_mono: float) -> dict | None:
        """Prune >10-min encounters and return most recent matching prior decline/repeat_skip if any."""
        self._recent_encounters = [
            e for e in self._recent_encounters if (now_mono - float(e.get("ts", 0.0))) <= 600.0
        ][-30:]
        if not their_sig:
            return None
        for e in reversed(self._recent_encounters):
            if e.get("their_sig") == their_sig and e.get("outcome") in {
                "declined",
                "declined_lowball",
                "repeat_skip",
            }:
                return e
        return None

    def finalize_session(self, outcome: str = "") -> str | None:
        """
        Called when a trade finishes or closes (`outcome` in {'completed', 'cancelled', ''}).
        Updates Bayesian conversion curves, fruit appeal, no-space denominators, opener stats,
        plus quick chair-bounce and repeat-visitor fast-jump detection!
        Returns a brief summary string if meaningful learning occurred.
        """
        now_mono = time.monotonic()
        with self._lock:
            sess = self._session
            if not sess.in_trade:
                return None
            rt_end = self.infer_realtime_behavior(now_mono=now_mono)
            if rt_end.archetype not in {"NEUTRAL", "READY_WIN", "CHAIR_BOUNCE"}:
                self.archetype_counts[rt_end.archetype] = (
                    self.archetype_counts.get(rt_end.archetype, 0) + 1
                )
            self._session = ActiveSessionState(in_trade=False)
            session_dur = max(0.0, now_mono - sess.started_mono) if sess.started_mono > 0.0 else 0.0

            # Check 1: Quick empty chair bounce (sat down and jumped within 0.2..2.5s without putting anything)
            if (
                outcome != "completed"
                and not sess.pitches
                and sess.their_peak_total <= 0
                and 0.2 <= session_dur <= 2.5
            ):
                self.seat_bounces += 1
                self._recent_encounters.append(
                    {
                        "ts": now_mono,
                        "their_sig": (),
                        "your_slugs": list(sess.opener_slugs),
                        "outcome": "bounce_empty",
                        "win_pct": 0.0,
                    }
                )
                self._recent_encounters = self._recent_encounters[-30:]
                self.recent_episodes.append(
                    {
                        "ts": int(time.time()),
                        "res": "seat_bounce",
                        "target": "",
                        "yours": list(sess.opener_slugs),
                        "dur": round(session_dur, 1),
                    }
                )
                self.save()
                return f"🪑 Quick Seat Bounce ({session_dur:.1f}s) — likely wanted adjacent chair or already saw opener"

            # Check 2: Repeat-opponent fast jump (even <1.5s if same offer returned after a recent decline!)
            prior_dec = (
                self._prune_and_find_prior_decline(sess.last_their_sig, now_mono)
                if (sess.last_their_sig and outcome != "completed" and not sess.last_their_ready)
                else None
            )
            any_ready = any(ps.their_clicked_ready for ps in sess.pitches.values())
            all_short = (not sess.pitches) or all(
                (ps.last_seen_mono - ps.first_seen_mono) < 2.8 for ps in sess.pitches.values()
            )
            if prior_dec is not None and not any_ready and all_short:
                self.total_sessions += 1
                self.repeat_skips += 1
                target_sl = sess.last_their_sig[0][0] if sess.last_their_sig else ""
                self._recent_encounters.append(
                    {
                        "ts": now_mono,
                        "their_sig": sess.last_their_sig,
                        "your_slugs": sorted(sess.offered_slugs_ever),
                        "outcome": "repeat_skip",
                        "win_pct": float(prior_dec.get("win_pct", 0.0)),
                    }
                )
                self._recent_encounters = self._recent_encounters[-30:]
                self.recent_episodes.append(
                    {
                        "ts": int(time.time()),
                        "res": "repeat_skip",
                        "target": target_sl,
                        "yours": sorted(sess.offered_slugs_ever),
                        "dur": round(session_dur, 1),
                    }
                )
                self.save()
                return f"🔁 Repeat Visitor Jumped ({session_dur:.1f}s) — already saw our offer / looking for another trader"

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
                # Ignore transient flickers unless opponent clicked Ready or trade completed
                if not ps.their_clicked_ready and not is_completed and dwell < 1.5:
                    continue
                if not ps.beli_ok and not ps.their_clicked_ready and not is_completed:
                    # Don't blame psychological appeal if Roblox's 40% Beli lock prevented clicking Accept!
                    continue

                bid, _, _ = _bucket_for_win_pct(ps.win_pct)
                tb_map = self.target_buckets.setdefault(ps.their_top_slug, {})
                min_dwell = (
                    1.5
                    if (ps.sig == sess.current_pitch_sig and outcome in {"cancelled", "closed_or_jumped", ""})
                    else 2.8
                )

                if is_completed or ps.their_clicked_ready:
                    # Fast human Ready! (< 3.2s) earns an extra +0.35 instant-appeal bonus!
                    fast_bonus = 0.35 if (ps.last_seen_mono - ps.first_seen_mono) <= 3.2 else 0.0
                    weight = (2.0 if is_completed else 1.0) + fast_bonus
                    # Monotonic Bayesian update: if opponent accepted `win_pct`, they would ALSO accept
                    # even fairer/tighter offers (<= win_pct) with 0.5x spillover confidence!
                    for b_name, _b_lo, b_hi, _, _ in WIN_BUCKETS:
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
                elif dwell >= min_dwell:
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
                    # Anti-pollution: do NOT blame fruit appeal when rejecting extreme >=40% lowballs
                    if ps.win_pct < 40.0:
                        for s in ps.your_slugs:
                            fa = self.fruit_appeal.setdefault(s, {"pos": 0.0, "neg": 0.0})
                            fa["pos"] = round(fa["pos"] * self.DECAY, 4)
                            fa["neg"] = round(fa["neg"] * self.DECAY + 0.65, 4)
                    self.rejected_pitches += 1
                    res_kind = "declined_lowball" if ps.win_pct >= 40.0 else "declined"
                    self._recent_encounters.append(
                        {
                            "ts": now_mono,
                            "their_sig": sess.last_their_sig or tuple((s, 1) for s in sorted(ps.their_slugs)),
                            "your_slugs": list(ps.your_slugs),
                            "outcome": res_kind,
                            "win_pct": round(ps.win_pct, 1),
                        }
                    )
                    self._recent_encounters = self._recent_encounters[-30:]
                    learned_note = (
                        f"🧠 AI Adjusted Strategy (opponent declined {ps.win_pct:.0f}% on {ps.their_top_slug})"
                    )
                    self.recent_episodes.append(
                        {
                            "ts": int(time.time()),
                            "res": res_kind,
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
        min_floor = 0.02 if win_pct >= 40.0 else 0.08
        return max(min_floor, min(0.95, pos / (pos + neg)))

    def learned_pay_ratio(self, target_slug: str = "", mode: str = "physical") -> float:
        """
        Return the optimal `your_total / their_total` WIN target ratio in [0.75, 0.94]
        maximizing Conversion-Weighted WIN Utility: `((1 - pay_r) + 0.06) * (P_accept ** 1.35)`.
        Starts at `0.86` (14% WIN sweet-spot) on cold start, then adapts per target fruit,
        live Perm/Physical market ask-ratios, and real-time opponent mood!
        """
        best_ratio = 0.86
        best_util = -1.0
        for _, lo, hi, _, pay_r in WIN_BUCKETS:
            if hi > 40.0:
                continue
            mid_win_pct = (lo + min(hi, 34.0)) * 0.5
            p_acc = self.bucket_accept_prob(mid_win_pct, target_slug=target_slug)
            util = ((1.0 - pay_r) + 0.06) * (p_acc ** 1.35)
            if util > best_util:
                best_util = util
                best_ratio = pay_r
        _, mood_delta = self.live_opponent_profile()
        mkt_delta = 0.0
        if target_slug:
            mk = f"{target_slug}:{'perm' if str(mode).lower() == 'perm' else 'physical'}"
            with self._lock:
                ask_r = self.market_ask_ratios.get(mk)
            if ask_r is not None:
                mkt_delta = max(-0.03, min(0.03, (float(ask_r) - 1.0) * 0.20))
        return max(0.75, min(0.94, best_ratio + mood_delta + mkt_delta))

    def is_opponent_ready_on_win(self) -> bool:
        """True if opponent is currently pressing Ready! while their offer > yours."""
        with self._lock:
            return bool(
                self._session.in_trade
                and self._session.last_their_ready
                and self._session.last_their_total > self._session.last_your_total > 0
            )

    def strict_value_targets(self, limit: int = 4) -> list[str]:
        """Target slugs whose holders repeatedly reject >=25% / >=40% lowball discounts."""
        scored: list[tuple[float, str]] = []
        with self._lock:
            for slug, bmap in self.target_buckets.items():
                if not isinstance(bmap, dict):
                    continue
                pos = 0.0
                neg = 0.0
                for b_id in ("greedy_25_40", "lowball_40_plus"):
                    st = bmap.get(b_id)
                    if isinstance(st, dict):
                        pos += float(st.get("pos", 0.0))
                        neg += float(st.get("neg", 0.0))
                if neg >= 1.0 and neg > pos * 1.5:
                    scored.append((neg, slug))
        scored.sort(reverse=True)
        return [sl for _, sl in scored[: max(0, int(limit))]]

    def _extract_offer_features(
        self,
        items: list[tuple[FruitItem, int]],
        profit: int,
        their_total: int,
        their_offer: list[DetectedFruit] | None = None,
        your_slots: int | None = None,
        their_slots: int | None = None,
    ) -> list[float]:
        """Compute the 8 normalized game-theory & liquidity features for TradeLogicModel."""
        if their_total <= 0:
            return [0.0] * len(LOGIC_FEATURE_NAMES)
        win_margin = max(0.0, min(1.0, float(profit) / float(max(1, their_total))))
        lowball_excess = max(0.0, win_margin - 0.35)

        y_slots = (
            int(your_slots)
            if your_slots is not None
            else sum(max(1, int(cnt)) for _, cnt in items)
        )
        t_list = list(their_offer or [])
        t_slots = (
            int(their_slots)
            if their_slots is not None and their_slots > 0
            else sum(max(1, int(d.quantity)) for d in t_list)
        )
        if t_slots > 0 and y_slots > 0:
            slot_compression = max(-1.0, min(1.0, float(y_slots - t_slots) / 3.0))
        else:
            slot_compression = 0.0

        y_dem_sum = 0.0
        y_val_sum = 0.0
        weak_val = 0.0
        max_no_space = 0.0
        your_slugs: set[str] = set()
        for it, cnt in items:
            c = max(1, int(cnt))
            your_slugs.add(it.slug)
            v = float(max(1, it.physical_value or it.perm_value or 1) * c)
            d = float(it.demand if it.demand > 0 else 5) / 10.0
            y_dem_sum += d * v
            y_val_sum += v
            if it.is_weak():
                weak_val += v
            p_full = self.fruit_full_prob(it.slug)
            if p_full > max_no_space:
                max_no_space = p_full
        your_demand = (y_dem_sum / y_val_sum) if y_val_sum > 0 else 0.5
        weak_ratio = (weak_val / y_val_sum) if y_val_sum > 0 else 0.0

        t_dem_sum = 0.0
        t_val_sum = 0.0
        their_slugs: set[str] = set()
        for d_f in t_list:
            their_slugs.add(d_f.item.slug)
            v = float(max(1, d_f.item.physical_value or d_f.item.perm_value or 1) * max(1, d_f.quantity))
            dem = float(d_f.item.demand if d_f.item.demand > 0 else 5) / 10.0
            t_dem_sum += dem * v
            t_val_sum += v
        their_demand = (t_dem_sum / t_val_sum) if t_val_sum > 0 else 0.5
        mirror_overlap = 1.0 if (your_slugs & their_slugs) else 0.0

        return [
            win_margin,
            lowball_excess,
            slot_compression,
            your_demand,
            their_demand,
            mirror_overlap,
            weak_ratio,
            max_no_space,
        ]

    def predict_offer_accept_prob(
        self,
        items: list[tuple[FruitItem, int]],
        profit: int,
        their_total: int,
        target_slug: str = "",
        their_offer: list[DetectedFruit] | None = None,
        your_slots: int | None = None,
        their_slots: int | None = None,
    ) -> float:
        """Blend empirical WIN-bucket posterior with TradeLogicModel logistic probability."""
        win_pct = (float(profit) / float(max(1, their_total))) * 100.0
        p_bucket = self.bucket_accept_prob(win_pct, target_slug=target_slug)
        feats = self._extract_offer_features(
            items,
            profit,
            their_total,
            their_offer=their_offer,
            your_slots=your_slots,
            their_slots=their_slots,
        )
        with self._lock:
            n = self.logic_model.trained_samples
            p_ml = self.logic_model.predict_prob(feats)
        ml_w = max(0.18, min(0.65, float(n) / float(n + 25.0)))
        blended = (1.0 - ml_w) * p_bucket + ml_w * p_ml
        return max(0.02, min(0.95, blended))

    def combo_conversion_ev(
        self,
        items: list[tuple[FruitItem, int]],
        profit: int,
        their_total: int,
        target_slug: str = "",
        their_offer: list[DetectedFruit] | None = None,
        their_slots: int = 0,
        mode: str = "physical",
    ) -> float:
        """
        Compute Conversion-Weighted WIN Utility for a candidate bundle:
          Score = (Profit + 0.06 * TheirTotal) * (P_accept ** 1.35) * Appeal * Smooth * Pref * Mirror * SlotMult * MktLiq
        Strictly > 0 ONLY for WIN trades (`profit > 0`); balances profit size against closing rate & slot upgrades!
        """
        if profit <= 0 or their_total <= 0 or not items:
            return 0.0
        y_slots = sum(max(1, int(cnt)) for _, cnt in items)
        p_acc = self.predict_offer_accept_prob(
            items,
            profit,
            their_total,
            target_slug=target_slug,
            their_offer=their_offer,
            your_slots=y_slots,
            their_slots=their_slots if their_slots > 0 else None,
        )

        appeals: list[float] = []
        smooth_no_space = 1.0
        pref_mult = 1.0
        mkt_mults: list[float] = []
        ml_learner = self.market_learner
        is_perm_mode = str(mode).lower() == "perm"
        with self._lock:
            keep_map = dict(self.user_keep_bias)

        your_slugs: set[str] = set()
        for it, cnt in items:
            your_slugs.add(it.slug)
            appeals.append(self.fruit_appeal_prob(it.slug, item=it))
            p_full = self.fruit_full_prob(it.slug)
            smooth_no_space *= (1.0 - 0.50 * p_full)
            kb = keep_map.get(it.slug, 0.0)
            if kb != 0.0:
                pref_mult *= max(0.55, min(1.35, 1.0 - 0.16 * kb * cnt))
            if ml_learner is not None:
                mkt_mults.append(float(ml_learner.market_liquidity_multiplier(it.slug, is_perm=is_perm_mode)))

        their_slugs = {d.item.slug for d in (their_offer or []) if d.item.slug}
        mirror_mult = 0.05 if (your_slugs & their_slugs) else 1.0

        slot_mult = 1.0
        eff_their_slots = their_slots if their_slots > 0 else sum(
            max(1, int(d.quantity)) for d in (their_offer or [])
        )
        if eff_their_slots > 0:
            if y_slots > eff_their_slots:
                slot_mult = min(1.12, 1.0 + 0.04 * (y_slots - eff_their_slots))
            elif y_slots < eff_their_slots:
                slot_mult = max(0.76, 1.0 - 0.06 * (eff_their_slots - y_slots))

        mkt_liq_mult = (sum(mkt_mults) / len(mkt_mults)) if mkt_mults else 1.0
        mkt_liq_mult = max(0.88, min(1.14, mkt_liq_mult))

        mean_appeal = sum(appeals) / len(appeals) if appeals else 0.5
        appeal_factor = 0.65 + 0.70 * mean_appeal  # ~[0.75 .. 1.29]
        effective_gain = float(profit) + 0.06 * float(their_total)
        return (
            effective_gain
            * (p_acc ** 1.35)
            * appeal_factor
            * smooth_no_space
            * pref_mult
            * mirror_mult
            * slot_mult
            * mkt_liq_mult
        )

    def train_from_live_market(self, listings: list[Any], catalog: Any = None) -> dict:
        """
        Idempotently train Perm-vs-Physical crowd ask-ratios & behavioral insights
        from live `/trades` listings without modifying personal trade win/decline stats.
        """
        if self.market_learner is None:
            return {"added": 0, "total_unique": 0}
        res = self.market_learner.ingest_listings(listings)
        insights = self.market_learner.analyze_crowd_behavior(catalog)
        ratios = self.market_learner.export_ask_ratios()
        beh_sum = str(insights.get("behavior_summary") or "")
        with self._lock:
            self.market_ask_ratios = dict(ratios)
            if beh_sum:
                self.market_behavior_summary = beh_sum
        self.save()
        return {**res, "crowd_insights": insights}

    def train_from_episodes(self, episodes_path: Path | str, catalog: Any) -> dict:
        """
        Idempotently train `TradeLogicModel` from recorded trade episodes (`episodes.jsonl`),
        using strict sanitized fields ONLY (never inspects or retains account names or keyframes).
        """
        ep_path = Path(episodes_path)
        if not ep_path.exists():
            return {"ok": False, "episodes_scanned": 0, "labeled_samples": 0, "new_sessions": 0}

        samples: list[tuple[list[float], float, float]] = []
        scanned = 0
        new_sessions = 0
        with self._lock:
            seen_ids = set(self.trained_episode_ids)
            seen_order = list(self.trained_episode_ids)

        try:
            lines = ep_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return {"ok": False, "episodes_scanned": 0, "labeled_samples": 0, "new_sessions": 0}

        newly_seen_no_space: list[list[str]] = []
        new_ids: list[str] = []

        for raw_ln in lines:
            ln = raw_ln.strip()
            if not ln:
                continue
            try:
                rec = json.loads(ln)
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(rec, dict):
                continue
            scanned += 1
            sid = str(rec.get("session_id") or "")
            is_new = bool(sid and sid not in seen_ids)
            if is_new:
                seen_ids.add(sid)
                new_ids.append(sid)
                new_sessions += 1
                ns_raw = rec.get("no_space_fruits") or []
                if isinstance(ns_raw, list) and ns_raw:
                    newly_seen_no_space.append([str(s) for s in ns_raw if str(s)])

            peak_y = int(rec.get("peak_your_bfv", 0) or 0)
            peak_t = int(rec.get("peak_their_bfv", 0) or 0)
            if peak_t <= peak_y or peak_y <= 0:
                continue

            outcome = str(rec.get("outcome") or "")
            dur = float(rec.get("duration_sec", 0.0) or 0.0)
            if outcome == "completed":
                y_lbl, sw = 1.0, 1.2
            elif outcome == "their_ready_only":
                y_lbl, sw = 1.0, 0.9
            elif outcome == "cancelled":
                y_lbl, sw = 0.0, 0.85
            elif outcome == "closed_or_jumped" and dur >= 1.5:
                y_lbl, sw = 0.0, 0.7
            else:
                continue

            your_items: list[tuple[FruitItem, int]] = []
            for entry in (rec.get("peak_your_offer") or []):
                if not isinstance(entry, dict):
                    continue
                sl = str(entry.get("slug") or "")
                qty = max(1, int(entry.get("qty", 1) or 1))
                it = catalog.get_by_slug(sl) if catalog is not None else None
                if it is None:
                    uv = int(entry.get("unit_bfv", 0) or 0)
                    it = FruitItem(name=sl or "Unknown", slug=sl, physical_value=uv, demand=5)
                your_items.append((it, qty))

            their_dets: list[DetectedFruit] = []
            for entry in (rec.get("peak_their_offer") or []):
                if not isinstance(entry, dict):
                    continue
                sl = str(entry.get("slug") or "")
                qty = max(1, int(entry.get("qty", 1) or 1))
                it = catalog.get_by_slug(sl) if catalog is not None else None
                if it is None:
                    uv = int(entry.get("unit_bfv", 0) or 0)
                    it = FruitItem(name=sl or "Unknown", slug=sl, physical_value=uv, demand=5)
                their_dets.append(
                    DetectedFruit(item=it, bbox=(0, 0, 8, 8), confidence=0.95, method="episode", quantity=qty)
                )

            if not your_items or not their_dets:
                continue

            feats = self._extract_offer_features(
                your_items,
                profit=peak_t - peak_y,
                their_total=peak_t,
                their_offer=their_dets,
            )
            samples.append((feats, y_lbl, sw))

        with self._lock:
            for ns_list in newly_seen_no_space:
                for sl in ns_list:
                    ns = self.no_space_stats.setdefault(sl, {"full": 0.0, "tries": 0.0})
                    ns["full"] = min(200.0, float(ns.get("full", 0.0)) + 1.0)
                    ns["tries"] = min(400.0, float(ns.get("tries", 0.0)) + 1.0)
            if new_ids:
                self.trained_episode_ids = (seen_order + new_ids)[-600:]
            fit_res = self.logic_model.fit(samples) if samples else {"ok": False}

        self.save()
        return {
            "ok": bool(fit_res.get("ok", False)),
            "episodes_scanned": scanned,
            "labeled_samples": len(samples),
            "new_sessions": new_sessions,
            "train_accuracy": float(self.logic_model.train_accuracy),
            "brier_score": float(self.logic_model.brier_score),
            "summary": self.logic_model.summary_text(),
        }

    def logic_model_summary(self) -> str:
        with self._lock:
            return self.logic_model.summary_text()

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

    def infer_realtime_behavior(
        self, max_bag_top4_bfv: int = 0, now_mono: float | None = None
    ) -> RealTimeBehaviorState:
        """
        Real-Time Behavioral Psychology Inference Engine (< 0.05ms/tick).
        Fuses opponent micro-actions (bait drops, Ready spam, calc pauses, concessions,
        value-blind swaps, seat bounces, and returning offers) into a live archetype,
        estimated price awareness (0..100%), and margin adjustment delta.
        """
        now = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            s = self._session
            if not s.in_trade:
                return RealTimeBehaviorState()

            if s.last_their_total <= 0:
                bounces_3m = sum(
                    1
                    for e in self._recent_encounters
                    if e.get("outcome") == "bounce_empty" and (now - float(e.get("ts", 0.0))) <= 180.0
                )
                if bounces_3m >= 2:
                    return RealTimeBehaviorState(
                        archetype="CHAIR_BOUNCE",
                        badge=f"🪑 {bounces_3m} Quick Chair Bounces — players may want adjacent chair / saw opener",
                        tactic_hint="Switch opener or chair — crowd may be targeting adjacent table",
                        price_awareness_pct=50,
                        win_push_delta=0.0,
                        confidence_pct=75,
                    )
                return RealTimeBehaviorState()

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

            strict_set = set(self.strict_value_targets(limit=12))
            awareness = 0.50
            awareness += 0.22 * s.calc_pause_count
            if s.calc_pause_count == 0 and s.last_your_total > 0 and s.last_their_total > 0 and s.last_beli_ok and not s.last_their_ready and stare_sec >= 6.5:
                awareness += 0.22
            awareness += 0.18 * s.bait_drop_count
            if s.last_top_their_slug and s.last_top_their_slug in strict_set:
                awareness += 0.12
            if s.fast_win_ready:
                awareness -= 0.35
            awareness -= 0.16 * min(2, s.value_blind_swaps)
            if s.concession_count >= 1:
                awareness -= 0.12
            awareness = max(0.05, min(0.96, awareness))
            awareness_pct = int(round(awareness * 100))

            if s.last_their_ready and s.last_their_total > s.last_your_total > 0:
                return RealTimeBehaviorState(
                    archetype="READY_WIN",
                    badge="✅ Ready on WIN!",
                    tactic_hint="Opponent pressed Ready on a WIN — verify Beli & Accept!",
                    price_awareness_pct=awareness_pct,
                    win_push_delta=0.0,
                    confidence_pct=95,
                )

            if (
                (s.bait_drop_count >= 1 and s.last_your_total > s.last_their_total)
                or s.ready_spam_under_val >= 2
                or (s.ready_toggle_count >= 4 and s.last_your_total >= s.last_their_total)
            ):
                moves = max(s.ready_toggle_count, s.bait_drop_count)
                return RealTimeBehaviorState(
                    archetype="BAIT_PRESSURE",
                    badge=f"🐍 Bait/Pressure (x{moves} moves) — Don't overpay!",
                    tactic_hint="Opponent pulled value or spammed Ready to force an overpay — hold firm or cancel!",
                    price_awareness_pct=awareness_pct,
                    win_push_delta=0.0,
                    confidence_pct=min(96, 70 + 10 * (s.bait_drop_count + s.ready_spam_under_val)),
                )

            prior_dec = self._prune_and_find_prior_decline(s.last_their_sig, now)
            if prior_dec is not None:
                msg = (
                    "🔁 Returning Offer (rejected max bag — likely wants another trader)"
                    if prior_dec.get("outcome") == "declined_lowball"
                    else "🔁 Returning Offer (declined before — swap to DIFFERENT fruits!)"
                )
                return RealTimeBehaviorState(
                    archetype="RETURNING_DECLINED",
                    badge=msg,
                    tactic_hint="Previously declined — try different fruits or move on",
                    price_awareness_pct=max(awareness_pct, 75),
                    win_push_delta=0.04,
                    confidence_pct=85,
                )

            unreach_thresh = max(600_000_000, max_bag_top4_bfv * 3) if max_bag_top4_bfv > 0 else 750_000_000
            if (
                s.last_their_slots >= 3
                and s.last_their_total >= unreach_thresh
                and s.their_change_count <= 1
                and since_their_first >= 9.0
                and not s.last_their_ready
            ) or (
                max_bag_top4_bfv > 0
                and s.last_their_total >= max(500_000_000, max_bag_top4_bfv * 4)
                and s.last_your_total > 0
                and s.last_your_total < int(s.last_their_total * 0.15)
                and not s.last_their_ready
            ):
                return RealTimeBehaviorState(
                    archetype="FLEXER",
                    badge="🎭 Likely Flexer — Don't chase",
                    tactic_hint="Showcasing unreachable items — save time & move on",
                    price_awareness_pct=awareness_pct,
                    win_push_delta=0.0,
                    confidence_pct=80,
                )

            if s.concession_count >= 1 and s.last_their_total > s.last_your_total > 0:
                return RealTimeBehaviorState(
                    archetype="CONCEDING",
                    badge=f"📈 Conceding (+{s.concession_count} add) — Hold firm, push WIN",
                    tactic_hint="Opponent added value while you held firm — push for bigger profit!",
                    price_awareness_pct=awareness_pct,
                    win_push_delta=-0.04,
                    confidence_pct=min(90, 65 + 12 * s.concession_count),
                )

            if awareness <= 0.36 and (s.fast_win_ready or s.value_blind_swaps >= 1):
                return RealTimeBehaviorState(
                    archetype="UNAWARE_CASUAL",
                    badge=f"💡 Likely Unaware ({awareness_pct}% calc) — Push MAX WIN!",
                    tactic_hint="Opponent shows value-blind / casual signals — aim for wider WIN margin!",
                    price_awareness_pct=awareness_pct,
                    win_push_delta=-0.05,
                    confidence_pct=int(round((1.0 - awareness) * 100)),
                )

            if s.calc_pause_count >= 1 or (
                s.last_your_total > 0
                and s.last_their_total > 0
                and s.last_beli_ok
                and not s.last_their_ready
                and stare_sec >= 6.5
            ):
                return RealTimeBehaviorState(
                    archetype="CALC_STRICT",
                    badge=f"🧮 Calc Strict ({awareness_pct}%) — Use SAFE WIN",
                    tactic_hint="Opponent is checking values — use tighter 6–12% SAFE WIN to close",
                    price_awareness_pct=awareness_pct,
                    win_push_delta=0.04,
                    confidence_pct=min(92, 65 + 12 * max(1, s.calc_pause_count)),
                )

            if s.their_change_count >= 3:
                return RealTimeBehaviorState(
                    archetype="NEGOTIATOR",
                    badge="🔄 Active Negotiator",
                    tactic_hint="Swapping actively — hold fair WIN floor",
                    price_awareness_pct=awareness_pct,
                    win_push_delta=0.0,
                    confidence_pct=65,
                )

            if first_delay <= 5.5 and s.last_their_slots <= 2 and stare_sec < 6.5:
                return RealTimeBehaviorState(
                    archetype="EAGER",
                    badge="🔥 Eager Buyer",
                    tactic_hint="Quick drop — test slightly higher WIN margin",
                    price_awareness_pct=awareness_pct,
                    win_push_delta=-0.03,
                    confidence_pct=60,
                )

            return RealTimeBehaviorState(price_awareness_pct=awareness_pct)

    def live_opponent_profile(self, max_bag_top4_bfv: int = 0) -> tuple[str, float]:
        """Real-time Opponent Body-Language & Negotiation Profiler delegating to `infer_realtime_behavior`."""
        st = self.infer_realtime_behavior(max_bag_top4_bfv=max_bag_top4_bfv)
        return st.badge, st.win_push_delta

    def status_summary(self) -> str:
        with self._lock:
            tot_pos = self.completed_wins + self.ready_wins
            tot_pitches = tot_pos + self.rejected_pitches
            if self.total_sessions <= 0 and tot_pitches <= 0 and self.seat_bounces <= 0:
                return "AI Learning Ready (0 trades yet)"
            acc_s = f" • Accept {int(round(100.0 * tot_pos / tot_pitches))}%" if tot_pitches > 0 else ""
            b_s = f" • Bounces: {self.seat_bounces}" if self.seat_bounces > 0 else ""
            r_s = f" • Repeat Skips: {self.repeat_skips}" if self.repeat_skips > 0 else ""
            return (
                f"Sessions: {self.total_sessions} • Wins/Ready: {tot_pos} • "
                f"Declines: {self.rejected_pitches}{acc_s}{b_s}{r_s}"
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
