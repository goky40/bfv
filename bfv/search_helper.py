from __future__ import annotations

import ctypes
import json
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .advisor import TradePattern
from .models import DetectedFruit, FruitItem


def stock_excluding_offer(
    owned_stock: dict[str, int], offer: list[DetectedFruit]
) -> dict[str, int]:
    """Return positive owned quantities after accounting for copies already in this offer."""
    available = {str(slug): max(0, int(qty)) for slug, qty in owned_stock.items()}
    for det in offer:
        slug = det.item.slug
        remaining = max(0, available.get(slug, 0) - max(1, int(det.quantity)))
        if remaining:
            available[slug] = remaining
        else:
            available.pop(slug, None)
    return available

# Win32 Clipboard & SendInput constants
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_CONTROL = 0x11
VK_BACK = 0x08
VK_A = 0x41
VK_F1 = 0x70
VK_LBUTTON = 0x01


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _item_trade_beli(item: FruitItem) -> int:
    if item.category in {"Limiteds", "Skins", "Gamepasses"} or item.rarity in {"Limited", "Gamepass"}:
        return 0
    return item.beli_price

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = ctypes.c_void_p
_kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
_kernel32.GlobalUnlock.restype = ctypes.c_int
_kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
_kernel32.GlobalFree.restype = ctypes.c_void_p

_user32.OpenClipboard.argtypes = [ctypes.c_void_p]
_user32.OpenClipboard.restype = ctypes.c_int
_user32.EmptyClipboard.argtypes = []
_user32.EmptyClipboard.restype = ctypes.c_int
_user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
_user32.SetClipboardData.restype = ctypes.c_void_p
_user32.CloseClipboard.argtypes = []
_user32.CloseClipboard.restype = ctypes.c_int


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("ki", _KEYBDINPUT),
        ("mi", _MOUSEINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("union", _INPUT_UNION),
    ]


_user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
_user32.SendInput.restype = ctypes.c_uint


def _ingame_picker_name(item: FruitItem) -> str:
    """Canonical display name inside Blox Fruits' in-trade '+ Search' picker."""
    if item.slug == "west-dragon":
        return "Dragon (West)"
    if item.slug == "east-dragon":
        return "Dragon (East)"
    return item.name.strip()


def _ranks_above_in_picker(other: FruitItem, target: FruitItem) -> bool:
    """True if `other` typically appears BEFORE `target` in Blox Fruits' value/rarity-sorted Search grid."""
    o_spec = other.category in {"Limiteds", "Skins", "Gamepasses"} or other.rarity in {"Limited", "Gamepass"}
    t_spec = target.category in {"Limiteds", "Skins", "Gamepasses"} or target.rarity in {"Limited", "Gamepass"}
    if o_spec != t_spec:
        return o_spec
    if other.beli_price != target.beli_price:
        return other.beli_price > target.beli_price
    return other.physical_value >= target.physical_value


def _is_subsequence(sub: str, target: str) -> bool:
    """True if all characters of `sub` appear in `target` in left-to-right order (e.g. 'mam' in 'magma')."""
    it = iter(target)
    return all(ch in it for ch in sub)


