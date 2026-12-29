from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Iterable

SCHEDULE_PRESETS_SEC: dict[str, int | None] = {
    "realtime": 300,           # 5 minutes
    "hourly": 3600,            # 1 hour
    "daily": 86_400,           # 24 hours
    "weekly": 7 * 86_400,      # 7 days
    "monthly": 30 * 86_400,    # 30 days
    "manual": None,            # Never auto-fetch; only on F9
}

DEFAULT_CONFIG: dict = {
    "_comment_schedule": "Options: 'realtime' (5m), 'hourly', 'daily', 'weekly', 'monthly', 'manual', or custom like '15m', '6h', '3d'",
    "price_refresh_schedule": "daily",
    "fps": 8,
    "default_price_mode": "physical",
    "roblox_only": True,
    "trade_split_default": False,
    "enable_trace": True,
    "max_trade_slots": 4,
    "min_win_pct": 4.0,
    "max_win_pct": 32.0,
    "max_patterns": 4,
    "_comment_chat": "Set chat_enabled to false if Roblox chat is off (disables 'Ask them' suggestions and reacts ONLY to what the other player offers)",
    "chat_enabled": False,
    "_comment_quota": "Blox Fruits allows 5 trades every 8 hours; min_profit_worth warns if a trade profit is too small to spend a slot (e.g. 3000000 = 3M)",
    "max_trades_8h": 5,
    "min_profit_worth": 3_000_000,
    "_comment_account_menu": "Set account_menu_enabled to true to allow opening the Account & Control Menu with Alt+A (or false to disable Alt+A; menu.bat always works)",
    "account_menu_enabled": True,
    "_comment_dataset": "Captures key trade frames & human reaction timelines into cache/trade_dataset/ (auto-capped <= 120 frames) for AI training",
    "record_trade_dataset": True,
    "_comment_audio": "Whisper-soft ~11% micro-audio cues ONLY on WIN+Ready, No-Space swap, and Scam Alert (never loud or spammy)",
    "smart_audio_enabled": True,
    "_comment_autopilot": "AI Autopilot: AI makes all trade choices automatically (picks combos, skips stuck/full fruits, adapts to opponent mood). Account choice always stays manual.",
    "ai_autopilot": True,
    "_comment_hotkeys": "Customizable global hotkeys; set '' to disable an action",
    "hotkeys": {
        "type_next": "F1",
        "upgrade_plan": "F2",
        "debug_snap": "F3",
        "train_ml": "F4",
        "reset_inventory": "F5",
        "trade_split": "F6",
        "toggle_source": "F7",
        "toggle_visible": "F8",
        "refresh_prices": "F9",
        "toggle_mode": "F10",
        "toggle_trace": "F11",
        "quit": "F12",
        "select_1": "1",
        "select_2": "2",
        "select_3": "3",
        "select_4": "4",
        "select_5": "5",
        "select_6": "6",
        "select_7": "7",
        "select_8": "8",
        "select_9": "9",
        "cancel_queue": "Alt+0",
        "skip_blocked": "Alt+X",
        "log_trade": "Alt+S",
        "account_menu": "Alt+A",
        "copy_negotiation": "Alt+C",
    },
    "_comment_cash_pricing": "Local Cash Benchmarks (anchored dynamically to LIVE Kitsune BFV value): price of 1 Kitsune in EGP & USDT-to-EGP exchange rate",
    "anchor_price_egp": 95.0,
    "usdt_to_egp": 55.0,
    "cash_rates_locked": True,
    "show_cash_on_overlay": True,
    "show_goal_step_hud": True,
    "avoid_roblox_chat": True,
    "allow_overlay_screenshots": False,
    "auto_reveal_for_screenshots": True,
    "menu_font_scale": 1.0,
    "overlay_font_scale": 1.0,
    "_comment_strategy": "Trade Strategy: 'balanced' | 'guaranteed_win' | 'buy_accumulate' | 'sell_liquidate' | 'upgrade_ladder'",
    "trade_strategy": "balanced",
    "min_demand_filter": 0,
    "reject_declining_in_win": True,
    "liquidity_adjusted_win": True,
    "smart_quota_guard": True,
    "strict_beli_safety": True,
    "debug_console": False,
    "open_menu_on_start": True,
    "menu_always_on_top": False,
    "ui_language": "en",
}

