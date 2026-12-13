"""Market intelligence: price history deltas, tentative trend radar, and portfolio impact."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .advisor import compute_beli_diff_pct, evaluate_trade
from .models import (
    CashBenchmark,
    DetectedFruit,
    FruitItem,
    compute_cash_valuation,
    format_egp,
    format_usdt,
    format_value,
)

MAX_COMPACT_SNAPSHOTS = 60


@dataclass(frozen=True)
class MarketIntelRow:
    item: FruitItem
    bfv_value: int
    fair_egp: float
    fair_usdt: float
    last_delta_bfv: int | None
    last_delta_pct: float | None
    delta_7d_bfv: int | None
    delta_7d_pct: float | None
    history_status: str          # "ok" | "insufficient_history"
    forecast_signal: str         # "🔥 Likely Rising (Estimate)" | "⚠️ Drop Risk (Estimate)" | "➖ Stable / Neutral (Estimate)"
    forecast_confidence: str     # "Medium (Est.)" | "Low (Est.)"
    forecast_reason: str


@dataclass(frozen=True)
class PortfolioMover:
    slug: str
    name: str
    owned_qty: int
    delta_bfv_unit: int
    delta_bfv_total: int
    delta_egp_total: float
    in_watchlist: bool = False


@dataclass(frozen=True)
class PortfolioImpactSummary:
    total_delta_bfv: int
    total_delta_egp: float
    movers: tuple[PortfolioMover, ...]
    has_history: bool


def update_compact_price_history(
    cache_dir: Path | str,
    items: Iterable[FruitItem],
    updated_at: float,
) -> Path:
    """
    Maintain a bounded atomic `cache/price_history.json` (last 60 snapshots)
    for fast UI delta/7d calculations alongside append-only `price_history.jsonl`.
    """
    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    path = cdir / "price_history.json"

    snapshots: list[dict] = []
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("snapshots"), list):
                snapshots = list(raw["snapshots"])
        except Exception:
            snapshots = []

    snap_items = {
        it.slug: {
            "p": int(it.physical_value),
            "pm": int(it.perm_value),
            "d": int(it.demand),
            "t": str(it.trend or ""),
        }
        for it in items
    }
    day_str = datetime.fromtimestamp(updated_at).strftime("%Y-%m-%d")
    new_entry = {"ts": round(float(updated_at), 3), "date": day_str, "items": snap_items}

    if snapshots and snapshots[-1].get("date") == day_str and len(snapshots) >= 2:
        # Keep the previous snapshot for instant comparison and update today's latest
        snapshots[-1] = new_entry
    else:
        snapshots.append(new_entry)

    if len(snapshots) > MAX_COMPACT_SNAPSHOTS:
        snapshots = snapshots[-MAX_COMPACT_SNAPSHOTS:]

    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps({"snapshots": snapshots}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return path


def load_price_snapshots(cache_dir: Path | str) -> list[dict]:
    """Load snapshots from `price_history.json`, falling back to `price_history.jsonl` if needed."""
    cdir = Path(cache_dir)
    compact_path = cdir / "price_history.json"
    if compact_path.exists():
        try:
            raw = json.loads(compact_path.read_text(encoding="utf-8"))
            snaps = raw.get("snapshots") if isinstance(raw, dict) else None
            if isinstance(snaps, list) and snaps:
                return snaps
        except Exception:
            pass

    jsonl_path = cdir / "price_history.jsonl"
    if not jsonl_path.exists():
        return []
    snaps_by_ts: dict[float, dict[str, dict]] = {}
    try:
        for line in jsonl_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = float(rec.get("ts", 0) or 0)
            if ts <= 0:
                continue
            bucket = snaps_by_ts.setdefault(ts, {})
            if rec.get("kind") == "daily_snapshot":
                for row in rec.get("items", []):
                    slug = str(row.get("slug", ""))
                    if slug:
                        bucket[slug] = {
                            "p": int(row.get("physical_bfv", 0) or 0),
                            "pm": int(row.get("perm_bfv", 0) or 0),
                            "d": int(row.get("demand", 0) or 0),
                            "t": str(row.get("trend", "") or ""),
                        }
            elif rec.get("kind") == "price_change" and isinstance(rec.get("item"), dict):
                row = rec["item"]
                slug = str(row.get("slug", ""))
                if slug:
                    bucket[slug] = {
                        "p": int(row.get("physical_bfv", 0) or 0),
                        "pm": int(row.get("perm_bfv", 0) or 0),
                        "d": int(row.get("demand", 0) or 0),
                        "t": str(row.get("trend", "") or ""),
                    }
    except OSError:
        return []
    return [
        {"ts": ts, "date": datetime.fromtimestamp(ts).strftime("%Y-%m-%d"), "items": items}
        for ts, items in sorted(snaps_by_ts.items())
    ]


def estimate_market_signal(
    item: FruitItem,
    last_delta_bfv: int | None,
    delta_7d_bfv: int | None,
) -> tuple[str, str, str]:
    """
    Heuristic market direction estimate (explicitly labeled Estimate; never a guarantee).
    Returns (signal_label, confidence_label, reason_text).
    """
    t = (item.trend or "").strip().lower()
    d = int(item.demand or 0)
    mom = last_delta_bfv if last_delta_bfv is not None else delta_7d_bfv
    has_hist = mom is not None
    hist_txt = "with history" if has_hist else "no prior history"

    if any(k in t for k in ("overpaid", "doing well", "recovering")) and d >= 8 and (mom is None or mom >= 0):
        conf = "Medium (Est.)" if has_hist else "Low (Est.)"
        return (
            "🔥 Likely Rising (Estimate)",
            conf,
            f"Demand {d}/10 + {item.trend or 'Strong'} ({hist_txt})",
        )
    if any(k in t for k in ("lowering", "declining", "underpaid", "dropping")) and (d <= 4 or (mom is not None and mom < 0)):
        conf = "Medium (Est.)" if has_hist else "Low (Est.)"
        return (
            "⚠️ Drop Risk (Estimate)",
            conf,
            f"Demand {d}/10 + {item.trend or 'Weak'} ({hist_txt})",
        )
    return (
        "➖ Stable / Neutral (Estimate)",
        "Low (Est.)",
        f"Demand {d}/10 • {item.trend or 'Stable'} ({hist_txt})",
    )


def build_market_intel(
    items: Iterable[FruitItem],
    snapshots: list[dict],
    bench: CashBenchmark,
    mode: str = "physical",
    now_ts: float | None = None,
) -> list[MarketIntelRow]:
    """Compute per-item live cash prices, historical deltas (when present), and radar estimates."""
    cur_ts = float(now_ts if now_ts is not None else time.time())
    val_key = "pm" if mode == "perm" else "p"
    sorted_snaps = sorted(snapshots, key=lambda s: float(s.get("ts", 0) or 0))
    seven_days_ago = cur_ts - 7 * 86_400

    rows: list[MarketIntelRow] = []
    for it in items:
        cur_val = it.value_for_mode(mode)
        cv = compute_cash_valuation(cur_val, bench)

        # Gather snapshots that contain this item
        item_hist: list[tuple[float, int]] = []
        for sn in sorted_snaps:
            sn_items = sn.get("items") if isinstance(sn, dict) else None
            if isinstance(sn_items, dict) and it.slug in sn_items:
                v = int((sn_items[it.slug] or {}).get(val_key, 0) or 0)
                ts = float(sn.get("ts", 0) or 0)
                if v > 0 and ts > 0:
                    item_hist.append((ts, v))

        last_d: int | None = None
        last_pct: float | None = None
        if len(item_hist) >= 2:
            prev_v = item_hist[-2][1]
            latest_v = cur_val if cur_val > 0 else item_hist[-1][1]
            if prev_v > 0 and latest_v > 0:
                last_d = latest_v - prev_v
                last_pct = (last_d / float(prev_v)) * 100.0
        elif len(item_hist) == 1 and cur_val > 0 and item_hist[0][1] != cur_val:
            prev_v = item_hist[0][1]
            last_d = cur_val - prev_v
            last_pct = (last_d / float(prev_v)) * 100.0

        d7: int | None = None
        d7_pct: float | None = None
        if len(item_hist) >= 2 and cur_val > 0:
            # Pick snapshot closest to 7 days ago (or earliest available if < 7d span)
            older = [pair for pair in item_hist[:-1] if pair[0] >= seven_days_ago]
            base_pair = older[0] if older else item_hist[0]
            if base_pair[1] > 0:
                d7 = cur_val - base_pair[1]
                d7_pct = (d7 / float(base_pair[1])) * 100.0

        hist_status = "ok" if (last_d is not None or d7 is not None) else "insufficient_history"
        sig, conf, reason = estimate_market_signal(it, last_d, d7)
        rows.append(
            MarketIntelRow(
                item=it,
                bfv_value=cur_val,
                fair_egp=cv.fair_egp,
                fair_usdt=cv.fair_usdt,
                last_delta_bfv=last_d,
                last_delta_pct=last_pct,
                delta_7d_bfv=d7,
                delta_7d_pct=d7_pct,
                history_status=hist_status,
                forecast_signal=sig,
                forecast_confidence=conf,
                forecast_reason=reason,
            )
        )
    return rows


def compute_portfolio_impact(
    rows: list[MarketIntelRow],
    stock: dict[str, int],
    bench: CashBenchmark,
    watchlist_slugs: set[str] | None = None,
) -> PortfolioImpactSummary:
    """Summarize latest price changes across the active account's bag and targets."""
    watch = set(watchlist_slugs or ())
    movers: list[PortfolioMover] = []
    tot_bfv = 0
    has_hist = any(r.history_status == "ok" for r in rows)

    for r in rows:
        d_unit = r.last_delta_bfv
        if d_unit is None or d_unit == 0:
            continue
        qty = int(stock.get(r.item.slug, 0) or 0)
        in_watch = r.item.slug.lower() in watch
        if qty <= 0 and not in_watch:
            continue
        d_tot = d_unit * qty
        tot_bfv += d_tot
        d_egp = compute_cash_valuation(abs(d_tot), bench).fair_egp * (1 if d_tot >= 0 else -1)
        movers.append(
            PortfolioMover(
                slug=r.item.slug,
                name=r.item.name,
                owned_qty=qty,
                delta_bfv_unit=d_unit,
                delta_bfv_total=d_tot,
                delta_egp_total=d_egp,
                in_watchlist=in_watch,
            )
        )

    movers.sort(key=lambda m: -abs(m.delta_bfv_total or m.delta_bfv_unit))
    tot_egp = compute_cash_valuation(abs(tot_bfv), bench).fair_egp * (1 if tot_bfv >= 0 else -1)
    return PortfolioImpactSummary(
        total_delta_bfv=tot_bfv,
        total_delta_egp=tot_egp,
        movers=tuple(movers),
        has_history=has_hist,
    )


