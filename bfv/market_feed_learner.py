"""Live /trades Crowd-Behavior Tracer & Perm/Physical-Separated Market Brain."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any


def market_key(slug: str, is_perm: bool = False) -> str:
    """Return canonical market-stats key separating Permanent vs Physical items."""
    clean = str(slug or "").strip().lower()
    return f"{clean}:{'perm' if is_perm else 'physical'}"


def parse_market_key(key: str) -> tuple[str, bool]:
    """Parse canonical `slug:perm` or `slug:physical` key back to `(slug, is_perm)`."""
    raw = str(key or "").strip().lower()
    if raw.endswith(":perm"):
        return raw[:-5], True
    if raw.endswith(":physical"):
        return raw[:-9], False
    return raw, False


def _slot_unit_value(item: Any, is_perm: bool, value_hint: int = 0) -> int:
    val = int(getattr(item, "perm_value", 0) or 0) if is_perm else int(getattr(item, "physical_value", 0) or 0)
    if val <= 0 and value_hint > 0:
        val = int(value_hint)
    return max(0, val)


def _extract_listing_slots(lst: Any, side: str) -> list[tuple[Any, int, bool, int]]:
    """
    Normalize offer/want slots from either `ParsedTradeListing` (`offer_slots` / `want_slots`)
    or legacy `(item, qty)` lists, keeping per-slot `is_perm` accurate.
    """
    slot_attr = "offer_slots" if side == "offer" else "want_slots"
    raw_slots = getattr(lst, slot_attr, None)
    if raw_slots:
        out: list[tuple[Any, int, bool, int]] = []
        for sl in raw_slots:
            it = getattr(sl, "item", None)
            if it is None:
                continue
            q = max(1, int(getattr(sl, "qty", 1) or 1))
            perm = bool(getattr(sl, "is_perm", False))
            vhint = int(getattr(sl, "value_hint", 0) or 0)
            out.append((it, q, perm, vhint))
        if out:
            return out

    pair_attr = "they_offer" if side == "offer" else "they_want"
    mode_s = str(getattr(lst, "mode", "physical") or "physical").lower()
    is_p = mode_s == "perm"
    out_legacy: list[tuple[Any, int, bool, int]] = []
    for entry in (getattr(lst, pair_attr, None) or []):
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            continue
        it, q = entry[0], entry[1]
        if it is None:
            continue
        out_legacy.append((it, max(1, int(q or 1)), is_p, 0))
    return out_legacy


class LiveMarketFeedLearner:
    """
    Deduplicated, read-only crowd-behavior learner fed by live `/trades` listings.

    Tracks live `Offering` vs `Looking For` pressure and seller ask-ratios strictly
    separated by `is_perm` (`slug:perm` vs `slug:physical`), storing zero PII.
    """

    MAX_SEEN_IDS = 2000
    MAX_TRACE_LINES = 1500
    PRUNE_TRACE_THRESHOLD = 1800

    def __init__(self, cache_dir: Path | str) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.intel_path = self.cache_dir / "live_market_intel.json"
        self.trace_path = self.cache_dir / "live_trades_trace.jsonl"
        self._lock = threading.RLock()

        self.total_unique_listings: int = 0
        self.physical_listings: int = 0
        self.perm_listings: int = 0
        self.mixed_listings: int = 0
        self.seen_ids: list[str] = []
        self._seen_set: set[str] = set()
        self.item_stats: dict[str, dict[str, float]] = {}
        self.pair_counts: dict[str, dict[str, int]] = {}
        self.crowd_insights: dict[str, Any] = {}
        self.updated_at: float = 0.0
        self.load()

    def load(self) -> None:
        if not self.intel_path.exists():
            return
        try:
            raw = json.loads(self.intel_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            with self._lock:
                self.total_unique_listings = max(0, int(raw.get("total_unique_listings", 0) or 0))
                self.physical_listings = max(0, int(raw.get("physical_listings", 0) or 0))
                self.perm_listings = max(0, int(raw.get("perm_listings", 0) or 0))
                self.mixed_listings = max(0, int(raw.get("mixed_listings", 0) or 0))
                ids = [str(x) for x in (raw.get("seen_ids") or []) if str(x)]
                self.seen_ids = ids[-self.MAX_SEEN_IDS :]
                self._seen_set = set(self.seen_ids)
                self.item_stats = {
                    str(k): {
                        "offer": float(v.get("offer", 0.0)),
                        "want": float(v.get("want", 0.0)),
                        "ask_ratio_sum": float(v.get("ask_ratio_sum", 0.0)),
                        "ask_ratio_n": float(v.get("ask_ratio_n", 0.0)),
                        "bid_ratio_sum": float(v.get("bid_ratio_sum", 0.0)),
                        "bid_ratio_n": float(v.get("bid_ratio_n", 0.0)),
                    }
                    for k, v in (raw.get("item_stats") or {}).items()
                    if isinstance(v, dict)
                }
                self.pair_counts = {
                    str(k): {str(pk): int(pv) for pk, pv in v.items()}
                    for k, v in (raw.get("pair_counts") or {}).items()
                    if isinstance(v, dict)
                }
                self.crowd_insights = dict(raw.get("crowd_insights") or {})
                self.updated_at = float(raw.get("updated_at", 0.0) or 0.0)
        except Exception:
            pass

    def save(self) -> None:
        with self._lock:
            payload = {
                "updated_at": round(time.time(), 2),
                "total_unique_listings": self.total_unique_listings,
                "physical_listings": self.physical_listings,
                "perm_listings": self.perm_listings,
                "mixed_listings": self.mixed_listings,
                "seen_ids": self.seen_ids[-self.MAX_SEEN_IDS :],
                "item_stats": self.item_stats,
                "pair_counts": self.pair_counts,
                "crowd_insights": self.crowd_insights,
            }
        tmp = self.intel_path.with_name(
            f"{self.intel_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        try:
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(str(tmp), str(self.intel_path))
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    @staticmethod
    def _fallback_listing_id(
        off_slots: list[tuple[Any, int, bool, int]],
        want_slots: list[tuple[Any, int, bool, int]],
        wildcards: list[str],
    ) -> str:
        sig_obj = {
            "o": sorted((str(getattr(it, "slug", "")), q, p) for it, q, p, _ in off_slots),
            "w": sorted((str(getattr(it, "slug", "")), q, p) for it, q, p, _ in want_slots),
            "wc": sorted(str(x).lower() for x in wildcards),
        }
        digest = hashlib.sha256(json.dumps(sig_obj, sort_keys=True).encode("utf-8")).hexdigest()
        return f"hash:{digest[:20]}"

    def _append_trace_lines(self, records: list[dict]) -> None:
        if not records:
            return
        try:
            with self.trace_path.open("a", encoding="utf-8") as fh:
                for rec in records:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            existing = self.trace_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            if len(existing) > self.PRUNE_TRACE_THRESHOLD:
                trimmed = existing[-self.MAX_TRACE_LINES :]
                tmp = self.trace_path.with_name(
                    f"{self.trace_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
                )
                tmp.write_text("\n".join(trimmed) + "\n", encoding="utf-8")
                os.replace(str(tmp), str(self.trace_path))
        except Exception:
            pass

    def ingest_listings(self, listings: list[Any]) -> dict:
        """
        Deduplicate and ingest parsed `/trades` listings into Perm/Physical crowd stats
        and `live_trades_trace.jsonl` (strictly sanitized, zero usernames/PII).
        """
        if not listings:
            with self._lock:
                return {
                    "added": 0,
                    "total_unique": self.total_unique_listings,
                    "physical_added": 0,
                    "perm_added": 0,
                    "mixed_added": 0,
                }

        added = 0
        phys_added = 0
        perm_added = 0
        mixed_added = 0
        trace_records: list[dict] = []
        now_ts = round(time.time(), 2)

        with self._lock:
            for lst in listings:
                off_slots = _extract_listing_slots(lst, "offer")
                want_slots = _extract_listing_slots(lst, "want")
                wildcards = [str(w) for w in (getattr(lst, "wildcards", None) or []) if str(w).strip()]
                if not off_slots and not want_slots:
                    continue

                raw_id = str(getattr(lst, "listing_id", "") or "").strip()
                lid = raw_id or self._fallback_listing_id(off_slots, want_slots, wildcards)
                if lid in self._seen_set:
                    continue

                self._seen_set.add(lid)
                self.seen_ids.append(lid)
                if len(self.seen_ids) > self.MAX_SEEN_IDS:
                    dropped = self.seen_ids[:-self.MAX_SEEN_IDS]
                    self.seen_ids = self.seen_ids[-self.MAX_SEEN_IDS :]
                    for old_id in dropped:
                        if old_id not in self.seen_ids:
                            self._seen_set.discard(old_id)

                all_perms = [p for _, _, p, _ in (off_slots + want_slots)]
                any_perm = any(all_perms)
                any_phys = any(not p for p in all_perms)
                if any_perm and any_phys:
                    self.mixed_listings += 1
                    mixed_added += 1
                elif any_perm:
                    self.perm_listings += 1
                    perm_added += 1
                else:
                    self.physical_listings += 1
                    phys_added += 1
                self.total_unique_listings += 1
                added += 1

                offer_bfv = 0
                want_bfv = 0
                off_json: list[dict] = []
                want_json: list[dict] = []

                for it, qty, is_p, vhint in off_slots:
                    sl = str(getattr(it, "slug", "") or "").strip().lower()
                    if not sl:
                        continue
                    uv = _slot_unit_value(it, is_p, vhint)
                    offer_bfv += uv * qty
                    off_json.append({"slug": sl, "qty": qty, "is_perm": is_p, "bfv": uv})
                    mk = market_key(sl, is_p)
                    st = self.item_stats.setdefault(
                        mk,
                        {
                            "offer": 0.0,
                            "want": 0.0,
                            "ask_ratio_sum": 0.0,
                            "ask_ratio_n": 0.0,
                            "bid_ratio_sum": 0.0,
                            "bid_ratio_n": 0.0,
                        },
                    )
                    st["offer"] += float(qty)

                for it, qty, is_p, vhint in want_slots:
                    sl = str(getattr(it, "slug", "") or "").strip().lower()
                    if not sl:
                        continue
                    uv = _slot_unit_value(it, is_p, vhint)
                    want_bfv += uv * qty
                    want_json.append({"slug": sl, "qty": qty, "is_perm": is_p, "bfv": uv})
                    mk = market_key(sl, is_p)
                    st = self.item_stats.setdefault(
                        mk,
                        {
                            "offer": 0.0,
                            "want": 0.0,
                            "ask_ratio_sum": 0.0,
                            "ask_ratio_n": 0.0,
                            "bid_ratio_sum": 0.0,
                            "bid_ratio_n": 0.0,
                        },
                    )
                    st["want"] += float(qty)

                # Track concrete ask/bid value ratios only when no open wildcard dilutes Looking For
                has_diluting_wc = any(
                    w.lower() in {"offers", "any fruits", "adds"} for w in wildcards
                )
                if offer_bfv > 0 and want_bfv > 0 and not has_diluting_wc:
                    ask_r = min(2.0, max(0.4, float(want_bfv) / float(offer_bfv)))
                    bid_r = min(2.0, max(0.4, float(offer_bfv) / float(want_bfv)))
                    for entry in off_json:
                        st = self.item_stats[market_key(entry["slug"], entry["is_perm"])]
                        st["ask_ratio_sum"] += ask_r
                        st["ask_ratio_n"] += 1.0
                    for entry in want_json:
                        st = self.item_stats[market_key(entry["slug"], entry["is_perm"])]
                        st["bid_ratio_sum"] += bid_r
                        st["bid_ratio_n"] += 1.0

                # Track co-occurring pairs (top 8 partners per key)
                if off_json and want_json:
                    for oe in off_json:
                        ok_key = market_key(oe["slug"], oe["is_perm"])
                        pmap = self.pair_counts.setdefault(ok_key, {})
                        for we in want_json:
                            wk_key = market_key(we["slug"], we["is_perm"])
                            pmap[wk_key] = int(pmap.get(wk_key, 0)) + 1
                        if len(pmap) > 12:
                            top8 = sorted(pmap.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
                            self.pair_counts[ok_key] = dict(top8)

                trace_records.append(
                    {
                        "id": lid,
                        "ts": now_ts,
                        "offering": off_json,
                        "looking_for": want_json,
                        "wildcards": wildcards,
                        "offer_bfv": offer_bfv,
                        "want_bfv": want_bfv,
                        "has_perm": any_perm,
                    }
                )

            self.updated_at = now_ts
            tot_u = self.total_unique_listings

        if added > 0:
            self._append_trace_lines(trace_records)
            self.analyze_crowd_behavior()
            self.save()

        return {
            "added": added,
            "total_unique": tot_u,
            "physical_added": phys_added,
            "perm_added": perm_added,
            "mixed_added": mixed_added,
        }

    # ------------------------------------------------------------------
    # Fast Inference (< 0.01ms) Separated by Perm vs Physical
    # ------------------------------------------------------------------

    def demand_pressure(self, slug: str, is_perm: bool = False) -> float:
        mk = market_key(slug, is_perm)
        with self._lock:
            st = self.item_stats.get(mk)
            if not st:
                return 1.0
            want = float(st.get("want", 0.0))
            offer = float(st.get("offer", 0.0))
            return (want + 2.0) / (offer + 2.0)

    def market_liquidity_multiplier(self, slug: str, is_perm: bool = False) -> float:
        mk = market_key(slug, is_perm)
        with self._lock:
            st = self.item_stats.get(mk)
            if not st:
                return 1.0
            want = float(st.get("want", 0.0))
            offer = float(st.get("offer", 0.0))
            if (want + offer) < 3.0:
                return 1.0
            pressure = (want + 2.0) / (offer + 2.0)
        # Smooth bounded mapping around 1.0 in [0.88, 1.14]
        mult = 1.0 + (pressure - 1.0) * 0.10
        return max(0.88, min(1.14, mult))

    def is_live_oversupplied(self, slug: str, is_perm: bool = False) -> bool:
        mk = market_key(slug, is_perm)
        with self._lock:
            st = self.item_stats.get(mk)
            if not st:
                return False
            offer = float(st.get("offer", 0.0))
            want = float(st.get("want", 0.0))
            return offer >= 5.0 and ((want + 0.5) / (offer + 0.5)) <= 0.35

    def expected_seller_ask_ratio(self, slug: str, is_perm: bool = False) -> float | None:
        mk = market_key(slug, is_perm)
        with self._lock:
            st = self.item_stats.get(mk)
            if not st:
                return None
            n = float(st.get("ask_ratio_n", 0.0))
            if n < 3.0:
                return None
            avg = float(st.get("ask_ratio_sum", 0.0)) / n
        return max(0.80, min(1.30, avg))

    def export_ask_ratios(self) -> dict[str, float]:
        out: dict[str, float] = {}
        with self._lock:
            for mk, st in self.item_stats.items():
                n = float(st.get("ask_ratio_n", 0.0))
                if n >= 3.0:
                    avg = float(st.get("ask_ratio_sum", 0.0)) / n
                    out[mk] = round(max(0.80, min(1.30, avg)), 4)
        return out

    def analyze_crowd_behavior(self, catalog: Any = None) -> dict[str, Any]:
        """
        Replay all traced `/trades` listings to learn real human market behavior:
          - Consolidation Upgrades vs Downgrades vs Open Offers %
          - Seller Ask Markup % (Normal vs Permanent strictly separated)
          - Real-time Overpaid vs Oversupplied/Dumped items per mode
        """
        records: list[dict] = []
        if self.trace_path.exists():
            try:
                for raw_ln in self.trace_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    ln = raw_ln.strip()
                    if not ln:
                        continue
                    try:
                        obj = json.loads(ln)
                        if isinstance(obj, dict):
                            records.append(obj)
                    except Exception:
                        continue
            except Exception:
                pass

        n_rec = len(records)
        upgrade_n = 0
        downgrade_n = 0
        open_n = 0
        swap_n = 0
        norm_markups: list[float] = []
        perm_markups: list[float] = []

        for rec in records:
            off_list = rec.get("offering") or []
            want_list = rec.get("looking_for") or []
            wilds = [str(w).lower() for w in (rec.get("wildcards") or [])]
            off_cnt = sum(max(1, int(x.get("qty", 1) or 1)) for x in off_list if isinstance(x, dict))
            want_cnt = sum(max(1, int(x.get("qty", 1) or 1)) for x in want_list if isinstance(x, dict))
            o_bfv = int(rec.get("offer_bfv", 0) or 0)
            w_bfv = int(rec.get("want_bfv", 0) or 0)
            has_p = bool(rec.get("has_perm", False))

            if want_cnt == 0 and wilds:
                open_n += 1
            elif ("upgrade" in wilds) or (off_cnt >= 2 and want_cnt == 1):
                upgrade_n += 1
            elif ("downgrade" in wilds) or (off_cnt == 1 and want_cnt >= 2):
                downgrade_n += 1
            else:
                swap_n += 1

            has_open_wc = any(w in {"offers", "any fruits", "adds"} for w in wilds)
            if o_bfv > 0 and w_bfv > 0 and not has_open_wc:
                markup_pct = max(-40.0, min(60.0, ((float(w_bfv) / float(o_bfv)) - 1.0) * 100.0))
                if has_p:
                    perm_markups.append(markup_pct)
                else:
                    norm_markups.append(markup_pct)

        base_n = max(1, n_rec)
        up_pct = round(100.0 * upgrade_n / base_n, 1) if n_rec > 0 else 0.0
        down_pct = round(100.0 * downgrade_n / base_n, 1) if n_rec > 0 else 0.0
        open_pct = round(100.0 * open_n / base_n, 1) if n_rec > 0 else 0.0
        avg_norm_m = round(sum(norm_markups) / len(norm_markups), 1) if norm_markups else 0.0
        avg_perm_m = round(sum(perm_markups) / len(perm_markups), 1) if perm_markups else 0.0

        norm_s = f"{avg_norm_m:+.1f}%" if norm_markups else "N/A"
        perm_s = f"{avg_perm_m:+.1f}%" if perm_markups else "N/A"
        if n_rec > 0:
            beh_line = (
                f"Crowd Behavior ({n_rec} traced): Upgrades {up_pct:.0f}% • "
                f"Downgrades {down_pct:.0f}% • Open Offers {open_pct:.0f}% • "
                f"Seller Ask: Normal {norm_s} | Perm {perm_s}"
            )
        else:
            beh_line = "Crowd Behavior: Waiting for live /trades samples"

        insights = {
            "analyzed_trades": n_rec,
            "upgrade_pct": up_pct,
            "downgrade_pct": down_pct,
            "open_offer_pct": open_pct,
            "avg_normal_ask_markup_pct": avg_norm_m,
            "avg_perm_ask_markup_pct": avg_perm_m,
            "normal_ratio_samples": len(norm_markups),
            "perm_ratio_samples": len(perm_markups),
            "behavior_summary": beh_line,
        }
        with self._lock:
            self.crowd_insights = insights
        return insights

    def summary_report(self, catalog: Any = None) -> dict:
        with self._lock:
            tot = self.total_unique_listings
            phys_n = self.physical_listings
            perm_n = self.perm_listings
            mixed_n = self.mixed_listings
            stats_copy = {k: dict(v) for k, v in self.item_stats.items()}
            insights = dict(self.crowd_insights or {})

        if not insights and self.trace_path.exists():
            insights = self.analyze_crowd_behavior(catalog)

        hot_phys: list[tuple[float, str]] = []
        hot_perm: list[tuple[float, str]] = []
        dump_phys: list[tuple[float, str]] = []
        dump_perm: list[tuple[float, str]] = []

        for mk, st in stats_copy.items():
            sl, is_p = parse_market_key(mk)
            offer = float(st.get("offer", 0.0))
            want = float(st.get("want", 0.0))
            if (offer + want) < 2.0:
                continue
            ratio = (want + 1.5) / (offer + 1.5)
            it = catalog.get_by_slug(sl) if catalog is not None else None
            label = it.name if it is not None else sl.replace("-", " ").title()
            if is_p:
                label = f"Perm {label}"
                hot_perm.append((ratio, f"{label} ({int(want)}W/{int(offer)}O)"))
                if offer >= 2.0 and ratio < 0.85:
                    dump_perm.append((ratio, f"{label} ({int(offer)}O/{int(want)}W)"))
            else:
                hot_phys.append((ratio, f"{label} ({int(want)}W/{int(offer)}O)"))
                if offer >= 2.0 and ratio < 0.85:
                    dump_phys.append((ratio, f"{label} ({int(offer)}O/{int(want)}W)"))

        hot_phys.sort(key=lambda x: -x[0])
        hot_perm.sort(key=lambda x: -x[0])
        dump_phys.sort(key=lambda x: x[0])
        dump_perm.sort(key=lambda x: x[0])

        hp = [lbl for _, lbl in hot_phys[:4]]
        hm = [lbl for _, lbl in hot_perm[:4]]
        dp = [lbl for _, lbl in dump_phys[:4]]
        dm = [lbl for _, lbl in dump_perm[:4]]

        if tot <= 0:
            line = "0 live trades traced yet (click Live Trace)"
        else:
            parts = [f"{tot} unique ({phys_n} Normal • {perm_n} Perm • {mixed_n} Mixed)"]
            if hp:
                parts.append(f"Hot Normal: {', '.join(hp[:2])}")
            if hm:
                parts.append(f"Hot Perm: {', '.join(hm[:2])}")
            if dp:
                parts.append(f"Oversupplied: {', '.join(dp[:2])}")
            line = " | ".join(parts)

        return {
            "total_unique": tot,
            "physical_count": phys_n,
            "perm_count": perm_n,
            "mixed_count": mixed_n,
            "hot_physical": hp,
            "hot_perm": hm,
            "dumping_physical": dp,
            "dumping_perm": dm,
            "behavior_summary": str(insights.get("behavior_summary") or ""),
            "crowd_insights": insights,
            "summary_line": line,
        }