VALID_TRADE_STRATEGIES = (
    "balanced",
    "guaranteed_win",
    "buy_accumulate",
    "sell_liquidate",
    "upgrade_ladder",
)

DEFAULT_HOTKEYS: dict[str, str] = dict(DEFAULT_CONFIG["hotkeys"])

HOTKEY_ACTIONS: tuple[tuple[str, str, str], ...] = (
    ("type_next", "Auto-Type Next Fruit", "Type current queued fruit into Roblox + Search"),
    ("upgrade_plan", "Trade Ladder / Upgrades", "Toggle Multi-Step Upgrade Planner"),
    ("debug_snap", "Debug Snapshot", "Save overlay visual debug snapshot"),
    ("train_ml", "Train ML Now", "Start live background ML training"),
    ("reset_inventory", "Reset Active Bag", "Clear active account bag for fresh Treasure scan"),
    ("trade_split", "Toggle Trade Mode", "Switch between normal overlay and Trade Mode"),
    ("toggle_source", "Switch Capture Source", "Toggle Roblox Window vs Full Screen capture"),
    ("toggle_visible", "Show / Hide Overlay", "Toggle overlay visibility"),
    ("refresh_prices", "Refresh Live Prices", "Fetch latest values from bloxfruitsvalues.com"),
    ("toggle_mode", "Physical / Perm Mode", "Toggle Physical vs Permanent valuation"),
    ("toggle_trace", "Toggle Trace Log", "Enable/disable trace.log recording"),
    ("quit", "Quit Overlay", "Exit the BFV overlay"),
    ("select_1", "Select Suggestion #1", "Activate Trade Suggestion #1 in queue"),
    ("select_2", "Select Suggestion #2", "Activate Trade Suggestion #2 in queue"),
    ("select_3", "Select Suggestion #3", "Activate Trade Suggestion #3 in queue"),
    ("select_4", "Select Suggestion #4", "Activate Trade Suggestion #4 in queue"),
    ("select_5", "Select Suggestion #5", "Activate Trade Suggestion #5 in queue"),
    ("select_6", "Select Suggestion #6", "Activate Trade Suggestion #6 in queue"),
    ("select_7", "Select Suggestion #7", "Activate Trade Suggestion #7 in queue"),
    ("select_8", "Select Suggestion #8", "Activate Trade Suggestion #8 in queue"),
    ("select_9", "Select Suggestion #9", "Activate Trade Suggestion #9 in queue"),
    ("cancel_queue", "Cancel Queue", "Clear active Ctrl+V fill queue"),
    ("skip_blocked", "Skip Blocked Fruit", "Skip current fruit if receiver has No Space"),
    ("log_trade", "Log Trade Manually", "Record active trade to ledger & bag"),
    ("account_menu", "Account & Control Menu", "Open/close the Alt+A Control Center"),
    ("copy_negotiation", "Copy Negotiation Reply", "Copy short English negotiation message to clipboard (when Chat Mode is ON)"),
)

_MOD_ORDER = ("Ctrl", "Alt", "Shift")
_MOD_ALIASES = {
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "alt": "Alt",
    "menu": "Alt",
    "shift": "Shift",
}
_KEY_VK_MAP: dict[str, tuple[str, int]] = {
    **{chr(c).lower(): (chr(c), c) for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): (str(d), 0x30 + d) for d in range(10)},
    **{f"f{i}": (f"F{i}", 0x6F + i) for i in range(1, 13)},
    **{f"numpad{d}": (f"Numpad{d}", 0x60 + d) for d in range(10)},
    **{f"num{d}": (f"Numpad{d}", 0x60 + d) for d in range(10)},
    "insert": ("Insert", 0x2D),
    "ins": ("Insert", 0x2D),
    "home": ("Home", 0x24),
    "end": ("End", 0x23),
    "pgup": ("PgUp", 0x21),
    "pageup": ("PgUp", 0x21),
    "prior": ("PgUp", 0x21),
    "pgdn": ("PgDn", 0x22),
    "pagedown": ("PgDn", 0x22),
    "next": ("PgDn", 0x22),
}
_FORBIDDEN_KEY_NAMES = {"win", "lwin", "rwin", "super", "meta", "windows", "tab", "esc", "escape"}


