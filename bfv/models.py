from __future__ import annotations

from dataclasses import dataclass, field
import re


def parse_value(raw: str | int | float | None) -> int:
    """Convert shorthand values like '30M', '2.22B', '550K', '1,500' to integer."""
    if raw is None:
        return 0
    if isinstance(raw, (int, float)):
        return int(raw)
    s = str(raw).strip().upper().replace(",", "").replace("$", "").replace(" ", "")
    if not s or s in {"N/A", "-", "NONE", "UNVALUED"}:
        return 0
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)([KMBT])?$", s)
    if not m:
        return 0
    num = float(m.group(1))
    suffix = m.group(2) or ""
    mult = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000, "T": 1_000_000_000_000}[suffix]
    return int(round(num * mult))


def format_value(val: int | float) -> str:
    """Format integer value cleanly like '80M', '1.25B', '550K'."""
    v = float(val)
    if v <= 0:
        return "0"
    if v >= 1_000_000_000:
        s = f"{v / 1_000_000_000:.2f}".rstrip("0").rstrip(".")
        return f"{s}B"
    if v >= 1_000_000:
        s = f"{v / 1_000_000:.2f}".rstrip("0").rstrip(".")
        return f"{s}M"
    if v >= 1_000:
        s = f"{v / 1_000:.1f}".rstrip("0").rstrip(".")
        return f"{s}K"
    return str(int(round(v)))


def normalize_name(name: str) -> str:
    """Normalize fruit / skin names for matching ('Hellfire (Gas)' == 'Hellfire Gas')."""
    s = name.lower().strip()
    s = s.replace("(", " ").replace(")", " ").replace("-", " ").replace("_", " ")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


# Arabic-to-English fruit/gamepass search aliases for quick lookup in Price Menu
ARABIC_FRUIT_ALIASES: dict[str, str] = {
    "كيتسوني": "kitsune",
    "التنين الغربي": "west dragon",
    "تنين غربي": "west dragon",
    "التنين الشرقي": "east dragon",
    "تنين شرقي": "east dragon",
    "تنين": "dragon",
    "المغناطيس": "magnet",
    "اليتي": "yeti",
    "يتي": "yeti",
    "النمر": "tiger",
    "نمر": "tiger",
    "العجين": "dough",
    "عجين": "dough",
    "الغاز": "gas",
    "غاز": "gas",
    "نار الجحيم": "hellfire gas",
    "السم": "venom",
    "سم": "venom",
    "الطيف": "spirit",
    "طيف": "spirit",
    "البرق البنفسجي": "purple lightning",
    "البرق": "lightning",
    "برق": "lightning",
    "بوذا": "buddha",
    "البوابة": "portal",
    "بوابة": "portal",
    "سيف الظلام": "dark blade",
    "تخزين فاكهة": "1 fruit storage",
    "مساحة فاكهة": "1 fruit storage",
    "دائم": "perm",
    "بيرم": "perm",
}


@dataclass(frozen=True)
class CashBenchmark:
    """Live Kitsune-anchored local cash pricing configuration (EGP & USDT)."""

    kitsune_bfv: int = 0
    anchor_price_egp: float = 95.0
    usdt_to_egp: float = 55.0

    @property
    def is_ready(self) -> bool:
        return self.kitsune_bfv > 0 and self.anchor_price_egp > 0 and self.usdt_to_egp > 0

    @property
    def rate_100m_egp(self) -> float:
        if self.kitsune_bfv <= 0 or self.anchor_price_egp <= 0:
            return 0.0
        return self.anchor_price_egp / (float(self.kitsune_bfv) / 100_000_000.0)

    @property
    def rate_100m_usdt(self) -> float:
        if self.usdt_to_egp <= 0:
            return 0.0
        return self.rate_100m_egp / self.usdt_to_egp