def _edit_distance_le1(a: str, b: str) -> bool:
    """Fast check for Levenshtein distance <= 1 between equal- or adjacent-length short strings."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diffs = sum(1 for ca, cb in zip(a, b, strict=True) if ca != cb)
        return diffs <= 1
    # Ensure la < lb (1 insertion in b)
    if la > lb:
        a, b = b, a
        la, lb = lb, la
    i = j = diffs = 0
    while i < la and j < lb:
        if a[i] == b[j]:
            i += 1
            j += 1
        else:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
    return True


def _picker_fuzzy_collides(sub: str, other_low: str, other_words: list[str]) -> bool:
    """
    Model Blox Fruits' in-trade '+ Search' loose matching so short codes like 'mam'
    are recognized as colliding with 'magma' (ordered subsequence m-a-m in m-a-g-m-a
    or 1-char edit window on short 3..4-char queries).
    """
    if sub in other_low or _is_subsequence(sub, other_low):
        return True
    ls = len(sub)
    if ls <= 4:
        for ow in other_words:
            if len(ow) < ls:
                if _edit_distance_le1(sub, ow):
                    return True
                continue
            for idx in range(0, len(ow) - ls + 1):
                if _edit_distance_le1(sub, ow[idx : idx + ls]):
                    return True
    return False


_BASE_FRUIT_TAILS: tuple[str, ...] = (
    "west dragon",
    "east dragon",
    "lightning",
    "blizzard",
    "creation",
    "kitsune",
    "mammoth",
    "gravity",
    "diamond",
    "phoenix",
    "control",
    "spirit",
    "spider",
    "shadow",
    "rubber",
    "portal",
    "magnet",
    "buddha",
    "dragon",
    "magma",
    "quake",
    "light",
    "ghost",
    "eagle",
    "sound",
    "venom",
    "dough",
    "tiger",
    "flame",
    "smoke",
    "spike",
    "blade",
    "pain",
    "bomb",
    "love",
    "sand",
    "dark",
    "yeti",
    "spin",
    "gas",
    "ice",
)


def _full_picker_query(item: FruitItem) -> str:
    """
    Exact full search query for `item` when an abbreviation would collide with another item:
      - Standard fruits: exact full fruit name ('mammoth', 'magma', 'lightning', 'light', 't-rex')
      - West / East Dragon: 'dragon (west)' / 'dragon (east)'
      - Limited skins: full distinctive skin name before the base fruit ('hellfire', 'super spirit',
        'rose quartz', 'crimson empyrean') so it matches whether Roblox wraps the fruit in '()' or not
      - Gamepasses: full gamepass name without leading '+' ('1 fruit storage', '2x mastery')
    """
    if item.slug == "west-dragon":
        return "dragon (west)"
    if item.slug == "east-dragon":
        return "dragon (east)"
    disp = _ingame_picker_name(item).strip()
    if item.category == "Gamepasses" or item.rarity == "Gamepass":
        return disp.lstrip("+").strip().lower()
    if item.category in {"Limiteds", "Skins"} or item.rarity == "Limited":
        if "(" in disp:
            pref = disp.split("(", 1)[0].strip().lower()
            if pref:
                return pref
        low = disp.lower()
        for tail in _BASE_FRUIT_TAILS:
            suffix = f" {tail}"
            if low.endswith(suffix) and len(low) > len(suffix):
                mod = low[: -len(suffix)].strip()
                if len(mod) >= 3:
                    return mod
        return low
    return disp.lower()


def compute_search_plan(
    item: FruitItem,
    catalog_items: list[FruitItem] | None = None,
    owned_stock: dict[str, int] | None = None,
    smart_key: bool = False,
) -> tuple[str, str]:
    """
    Smart bag-aware search planner for Blox Fruits' in-trade '+ Search' box:
      1) Checks ONLY the fruits/skins you actually own in `owned_stock` when your bag is loaded
         (falling back to `catalog_items` only when `owned_stock` is empty/unscanned), so unowned
         skins/fruits never create false confusion or warning clutter!
      2) Fast Abbreviation vs Exact Full Name:
         - If a short prefix code (3..5 chars, e.g. `'mam'`, `'por'`, `'pai'`, `'bud'`, `'hellf'`)
           has ZERO similarity (substring, ordered subsequence like `'mam'` in `'magma'`, or 1-edit
           fuzzy match) with your other owned items, uses the concise code cleanly.
         - The moment ANY similarity exists with another item you own (e.g. you own `Magma` while
           searching `Mammoth`, or own `Light` while searching `Lightning`, or own `Creation` while
           searching `Control`), automatically puts the **exact full name** (`'mammoth'`,
           `'lightning'`, `'control'`, `'spider'`) to eliminate the mix-up!
      3) Shows a clean warning ONLY if another item *in your bag* still matches even the full name
         (e.g. you actually own `Hellfire Gas` while searching `Gas`, or own `Lightning` while
         searching `Light`).
    """
    import re as _re

    disp = _ingame_picker_name(item)
    t_low = disp.lower()
    full_q = _full_picker_query(item)
    cat_list = list(catalog_items) if catalog_items else []
    owned_map = {k: v for k, v in (owned_stock or {}).items() if v and v > 0}
    has_bag = bool(owned_map)

    # Active competitor pool: strictly your owned bag when known; full catalog only when bag is unscanned!
    competitors: list[tuple[FruitItem, str, list[str], bool]] = []
    for o in cat_list:
        if o.slug == item.slug:
            continue
        in_bag = owned_map.get(o.slug, 0) > 0
        if has_bag and not in_bag:
            continue
        o_low = _ingame_picker_name(o).lower()
        o_words = _re.findall(r"[a-z0-9]+", o_low)
        above = _ranks_above_in_picker(o, item)
        competitors.append((o, o_low, o_words, above))

    def _find_collisions(q_str: str) -> tuple[list[FruitItem], list[FruitItem]]:
        q_words = _re.findall(r"[a-z0-9]+", q_str)
        sub_hits: list[FruitItem] = []
        fuz_hits: list[FruitItem] = []
        for o, o_low, o_words, _ in competitors:
            if q_str in o_low:
                sub_hits.append(o)
                fuz_hits.append(o)
            elif _picker_fuzzy_collides(q_str, o_low, o_words):
                fuz_hits.append(o)
            elif len(q_words) == 1 and len(o_low) >= 4 and len(q_str) > len(o_low) and q_str.startswith(o_low):
                # Note: full name like 'lightning' (> 'light') does NOT match 'light' in Roblox once typed;
                # only short prefixes shorter/equal to `o_low` collide.
                pass
        return sub_hits, fuz_hits

    # Smart Key Copier: when requested and catalog_items is known, discover the shortest
    # 100%-collision-free word-start key (3..6 chars, saving >= 2 chars) to skip scrolling/typing.
    chosen_q = full_q
    if smart_key and cat_list:
        words = [w for w in _re.findall(r"[a-z0-9]+", t_low) if len(w) >= 3]
        key_cands: list[tuple[int, str]] = []
        for w in words:
            for length in range(3, min(7, len(w) + 1)):
                sub = w[:length]
                if len(full_q) - len(sub) < 2:
                    continue
                sub_hits, fuz_hits = _find_collisions(sub)
                if not sub_hits and not fuz_hits:
                    key_cands.append((length, sub))
                    break
        if key_cands:
            key_cands.sort(key=lambda pair: (pair[0], pair[1]))
            chosen_q = key_cands[0][1]

    rem_sub_hits, rem_fuz_hits = _find_collisions(chosen_q)
    # Only real substring matches in Roblox can appear for full names
    active_blockers = rem_sub_hits if len(chosen_q) >= 5 else rem_fuz_hits

    hint = ""
    if active_blockers:
        # Sort higher-ranked items first in the label warning for clarity
        ordered_b = sorted(
            active_blockers,
            key=lambda o: (0 if _ranks_above_in_picker(o, item) else 1, -o.physical_value, o.name),
        )
        b_names = ", ".join(o.name for o in ordered_b[:2])
        more = "…" if len(ordered_b) > 2 else ""
        where_lbl = "Similar in your bag" if has_bag else "Similar results"
        hint = f"⚠ {where_lbl}: {b_names}{more}. Select the tile labeled '{item.name}'."
    return chosen_q, hint


def search_query_for_item(
    item: FruitItem,
    catalog_items: list[FruitItem] | None = None,
    owned_stock: dict[str, int] | None = None,
) -> str:
    """Return the smart minimal collision-free search code for Blox Fruits' '+ Search' bar."""
    q, _ = compute_search_plan(item, catalog_items=catalog_items, owned_stock=owned_stock)
    return q


def copy_to_clipboard(text: str) -> bool:
    """Copy Unicode text safely to the Windows clipboard via ctypes."""
    if not text:
        return False
    encoded = (text + "\x00").encode("utf-16-le")
    for _ in range(3):
        if _user32.OpenClipboard(None):
            h_mem = None
            try:
                _user32.EmptyClipboard()
                h_mem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
                if not h_mem:
                    return False
                ptr = _kernel32.GlobalLock(h_mem)
                if not ptr:
                    _kernel32.GlobalFree(h_mem)
                    return False
                try:
                    ctypes.memmove(ptr, encoded, len(encoded))
                finally:
                    _kernel32.GlobalUnlock(h_mem)
                if not _user32.SetClipboardData(CF_UNICODETEXT, h_mem):
                    _kernel32.GlobalFree(h_mem)
                    return False
                h_mem = None  # Clipboard owns memory now
                return True
            finally:
                _user32.CloseClipboard()
        time.sleep(0.015)
    return False


def clear_clipboard_text() -> bool:
    """Empty Windows clipboard safely so a rejected fruit isn't pasted again by muscle memory."""
    for _ in range(3):
        if _user32.OpenClipboard(None):
            try:
                _user32.EmptyClipboard()
                return True
            finally:
                _user32.CloseClipboard()
        time.sleep(0.015)
    return False


def _send_vk(vk: int, key_up: bool = False) -> None:
    inp = _INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki.wVk = vk
    inp.union.ki.wScan = 0
    inp.union.ki.dwFlags = KEYEVENTF_KEYUP if key_up else 0
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def _send_unicode_char(ch: str) -> None:
    code = ord(ch)
    down = _INPUT()
    down.type = INPUT_KEYBOARD
    down.union.ki.wVk = 0
    down.union.ki.wScan = code
    down.union.ki.dwFlags = KEYEVENTF_UNICODE

    up = _INPUT()
    up.type = INPUT_KEYBOARD
    up.union.ki.wVk = 0
    up.union.ki.wScan = code
    up.union.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP

    arr = (_INPUT * 2)(down, up)
    _user32.SendInput(2, arr, ctypes.sizeof(_INPUT))


