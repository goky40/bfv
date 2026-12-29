from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from ..advisor import InventoryTracker
from ..models import FruitItem, format_value
from ..scraper import PriceCatalog
from ..trade_ledger import TradeLedger

DEFAULT_BLOX_FRUITS_URL = "https://www.roblox.com/games/2753915549/Blox-Fruits"
INTERNAL_SANDBOX_MODE = "__internal__"


def discover_browsers() -> list[tuple[str, str]]:
    """Return list of (label, exe_path) for installed official Chromium browsers on Windows."""
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    pfx86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")

    candidates = [
        ("Google Chrome", Path(pf) / "Google/Chrome/Application/chrome.exe"),
        ("Google Chrome", Path(pfx86) / "Google/Chrome/Application/chrome.exe"),
        ("Google Chrome", Path(local) / "Google/Chrome/Application/chrome.exe"),
        ("Microsoft Edge", Path(pfx86) / "Microsoft/Edge/Application/msedge.exe"),
        ("Microsoft Edge", Path(pf) / "Microsoft/Edge/Application/msedge.exe"),
        ("Brave Browser", Path(pf) / "BraveSoftware/Brave-Browser/Application/brave.exe"),
        ("Brave Browser", Path(local) / "BraveSoftware/Brave-Browser/Application/brave.exe"),
    ]
    seen_labels: set[str] = set()
    found: list[tuple[str, str]] = []
    for label, p in candidates:
        if label not in seen_labels and p.exists():
            seen_labels.add(label)
            found.append((label, str(p)))
    return found


