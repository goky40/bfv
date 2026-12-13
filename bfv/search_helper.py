from __future__ import annotations

import ctypes
import threading
import time
from collections import Counter
from dataclasses import dataclass, field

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
        diffs = sum(1 for ca, cb in zip(a, b) if ca != cb)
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


class TradeFillQueue:
    """
    Tracks a user-selected suggestion ([Alt+1]..[Alt+4]) step by step:
      - Verifies every fruit actually placed on the Left side of TREASURE TRADE
      - Automatically copies the NEXT unplaced fruit to clipboard when the current one is verified
      - Tracks live click verification & opponent no-space rejections with instant UI status!
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._active: bool = False
        self._pattern_index: int = -1
        self._pattern_tag: str = ""
        self._direction: str = "add_yours"
        self._target_name: str = ""
        self._steps: list[FillStep] = []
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
        """Select a suggestion [1..4] and immediately prepare step 1 in the clipboard."""
        with self._lock:
            steps: list[FillStep] = []
            slot_num = 1
            for it, cnt in pattern.items:
                q, c_hint = compute_search_plan(
                    it,
                    catalog_items=catalog_items,
                    owned_stock=owned_stock,
                    smart_key=smart_key,
                )
                for _ in range(max(1, cnt)):
                    steps.append(
                        FillStep(
                            item=it,
                            search_text=q,
                            slot_num=slot_num,
                            placed=False,
                            collision_hint=c_hint,
                        )
                    )
                    slot_num += 1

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
                return (
                    f"COPIED #{pattern_index + 1}: '{nxt.search_text}' → {nxt.item.name} "
                    f"• Paste Ctrl+V or [F1] in Search!"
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
                advanced_name = ""

                if live_your_beli is not None and live_your_beli > expected_beli_now:
                    delta_beli = live_your_beli - expected_beli_now
                    # 1) Prefer exact match on current next_step
                    if nxt_beli > 0:
                        tol_n = max(25_000, int(nxt_beli * 0.15))
                        if abs(delta_beli - nxt_beli) <= tol_n:
                            nxt.placed = True
                            advanced_name = nxt.item.name
                    # 2) Out-of-order match: user placed step #2 or #3 before #1!
                    if not advanced_name:
                        for cand_st in self._steps:
                            if cand_st.placed or cand_st.slot_num == nxt.slot_num:
                                continue
                            cb = _item_trade_beli(cand_st.item)
                            if cb > 0:
                                tol_c = max(25_000, int(cb * 0.15))
                                if abs(delta_beli - cb) <= tol_c:
                                    cand_st.placed = True
                                    advanced_name = cand_st.item.name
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
                        advanced_name = nxt.item.name
                        self._pending_zero_beli_ts = 0.0
                        self._pending_zero_beli_slot = -1

                if not advanced_name:
                    return None

                placed_n = sum(1 for s in self._steps if s.placed)
                total_n = len(self._steps)
                self._last_tile_click_ts = 0.0
                self._unadded_click_streak = 0
                nxt_after = self._next_unplaced_locked()
                if nxt_after is None:
                    self._was_done = True
                    self._event_state = "ADDED"
                    self._event_until = time.monotonic() + 3.5
                    self._event_title = f"✅ {advanced_name} ADDED ({total_n}/{total_n})!"
                    self._event_sub = "✓ ALL FRUITS IN TRADE — Close Search & Check W/F/L!"
                    return f"✓ ALL {total_n}/{total_n} FRUITS ADDED!"
                copy_to_clipboard(nxt_after.search_text)
                self._last_copied_idx = nxt_after.slot_num
                self._last_copied_ts = time.monotonic()
                self._event_state = "ADDED"
                self._event_until = time.monotonic() + 3.0
                self._event_title = f"✅ {advanced_name} ADDED ({placed_n}/{total_n})!"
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
                )
                for s in self._steps
            ]
            nxt = next((s for s in steps_copy if not s.placed), None)
            placed_n = sum(1 for s in steps_copy if s.placed)
            is_done = len(steps_copy) > 0 and nxt is None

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
                s_title = f"📋 Ctrl+V [{placed_n + 1}/{len(steps_copy)}]: '{nxt.search_text}' → {nxt.item.name}"
                s_sub = nxt.collision_hint or f"Paste (Ctrl+V / F1) in Search; select '{nxt.item.name}' by its label."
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
            )