def quick_what_if_trade(
    yours: list[tuple[FruitItem, int]],
    theirs: list[tuple[FruitItem, int]],
    mode: str,
    bench: CashBenchmark,
) -> dict:
    """Evaluate a hypothetical trade using live BFV, Beli 40%/100% gate, and EGP/USDT delta."""
    y_dets = [DetectedFruit((0, 0, 1, 1), it, max(1, qty), 1.0, "manual") for it, qty in yours]
    t_dets = [DetectedFruit((0, 0, 1, 1), it, max(1, qty), 1.0, "manual") for it, qty in theirs]
    verdict = evaluate_trade(y_dets, t_dets, mode=mode)
    diff = verdict.diff
    diff_cv = compute_cash_valuation(abs(diff), bench)
    sign = 1.0 if diff >= 0 else -1.0
    return {
        "verdict_code": verdict.code,
        "headline": verdict.headline,
        "your_bfv": verdict.your_total,
        "their_bfv": verdict.their_total,
        "diff_bfv": diff,
        "diff_egp_str": format_egp(sign * diff_cv.fair_egp, signed=True) if diff_cv.valid else "—",
        "diff_usdt_str": format_usdt(sign * diff_cv.fair_usdt, signed=True) if diff_cv.valid else "—",
        "beli_ok": verdict.beli_ok,
        "beli_diff_pct": verdict.beli_diff_pct,
        "beli_limit_pct": verdict.beli_limit_pct,
    }
