"""Per-account economy preferences, inventory cost basis, and market summaries."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .models import CashBenchmark, compute_cash_valuation

ECONOMY_SCHEMA_VERSION = 1
ECONOMY_OVERRIDE_KEYS = (
    "anchor_price_egp", "usdt_to_egp", "default_price_mode",
    "min_win_pct", "max_win_pct", "min_profit_worth",
    "trade_strategy", "min_demand_filter", "reject_declining_in_win",
    "liquidity_adjusted_win", "smart_quota_guard", "strict_beli_safety",
)


def _new_profile() -> dict[str, Any]:
    return {
        "schema_version": ECONOMY_SCHEMA_VERSION,
        "overrides": {},
        "targets": {"buy_targets": [], "sell_targets": [], "upgrade_goal_slug": ""},
        "baseline": None,
        "applied_trade_ids": [],
    }


class EconomyProfileStore:
    """Stores account economics separately without altering global config or legacy cache."""

    def __init__(self, accounts_dir: Path | str, user_id: str) -> None:
        uid = str(user_id or "default")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", uid):
            raise ValueError("Invalid account key")
        self.path = Path(accounts_dir) / f"economy_{uid}.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data = self.load()

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            return _new_profile()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("profile must be an object")
            base = _new_profile()
            base.update(raw)
            base["schema_version"] = ECONOMY_SCHEMA_VERSION
            base["overrides"] = dict(base.get("overrides") or {})
            targets = dict(base.get("targets") or {})
            base["targets"] = {
                "buy_targets": list(dict.fromkeys(str(x) for x in targets.get("buy_targets", []) if x)),
                "sell_targets": list(dict.fromkeys(str(x) for x in targets.get("sell_targets", []) if x)),
                "upgrade_goal_slug": str(targets.get("upgrade_goal_slug") or ""),
            }
            base["applied_trade_ids"] = list(dict.fromkeys(str(x) for x in base.get("applied_trade_ids", []) if x))
            self.data = base
            return base
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError):
            corrupt = self.path.with_suffix(self.path.suffix + ".corrupt")
            try:
                if not corrupt.exists():
                    shutil.copy2(self.path, corrupt)
            except OSError:
                pass
            return _new_profile()

    def save(self) -> None:
        self.data["schema_version"] = ECONOMY_SCHEMA_VERSION
        tmp = self.path.with_name(f"{self.path.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.path)

    def effective_settings(self, global_config) -> dict[str, Any]:
        values = {key: getattr(global_config, key) for key in ECONOMY_OVERRIDE_KEYS}
        values.update({k: v for k, v in self.data.get("overrides", {}).items() if k in values})
        return values

    def set_overrides(self, values: dict[str, Any]) -> None:
        self.data["overrides"] = {k: values[k] for k in ECONOMY_OVERRIDE_KEYS if k in values and values[k] is not None}
        self.save()

    def set_targets(self, buy_targets: list[str], sell_targets: list[str], upgrade_goal_slug: str = "") -> None:
        self.data["targets"] = {
            "buy_targets": list(dict.fromkeys(str(s).strip().lower() for s in buy_targets if str(s).strip())),
            "sell_targets": list(dict.fromkeys(str(s).strip().lower() for s in sell_targets if str(s).strip())),
            "upgrade_goal_slug": str(upgrade_goal_slug or "").strip().lower(),
        }
        self.save()

    def capture_baseline(self, stock: dict[str, int], catalog, mode: str, basis_type: str = "estimated_first_scan") -> dict:
        items: dict[str, dict[str, int]] = {}
        unpriced: list[str] = []
        total = 0
        for slug, qty in sorted(stock.items()):
            item = catalog.get_by_slug(slug)
            value = item.value_for_mode(mode) if item else 0
            count = max(0, int(qty))
            if count <= 0:
                continue
            if value <= 0:
                unpriced.append(slug)
                continue
            items[slug] = {"qty": count, "unit_bfv": int(value)}
            total += count * int(value)
        self.data["baseline"] = {
            "captured_at": time.time(),
            "catalog_updated_at": float(getattr(catalog, "last_updated", 0.0) or 0.0),
            "mode": mode,
            "basis_type": basis_type,
            "items": items,
            "total_bfv": total,
            "unpriced_types": unpriced,
        }
        self.data["applied_trade_ids"] = []
        self.save()
        return self.data["baseline"]

    def apply_confirmed_trades_to_basis(self, ledger_records: list[dict]) -> None:
        baseline = self.data.get("baseline")
        if not isinstance(baseline, dict):
            return
        basis = dict(baseline.get("items") or {})
        applied = set(self.data.get("applied_trade_ids", []))
        changed = False
        for rec in ledger_records:
            if str(rec.get("mode", "physical")) != str(baseline.get("mode", "physical")):
                continue
            # A baseline is the opening position. Never replay trades already reflected in it.
            try:
                if float(rec.get("ts", 0) or 0) <= float(baseline.get("captured_at", 0) or 0):
                    continue
            except (TypeError, ValueError):
                continue
            trade_id = str(rec.get("trade_id") or f"legacy:{rec.get('ts', '')}:{rec.get('time_str', '')}")
            if trade_id in applied:
                continue
            if rec.get("confirmed", True) is not True:
                continue
            for row in rec.get("given_items", []):
                slug, qty = str(row.get("slug", "")), max(0, int(row.get("qty", 0)))
                old = dict(basis.get(slug) or {})
                remaining = max(0, int(old.get("qty", 0)) - qty)
                if remaining:
                    old["qty"] = remaining
                    basis[slug] = old
                else:
                    basis.pop(slug, None)
            for row in rec.get("received_items", []):
                slug, qty = str(row.get("slug", "")), max(0, int(row.get("qty", 0)))
                unit = max(0, int(row.get("unit_bfv", 0)))
                if slug and qty and unit:
                    old = dict(basis.get(slug) or {})
                    old_qty = max(0, int(old.get("qty", 0)))
                    old_unit = max(0, int(old.get("unit_bfv", 0)))
                    new_qty = old_qty + qty
                    old["unit_bfv"] = int(round((old_qty * old_unit + qty * unit) / new_qty))
                    old["qty"] = new_qty
                    basis[slug] = old
            applied.add(trade_id)
            changed = True
        if changed:
            baseline["items"] = basis
            self.data["applied_trade_ids"] = sorted(applied)
            self.save()


def compute_account_economy_summary(
    stock: dict[str, int], ledger_records: list[dict], economy_profile: dict,
    catalog, mode: str, cash_bench: CashBenchmark,
) -> dict[str, Any]:
    """Pure accounting view: current MTM, frozen realized P/L, and baseline-based unrealized MTM."""
    current_total = 0
    unpriced_types: list[str] = []
    unpriced_units = 0
    for slug, qty in stock.items():
        item = catalog.get_by_slug(slug)
        unit = item.value_for_mode(mode) if item else 0
        count = max(0, int(qty))
        if unit <= 0:
            unpriced_types.append(slug)
            unpriced_units += count
        else:
            current_total += unit * count
    cash = compute_cash_valuation(current_total, cash_bench)
    realized = sum(
        int(rec.get("profit", 0)) for rec in ledger_records
        if str(rec.get("mode", "physical")) == mode and rec.get("confirmed", True) is True
    )
    baseline = economy_profile.get("baseline") if isinstance(economy_profile, dict) else None
    if not isinstance(baseline, dict):
        baseline_status, unrealized = "missing", None
    else:
        basis = baseline.get("items") or {}
        basis_cost = 0
        covered = 0
        for slug, cost in basis.items():
            held = min(max(0, int(stock.get(slug, 0))), max(0, int(cost.get("qty", 0))))
            item = catalog.get_by_slug(slug)
            current_unit = item.value_for_mode(mode) if item else 0
            basis_unit = max(0, int(cost.get("unit_bfv", 0)))
            if held and current_unit > 0 and basis_unit > 0:
                basis_cost += held * basis_unit
                covered += held * current_unit
        unrealized = covered - basis_cost
        baseline_status = "estimated" if str(baseline.get("basis_type")) == "estimated_first_scan" else "captured"
    history_path = Path(getattr(catalog, "cache_dir", Path("cache"))) / "price_history.jsonl"
    timestamps: set[str] = set()
    signals: list[dict] = []
    try:
        for line in history_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = float(row.get("ts", 0) or 0)
            if ts:
                timestamps.add(datetime.fromtimestamp(ts).strftime("%Y-%m-%d"))
            if row.get("kind") == "price_change" and isinstance(row.get("item"), dict):
                signals.append(row["item"])
            elif row.get("kind") == "daily_snapshot":
                signals.extend(row.get("items", []))
    except OSError:
        pass
    history_days = len(timestamps)
    market_signal = {
        "status": "insufficient_history" if history_days < 14 else "uncertain",
        "history_days": history_days,
        "demand_trend": {
            slug: {"demand": int(item.demand), "trend": str(item.trend)}
            for slug in stock if (item := catalog.get_by_slug(slug)) is not None
        },
    }
    if history_days >= 14 and signals:
        market_signal["status"] = "uncertain"
        market_signal["signal_samples"] = len(signals)
    return {
        "current_inventory_bfv": current_total,
        "fair_egp": cash.fair_egp if cash.valid else None,
        "fair_usdt": cash.fair_usdt if cash.valid else None,
        "unpriced_types": sorted(unpriced_types),
        "unpriced_units": unpriced_units,
        "realized_trade_pl_bfv": realized,
        "unrealized_mtm_bfv": unrealized,
        "baseline_status": baseline_status,
        "market_signal_summary": market_signal,
    }


def compute_daily_pnl_series(
    trades_path: Path | str,
    *,
    days: int = 7,
    mode: str = "physical",
    bench: CashBenchmark | None = None,
    reference_ts: float | None = None,
) -> list[dict[str, Any]]:
    """
    Aggregate Realized Trade Delta (BFV + EGP/USDT) per local calendar day over the last `days` days
    strictly from a single account's `trades_<uid>.jsonl` ledger (never mixes accounts, and strictly
    separate from Mark-to-Market inventory revaluation).
    """
    n_days = max(1, min(30, int(days)))
    ref_dt = datetime.fromtimestamp(reference_ts if reference_ts is not None else time.time())
    buckets: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []
    for offset in range(n_days - 1, -1, -1):
        d = (ref_dt - timedelta(days=offset)).date()
        k = d.isoformat()
        ordered_keys.append(k)
        buckets[k] = {
            "date": k,
            "label": d.strftime("%m-%d"),
            "trades": 0,
            "bfv_profit": 0,
            "egp": 0.0,
            "usdt": 0.0,
        }

    p = Path(trades_path)
    if p.exists():
        try:
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                rec_mode = str(rec.get("mode") or "physical").lower()
                if mode and rec_mode != mode.lower():
                    continue
                ts_val = rec.get("ts")
                if ts_val is None:
                    continue
                try:
                    dt_str = datetime.fromtimestamp(float(ts_val)).date().isoformat()
                except Exception:
                    continue
                if dt_str not in buckets:
                    continue
                prof = int(rec.get("profit", 0) or 0)
                buckets[dt_str]["trades"] += 1
                buckets[dt_str]["bfv_profit"] += prof
        except Exception:
            pass

    if bench is not None and bench.is_ready:
        for k in ordered_keys:
            bfv_p = buckets[k]["bfv_profit"]
            if bfv_p != 0:
                val = compute_cash_valuation(abs(bfv_p), bench)
                sign = 1.0 if bfv_p >= 0 else -1.0
                buckets[k]["egp"] = round(sign * val.fair_egp, 2)
                buckets[k]["usdt"] = round(sign * val.fair_usdt, 2)

    return [buckets[k] for k in ordered_keys]