def _safe_folder_key(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", name.strip())
    return cleaned[:48] or "account"


def summarize_inventory_value(
    stock: dict[str, int], items: list[FruitItem], mode: str = "physical"
) -> tuple[int, int, int]:
    """Return (priced BFV total, unpriced fruit types, unpriced units) for a saved bag."""
    by_slug = {item.slug: item for item in items}
    total = 0
    unpriced_types = 0
    unpriced_units = 0
    for slug, raw_qty in stock.items():
        qty = max(0, int(raw_qty or 0))
        if qty <= 0:
            continue
        item = by_slug.get(slug)
        value = item.value_for_mode(mode) if item else 0
        if value <= 0:
            unpriced_types += 1
            unpriced_units += qty
        else:
            total += value * qty
    return total, unpriced_types, unpriced_units


def _close_open_roblox_clients() -> None:
    """Politely close running RobloxPlayerBeta.exe before switching single-client sessions."""
    try:
        subprocess.run(
            ["taskkill", "/IM", "RobloxPlayerBeta.exe", "/F"],
            capture_output=True,
            timeout=3.0,
            creationflags=0x08000000,
        )
    except Exception:
        pass


class AccountLauncherStore:
    """Manages saved account list & isolated official browser profile folders (never touches cookies!)."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.accounts_dir = self.base_dir / "cache" / "accounts"
        self.sessions_dir = self.base_dir / "cache" / "browser_sessions"
        self.accounts_dir.mkdir(parents=True, exist_ok=True)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.accounts_dir / "launcher_settings.json"
        self.profiles_path = self.accounts_dir / "profiles.json"

    def load_settings(self) -> dict:
        data: dict = {
            "sandbox_mode": INTERNAL_SANDBOX_MODE,
            "target_url": DEFAULT_BLOX_FRUITS_URL,
            "close_existing_roblox": False,
            "accounts": [],
        }
        if self.settings_path.exists():
            try:
                raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data.update(raw)
            except Exception:
                pass

        # Auto-merge any accounts discovered from Roblox logs (`profiles.json`)!
        known_entries: list[dict] = list(data.get("accounts") or [])
        seen_keys = {str(e.get("key", "")).lower() for e in known_entries}
        seen_unames = {str(e.get("username", "")).lower() for e in known_entries}

        if self.profiles_path.exists():
            try:
                profs = json.loads(self.profiles_path.read_text(encoding="utf-8"))
                if isinstance(profs, dict):
                    for uid, info in profs.items():
                        if not isinstance(info, dict):
                            continue
                        uname = str(info.get("username") or "").strip()
                        dname = str(info.get("display_name") or uname).strip()
                        key = _safe_folder_key(uname or uid)
                        if key.lower() in seen_keys or (uname and uname.lower() in seen_unames):
                            # Backfill user_id if missing
                            for e in known_entries:
                                if str(e.get("username", "")).lower() == uname.lower() and not e.get("user_id"):
                                    e["user_id"] = str(uid)
                            continue
                        known_entries.append(
                            {
                                "key": key,
                                "user_id": str(uid),
                                "username": uname or f"User_{uid}",
                                "display_name": dname,
                            }
                        )
                        seen_keys.add(key.lower())
                        if uname:
                            seen_unames.add(uname.lower())
            except Exception:
                pass

        data["accounts"] = known_entries
        return data

    def save_settings(self, data: dict) -> None:
        tmp = self.settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.settings_path)

    def has_saved_browser_profile(self, key: str) -> bool:
        sdir = self.sessions_dir / _safe_folder_key(key)
        return (sdir / "storage" / "Cookies").exists() or (sdir / "Default" / "Network" / "Cookies").exists()

    def account_stats_text(
        self,
        entry: dict,
        max_trades_8h: int = 5,
        catalog: PriceCatalog | None = None,
        mode: str = "physical",
    ) -> str:
        uid = str(entry.get("user_id") or "").strip()
        if not uid:
            return "Bag: auto-links on first join"
        inv_p = self.accounts_dir / f"inv_{uid}.json"
        tr_p = self.accounts_dir / f"trades_{uid}.jsonl"
        inventory = InventoryTracker(inv_p) if inv_p.exists() else None
        n_types = inventory.count_distinct() if inventory else 0
        n_units = inventory.count_total_units() if inventory else 0
        value_text = ""
        if inventory is not None and catalog is not None:
            total, unpriced_types, unpriced_units = summarize_inventory_value(
                inventory.snapshot_stock(), catalog.all_items(), mode
            )
            value_text = f" • Total: {format_value(total)} BFV"
            if unpriced_types:
                value_text += f" • Unpriced: {unpriced_types} types / {unpriced_units} fruits"
        qs = TradeLedger(tr_p, max_trades_8h=max_trades_8h).quota_status()
        return f"Bag: {n_types} types / {n_units} fruits{value_text} • Trades: {qs.trades_left}/{qs.max_trades_8h}"

    def launch_account_browser(
        self,
        entry: dict,
        browser_exe: str,
        target_url: str,
        close_existing: bool = False,
    ) -> tuple[bool, str]:
        if close_existing:
            _close_open_roblox_clients()

        key = _safe_folder_key(str(entry.get("key") or entry.get("username") or "account"))
        uname = str(entry.get("username") or key).lstrip("@")
        prof_dir = self.sessions_dir / key
        prof_dir.mkdir(parents=True, exist_ok=True)
        url = (target_url or DEFAULT_BLOX_FRUITS_URL).strip()
        if not url.startswith(("http://", "https://")):
            url = DEFAULT_BLOX_FRUITS_URL

        # Default: 100% Built-in Internal App Sandbox (no Chrome/Edge opened!)
        if not browser_exe or browser_exe == INTERNAL_SANDBOX_MODE:
            py_exe = Path(sys.executable)
            pyw = py_exe.with_name("pythonw.exe")
            runner = str(pyw if pyw.exists() else py_exe)
            cmd = [
                runner,
                "-m",
                "bfv.sandbox_browser",
                "--session-dir",
                str(prof_dir),
                "--account",
                uname,
                "--url",
                url,
            ]
            try:
                subprocess.Popen(cmd, cwd=str(self.base_dir))
                return (
                    True,
                    f"Opened Internal BFV Sandbox for @{uname} → Click green Play ▶ (auto-closes after launch!)",
                )
            except Exception as exc:
                return False, f"Internal sandbox launch failed: {exc}"

        if not Path(browser_exe).exists():
            return False, "Selected external browser was not found."

        cmd = [
            browser_exe,
            f"--user-data-dir={prof_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            f"--app={url}",
        ]
        try:
            subprocess.Popen(cmd, cwd=str(self.base_dir))
            return True, f"Opened @{uname} session → Click green Play ▶!"
        except Exception as exc:
            return False, f"Launch failed: {exc}"