def format_hotkey_spec(mods: Iterable[str], key: str) -> str:
    """Format canonical hotkey string like 'Ctrl+Alt+X' or 'F8' (or '' if disabled)."""
    k = str(key or "").strip()
    if not k:
        return ""
    norm_mods = [_MOD_ALIASES.get(str(m).strip().lower(), "") for m in mods]
    ordered = [m for m in _MOD_ORDER if m in norm_mods]
    return "+".join([*ordered, k])


def parse_hotkey_spec(spec: str | None) -> tuple[bool, tuple[str, ...], str, int | None, str]:
    """
    Parse and validate a hotkey string.
    Returns (is_valid, modifiers_tuple, canonical_key, win32_vk, error_message).
    Empty string '' is valid and means disabled.
    """
    raw = str(spec or "").strip()
    if not raw:
        return True, (), "", None, ""
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        return True, (), "", None, ""

    key_token = parts[-1].lower()
    if key_token in _FORBIDDEN_KEY_NAMES:
        return False, (), "", None, f"Key '{parts[-1]}' is reserved/not allowed."

    mods: list[str] = []
    for p in parts[:-1]:
        low = p.lower()
        if low in _FORBIDDEN_KEY_NAMES:
            return False, (), "", None, f"System modifier '{p}' is not allowed."
        m = _MOD_ALIASES.get(low)
        if not m:
            return False, (), "", None, f"Unknown modifier '{p}'."
        if m not in mods:
            mods.append(m)

    if key_token not in _KEY_VK_MAP:
        return False, (), "", None, f"Unsupported key '{parts[-1]}'."

    canon_key, vk = _KEY_VK_MAP[key_token]
    ordered_mods = tuple(m for m in _MOD_ORDER if m in mods)

    if ordered_mods == ("Alt",) and canon_key == "F4":
        return False, (), "", None, "Alt+F4 is reserved by Windows."
    if ordered_mods == ("Ctrl", "Alt") and canon_key in {"Delete", "Del"}:
        return False, (), "", None, "Ctrl+Alt+Delete is reserved by Windows."

    return True, ordered_mods, canon_key, vk, ""


def validate_hotkeys_map(
    hotkeys: dict[str, str] | None,
) -> tuple[bool, dict[str, str], list[tuple[str, str]], list[str]]:
    """
    Validate and normalize a hotkeys dict against DEFAULT_HOTKEYS.
    Returns (is_valid, normalized_map, duplicate_pairs, errors).
    """
    normalized: dict[str, str] = {}
    errors: list[str] = []
    seen_combo: dict[str, str] = {}
    duplicates: list[tuple[str, str]] = []

    src = dict(DEFAULT_HOTKEYS)
    if isinstance(hotkeys, dict):
        # Migrate legacy select_pattern_1..4 if present
        for i in range(1, 5):
            leg = f"select_pattern_{i}"
            new_k = f"select_{i}"
            if leg in hotkeys and new_k not in hotkeys:
                src[new_k] = hotkeys[leg]
        for k in DEFAULT_HOTKEYS:
            if k in hotkeys:
                src[k] = "" if hotkeys[k] is None else str(hotkeys[k]).strip()

    for action in DEFAULT_HOTKEYS:
        val = src.get(action, DEFAULT_HOTKEYS[action])
        ok, mods, canon_key, _, err = parse_hotkey_spec(val)
        if not ok:
            errors.append(f"{action}: {err}")
            normalized[action] = val
            continue
        canon_str = format_hotkey_spec(mods, canon_key)
        normalized[action] = canon_str
        if canon_str:
            if canon_str in seen_combo:
                duplicates.append((seen_combo[canon_str], action))
            else:
                seen_combo[canon_str] = action

    if duplicates:
        errors.extend(f"Duplicate hotkey '{normalized[b]}' on {a} and {b}" for a, b in duplicates)
    return (len(errors) == 0), normalized, duplicates, errors


