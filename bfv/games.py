"""Multi-game registry, Roblox log game detection, and strictly isolated cache paths.

Supported games:
  - ``bfv`` (Blox Fruits) — preserves legacy paths in ``cache/`` untouched.
  - ``mm2`` (Murder Mystery 2) — isolated under ``cache/games/mm2/``.
  - ``adoptme`` (Adopt Me!) — isolated under ``cache/games/adoptme/``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

_PLACEID_RE = re.compile(r"placeid:(\d{4,20})", re.IGNORECASE)
_UNIVERSEID_RE = re.compile(r"universeid:(\d{4,20})", re.IGNORECASE)
_SAFE_UID_RE = re.compile(r"[^A-Za-z0-9_-]")


@dataclass(frozen=True)
class GameSpec:
    game_id: str
    display_name: str
    short_tag: str
    unit_label: str
    place_ids: frozenset[str]
    universe_ids: frozenset[str]
    value_list_url: str
    sitemap_url: str
    item_url_prefix: str
    base_url: str
    has_beli_rule: bool = False
    supports_live_ocr: bool = False
    supports_variants: bool = False


GAMES: dict[str, GameSpec] = {
    "bfv": GameSpec(
        game_id="bfv",
        display_name="Blox Fruits",
        short_tag="BFV",
        unit_label="BFV",
        place_ids=frozenset({"2753915549", "4442272183", "7449423635"}),
        universe_ids=frozenset({"994732206"}),
        value_list_url="https://bloxfruitsvalues.com/value-list",
        sitemap_url="https://bloxfruitsvalues.com/sitemaps/bloxfruits.xml",
        item_url_prefix="https://bloxfruitsvalues.com/value-list/",
        base_url="https://bloxfruitsvalues.com",
        has_beli_rule=True,
        supports_live_ocr=True,
        supports_variants=False,
    ),
    "mm2": GameSpec(
        game_id="mm2",
        display_name="Murder Mystery 2",
        short_tag="MM2",
        unit_label="Value",
        place_ids=frozenset({"142823291"}),
        universe_ids=frozenset({"66654135"}),
        value_list_url="https://gameful.com/murder-mystery-2/value-list",
        sitemap_url="https://gameful.com/sitemaps/mm2.xml",
        item_url_prefix="https://gameful.com/murder-mystery-2/items/",
        base_url="https://gameful.com",
        has_beli_rule=False,
        supports_live_ocr=False,
        supports_variants=False,
    ),
    "adoptme": GameSpec(
        game_id="adoptme",
        display_name="Adopt Me!",
        short_tag="ADOPT",
        unit_label="RP",
        place_ids=frozenset({"920587237"}),
        universe_ids=frozenset({"383310974"}),
        value_list_url="https://adoptmevalues.gg/value-list",
        sitemap_url="https://adoptmevalues.gg/sitemaps/adoptme.xml",
        item_url_prefix="https://adoptmevalues.gg/items/",
        base_url="https://adoptmevalues.gg",
        has_beli_rule=False,
        supports_live_ocr=False,
        supports_variants=True,
    ),
}

EXTERNAL_GAME_IDS: tuple[str, ...] = ("mm2", "adoptme")

_PLACE_TO_GAME: dict[str, str] = {
    pid: spec.game_id for spec in GAMES.values() for pid in spec.place_ids
}
_UNIVERSE_TO_GAME: dict[str, str] = {
    uid: spec.game_id for spec in GAMES.values() for uid in spec.universe_ids
}


def sanitize_uid(uid: str | None) -> str:
    cleaned = _SAFE_UID_RE.sub("", str(uid or "").strip())
    return cleaned or "default"


def get_game_spec(game_id: str) -> GameSpec:
    gid = (game_id or "").strip().lower()
    if gid not in GAMES:
        raise ValueError(f"Unsupported game_id: {game_id!r}")
    return GAMES[gid]


@dataclass(frozen=True)
class GamePaths:
    game_id: str
    root_dir: Path
    prices_file: Path
    icons_dir: Path
    accounts_dir: Path
    card_memory_path: Path

    def inventory_path(self, user_id: str) -> Path:
        uid = sanitize_uid(user_id)
        if self.game_id == "bfv" and uid == "default":
            return self.root_dir / "my_inventory.json"
        return self.accounts_dir / f"inv_{uid}.json"

    def ledger_path(self, user_id: str) -> Path:
        uid = sanitize_uid(user_id)
        if self.game_id == "bfv" and uid == "default":
            return self.root_dir / "trade_history.jsonl"
        return self.accounts_dir / f"trades_{uid}.jsonl"


def game_paths(base_dir: Path | str, game_id: str) -> GamePaths:
    """Return strictly isolated filesystem paths for ``game_id``.

    Blox Fruits keeps its existing ``cache/`` layout untouched for 100% backward compatibility.
    """
    spec = get_game_spec(game_id)
    base = Path(base_dir)
    if spec.game_id == "bfv":
        root = base / "cache"
    else:
        root = base / "cache" / "games" / spec.game_id
    return GamePaths(
        game_id=spec.game_id,
        root_dir=root,
        prices_file=root / "prices.json",
        icons_dir=root / "icons",
        accounts_dir=root / "accounts",
        card_memory_path=root / "card_memory.npz",
    )


def detect_game_from_text(log_text: str) -> str:
    """Identify game_id from Roblox log text using placeid / universeid.

    Returns ``"bfv"``, ``"mm2"``, ``"adoptme"``, ``"unknown"`` (when another Roblox
    game's placeid/universeid is explicitly present), or ``""`` (when no ID exists).
    """
    place_matches = _PLACEID_RE.findall(log_text)
    if place_matches:
        last_place = place_matches[-1]
        if last_place in _PLACE_TO_GAME:
            return _PLACE_TO_GAME[last_place]
        # Check universeid fallback before declaring unknown (handles new sub-places).
        uni_matches = _UNIVERSEID_RE.findall(log_text)
        if uni_matches and uni_matches[-1] in _UNIVERSE_TO_GAME:
            return _UNIVERSE_TO_GAME[uni_matches[-1]]
        return "unknown"

    uni_matches = _UNIVERSEID_RE.findall(log_text)
    if uni_matches:
        return _UNIVERSE_TO_GAME.get(uni_matches[-1], "unknown")
    return ""


def detect_game_from_log(log_path: Path) -> str:
    """Read a Roblox Player log (tail-first) and return the latest detected game_id."""
    try:
        size = log_path.stat().st_size
        if size <= 0:
            return ""
        with log_path.open("rb") as fh:
            tail_bytes = min(size, 384 * 1024)
            fh.seek(size - tail_bytes)
            tail_txt = fh.read(tail_bytes).decode("utf-8", errors="ignore")
            found = detect_game_from_text(tail_txt)
            if found:
                return found

            if size > tail_bytes:
                fh.seek(0)
                last_found = ""
                overlap = ""
                while True:
                    chunk = fh.read(512 * 1024)
                    if not chunk:
                        break
                    txt = overlap + chunk.decode("utf-8", errors="ignore")
                    hit = detect_game_from_text(txt)
                    if hit:
                        last_found = hit
                    overlap = txt[-64:]
                return last_found
    except OSError:
        return ""
    return ""


def is_bfv_active(game_id: str) -> bool:
    """Return True when BFV live OCR/trade logic is safe to run.

    Empty string ``""`` preserves backward compatibility for legacy logs without placeid.
    """
    return game_id in ("", "bfv")


def format_non_bfv_hud_message(game_id: str) -> str:
    """Short HUD message shown when Roblox is inside MM2, Adopt Me, or another game."""
    if game_id in GAMES:
        spec = GAMES[game_id]
        return (
            f"[{spec.short_tag}] {spec.display_name} detected • "
            "Values in Alt+A → MM2 & Adopt Me • BFV Bag Protected"
        )
    return "Other Roblox game detected • BFV OCR paused • BFV Bag Protected"
