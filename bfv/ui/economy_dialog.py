from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..advisor import InventoryTracker
from ..config import load_config
from ..economy import EconomyProfileStore, compute_account_economy_summary, compute_daily_pnl_series
from ..models import format_egp, format_usdt, format_value
from ..scraper import PriceCatalog
from ..trade_ledger import TradeLedger

class DailyPnlChartWidget(QWidget):
    """Lightweight QPainter 7-day Realized Trade P/L bar chart (no external libs)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._series: list[dict] = []
        self.setMinimumHeight(112)
        self.setMaximumHeight(130)

    def set_series(self, series: list[dict]) -> None:
        self._series = list(series or [])
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        painter.fillRect(QRectF(0, 0, w, h), QColor(12, 16, 24))
        painter.setPen(QPen(QColor(36, 48, 68), 1))
        painter.drawRect(QRectF(0.5, 0.5, w - 1, h - 1))

        tot_trades = sum(int(d.get("trades", 0)) for d in self._series)
        tot_bfv = sum(int(d.get("bfv_profit", 0)) for d in self._series)
        tot_egp = sum(float(d.get("egp", 0.0)) for d in self._series)
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        painter.setPen(QColor(255, 214, 102))
        hdr_txt = (
            f"📊 7-Day Realized Trade P/L: {'+' if tot_bfv >= 0 else '-'}{format_value(abs(tot_bfv))} "
            f"({'+' if tot_egp >= 0 else ''}{tot_egp:.1f} EGP • {tot_trades} trade(s) — Realized Only, excl. Market MTM)"
        )
        painter.drawText(QRectF(8, 4, w - 16, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hdr_txt)

        if not self._series or tot_trades == 0:
            painter.setFont(QFont("Segoe UI", 9))
            painter.setPen(QColor(150, 165, 188))
            painter.drawText(
                QRectF(8, 24, w - 16, h - 30),
                Qt.AlignmentFlag.AlignCenter,
                "No realized trades recorded in the last 7 days for this account.",
            )
            painter.end()
            return

        max_abs = max(max(abs(int(d.get("bfv_profit", 0))) for d in self._series), 1)
        plot_x = 12.0
        plot_w = max(40.0, w - 24.0)
        plot_top = 28.0
        plot_bot = h - 22.0
        mid_y = (plot_top + plot_bot) / 2.0
        half_h = max(10.0, (plot_bot - plot_top) / 2.0 - 4.0)

        painter.setPen(QPen(QColor(58, 72, 96), 1))
        painter.drawLine(int(plot_x), int(mid_y), int(plot_x + plot_w), int(mid_y))

        n = len(self._series)
        slot_w = plot_w / float(max(1, n))
        bar_w = min(38.0, max(12.0, slot_w * 0.52))
        for i, d in enumerate(self._series):
            val = int(d.get("bfv_profit", 0))
            cx = plot_x + (i + 0.5) * slot_w
            bx = cx - bar_w / 2.0
            bh = (abs(val) / float(max_abs)) * half_h if val != 0 else 2.0
            if val > 0:
                by = mid_y - bh
                col = QColor(72, 232, 148)
            elif val < 0:
                by = mid_y
                col = QColor(245, 98, 110)
            else:
                by = mid_y - 1.0
                col = QColor(90, 108, 136)
            painter.fillRect(QRectF(bx, by, bar_w, max(2.0, bh)), col)

            painter.setFont(QFont("Segoe UI", 7))
            painter.setPen(QColor(175, 192, 215))
            painter.drawText(
                QRectF(cx - slot_w / 2.0, plot_bot + 2, slot_w, 16),
                Qt.AlignmentFlag.AlignCenter,
                str(d.get("label", "")),
            )
        painter.end()


class AccountEconomyDialog(QDialog):
    """Isolated per-account economy dialog: view/modify targets, baseline, and 4 metrics."""

    def __init__(
        self,
        parent,
        base_dir: Path,
        entry: dict,
        catalog: PriceCatalog | None = None,
        stock_getter: Callable[[], dict[str, int]] | None = None,
        log_fn: Callable[[str], None] | None = None,
        on_applied: Callable[[], None] | None = None,
        price_mode: str = "physical",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Per-Account Economy — @{entry.get('username', 'Unknown')}")
        self.resize(520, 430)
        self.base_dir = Path(base_dir)
        self.entry = entry
        self.catalog = catalog or PriceCatalog(self.base_dir / "cache")
        if not self.catalog.all_items():
            self.catalog.load_cache()
        self.stock_getter = stock_getter
        self.log_fn = log_fn
        self.on_applied = on_applied
        self.price_mode = "perm" if price_mode == "perm" else "physical"
        uid = str(entry.get("user_id") or entry.get("key") or "default")
        self.uid = uid
        self.economy = EconomyProfileStore(self.base_dir / "cache" / "accounts", uid)

        layout = QVBoxLayout(self)

        # Targets group
        g_targets = QGroupBox("Buy / Sell Targets (soft preferences)")
        tg = QVBoxLayout(g_targets)
        self.buy_edit = QLineEdit("; ".join(self.economy.data.get("targets", {}).get("buy_targets", [])))
        self.sell_edit = QLineEdit("; ".join(self.economy.data.get("targets", {}).get("sell_targets", [])))
        self.goal_edit = QLineEdit(self.economy.data.get("targets", {}).get("upgrade_goal_slug", ""))
        tg.addWidget(QLabel("Buy targets (semicolon-separated):"))
        tg.addWidget(self.buy_edit)
        tg.addWidget(QLabel("Sell targets (semicolon-separated):"))
        tg.addWidget(self.sell_edit)
        tg.addWidget(QLabel("Upgrade goal slug:"))
        tg.addWidget(self.goal_edit)
        layout.addWidget(g_targets)

        # Baseline group
        g_baseline = QGroupBox("Cost Basis (Baseline)")
        bg = QVBoxLayout(g_baseline)
        baseline = self.economy.data.get("baseline")
        if isinstance(baseline, dict) and baseline.get("items"):
            items_txt = "; ".join(f"{k}:{v['qty']}" for k, v in list(baseline["items"].items())[:8])
        else:
            items_txt = "(not captured yet — click 'Capture Baseline' after full Treasure sweep)"
        self.baseline_txt = QLabel(items_txt)
        bg.addWidget(QLabel("Baseline status:"))
        bg.addWidget(self.baseline_txt)
        btn_capture = QPushButton("Capture Baseline (Full Treasure Sweep)")
        btn_capture.clicked.connect(self._capture_baseline)
        bg.addWidget(btn_capture)
        layout.addWidget(g_baseline)

        # Metrics summary
        g_metrics = QGroupBox("Accounting Metrics (4 views)")
        mg = QVBoxLayout(g_metrics)
        self.metrics_txt = QLabel("— Loading metrics —")
        mg.addWidget(self.metrics_txt)
        self.pnl_chart = DailyPnlChartWidget()
        mg.addWidget(self.pnl_chart)
        layout.addWidget(g_metrics)

        # Buttons
        btns = QHBoxLayout()
        btn_apply = QPushButton("Apply Targets")
        btn_apply.clicked.connect(self._apply_targets)
        btn_save = QPushButton("Save Profile")
        btn_save.clicked.connect(self._save_profile)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.close)
        btns.addWidget(btn_apply)
        btns.addWidget(btn_save)
        btns.addWidget(btn_close)
        layout.addLayout(btns)

        self._update_metrics()

    def _resolve_stock(self) -> dict[str, int]:
        if self.stock_getter is not None:
            return dict(self.stock_getter() or {})
        u = str(self.entry.get("user_id") or "").strip()
        if u:
            inv_p = self.base_dir / "cache" / "accounts" / f"inv_{u}.json"
            if inv_p.exists():
                return InventoryTracker(inv_p).snapshot_stock()
        default_inv = self.base_dir / "cache" / "my_inventory.json"
        return InventoryTracker(default_inv).snapshot_stock() if default_inv.exists() else {}

    def _resolve_trade_records(self) -> list[dict]:
        u = str(self.entry.get("user_id") or "").strip()
        tr_p = (
            self.base_dir / "cache" / "accounts" / f"trades_{u}.jsonl"
            if u
            else self.base_dir / "cache" / "trade_history.jsonl"
        )
        if not tr_p.exists():
            return []
        try:
            return list(TradeLedger(tr_p)._records)
        except Exception:
            return []

    def _capture_baseline(self) -> None:
        """Capture baseline from current inventory after full Treasure sweep."""
        stock = self._resolve_stock()
        basis = self.economy.capture_baseline(stock, self.catalog, self.price_mode, "estimated_first_scan")
        self.baseline_txt.setText(f"Baseline captured: {basis['total_bfv']:,} BFV ({len(basis['unpriced_types'])} unpriced types)")
        self._update_metrics()

    def _apply_targets(self) -> None:
        """Save buy/sell targets from the dialog."""
        buy = [s.strip().lower() for s in self.buy_edit.text().split(";") if s.strip()]
        sell = [s.strip().lower() for s in self.sell_edit.text().split(";") if s.strip()]
        goal = self.goal_edit.text().strip().lower() or ""
        self.economy.set_targets(buy, sell, goal)
        if self.log_fn is not None:
            self.log_fn(f"ACCOUNT_ECONOMY_TARGETS_APPLIED uid={self.uid} buy={buy} sell={sell} goal={goal}")
        if self.on_applied is not None:
            self.on_applied()
        QMessageBox.information(self, "Applied", "Targets saved to isolated profile.")

    def _save_profile(self) -> None:
        """Save the economy profile with atomic file write."""
        try:
            self.economy.save()
            if self.on_applied is not None:
                self.on_applied()
            QMessageBox.information(self, "Saved", "Profile saved atomically via temp+PID file.")
            self._update_metrics()
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Failed to save profile: {e}")

    def _update_metrics(self) -> None:
        """Compute and display the 4 accounting metrics."""
        from bfv.models import CashBenchmark

        stock = self._resolve_stock()
        ledger_records = self._resolve_trade_records()
        cfg = load_config(self.base_dir / "config.json")
        kit = self.catalog.get_by_slug("kitsune")
        kit_bfv = kit.physical_value if kit else 0
        bench = CashBenchmark(
            kitsune_bfv=kit_bfv,
            anchor_price_egp=float(cfg.anchor_price_egp),
            usdt_to_egp=float(cfg.usdt_to_egp),
        )
        try:
            summary = compute_account_economy_summary(
                stock, ledger_records, self.economy.data, self.catalog, self.price_mode, bench
            )
            unpriced = summary.get("unpriced_types", [])
            unpriced_units = summary.get("unpriced_units", 0)
            current_bfv = summary.get("current_inventory_bfv", 0)
            fair_egp = summary.get("fair_egp")
            fair_usdt = summary.get("fair_usdt")
            realized = summary.get("realized_trade_pl_bfv", 0)
            unrealized = summary.get("unrealized_mtm_bfv")
            baseline_status = summary.get("baseline_status", "missing")
            market = summary.get("market_signal_summary", {})

            cash_str = ""
            if fair_egp is not None and fair_usdt is not None:
                cash_str = f" ({format_egp(fair_egp)} | {format_usdt(fair_usdt)})"

            lines = []
            lines.append(f"1. Current Inventory BFV: {current_bfv:,}{cash_str}")
            lines.append(f"   Unpriced types: {', '.join(unpriced[:6]) or 'none'} ({unpriced_units} units)")
            lines.append(f"2. Realized Trade P/L BFV: {realized:,}")
            lines.append(f"3. Unrealized MTM BFV: {f'{unrealized:,}' if unrealized is not None else 'N/A (no baseline)'}")
            lines.append(f"   Baseline status: {baseline_status}")
            lines.append(f"4. Market Signal: {market.get('status', 'unknown')} (history_days={market.get('history_days', 0)})")
            self.metrics_txt.setText("\n".join(lines))
            tr_p = self.base_dir / "cache" / "accounts" / f"trades_{self.uid}.jsonl"
            self.pnl_chart.set_series(
                compute_daily_pnl_series(tr_p, days=7, mode=self.price_mode, bench=bench)
            )
        except Exception as e:
            self.metrics_txt.setText(f"Error computing metrics: {e}")
