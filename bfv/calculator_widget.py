"""Backward-compatible facade for `bfv.calc_engine` and `bfv.ui.calculator_tab`."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from .calc_engine import (
    MAX_CALC_SLOTS,
    BeliFillerOption,
    CalcBeliCheck,
    CalcEvaluation,
    CalcSlot,
    build_calc_share_url,
    compute_mixed_beli_check_and_fillers,
    encode_calc_slots,
    evaluate_calculator_trade,
)
from .scraper import PriceCatalog


def create_trade_calculator_widget(
    base_dir: Path,
    catalog_getter: Callable[[], PriceCatalog],
    status_callback: Callable[[str], None] | None = None,
    lang: str = "en",
):
    from .ui.calculator_tab import TradeCalculatorWidget

    return TradeCalculatorWidget(
        base_dir=base_dir,
        catalog_getter=catalog_getter,
        status_callback=status_callback,
        lang=lang,
    )


__all__ = [
    "MAX_CALC_SLOTS",
    "BeliFillerOption",
    "CalcBeliCheck",
    "CalcEvaluation",
    "CalcSlot",
    "build_calc_share_url",
    "compute_mixed_beli_check_and_fillers",
    "create_trade_calculator_widget",
    "encode_calc_slots",
    "evaluate_calculator_trade",
]