def parse_schedule_seconds(value: str | int | float | None) -> int | None:
    """Parse schedule preset ('daily', 'weekly', 'monthly', 'manual') or duration ('6h', '30m', '3d')."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        sec = int(value)
        return sec if sec > 0 else None

    s = str(value).strip().lower()
    if s in SCHEDULE_PRESETS_SEC:
        return SCHEDULE_PRESETS_SEC[s]

    m = re.match(r"^(\d+(?:\.\d+)?)\s*(s|sec|m|min|h|hr|d|day|w|wk|mo|month)s?$", s)
    if not m:
        return SCHEDULE_PRESETS_SEC["daily"]

    num = float(m.group(1))
    unit = m.group(2)
    mult = {
        "s": 1,
        "sec": 1,
        "m": 60,
        "min": 60,
        "h": 3600,
        "hr": 3600,
        "d": 86_400,
        "day": 86_400,
        "w": 7 * 86_400,
        "wk": 7 * 86_400,
        "mo": 30 * 86_400,
        "month": 30 * 86_400,
    }[unit]
    return max(60, int(round(num * mult)))


@dataclass
class AppConfig:
    price_refresh_schedule: str = "daily"
    refresh_interval_sec: int | None = 86_400
    fps: int = 8
    default_price_mode: str = "physical"
    roblox_only: bool = True
    trade_split_default: bool = False
    enable_trace: bool = True
    max_trade_slots: int = 4
    min_win_pct: float = 4.0
    max_win_pct: float = 32.0
    max_patterns: int = 4
    chat_enabled: bool = False
    max_trades_8h: int = 5
    min_profit_worth: int = 3_000_000
    account_menu_enabled: bool = True
    record_trade_dataset: bool = True
    smart_audio_enabled: bool = True
    ai_autopilot: bool = True
    anchor_price_egp: float = 95.0
    usdt_to_egp: float = 55.0
    cash_rates_locked: bool = True
    show_cash_on_overlay: bool = True
    show_goal_step_hud: bool = True
    avoid_roblox_chat: bool = True
    allow_overlay_screenshots: bool = False
    auto_reveal_for_screenshots: bool = True
    menu_font_scale: float = 1.0
    overlay_font_scale: float = 1.0
    trade_strategy: str = "balanced"
    min_demand_filter: int = 0
    reject_declining_in_win: bool = True
    liquidity_adjusted_win: bool = True
    smart_quota_guard: bool = True
    strict_beli_safety: bool = True
    debug_console: bool = False
    open_menu_on_start: bool = True
    menu_always_on_top: bool = False
    ui_language: str = "en"
    hotkeys: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_HOTKEYS))


def update_config_values(path: Path | str, updates: dict) -> None:
    """Safely update one or more keys in config.json while preserving existing keys & comments."""
    cfg_path = Path(path)
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else dict(DEFAULT_CONFIG)
    except (OSError, UnicodeError, json.JSONDecodeError):
        # Preserve a damaged/unreadable config for manual recovery; never overwrite it
        # with defaults as a side effect of an unrelated settings update.
        return
    raw.update(updates)
    tmp = cfg_path.with_name(f"{cfg_path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(cfg_path)


def load_config(path: Path | str) -> AppConfig:
    cfg_path = Path(path)
    if not cfg_path.exists():
        cfg_path.write_text(
            json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        raw = dict(DEFAULT_CONFIG)
    else:
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            raw = dict(DEFAULT_CONFIG)

    sched = str(raw.get("price_refresh_schedule", "daily")).strip()
    interval = parse_schedule_seconds(sched)
    mode = str(raw.get("default_price_mode", "physical")).strip().lower()
    if mode not in {"physical", "perm"}:
        mode = "physical"

    # Keep the former shared setting as a migration fallback so existing users
    # retain their chosen scale until they tune the menu and overlay separately.
    legacy_font_scale = raw.get("font_scale", 1.0)
    menu_font_scale = max(0.75, min(1.5, float(raw.get("menu_font_scale", legacy_font_scale) or 1.0)))
    overlay_font_scale = max(0.75, min(1.5, float(raw.get("overlay_font_scale", legacy_font_scale) or 1.0)))

    strategy = str(raw.get("trade_strategy", "balanced")).strip().lower()
    if strategy not in VALID_TRADE_STRATEGIES:
        strategy = "balanced"

    raw_hk = raw.get("hotkeys")
    _, merged_hotkeys, _, _ = validate_hotkeys_map(raw_hk if isinstance(raw_hk, dict) else None)
    # Fall back per invalid entry to DEFAULT_HOTKEYS cleanly
    for hk_key, hk_def in DEFAULT_HOTKEYS.items():
        ok_hk, _, _, _, _ = parse_hotkey_spec(merged_hotkeys.get(hk_key, ""))
        if not ok_hk:
            merged_hotkeys[hk_key] = hk_def

    ui_lang = str(raw.get("ui_language", "en")).strip().lower()
    if ui_lang not in {"en", "ar"}:
        ui_lang = "en"

    return AppConfig(
        price_refresh_schedule=sched,
        refresh_interval_sec=interval,
        fps=max(5, min(60, int(raw.get("fps", DEFAULT_CONFIG["fps"])))),
        default_price_mode=mode,
        roblox_only=bool(raw.get("roblox_only", True)),
        trade_split_default=bool(raw.get("trade_split_default", False)),
        enable_trace=bool(raw.get("enable_trace", True)),
        max_trade_slots=max(1, min(6, int(raw.get("max_trade_slots", 4)))),
        min_win_pct=float(raw.get("min_win_pct", 4.0)),
        max_win_pct=float(raw.get("max_win_pct", 32.0)),
        max_patterns=max(1, min(6, int(raw.get("max_patterns", 4)))),
        chat_enabled=bool(raw.get("chat_enabled", False)),
        max_trades_8h=max(1, min(20, int(raw.get("max_trades_8h", 5)))),
        min_profit_worth=max(0, int(raw.get("min_profit_worth", 3_000_000))),
        account_menu_enabled=bool(raw.get("account_menu_enabled", True)),
        record_trade_dataset=bool(raw.get("record_trade_dataset", True)),
        smart_audio_enabled=bool(raw.get("smart_audio_enabled", True)),
        ai_autopilot=bool(raw.get("ai_autopilot", True)),
        anchor_price_egp=max(1.0, min(100_000.0, float(raw.get("anchor_price_egp", 95.0) or 95.0))),
        usdt_to_egp=max(1.0, min(10_000.0, float(raw.get("usdt_to_egp", 55.0) or 55.0))),
        cash_rates_locked=bool(raw.get("cash_rates_locked", True)),
        show_cash_on_overlay=bool(raw.get("show_cash_on_overlay", True)),
        show_goal_step_hud=bool(raw.get("show_goal_step_hud", True)),
        avoid_roblox_chat=bool(raw.get("avoid_roblox_chat", True)),
        allow_overlay_screenshots=bool(raw.get("allow_overlay_screenshots", False)),
        auto_reveal_for_screenshots=bool(raw.get("auto_reveal_for_screenshots", True)),
        menu_font_scale=menu_font_scale,
        overlay_font_scale=overlay_font_scale,
        trade_strategy=strategy,
        min_demand_filter=max(0, min(10, int(raw.get("min_demand_filter", 0) or 0))),
        reject_declining_in_win=bool(raw.get("reject_declining_in_win", True)),
        liquidity_adjusted_win=bool(raw.get("liquidity_adjusted_win", True)),
        smart_quota_guard=bool(raw.get("smart_quota_guard", True)),
        strict_beli_safety=bool(raw.get("strict_beli_safety", True)),
        debug_console=bool(raw.get("debug_console", False)),
        open_menu_on_start=bool(raw.get("open_menu_on_start", True)),
        menu_always_on_top=bool(raw.get("menu_always_on_top", False)),
        ui_language=ui_lang,
        hotkeys=merged_hotkeys,
    )