@dataclass(frozen=True)
class CashValuation:
    """Fair EGP & USDT pricing derived dynamically from live Kitsune BFV value."""

    bfv_value: int
    anchor_units: float
    fair_egp: float
    fair_usdt: float
    rate_100m_egp: float
    rate_100m_usdt: float

    @property
    def valid(self) -> bool:
        return self.bfv_value > 0 and self.rate_100m_egp > 0


def compute_cash_valuation(bfv_value: int | float, bench: CashBenchmark) -> CashValuation:
    """Compute Kitsune-anchored EGP & USDT fair prices without hardcoding Kitsune BFV."""
    val = int(round(bfv_value))
    if val <= 0 or not bench.is_ready:
        return CashValuation(
            bfv_value=max(0, val),
            anchor_units=0.0,
            fair_egp=0.0,
            fair_usdt=0.0,
            rate_100m_egp=bench.rate_100m_egp,
            rate_100m_usdt=bench.rate_100m_usdt,
        )
    anchor_units = float(val) / float(bench.kitsune_bfv)
    fair_egp = anchor_units * float(bench.anchor_price_egp)
    fair_usdt = fair_egp / float(bench.usdt_to_egp)
    return CashValuation(
        bfv_value=val,
        anchor_units=anchor_units,
        fair_egp=fair_egp,
        fair_usdt=fair_usdt,
        rate_100m_egp=bench.rate_100m_egp,
        rate_100m_usdt=bench.rate_100m_usdt,
    )


def format_egp(amount: float, signed: bool = False) -> str:
    """Format EGP value concisely ('95 EGP', '1,240 EGP', '4.5 EGP')."""
    v = abs(float(amount))
    if v >= 100.0:
        num = f"{v:,.0f}"
    elif v >= 10.0:
        num = f"{v:.1f}".rstrip("0").rstrip(".")
    elif v >= 0.1:
        num = f"{v:.2f}".rstrip("0").rstrip(".")
    else:
        num = "0"
    if signed:
        prefix = "+" if amount >= 0 else "-"
        return f"{prefix}{num} EGP"
    return f"{num} EGP"


def format_usdt(amount: float, signed: bool = False) -> str:
    """Format USDT value concisely ('$1.73', '+$0.51')."""
    v = abs(float(amount))
    if v >= 100.0:
        num = f"{v:,.1f}".rstrip("0").rstrip(".")
    elif v >= 0.01:
        num = f"{v:.2f}"
    else:
        num = "0.00"
    if signed:
        prefix = "+" if amount >= 0 else "-"
        return f"{prefix}${num}"
    return f"${num}"


def format_cash_pair(bfv_value: int | float, bench: CashBenchmark, signed: bool = False) -> str:
    """Return compact '95 EGP ($1.73)' or empty string if Kitsune live anchor unavailable."""
    if not bench.is_ready:
        return ""
    if signed:
        raw_val = float(bfv_value)
        cv = compute_cash_valuation(abs(raw_val), bench)
        sign = 1.0 if raw_val >= 0 else -1.0
        return f"{format_egp(sign * cv.fair_egp, signed=True)} ({format_usdt(sign * cv.fair_usdt, signed=True)})"
    cv = compute_cash_valuation(bfv_value, bench)
    if not cv.valid:
        return ""
    return f"{format_egp(cv.fair_egp)} ({format_usdt(cv.fair_usdt)})"


def classify_trend_risk(trend: str, demand: int = 0) -> tuple[str, float]:
    """Return (short_label, resale_multiplier) following BFV cash risk rules."""
    t = (trend or "").strip().lower()
    if any(k in t for k in ("declining", "lowering", "dropping", "falling")):
        return ("High Drop Risk (-12.5%)", 0.875)
    if any(k in t for k in ("underpaid", "fluctuating")):
        return ("Slow / Discount Risk (-5%)", 0.95)
    if any(k in t for k in ("overpaid", "doing well")) or demand >= 8:
        return ("High Liquidity / Fast", 1.0)
    if "recovering" in t:
        return ("Recovering / Hold", 1.0)
    return ("Stable", 1.0)


