"""Pure headless W/F/L Trade Calculator engine matching BFV Hub web `#/calculator`."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .advisor import _is_special_item, _trade_beli_price, compute_beli_diff_pct
from .models import ARABIC_FRUIT_ALIASES, CashBenchmark, FruitItem, compute_cash_valuation
from .web_sync import DEFAULT_WEB_PAGE_URL

MAX_CALC_SLOTS = 4


@dataclass
class CalcSlot:
    item: FruitItem
    mode: str = "physical"  # "physical" | "perm"
    qty: int = 1

    def clean_mode(self) -> str:
        if self.mode == "perm" and not _is_special_item(self.item) and self.item.perm_value > 0:
            return "perm"
        return "physical"


@dataclass(frozen=True)
class CalcEvaluation:
    give_bfv: int
    get_bfv: int
    diff_bfv: int
    diff_pct: float
    verdict: str  # BIG_WIN | WIN | SMALL_WIN | FAIR | SMALL_LOSS | LOSS | BIG_LOSS
    give_demand: float
    get_demand: float
    give_egp: float
    get_egp: float
    diff_egp: float
    give_usdt: float
    get_usdt: float
    diff_usdt: float


@dataclass(frozen=True)
class BeliFillerOption:
    item: FruitItem
    beli_price: int
    physical_value: int
    covers_gap: bool


@dataclass(frozen=True)
class CalcBeliCheck:
    beli_give: int
    beli_get: int
    beli_diff_pct: float
    limit_pct: float
    beli_ok: bool
    bypass_reason: str  # "" | "perm_or_special"
    lower_side: str  # "" | "give" | "get"
    min_beli_needed: int
    suggested_fillers: tuple[BeliFillerOption, ...]


def encode_calc_slots(slots: list[CalcSlot]) -> str:
    """Encode slots to the exact BFV Hub web `#/calculator` query format (`slug:p,slug:m`)."""
    return ",".join(f"{s.item.slug}:{'m' if s.clean_mode() == 'perm' else 'p'}" for s in slots)


def build_calc_share_url(give_slots: list[CalcSlot], get_slots: list[CalcSlot]) -> str:
    """Build shareable URL linking directly to `https://goky40.github.io/bfv/#/calculator`."""
    base = f"{DEFAULT_WEB_PAGE_URL.rstrip('/')}/#/calculator"
    params: list[str] = []
    g_str = encode_calc_slots(give_slots)
    t_str = encode_calc_slots(get_slots)
    if g_str:
        params.append(f"g={g_str}")
    if t_str:
        params.append(f"t={t_str}")
    return f"{base}?{'&'.join(params)}" if params else base


def _sum_calc_side(slots: list[CalcSlot], bench: CashBenchmark) -> tuple[int, float, float, float]:
    bfv_sum = 0
    egp_sum = 0.0
    usdt_sum = 0.0
    dem_sum = 0.0
    units = 0
    for slot in slots:
        qty = max(1, int(slot.qty or 1))
        mode = slot.clean_mode()
        val = slot.item.value_for_mode(mode)
        bfv_sum += val * qty
        if bench.is_ready and val > 0:
            cv = compute_cash_valuation(val, bench)
            egp_sum += cv.fair_egp * qty
            usdt_sum += cv.fair_usdt * qty
        dem = (
            slot.item.perm_demand
            if (mode == "perm" and getattr(slot.item, "perm_demand", 0) > 0)
            else slot.item.demand
        )
        dem_sum += float(dem or 0) * qty
        units += qty
    return bfv_sum, egp_sum, usdt_sum, (dem_sum / units if units > 0 else 0.0)


def _classify_wfl_verdict(diff_pct: float) -> str:
    if diff_pct > 25.0:
        return "BIG_WIN"
    if diff_pct > 10.0:
        return "WIN"
    if diff_pct > 5.0:
        return "SMALL_WIN"
    if diff_pct >= -5.0:
        return "FAIR"
    if diff_pct >= -10.0:
        return "SMALL_LOSS"
    if diff_pct >= -25.0:
        return "LOSS"
    return "BIG_LOSS"


def evaluate_calculator_trade(
    give_slots: list[CalcSlot],
    get_slots: list[CalcSlot],
    bench: CashBenchmark,
) -> CalcEvaluation:
    """Pure W/F/L, demand, and Kitsune-anchored EGP/USDT evaluation matching web `bfvMath.ts`."""
    give_bfv, give_egp, give_usdt, give_dem = _sum_calc_side(give_slots, bench)
    get_bfv, get_egp, get_usdt, get_dem = _sum_calc_side(get_slots, bench)
    diff_bfv = get_bfv - give_bfv
    if give_bfv > 0:
        diff_pct = (diff_bfv / float(give_bfv)) * 100.0
    elif get_bfv > 0:
        diff_pct = 100.0
    else:
        diff_pct = 0.0

    return CalcEvaluation(
        give_bfv=give_bfv,
        get_bfv=get_bfv,
        diff_bfv=diff_bfv,
        diff_pct=diff_pct,
        verdict=_classify_wfl_verdict(diff_pct),
        give_demand=give_dem,
        get_demand=get_dem,
        give_egp=give_egp,
        get_egp=get_egp,
        diff_egp=get_egp - give_egp,
        give_usdt=give_usdt,
        get_usdt=get_usdt,
        diff_usdt=get_usdt - give_usdt,
    )


def _side_beli_and_bypass(slots: list[CalcSlot]) -> tuple[int, bool]:
    beli = 0
    bypass = False
    for slot in slots:
        qty = max(1, int(slot.qty or 1))
        if slot.clean_mode() == "perm" or _is_special_item(slot.item):
            bypass = True
        else:
            beli += _trade_beli_price(slot.item) * qty
    return beli, bypass


def _pick_beli_fillers(all_items: list[FruitItem], min_needed: int) -> tuple[BeliFillerOption, ...]:
    phys_fruits = [
        it
        for it in all_items
        if it.category == "Fruits" and not _is_special_item(it) and it.beli_price > 0
    ]
    full_covers = sorted(
        (it for it in phys_fruits if it.beli_price >= min_needed),
        key=lambda x: (x.physical_value, x.beli_price, x.name.lower()),
    )

    chosen: list[BeliFillerOption] = []
    used: set[str] = set()
    for it in full_covers[:3]:
        chosen.append(
            BeliFillerOption(
                item=it,
                beli_price=it.beli_price,
                physical_value=it.physical_value,
                covers_gap=True,
            )
        )
        used.add(it.slug)

    if len(chosen) < 3:
        partials = sorted(
            (it for it in phys_fruits if it.slug not in used),
            key=lambda x: (-x.beli_price, x.physical_value, x.name.lower()),
        )
        for it in partials:
            chosen.append(
                BeliFillerOption(
                    item=it,
                    beli_price=it.beli_price,
                    physical_value=it.physical_value,
                    covers_gap=it.beli_price >= min_needed,
                )
            )
            if len(chosen) >= 3:
                break
    return tuple(chosen)


def compute_mixed_beli_check_and_fillers(
    give_slots: list[CalcSlot],
    get_slots: list[CalcSlot],
    all_items: list[FruitItem],
) -> CalcBeliCheck:
    """Compute Roblox 40%/100% Beli check and cheapest physical filler fruits."""
    beli_give, bypass_give = _side_beli_and_bypass(give_slots)
    beli_get, bypass_get = _side_beli_and_bypass(get_slots)

    if bypass_give or bypass_get:
        return CalcBeliCheck(
            beli_give=beli_give,
            beli_get=beli_get,
            beli_diff_pct=0.0,
            limit_pct=100.0,
            beli_ok=True,
            bypass_reason="perm_or_special",
            lower_side="",
            min_beli_needed=0,
            suggested_fillers=(),
        )

    max_beli = max(beli_give, beli_get)
    min_beli = min(beli_give, beli_get)
    if max_beli <= 0:
        return CalcBeliCheck(0, 0, 0.0, 40.0, True, "", "", 0, ())

    diff_pct, beli_ok = compute_beli_diff_pct(beli_give, beli_get, max_diff_pct=40.0)
    if beli_ok or beli_give == beli_get:
        return CalcBeliCheck(beli_give, beli_get, diff_pct, 40.0, True, "", "", 0, ())

    lower_side = "give" if beli_give < beli_get else "get"
    min_needed = max(1, int(math.ceil(max_beli * 0.6 - min_beli)))
    return CalcBeliCheck(
        beli_give=beli_give,
        beli_get=beli_get,
        beli_diff_pct=diff_pct,
        limit_pct=40.0,
        beli_ok=False,
        bypass_reason="",
        lower_side=lower_side,
        min_beli_needed=min_needed,
        suggested_fillers=_pick_beli_fillers(all_items, min_needed),
    )


def matches_item_query(item: FruitItem, query: str) -> bool:
    """Case-insensitive English/Arabic fruit search matcher."""
    q = (query or "").strip().lower()
    if not q:
        return True
    hay = f"{item.name.lower()} {item.slug.lower()} {item.category.lower()}"
    if q in hay:
        return True
    return any(ar_key in q and en_val in hay for ar_key, en_val in ARABIC_FRUIT_ALIASES.items())