def type_search_text_async(
    text: str,
    wait_vk_release: int = VK_F1,
    clear_existing: bool = True,
) -> None:
    """
    User-triggered (F1) Unicode typer for the currently focused Search box.
    - NEVER clicks or moves the mouse, NEVER hits Enter or Accept.
    - Works identically whether Windows keyboard layout is Arabic or English!
    """
    if not text:
        return

    def _worker() -> None:
        # Wait briefly until user releases F1 and any modifier keys so Ctrl+A doesn't collide
        t0 = time.monotonic()
        while (time.monotonic() - t0) < 0.35:
            if not (_user32.GetAsyncKeyState(wait_vk_release) & 0x8000):
                break
            time.sleep(0.012)
        t_mod = time.monotonic()
        while (time.monotonic() - t_mod) < 0.25:
            if not (
                (_user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                or (_user32.GetAsyncKeyState(0x12) & 0x8000)
                or (_user32.GetAsyncKeyState(0x10) & 0x8000)
            ):
                break
            time.sleep(0.012)
        time.sleep(0.03)

        if clear_existing:
            # Ctrl+A then Backspace clears any old search query in the focused box
            _send_vk(VK_CONTROL, False)
            _send_vk(VK_A, False)
            _send_vk(VK_A, True)
            _send_vk(VK_CONTROL, True)
            time.sleep(0.03)
            _send_vk(VK_BACK, False)
            _send_vk(VK_BACK, True)
            time.sleep(0.04)

        for ch in text:
            _send_unicode_char(ch)
            time.sleep(0.014)

    threading.Thread(target=_worker, daemon=True, name="F1SearchTyper").start()


@dataclass
class FillStep:
    item: FruitItem
    search_text: str
    slot_num: int         # 1-based index in the queue
    placed: bool = False  # True once verified on Left side of TREASURE TRADE!
    collision_hint: str = ""  # Shown when an owned skin shares the base fruit's full name!
    skip_search: bool = False   # True when NO Ctrl+V/typing is needed (Top of bag / Same tile / Shared screen)
    skip_reason: str = ""       # "TOP_OF_BAG" | "SAME_TILE" | "SHARED_QUERY" | ""
    grid_rank: int = 0          # Predicted 1-based position inside '+ Search' bag grid


@dataclass
class FillQueueSnapshot:
    active: bool = False
    pattern_index: int = -1       # 0..3 matching [1]..[4]
    pattern_tag: str = ""
    steps: list[FillStep] = field(default_factory=list)
    done: bool = False
    next_step: FillStep | None = None
    placed_count: int = 0
    total_count: int = 0
    target_name: str = ""         # For UPGRADE plans (e.g. "Kitsune")
    # Live Ctrl+V & Opponent Space Monitor state (always visible next to + Search!):
    action_state: str = "IDLE"    # "IDLE", "READY", "CHECKING", "ADDED", "NO_SPACE", "STOP_NO_SPACE", "STUCK", "DONE"
    status_title: str = ""
    status_sub: str = ""
    rejected_fruits: list[str] = field(default_factory=list)
    receiver_cap: int | None = None
    searches_needed: int = 0
    naive_searches: int = 0
    searches_saved: int = 0


def estimate_bag_grid_ranks(
    catalog_items: list[FruitItem] | None,
    owned_stock: dict[str, int] | None,
) -> dict[str, tuple[int, int]]:
    """
    Predict each owned item's 1-based rank `(rank, total_bag_types)` in Blox Fruits'
    in-trade '+ Search' menu (sorted Special/Limited/Gamepass first, then Beli desc, BFV desc).
    """
    if not catalog_items or not owned_stock:
        return {}
    owned_items: list[FruitItem] = []
    seen: set[str] = set()
    for it in catalog_items:
        if it.slug in seen:
            continue
        if int(owned_stock.get(it.slug, 0) or 0) > 0:
            seen.add(it.slug)
            owned_items.append(it)
    if not owned_items:
        return {}
    owned_items.sort(
        key=lambda x: (
            0
            if (x.category in {"Limiteds", "Skins", "Gamepasses"} or x.rarity in {"Limited", "Gamepass"})
            else 1,
            -int(x.beli_price or 0),
            -int(x.physical_value or 0),
            x.name.lower(),
        )
    )
    tot = len(owned_items)
    return {it.slug: (idx + 1, tot) for idx, it in enumerate(owned_items)}


class PickerSearchAI:
    """
    Lightweight self-learning picker speed & scroll-friction memory.
    Learns from live placement duration & `picker_scrolling` events whether a fruit's
    abbreviated `smart_key` causes extra scrolling/confusion, and upgrades it to full name.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._lock = threading.RLock()
        self._stats: dict[str, dict] = {}
        if self.path is not None:
            self._load()

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("stats"), dict):
                with self._lock:
                    for k, v in raw["stats"].items():
                        if isinstance(v, dict):
                            self._stats[str(k)] = {
                                "hits": max(0, int(v.get("hits", 0) or 0)),
                                "scrolls": max(0, int(v.get("scrolls", 0) or 0)),
                                "total_sec": max(0.0, float(v.get("total_sec", 0.0) or 0.0)),
                                "avoid_short": bool(v.get("avoid_short", False)),
                            }
        except Exception:
            pass

    def _save(self) -> None:
        if self.path is None:
            return
        with self._lock:
            payload = {"version": 1, "stats": dict(sorted(self._stats.items()))}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    def should_avoid_short(self, slug: str) -> bool:
        with self._lock:
            rec = self._stats.get(slug)
            return bool(rec and rec.get("avoid_short", False))

    def record_step_outcome(
        self,
        slug: str,
        elapsed_sec: float,
        saw_scroll: bool,
        was_short_key: bool,
    ) -> None:
        if not slug:
            return
        clamped = max(0.05, min(20.0, float(elapsed_sec)))
        with self._lock:
            rec = self._stats.setdefault(
                slug,
                {"hits": 0, "scrolls": 0, "total_sec": 0.0, "avoid_short": False},
            )
            rec["hits"] += 1
            if saw_scroll:
                rec["scrolls"] += 1
            rec["total_sec"] += clamped
            avg = rec["total_sec"] / max(1, rec["hits"])
            if was_short_key and (saw_scroll or (rec["hits"] >= 2 and avg >= 4.0)):
                rec["avoid_short"] = True
            elif not saw_scroll and rec["scrolls"] == 0 and rec["hits"] >= 4 and avg < 2.2:
                rec["avoid_short"] = False
        self._save()

    def summary_metrics(self) -> dict[str, object]:
        with self._lock:
            n_fruits = len(self._stats)
            tot_hits = sum(int(v.get("hits", 0)) for v in self._stats.values())
            tot_scrolls = sum(int(v.get("scrolls", 0)) for v in self._stats.values())
            tot_sec = sum(float(v.get("total_sec", 0.0)) for v in self._stats.values())
            forced = sorted(k for k, v in self._stats.items() if v.get("avoid_short"))
            return {
                "learned_fruits": n_fruits,
                "total_placements": tot_hits,
                "scroll_incidents": tot_scrolls,
                "avg_place_sec": round(tot_sec / max(1, tot_hits), 2) if tot_hits else 0.0,
                "forced_full_slugs": forced,
            }


def _find_shared_queries(
    items: list[FruitItem],
    catalog_items: list[FruitItem],
    owned_stock: dict[str, int] | None,
) -> dict[str, str]:
    """
    Set-cover grouping: discover single search tokens (e.g. 'light' for Light + Lightning,
    'dragon' for West Dragon + East Dragon, 'gas' for Gas + Hellfire Gas) that surface >=2
    distinct queued fruits on one '+ Search' screen with minimal clutter.
    """
    if len(items) < 2:
        return {}
    distinct: dict[str, FruitItem] = {}
    for it in items:
        distinct.setdefault(it.slug, it)
    if len(distinct) < 2:
        return {}

    owned_map = {k: int(v or 0) for k, v in (owned_stock or {}).items() if int(v or 0) > 0}
    has_bag = bool(owned_map)
    pool_other = [
        o for o in catalog_items
        if o.slug not in distinct and (not has_bag or owned_map.get(o.slug, 0) > 0)
    ]

    candidate_tokens: set[str] = set()
    for it in distinct.values():
        fq = _ingame_picker_name(it).lower()
        for w in re.findall(r"[a-z]{3,}", fq):
            if w not in {"the", "for", "and", "perm"}:
                candidate_tokens.add(w)

    ranked_clusters: list[tuple[int, int, int, str, list[str]]] = []
    for tok in sorted(candidate_tokens):
        matched_slugs = [
            sl for sl, it in distinct.items()
            if tok in _ingame_picker_name(it).lower()
        ]
        if len(matched_slugs) < 2:
            continue
        matched_items = [distinct[sl] for sl in matched_slugs]
        above_distractors = 0
        any_distractors = 0
        for o in pool_other:
            if tok in _ingame_picker_name(o).lower():
                any_distractors += 1
                if any(_ranks_above_in_picker(o, mi) for mi in matched_items):
                    above_distractors += 1
        # Keep only ultra-clean shared searches (<= 1 unwanted item above them)
        if above_distractors <= 1 and any_distractors <= 2:
            ranked_clusters.append((-len(matched_slugs), above_distractors, len(tok), tok, matched_slugs))

    ranked_clusters.sort()
    assigned: dict[str, str] = {}
    for _, _, _, tok, slugs in ranked_clusters:
        free = [sl for sl in slugs if sl not in assigned]
        if len(free) >= 2:
            for sl in free:
                assigned[sl] = tok
    return assigned


def optimize_fill_steps(
    pattern_items: list[tuple[FruitItem, int]],
    *,
    catalog_items: list[FruitItem] | None = None,
    owned_stock: dict[str, int] | None = None,
    smart_key: bool = True,
    top_visible_limit: int = 6,
    picker_ai: PickerSearchAI | None = None,
) -> tuple[list[FillStep], int, int]:
    """
    AI Minimum-Effort Queue Optimizer:
      1) Places Top-of-Bag visible items (rank <= 6 in your bag) FIRST -> 0 Ctrl+V, 0 scrolling.
      2) Groups Shared-Screen pairs under 1 search token ('light' -> Light + Lightning).
      3) Keeps duplicate copies together ('SAME_TILE' -> click again without re-pasting).
      4) Uses self-learned shortest collision-free keys for deep-bag items.
    Returns `(steps, searches_needed, naive_searches)`.
    """
    if not pattern_items:
        return [], 0, 0

    cat_list = list(catalog_items) if catalog_items else []
    ranks = estimate_bag_grid_ranks(cat_list, owned_stock)
    expanded: list[tuple[FruitItem, int]] = [
        (it, max(1, int(cnt))) for it, cnt in pattern_items
    ]
    naive_total = sum(cnt for _, cnt in expanded)

    top_entries: list[tuple[int, FruitItem, int]] = []
    search_entries: list[tuple[int, int, FruitItem, int]] = []
    for orig_idx, (it, cnt) in enumerate(expanded):
        rank_num = ranks.get(it.slug, (999, 0))[0]
        if ranks and 1 <= rank_num <= top_visible_limit:
            top_entries.append((rank_num, it, cnt))
        else:
            search_entries.append((orig_idx, rank_num if rank_num < 999 else 0, it, cnt))

    top_entries.sort(key=lambda t: (t[0], -int(t[1].physical_value or 0), t[1].name))
    shared_map = _find_shared_queries(
        [it for _, _, it, _ in search_entries], cat_list, owned_stock
    ) if cat_list else {}

    per_slug_query: dict[str, tuple[str, str]] = {}
    for it, _ in expanded:
        if it.slug in per_slug_query:
            continue
        if it.slug in shared_map:
            sq = shared_map[it.slug]
            partners = [
                o_it.name for _, _, o_it, _ in search_entries
                if o_it.slug != it.slug and shared_map.get(o_it.slug) == sq
            ]
            p_txt = " & ".join(partners[:2])
            hint = f"⚡ AI Shared Search '{sq}' — click {it.name} + {p_txt} (1 search!)" if partners else ""
            per_slug_query[it.slug] = (sq, hint)
        else:
            use_sk = smart_key and not (picker_ai is not None and picker_ai.should_avoid_short(it.slug))
            q, ch = compute_search_plan(
                it,
                catalog_items=catalog_items,
                owned_stock=owned_stock,
                smart_key=use_sk,
            )
            per_slug_query[it.slug] = (q, ch)

    # Order Tier-2 entries preserving input order while clustering shared-query siblings adjacent
    first_idx_by_q: dict[str, int] = {}
    for orig_idx, _, it, _ in search_entries:
        q_k = per_slug_query[it.slug][0]
        if q_k not in first_idx_by_q:
            first_idx_by_q[q_k] = orig_idx
    search_entries.sort(key=lambda t: (first_idx_by_q[per_slug_query[t[2].slug][0]], t[0]))

    steps: list[FillStep] = []
    slot_num = 1

    # Tier 1: Top-of-bag items placed BEFORE typing in Search
    for rank_num, it, cnt in top_entries:
        q, ch = per_slug_query[it.slug]
        for copy_i in range(cnt):
            reason = "TOP_OF_BAG" if copy_i == 0 else "SAME_TILE"
            steps.append(
                FillStep(
                    item=it,
                    search_text=q,
                    slot_num=slot_num,
                    placed=False,
                    collision_hint=ch,
                    skip_search=True,
                    skip_reason=reason,
                    grid_rank=rank_num,
                )
            )
            slot_num += 1

    # Tier 2: Grouped searched items
    active_query = ""
    for _, rank_num, it, cnt in search_entries:
        q, ch = per_slug_query[it.slug]
        eff_rank = rank_num
        for copy_i in range(cnt):
            if copy_i > 0:
                skip = True
                reason = "SAME_TILE"
            elif q == active_query and active_query:
                skip = True
                reason = "SHARED_QUERY"
            else:
                skip = False
                reason = ""
                active_query = q
            steps.append(
                FillStep(
                    item=it,
                    search_text=q,
                    slot_num=slot_num,
                    placed=False,
                    collision_hint=ch,
                    skip_search=skip,
                    skip_reason=reason,
                    grid_rank=eff_rank,
                )
            )
            slot_num += 1

    searches_needed = sum(1 for s in steps if not s.skip_search)
    return steps, searches_needed, naive_total


class TradeFillQueue:
    """
    Tracks a user-selected suggestion ([Alt+1]..[Alt+4]) step by step:
      - Verifies every fruit actually placed on the Left side of TREASURE TRADE
      - Automatically copies the NEXT unplaced fruit to clipboard when the current one is verified
      - Tracks live click verification & opponent no-space rejections with instant UI status!
    """

    def __init__(self, picker_ai: PickerSearchAI | None = None) -> None:
        self._lock = threading.RLock()
        self._picker_ai: PickerSearchAI | None = picker_ai
        self._active: bool = False
        self._pattern_index: int = -1
        self._pattern_tag: str = ""
        self._direction: str = "add_yours"
        self._target_name: str = ""
        self._steps: list[FillStep] = []
        self._searches_needed: int = 0
        self._naive_searches: int = 0
        self._step_started_ts: float = 0.0
        self._saw_scroll_on_step: bool = False
        self._base_counts: Counter = Counter()         # Pre-existing Left fruits for "add_yours"
        self._initial_offer_counts: Counter = Counter()  # Snapshot at activate() so swap_yours never loops!
        self._base_beli: int = 0
        self._last_copied_idx: int = -1
        self._last_copied_ts: float = 0.0
        self._was_done: bool = False
        self._typing_cooldown_until: float = 0.0
        self._lbutton_prev: bool = False
        self._pending_zero_beli_ts: float = 0.0
        self._pending_zero_beli_slot: int = -1
        # Live status & space-verification state
        self._last_tile_click_ts: float = 0.0
        self._click_slot_num: int = -1
        self._unadded_click_streak: int = 0
        self._event_state: str = ""
        self._event_until: float = 0.0
        self._event_title: str = ""
        self._event_sub: str = ""
        self._rejected_labels: list[str] = []
        self._receiver_cap: int | None = None
        self._scroll_grace_until: float = 0.0
        self.last_out_of_order: bool = False

    def is_active(self) -> bool:
        with self._lock:
            return self._active

    def reset_trade_session(self) -> None:
        """Full reset when leaving TREASURE TRADE completely."""
        with self._lock:
            self.clear()
            self._rejected_labels.clear()
            self._receiver_cap = None
            self._event_state = ""
            self._event_until = 0.0
            self._event_title = ""
            self._event_sub = ""

    def clear(self, clear_clipboard: bool = False) -> None:
        with self._lock:
            had_copied = self._last_copied_idx > 0
            self._active = False
            self._pattern_index = -1
            self._pattern_tag = ""
            self._direction = "add_yours"
            self._target_name = ""
            self._steps = []
            self._searches_needed = 0
            self._naive_searches = 0
            self._step_started_ts = 0.0
            self._saw_scroll_on_step = False
            self._base_counts = Counter()
            self._initial_offer_counts = Counter()
            self._base_beli = 0
            self._last_copied_idx = -1
            self._last_copied_ts = 0.0
            self._was_done = False
            self._pending_zero_beli_ts = 0.0
            self._pending_zero_beli_slot = -1
            self._last_tile_click_ts = 0.0
            self._click_slot_num = -1
            self._unadded_click_streak = 0
        if clear_clipboard and had_copied:
            clear_clipboard_text()

    def activate(
        self,
        pattern_index: int,
        pattern: TradePattern,
        current_your_offer: list[DetectedFruit],
        preserve_no_space_flash: bool = False,
        catalog_items: list[FruitItem] | None = None,
        owned_stock: dict[str, int] | None = None,
        live_your_beli: int | None = None,
        smart_key: bool = True,
    ) -> str:
        """Select a suggestion [1..4], optimize step order to cut Ctrl+V/scrolls, and prep step 1."""
        with self._lock:
            steps, searches_needed, naive_total = optimize_fill_steps(
                list(pattern.items),
                catalog_items=catalog_items,
                owned_stock=owned_stock,
                smart_key=smart_key,
                picker_ai=self._picker_ai,
            )

            init_counts = Counter()
            for d in current_your_offer:
                init_counts[d.item.slug] += max(1, d.quantity)

            # For "add_yours", count pre-existing fruits on Left as baseline so only NEW additions check off!
            base = Counter()
            base_beli = 0
            if pattern.direction == "add_yours":
                for d in current_your_offer:
                    q_cnt = max(1, d.quantity)
                    base[d.item.slug] += q_cnt
                    base_beli += _item_trade_beli(d.item) * q_cnt
                if live_your_beli is not None and live_your_beli > base_beli and not current_your_offer:
                    base_beli = int(live_your_beli)

            self._active = bool(steps)
            self._pattern_index = pattern_index
            self._pattern_tag = pattern.tag
            self._direction = pattern.direction
            self._target_name = pattern.target_item.name if pattern.target_item else ""
            self._steps = steps
            self._searches_needed = searches_needed
            self._naive_searches = naive_total
            self._step_started_ts = time.monotonic()
            self._saw_scroll_on_step = False
            self._base_counts = base
            self._initial_offer_counts = init_counts
            self._base_beli = base_beli
            self._last_copied_idx = -1
            self._was_done = False
            self._pending_zero_beli_ts = 0.0
            self._pending_zero_beli_slot = -1
            self._last_tile_click_ts = 0.0
            self._click_slot_num = -1
            self._unadded_click_streak = 0
            if not preserve_no_space_flash:
                self._event_state = ""
                self._event_until = 0.0

            if not steps:
                return ""

            # Sync immediately in case swap/upgrade already has some fruits placed on Left
            self._sync_locked(current_your_offer)
            nxt = self._next_unplaced_locked()
            if nxt is not None:
                copy_to_clipboard(nxt.search_text)
                self._last_copied_idx = nxt.slot_num
                self._last_copied_ts = time.monotonic()
                saved = max(0, naive_total - searches_needed)
                saved_s = f" (Saved {saved} Ctrl+V)" if saved > 0 else ""
                if nxt.skip_reason == "TOP_OF_BAG":
                    return (
                        f"TOP #{nxt.grid_rank} IN BAG #{pattern_index + 1}: "
                        f"Click '{nxt.item.name}' directly — NO Ctrl+V!{saved_s}"
                    )
                return (
                    f"COPIED #{pattern_index + 1}: '{nxt.search_text}' → {nxt.item.name}"
                    f"{saved_s} • Paste Ctrl+V or [F1] in Search!"
                )
            return f"QUEUE #{pattern_index + 1} — All fruits already placed ✓"

    def _sync_locked(self, current_your_offer: list[DetectedFruit]) -> tuple[list[str], FillStep | None, bool]:
        """Update placed flags ONLY from OCR/high-confidence verified Left-side detections."""
        live_counts = Counter()
        for d in current_your_offer:
            if d.method in {"hybrid", "ocr"} or d.confidence >= 0.80:
                live_counts[d.item.slug] += max(1, d.quantity)

        # Subtract pre-existing baseline counts for "add_yours"
        avail = Counter()
        for slug, cnt in live_counts.items():
            rem = cnt - self._base_counts.get(slug, 0)
            if rem > 0:
                avail[slug] = rem

        newly_placed: list[str] = []
        for st in self._steps:
            was = st.placed
            if avail[st.item.slug] > 0:
                st.placed = True
                avail[st.item.slug] -= 1
            else:
                st.placed = False
            if st.placed and not was:
                newly_placed.append(st.item.name)

        nxt = self._next_unplaced_locked()
        all_done = len(self._steps) > 0 and nxt is None
        just_finished = all_done and not self._was_done
        self._was_done = all_done
        return newly_placed, nxt, just_finished

    def _next_unplaced_locked(self) -> FillStep | None:
        for st in self._steps:
            if not st.placed:
                return st
        return None

    def poll_picker_tile_click(
        self,
        picker_open: bool,
        trade_box_frame: tuple[int, int, int, int] | None,
        frame_size: tuple[int, int],
        region_left: int,
        region_top: int,
        region_w: int,
        region_h: int,
        picker_scrolling: bool = False,
    ) -> bool:
        """Read-only check: did user just left-click inside the '+' Search fruit-tile grid (excl. scrollbar)?"""
        down = bool(_user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
        just_clicked = down and not self._lbutton_prev
        self._lbutton_prev = down
        if picker_scrolling:
            with self._lock:
                self._scroll_grace_until = time.monotonic() + 1.2
                self._unadded_click_streak = 0
            return False
        if not just_clicked or not picker_open or trade_box_frame is None:
            return False
        if time.monotonic() < self._scroll_grace_until:
            return False
        if frame_size[0] <= 0 or frame_size[1] <= 0 or region_w <= 0 or region_h <= 0:
            return False
        pt = _POINT()
        if not _user32.GetCursorPos(ctypes.byref(pt)):
            return False
        sx = region_w / float(frame_size[0])
        sy = region_h / float(frame_size[1])
        tx, ty, tw, th = trade_box_frame
        gx0 = region_left + (tx + tw * 0.025) * sx
        gx1 = region_left + (tx + tw * 0.450) * sx  # Exclude right-side Scrollbar strip!
        gy0 = region_top + (ty + th * 0.255) * sy   # Exclude top Search input box!
        gy1 = region_top + (ty + th * 0.715) * sy
        hit = (gx0 <= pt.x <= gx1) and (gy0 <= pt.y <= gy1)
        if hit:
            with self._lock:
                nxt = self._next_unplaced_locked() if self._active else None
                if nxt is not None:
                    self._last_tile_click_ts = time.monotonic()
                    if self._click_slot_num == nxt.slot_num:
                        self._unadded_click_streak += 1
                    else:
                        self._click_slot_num = nxt.slot_num
                        self._unadded_click_streak = 1
        return hit

    def stuck_step_age(self) -> float:
        """Seconds since the last un-added click when the same step was clicked >=2 times (else -1)."""
        with self._lock:
            if not self._active or self._unadded_click_streak < 2 or self._last_tile_click_ts <= 0.0:
                return -1.0
            nxt = self._next_unplaced_locked()
            if nxt is None or nxt.slot_num != self._click_slot_num:
                return -1.0
            return time.monotonic() - self._last_tile_click_ts

    def recent_picker_click_step(self, max_age_sec: float = 1.8) -> FillStep | None:
        """If user left-clicked inside + Search within `max_age_sec` and step is still unplaced, return it."""
        with self._lock:
            if not self._active or self._last_tile_click_ts <= 0.0:
                return None
            if (time.monotonic() - self._last_tile_click_ts) > max_age_sec:
                return None
            nxt = self._next_unplaced_locked()
            if nxt is not None and nxt.slot_num == self._click_slot_num:
                return nxt
            return None

    def newly_placed_items_since_activate(
        self, visible_offer: list[DetectedFruit]
    ) -> list[FruitItem]:
        """
        Return FruitItems verified as `placed=True` inside `+ Search` that aren't yet in `visible_offer`
        (because `+ Search` is still covering the 4 Left slots!).
        """
        with self._lock:
            if not self._active or not self._steps:
                return []
            vis_counts = Counter()
            for d in visible_offer:
                vis_counts[d.item.slug] += max(1, d.quantity)
            target_counts = Counter(self._base_counts)
            item_by_slug: dict[str, FruitItem] = {}
            for st in self._steps:
                if st.placed:
                    target_counts[st.item.slug] += 1
                    item_by_slug[st.item.slug] = st.item
            extra: list[FruitItem] = []
            for slug, tot_c in target_counts.items():
                diff_c = tot_c - vis_counts.get(slug, 0)
                if diff_c > 0 and slug in item_by_slug:
                    extra.extend([item_by_slug[slug]] * diff_c)
            return extra

    def record_no_space_event(
        self,
        blocked_label: str,
        cap: int | None,
        new_next_search: str | None,
    ) -> None:
        """Record an unmistakable 'Opponent Has No Space' state for the live Ctrl+V Monitor UI."""
        with self._lock:
            if blocked_label and blocked_label not in self._rejected_labels:
                self._rejected_labels.append(blocked_label)
            if cap is not None:
                self._receiver_cap = cap
            self._last_tile_click_ts = 0.0
            self._unadded_click_streak = 0
            cap_txt = f" (Max Cap: {cap})" if cap else ""
            now = time.monotonic()
            if new_next_search:
                self._event_state = "NO_SPACE"
                self._event_until = now + 6.5
                self._event_title = f"⛔ NO SPACE FOR {blocked_label}{cap_txt}!"
                self._event_sub = f"🔄 Auto-Swapped Ctrl+V → '{new_next_search}'"
            else:
                # No replacement combo left -> clear active queue & empty clipboard so user stops pasting!
                self.clear(clear_clipboard=True)
                self._event_state = "STOP_NO_SPACE"
                self._event_until = now + 10.0
                self._event_title = f"⛔ NO SPACE FOR {blocked_label}{cap_txt}!"
                self._event_sub = "🛑 Ctrl+V CLEARED — Do NOT paste again (Pick Alt+2 or wait)"

    def update_space_metadata(self, rejected_labels: list[str], cap: int | None) -> None:
        with self._lock:
            for lbl in rejected_labels:
                if lbl and lbl not in self._rejected_labels:
                    self._rejected_labels.append(lbl)
            if cap is not None:
                self._receiver_cap = cap

    def sync_with_offer(
        self,
        current_your_offer: list[DetectedFruit],
        picker_open: bool = False,
        live_your_beli: int | None = None,
        picker_tile_clicked: bool = False,
        has_error_toast: bool = False,
        picker_scrolling: bool = False,
    ) -> str | None:
        """
        Verify placed fruits AND advance Ctrl+V immediately:
          - While '+' Search picker is OPEN: watches live bottom-left 'Value: $X' Beli delta
            (including out-of-order placement + visible offer reconciliation) so Ctrl+V jumps
            to the NEXT unplaced fruit immediately.
          - When '+' Search picker is CLOSED: reconciles against visible Left-side fruit slots.
        """
        with self._lock:
            if not self._active or not self._steps:
                return None

            if picker_scrolling:
                self._scroll_grace_until = time.monotonic() + 1.2
                self._unadded_click_streak = 0
                self._saw_scroll_on_step = True

            if picker_open:
                # Reconcile any step already visible in current_your_offer beyond _base_counts
                vis_rem = Counter()
                for d in current_your_offer:
                    vis_rem[d.item.slug] += max(1, d.quantity)
                for sl, b_cnt in self._base_counts.items():
                    vis_rem[sl] = max(0, vis_rem.get(sl, 0) - b_cnt)
                for st in self._steps:
                    if st.placed and vis_rem.get(st.item.slug, 0) > 0:
                        vis_rem[st.item.slug] -= 1
                for st in self._steps:
                    if not st.placed and vis_rem.get(st.item.slug, 0) > 0:
                        st.placed = True
                        vis_rem[st.item.slug] -= 1

                nxt = self._next_unplaced_locked()
                if nxt is None:
                    self._was_done = True
                    return f"✓ ALL {len(self._steps)}/{len(self._steps)} FRUITS ADDED!"
                if has_error_toast:
                    self._pending_zero_beli_ts = 0.0
                    self._pending_zero_beli_slot = -1
                    return None

                expected_beli_now = self._base_beli + sum(
                    _item_trade_beli(s.item) for s in self._steps if s.placed
                )
                nxt_beli = _item_trade_beli(nxt.item)
                advanced_step: FillStep | None = None

                if live_your_beli is not None and live_your_beli > expected_beli_now:
                    delta_beli = live_your_beli - expected_beli_now
                    # 1) Prefer exact match on current next_step
                    if nxt_beli > 0:
                        tol_n = max(25_000, int(nxt_beli * 0.15))
                        if abs(delta_beli - nxt_beli) <= tol_n:
                            nxt.placed = True
                            advanced_step = nxt
                    # 2) Out-of-order match: user placed step #2 or #3 before #1!
                    if advanced_step is None:
                        for cand_st in self._steps:
                            if cand_st.placed or cand_st.slot_num == nxt.slot_num:
                                continue
                            cb = _item_trade_beli(cand_st.item)
                            if cb > 0:
                                tol_c = max(25_000, int(cb * 0.15))
                                if abs(delta_beli - cb) <= tol_c:
                                    cand_st.placed = True
                                    advanced_step = cand_st
                                    self.last_out_of_order = True
                                    break
                elif nxt_beli == 0:
                    now = time.monotonic()
                    if picker_tile_clicked:
                        self._pending_zero_beli_ts = now
                        self._pending_zero_beli_slot = nxt.slot_num
                    elif (
                        self._pending_zero_beli_slot == nxt.slot_num
                        and self._pending_zero_beli_ts > 0.0
                        and (now - self._pending_zero_beli_ts) >= 0.42
                    ):
                        nxt.placed = True
                        advanced_step = nxt
                        self._pending_zero_beli_ts = 0.0
                        self._pending_zero_beli_slot = -1

                if advanced_step is None:
                    return None

                advanced_name = advanced_step.item.name
                now_done = time.monotonic()
                if self._picker_ai is not None and not advanced_step.skip_search:
                    step_sec = (now_done - self._step_started_ts) if self._step_started_ts > 0.0 else 1.5
                    was_short = len(advanced_step.search_text) < len(_full_picker_query(advanced_step.item))
                    self._picker_ai.record_step_outcome(
                        advanced_step.item.slug,
                        elapsed_sec=step_sec,
                        saw_scroll=self._saw_scroll_on_step,
                        was_short_key=was_short,
                    )
                self._step_started_ts = now_done
                self._saw_scroll_on_step = False

                placed_n = sum(1 for s in self._steps if s.placed)
                total_n = len(self._steps)
                self._last_tile_click_ts = 0.0
                self._unadded_click_streak = 0
                nxt_after = self._next_unplaced_locked()
                if nxt_after is None:
                    self._was_done = True
                    self._event_state = "ADDED"
                    self._event_until = now_done + 3.5
                    self._event_title = f"✅ {advanced_name} ADDED ({total_n}/{total_n})!"
                    self._event_sub = "✓ ALL FRUITS IN TRADE — Close Search & Check W/F/L!"
                    return f"✓ ALL {total_n}/{total_n} FRUITS ADDED!"

                self._last_copied_idx = nxt_after.slot_num
                self._last_copied_ts = now_done
                self._event_state = "ADDED"
                self._event_until = now_done + 3.0
                self._event_title = f"✅ {advanced_name} ADDED ({placed_n}/{total_n})!"

                if nxt_after.skip_reason == "SAME_TILE":
                    self._event_sub = f"👆 Click {nxt_after.item.name} AGAIN (Still on screen — NO Ctrl+V!)"
                    return f"✓ Added {advanced_name} ({placed_n}/{total_n}) • Click {nxt_after.item.name} again (NO Ctrl+V)!"
                if nxt_after.skip_reason == "SHARED_QUERY":
                    self._event_sub = f"👆 Click {nxt_after.item.name} NOW (Shown by '{nxt_after.search_text}'!)"
                    return f"✓ Added {advanced_name} ({placed_n}/{total_n}) • Click {nxt_after.item.name} now!"

                copy_to_clipboard(nxt_after.search_text)
                if nxt_after.skip_reason == "TOP_OF_BAG":
                    self._event_sub = f"👆 TOP #{nxt_after.grid_rank} in Bag: Click {nxt_after.item.name} directly!"
                    return f"✓ Added {advanced_name} ({placed_n}/{total_n}) • TOP #{nxt_after.grid_rank}: Click {nxt_after.item.name}"
                self._event_sub = (
                    nxt_after.collision_hint
                    or f"➡ NEXT in Ctrl+V: '{nxt_after.search_text}' → {nxt_after.item.name}"
                )
                return (
                    f"✓ Added {advanced_name} ({placed_n}/{total_n}) • "
                    f"Copied Next: '{nxt_after.search_text}' → {nxt_after.item.name}"
                )

            self._pending_zero_beli_ts = 0.0
            self._pending_zero_beli_slot = -1
            newly_placed, nxt, just_finished = self._sync_locked(current_your_offer)
            placed_n = sum(1 for s in self._steps if s.placed)
            total_n = len(self._steps)

            if just_finished:
                self._last_tile_click_ts = 0.0
                self._unadded_click_streak = 0
                return f"✓ ALL {total_n}/{total_n} FRUITS VERIFIED IN TRADE!"

            if nxt is not None and nxt.slot_num != self._last_copied_idx:
                copy_to_clipboard(nxt.search_text)
                self._last_copied_idx = nxt.slot_num
                self._last_copied_ts = time.monotonic()
                self._last_tile_click_ts = 0.0
                self._unadded_click_streak = 0
                if newly_placed:
                    added_s = ", ".join(newly_placed)
                    self._event_state = "ADDED"
                    self._event_until = time.monotonic() + 3.0
                    self._event_title = f"✅ {added_s} VERIFIED ({placed_n}/{total_n})!"
                    self._event_sub = f"➡ NEXT in Ctrl+V NOW: '{nxt.search_text}'"
                    return (
                        f"✓ Verified {added_s} ({placed_n}/{total_n}) • "
                        f"Copied Next: '{nxt.search_text}' (Ctrl+V / F1)"
                    )
            return None

    def trigger_f1_type(self) -> str:
        """Called when user presses F1 while focused on Roblox's Search box."""
        with self._lock:
            now = time.monotonic()
            if now < self._typing_cooldown_until:
                return ""
            if not self._active or not self._steps:
                return "Pick a suggestion first with Alt+1..4 (then click Search & press F1)!"
            nxt = self._next_unplaced_locked()
            if nxt is None:
                return "✓ All fruits in your selected combo are already placed!"
            self._typing_cooldown_until = now + 0.45
            query = nxt.search_text
            fname = nxt.item.name
            slot = nxt.slot_num
            total = len(self._steps)

        copy_to_clipboard(query)
        type_search_text_async(query, wait_vk_release=VK_F1, clear_existing=True)
        return f"[F1] Typed '{query}' ({fname} • {slot}/{total}) — click it to add!"

    def is_off_script(self, current_your_offer: list[DetectedFruit]) -> bool:
        """
        True if the user placed a verified fruit on the Left that is NOT expected by the active queue
        (e.g., queue expected Gravity+Lime Blade, but user manually placed Scarlet Ghost instead!).
        """
        with self._lock:
            if not self._active or not self._steps:
                return False
            expected = Counter(self._base_counts)
            for st in self._steps:
                expected[st.item.slug] += 1
            live = Counter()
            for d in current_your_offer:
                if d.method in {"hybrid", "ocr"} or d.confidence >= 0.80:
                    live[d.item.slug] += max(1, d.quantity)
            for slug, cnt in live.items():
                allowed = max(expected.get(slug, 0), self._initial_offer_counts.get(slug, 0))
                if cnt > allowed:
                    return True
            return False

    def snapshot(self) -> FillQueueSnapshot:
        with self._lock:
            now = time.monotonic()
            evt_active = bool(self._event_state and now < self._event_until)
            rej = list(self._rejected_labels)
            rcap = self._receiver_cap

            if not self._active:
                if evt_active and self._event_state == "STOP_NO_SPACE":
                    return FillQueueSnapshot(
                        active=False,
                        action_state="STOP_NO_SPACE",
                        status_title=self._event_title,
                        status_sub=self._event_sub,
                        rejected_fruits=rej,
                        receiver_cap=rcap,
                    )
                return FillQueueSnapshot(
                    active=False,
                    action_state="IDLE",
                    rejected_fruits=rej,
                    receiver_cap=rcap,
                )

            steps_copy = [
                FillStep(
                    item=s.item,
                    search_text=s.search_text,
                    slot_num=s.slot_num,
                    placed=s.placed,
                    collision_hint=s.collision_hint,
                    skip_search=s.skip_search,
                    skip_reason=s.skip_reason,
                    grid_rank=s.grid_rank,
                )
                for s in self._steps
            ]
            nxt = next((s for s in steps_copy if not s.placed), None)
            placed_n = sum(1 for s in steps_copy if s.placed)
            is_done = len(steps_copy) > 0 and nxt is None
            naive_n = self._naive_searches or len(steps_copy)
            need_n = self._searches_needed if self._searches_needed >= 0 else len(steps_copy)
            saved_n = max(0, naive_n - need_n)

            # Compute crystal-clear live action state for the Left Monitor card!
            click_age = (now - self._last_tile_click_ts) if self._last_tile_click_ts > 0.0 else 999.0
            if evt_active and self._event_state in {"NO_SPACE", "STOP_NO_SPACE"}:
                a_state = self._event_state
                s_title = self._event_title
                s_sub = self._event_sub
            elif is_done:
                a_state = "DONE"
                s_title = f"✅ ALL {len(steps_copy)}/{len(steps_copy)} FRUITS IN TRADE!"
                s_sub = "Do NOT paste again • Check W/F/L banner above"
            elif click_age <= 0.70 and nxt is not None and self._click_slot_num == nxt.slot_num:
                a_state = "CHECKING"
                s_title = f"⏳ Checking '{nxt.item.name}'..."
                s_sub = "Verifying BFV Value & Opponent space..."
            elif evt_active and self._event_state == "ADDED" and nxt is not None:
                a_state = "ADDED"
                s_title = self._event_title
                s_sub = self._event_sub
            elif now < self._scroll_grace_until and nxt is not None:
                a_state = "READY"
                s_title = f"📜 Scrolling picker — looking for {nxt.item.name}..."
                s_sub = f"Ctrl+V ready: '{nxt.search_text}' [{placed_n + 1}/{len(steps_copy)}]"
            elif (
                self._unadded_click_streak >= 2
                and click_age <= 5.0
                and nxt is not None
                and self._click_slot_num == nxt.slot_num
            ):
                a_state = "STUCK"
                s_title = f"⚠ '{nxt.item.name}' NOT entering trade!"
                s_sub = "If he's FULL or 0 left → press [Alt+X] to skip & swap!"
            elif nxt is not None:
                a_state = "READY"
                if nxt.skip_reason == "TOP_OF_BAG":
                    s_title = f"👆 TOP #{nxt.grid_rank} [{placed_n + 1}/{len(steps_copy)}]: Click '{nxt.item.name}'"
                    s_sub = nxt.collision_hint or "Visible at top of bag — Zero Ctrl+V & Zero Scroll!"
                elif nxt.skip_reason == "SAME_TILE":
                    s_title = f"👆 CLICK '{nxt.item.name}' AGAIN [{placed_n + 1}/{len(steps_copy)}]"
                    s_sub = "Still open on screen — Click again (NO Ctrl+V!)"
                elif nxt.skip_reason == "SHARED_QUERY":
                    s_title = f"⚡ CLICK '{nxt.item.name}' NOW [{placed_n + 1}/{len(steps_copy)}]"
                    s_sub = f"Already visible under '{nxt.search_text}' — NO extra typing!"
                else:
                    s_title = f"📋 Ctrl+V [{placed_n + 1}/{len(steps_copy)}]: '{nxt.search_text}' → {nxt.item.name}"
                    s_sub = nxt.collision_hint or "Paste Ctrl+V or press [F1] (auto-clears & types!)"
            else:
                a_state = "READY"
                s_title = ""
                s_sub = ""

            return FillQueueSnapshot(
                active=True,
                pattern_index=self._pattern_index,
                pattern_tag=self._pattern_tag,
                steps=steps_copy,
                done=is_done,
                next_step=nxt,
                placed_count=placed_n,
                total_count=len(steps_copy),
                target_name=self._target_name,
                action_state=a_state,
                status_title=s_title,
                status_sub=s_sub,
                rejected_fruits=rej,
                receiver_cap=rcap,
                searches_needed=need_n,
                naive_searches=naive_n,
                searches_saved=saved_n,
            )