@dataclass
class FruitItem:
    slug: str
    name: str
    category: str = "Fruits"
    rarity: str = ""
    physical_value: int = 0
    physical_str: str = "0"
    perm_value: int = 0
    perm_str: str = ""
    beli_price: int = 0       # In-game Beli value (used for Roblox 40% trade rule!)
    demand: int = 0
    trend: str = ""
    image_path: str = ""      # Site path e.g. '6b/6be0e...webp'
    image_url: str = ""       # Full URL
    local_icon: str = ""      # Local cached file path
    aliases: list[str] = field(default_factory=list)
    valuation_status: str = "unpriced"  # priced, offer_only (O/C/C/C), or unpriced
    robux_price: int = 0
    perm_demand: int = 0
    value_min: int = 0
    value_max: int = 0

    def value_for_mode(self, mode: str = "physical") -> int:
        if mode == "perm":
            if self.perm_value > 0:
                return self.perm_value
            # Gamepasses, Limiteds, and Skins can have only one catalog price.
            # Fruits without an explicit Permanent value are not valued as physical.
            if self.category in {"Gamepasses", "Limiteds", "Skins"}:
                return self.physical_value
            return 0
        return self.physical_value

    def is_hot(self) -> bool:
        """True if fruit is Overpaid / Doing Well or very high demand (8-10)."""
        t = self.trend.lower()
        return self.demand >= 8 or any(k in t for k in ("overpaid", "doing well", "rising", "hype"))

    def is_weak(self) -> bool:
        """True if fruit is Underpaid / Dropping or low demand (<= 4)."""
        t = self.trend.lower()
        if any(k in t for k in ("underpaid", "declining", "lowering", "dropping", "falling")):
            return True
        return 0 < self.demand <= 4

    def to_dict(self) -> dict:
        return {
            "slug": self.slug,
            "name": self.name,
            "category": self.category,
            "rarity": self.rarity,
            "physical_value": self.physical_value,
            "physical_str": self.physical_str,
            "perm_value": self.perm_value,
            "perm_str": self.perm_str,
            "beli_price": self.beli_price,
            "demand": self.demand,
            "trend": self.trend,
            "image_path": self.image_path,
            "image_url": self.image_url,
            "local_icon": self.local_icon,
            "aliases": self.aliases,
            "valuation_status": self.valuation_status,
            "robux_price": self.robux_price,
            "perm_demand": self.perm_demand,
            "value_min": self.value_min,
            "value_max": self.value_max,
        }

    @classmethod
    def from_dict(cls, d: dict) -> FruitItem:
        raw_status = str(d.get("valuation_status") or "").strip().lower()
        raw_physical = re.sub(r"\s+", "", str(d.get("physical_str", ""))).upper()
        if raw_status not in {"priced", "offer_only", "unpriced"}:
            raw_status = (
                "offer_only" if raw_physical in {"O/C", "C/C"}
                else ("priced" if int(d.get("physical_value", 0) or 0) > 0 else "unpriced")
            )
        return cls(
            slug=d.get("slug", ""),
            name=d.get("name", ""),
            category=d.get("category", "Fruits"),
            rarity=d.get("rarity", ""),
            physical_value=int(d.get("physical_value", 0)),
            physical_str=d.get("physical_str", "0"),
            perm_value=int(d.get("perm_value", 0)),
            perm_str=d.get("perm_str", ""),
            beli_price=int(d.get("beli_price", 0)),
            demand=int(d.get("demand", 0)),
            trend=d.get("trend", ""),
            image_path=d.get("image_path", ""),
            image_url=d.get("image_url", ""),
            local_icon=d.get("local_icon", ""),
            aliases=list(d.get("aliases", [])),
            valuation_status=raw_status,
            robux_price=int(d.get("robux_price", 0) or 0),
            perm_demand=int(d.get("perm_demand", 0) or 0),
            value_min=int(d.get("value_min", 0) or 0),
            value_max=int(d.get("value_max", 0) or 0),
        )


@dataclass(frozen=True)
class CashDealAudit:
    """Bundle audit & flipping profit summary anchored dynamically to live Kitsune value."""

    total_bfv: int
    anchor_units: float
    total_fair_egp: float
    total_fair_usdt: float
    offer_egp: float
    offer_usdt: float
    difference_egp: float
    has_kitsune_isolation: bool
    remainder_bfv: int
    remainder_paid_egp: float
    remainder_fair_egp: float
    remainder_effective_rate_100m: float
    premium_or_discount_pct: float
    realistic_resale_egp: float
    gross_profit_egp: float
    expected_net_profit_egp: float
    roi_pct: float
    risk_notes: tuple[str, ...] = ()


def audit_cash_deal(
    entries: list[tuple[FruitItem, int, str]],
    offer_amount: float,
    offer_currency: str,
    bench: CashBenchmark,
) -> CashDealAudit:
    """
    Evaluate a single item or bundle cash offer (EGP or USDT), isolating physical Kitsune
    when present and applying trend-risk resale multipliers.
    """
    offer_curr = (offer_currency or "EGP").strip().upper()
    offer_egp = float(offer_amount) * float(bench.usdt_to_egp) if offer_curr == "USDT" else float(offer_amount)
    offer_usdt = (offer_egp / float(bench.usdt_to_egp)) if bench.usdt_to_egp > 0 else 0.0

    total_bfv = 0
    kitsune_bfv_total = 0
    realistic_resale_egp = 0.0
    notes: list[str] = []

    for item, qty, m in entries:
        q = max(1, int(qty))
        mode = "perm" if m == "perm" else "physical"
        line_bfv = item.value_for_mode(mode) * q
        total_bfv += line_bfv
        if item.slug == "kitsune" and mode == "physical":
            kitsune_bfv_total += line_bfv
        if bench.is_ready and line_bfv > 0:
            line_fair = compute_cash_valuation(line_bfv, bench).fair_egp
            risk_lbl, mult = classify_trend_risk(item.trend, item.demand)
            realistic_resale_egp += line_fair * mult
            if mult < 1.0:
                notes.append(f"{item.name}: {risk_lbl}")

    total_val = compute_cash_valuation(total_bfv, bench)
    total_fair_egp = total_val.fair_egp
    total_fair_usdt = total_val.fair_usdt
    diff_egp = offer_egp - total_fair_egp

    has_iso = bench.is_ready and kitsune_bfv_total > 0 and total_bfv > kitsune_bfv_total
    if has_iso:
        anchor_total_egp = compute_cash_valuation(kitsune_bfv_total, bench).fair_egp
        rem_bfv = total_bfv - kitsune_bfv_total
        rem_paid = offer_egp - anchor_total_egp
        rem_fair = compute_cash_valuation(rem_bfv, bench).fair_egp
        rem_rate_100m = (rem_paid / (float(rem_bfv) / 100_000_000.0)) if rem_bfv > 0 else 0.0
        prem_pct = (
            ((rem_rate_100m - bench.rate_100m_egp) / bench.rate_100m_egp) * 100.0
            if bench.rate_100m_egp > 0
            else 0.0
        )
    else:
        rem_bfv = total_bfv
        rem_paid = offer_egp
        rem_fair = total_fair_egp
        rem_rate_100m = (offer_egp / (float(total_bfv) / 100_000_000.0)) if total_bfv > 0 else 0.0
        prem_pct = (((offer_egp - total_fair_egp) / total_fair_egp) * 100.0) if total_fair_egp > 0 else 0.0

    gross_profit = total_fair_egp - offer_egp
    net_profit = realistic_resale_egp - offer_egp
    roi = ((net_profit / offer_egp) * 100.0) if offer_egp > 0 else 0.0

    return CashDealAudit(
        total_bfv=total_bfv,
        anchor_units=total_val.anchor_units,
        total_fair_egp=total_fair_egp,
        total_fair_usdt=total_fair_usdt,
        offer_egp=offer_egp,
        offer_usdt=offer_usdt,
        difference_egp=diff_egp,
        has_kitsune_isolation=has_iso,
        remainder_bfv=rem_bfv,
        remainder_paid_egp=rem_paid,
        remainder_fair_egp=rem_fair,
        remainder_effective_rate_100m=rem_rate_100m,
        premium_or_discount_pct=prem_pct,
        realistic_resale_egp=realistic_resale_egp,
        gross_profit_egp=gross_profit,
        expected_net_profit_egp=net_profit,
        roi_pct=roi,
        risk_notes=tuple(notes),
    )


@dataclass
class PriceChange:
    slug: str
    name: str
    old_value: int
    new_value: int
    delta: int
    owned_qty: int = 0

    def summary(self) -> str:
        arrow = "▲" if self.delta > 0 else "▼"
        sign = "+" if self.delta > 0 else "-"
        return f"{arrow} {self.name}: {format_value(self.old_value)}→{format_value(self.new_value)} ({sign}{format_value(abs(self.delta))})"


@dataclass
class DetectedFruit:
    bbox: tuple[int, int, int, int]  # x, y, w, h relative to captured frame
    item: FruitItem
    quantity: int = 1
    is_retained: bool = False
    confidence: float = 0.0
    method: str = "hybrid"
    raw_ocr: str = ""

    def unit_value(self, mode: str = "physical") -> int:
        return self.item.value_for_mode(mode)

    def total_value(self, mode: str = "physical") -> int:
        return self.unit_value(mode) * max(1, self.quantity)


def select_live_trade_offer(
    observed_offer: list[DetectedFruit],
    last_valid_offer: list[DetectedFruit],
    preserve_if_empty: bool,
) -> list[DetectedFruit]:
    """Use live slots when present; only preserve a snapshot across an obscured empty frame."""
    if observed_offer:
        return list(observed_offer)
    if preserve_if_empty and last_valid_offer:
        return list(last_valid_offer)
    return []


@dataclass
class FrameAnalysis:
    detections: list[DetectedFruit] = field(default_factory=list)
    elapsed_ms: float = 0.0
    frame_size: tuple[int, int] = (0, 0)
    active_tab: str = ""  # "", "trade", "treasure", "wardrobe", "backpack", "stash", "build"
    their_live_beli: int | None = None  # Parsed 'Value: $X' from bottom-right of TREASURE TRADE
    trade_split_x: float = 0.0  # Exact center divider X of TREASURE TRADE window when active
    trade_box: tuple[int, int, int, int] | None = None  # (tx, ty, tw, th) of TREASURE TRADE box
    left_picker_open: bool = False  # True while '+' Search fruit picker covers Left side of Trade
    picker_scrolling: bool = False  # True while user is actively scrolling inside '+' Search grid
    picker_empty_results: bool = False  # True when '+' Search is open and query matches 0 items in bag!
    picker_query_text: str = ""         # Parsed query inside '+' Search when picker_empty_results is True
    blocked_trade_fruit: str = ""   # Slug of fruit rejected by Roblox 'exceed their fruit capacity' toast
    receiver_capacity: int | None = None  # Receiver's fruit storage cap parsed from Roblox toast (e.g. 1, 2)
    red_toast_visible: bool = False       # Instant (<0.2ms) visual detection of top red error banner
    receiver_full_toast: bool = False     # True when OCR confirms toast is a 'Receiver cannot receive / capacity' error
    your_ready: bool = False        # True when Left side shows green 'Ready!' in TREASURE TRADE
    their_ready: bool = False       # True when Right side shows green 'Ready!' in TREASURE TRADE
    your_live_beli: int | None = None  # Live parsed 'Value: $X' from bottom-left of TREASURE TRADE (works even while + Search is open!)
    treasure_scroll_pos: str = ""   # "", "single_page", "top", "mid", "bottom"

    def grand_total(self, mode: str = "physical") -> int:
        return sum(d.total_value(mode) for d in self.detections)

    def total_count(self) -> int:
        return sum(max(1, d.quantity) for d in self.detections)

