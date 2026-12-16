from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import os
import re
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

_LOG_NAME_RE = re.compile(
    r"^\d[\d.]*_(\d{8}T\d{6}Z)_Player_[A-Za-z0-9]+_last\.log$", re.IGNORECASE
)
_USERID_RE = re.compile(r"userid:(\d{4,20})", re.IGNORECASE)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_EPOCH_AS_FILETIME = 116444736000000000  # Jan 1, 1970 as Windows 100-ns FILETIME
_HUNDREDS_OF_NS = 10_000_000

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)


def get_process_start_utc(pid: int) -> float | None:
    """Return UTC creation timestamp (epoch seconds) of a Windows PID via GetProcessTimes (~0.02ms)."""
    if pid <= 0:
        return None
    h_proc = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h_proc:
        return None
    try:
        c_time = ctypes.wintypes.FILETIME()
        e_time = ctypes.wintypes.FILETIME()
        k_time = ctypes.wintypes.FILETIME()
        u_time = ctypes.wintypes.FILETIME()
        if not _k32.GetProcessTimes(
            h_proc,
            ctypes.byref(c_time),
            ctypes.byref(e_time),
            ctypes.byref(k_time),
            ctypes.byref(u_time),
        ):
            return None
        ft = (c_time.dwHighDateTime << 32) | c_time.dwLowDateTime
        if ft <= _EPOCH_AS_FILETIME:
            return None
        return (ft - _EPOCH_AS_FILETIME) / float(_HUNDREDS_OF_NS)
    finally:
        _k32.CloseHandle(h_proc)


def _parse_log_start_utc(filename: str) -> float | None:
    m = _LOG_NAME_RE.match(filename)
    if not m:
        return None
    try:
        dt = datetime.strptime(m.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _extract_latest_userid_from_log(log_path: Path) -> str | None:
    """Read Roblox player log safely (tail-first, then chunk scan) and return latest joined UserId."""
    try:
        size = log_path.stat().st_size
        if size <= 0:
            return None
        with log_path.open("rb") as f:
            # 1) Check last 384 KB first (catches latest server join / in-app account switch in ~0.3ms)
            tail_bytes = min(size, 384 * 1024)
            f.seek(size - tail_bytes)
            tail_txt = f.read(tail_bytes).decode("utf-8", errors="ignore")
            matches = _USERID_RE.findall(tail_txt)
            if matches:
                return matches[-1]

            # 2) Long session (>384 KB since join): scan forward in 512 KB chunks, keep last match
            if size > tail_bytes:
                f.seek(0)
                last_uid: str | None = None
                overlap = ""
                while True:
                    chunk = f.read(512 * 1024)
                    if not chunk:
                        break
                    txt = overlap + chunk.decode("utf-8", errors="ignore")
                    found = _USERID_RE.findall(txt)
                    if found:
                        last_uid = found[-1]
                    overlap = txt[-64:]
                return last_uid
    except OSError:
        return None
    return None


@dataclass(frozen=True)
class AccountProfile:
    user_id: str          # e.g. "1234567890" or "default"
    username: str         # e.g. "PlayerOne"
    display_name: str     # e.g. "Player One"
    inventory_path: Path
    ledger_path: Path

    @property
    def short_tag(self) -> str:
        if self.user_id == "default":
            return ""
        return f"@{self.username}" if self.username else f"ID:{self.user_id}"

    @property
    def full_label(self) -> str:
        if self.user_id == "default":
            return "Default Profile"
        if self.display_name and self.display_name.lower() != self.username.lower():
            return f"@{self.username} ({self.display_name})"
        return f"@{self.username}"


class RobloxAccountManager:
    """
    Automatically detects which Roblox account owns each running Roblox window (by PID -> Log -> UserId),
    resolves Username/DisplayName via Roblox's public Users API, and isolates each account's
    saved fruit bag (`inv_<userid>.json`) and 5/8h trade ledger (`trades_<userid>.jsonl`).
    """

    def __init__(self, base_dir: Path, log_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir)
        self.accounts_dir = self.base_dir / "cache" / "accounts"
        self.accounts_dir.mkdir(parents=True, exist_ok=True)
        self.profiles_path = self.accounts_dir / "profiles.json"

        if log_dir is not None:
            self.log_dir = Path(log_dir)
        else:
            local_app = os.environ.get("LOCALAPPDATA", "")
            self.log_dir = Path(local_app) / "Roblox" / "Logs" if local_app else Path()

        self._lock = threading.RLock()
        self._profiles: dict[str, dict[str, str]] = {}
        self._resolving_uids: set[str] = set()
        self._pid_log_cache: dict[int, Path] = {}
        self._log_uid_cache: dict[tuple[str, float], str] = {}
        self._last_poll_mono: float = 0.0
        self._last_pid: int = -1
        self.pid_unresolved: bool = False
        self._empire_cache_key: tuple | None = None
        self._empire_cache_val: dict = {}
        self._current: AccountProfile = self._make_default_profile()
        self._load_profiles()
        self._seed_current_from_legacy_if_needed()

    def _make_default_profile(self) -> AccountProfile:
        return AccountProfile(
            user_id="default",
            username="default",
            display_name="Default",
            inventory_path=self.base_dir / "cache" / "my_inventory.json",
            ledger_path=self.base_dir / "cache" / "trade_history.jsonl",
        )

    def _profile_for_uid(self, uid: str) -> AccountProfile:
        if not uid or uid == "default":
            return self._make_default_profile()
        with self._lock:
            info = self._profiles.get(uid, {})
        uname = info.get("username") or f"User_{uid[-4:]}"
        dname = info.get("display_name") or uname
        return AccountProfile(
            user_id=uid,
            username=uname,
            display_name=dname,
            inventory_path=self.accounts_dir / f"inv_{uid}.json",
            ledger_path=self.accounts_dir / f"trades_{uid}.jsonl",
        )

    def _load_profiles(self) -> None:
        if not self.profiles_path.exists():
            return
        try:
            data = json.loads(self.profiles_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                with self._lock:
                    for k, v in data.items():
                        if isinstance(v, dict):
                            self._profiles[str(k)] = {
                                "username": str(v.get("username", "")),
                                "display_name": str(v.get("display_name", "")),
                            }
        except Exception:
            pass

    def _save_profiles(self) -> None:
        with self._lock:
            payload = dict(sorted(self._profiles.items()))
        try:
            tmp = self.profiles_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.profiles_path)
        except Exception:
            pass

    def _seed_current_from_legacy_if_needed(self) -> None:
        """
        One-time seamless migration: if legacy `cache/my_inventory.json` exists and no per-account
        bags exist yet, seed the most recently active Roblox log's UserId so the user's currently
        open account keeps its already-scanned fruits right away!
        """
        existing_bags = list(self.accounts_dir.glob("inv_*.json"))
        legacy_inv = self.base_dir / "cache" / "my_inventory.json"
        if existing_bags or not legacy_inv.exists() or not self.log_dir.exists():
            return
        try:
            logs = sorted(
                (
                    p for p in self.log_dir.glob("*_Player_*_last.log")
                    if "crashhandler" not in p.name.lower()
                ),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for lp in logs[:3]:
                uid = _extract_latest_userid_from_log(lp)
                if uid:
                    self._ensure_username_resolved(uid, sync=True)
                    prof = self._profile_for_uid(uid)
                    data = json.loads(legacy_inv.read_text(encoding="utf-8"))
                    data["account"] = {
                        "user_id": prof.user_id,
                        "username": prof.username,
                        "display_name": prof.display_name,
                    }
                    target_inv = self.accounts_dir / f"inv_{uid}.json"
                    target_inv.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
                    legacy_tr = self.base_dir / "cache" / "trade_history.jsonl"
                    if legacy_tr.exists():
                        target_tr = self.accounts_dir / f"trades_{uid}.jsonl"
                        target_tr.write_text(legacy_tr.read_text(encoding="utf-8"), encoding="utf-8")
                    break
        except Exception:
            pass

    def _ensure_username_resolved(self, uid: str, sync: bool = False) -> None:
        if not uid or uid == "default":
            return
        with self._lock:
            if uid in self._profiles and self._profiles[uid].get("username"):
                return
            if uid in self._resolving_uids:
                return
            self._resolving_uids.add(uid)

        def _fetch() -> None:
            try:
                req = urllib.request.Request(
                    f"https://users.roblox.com/v1/users/{uid}",
                    headers={"Accept": "application/json", "User-Agent": "BFVOverlay/1.0"},
                )
                with urllib.request.urlopen(req, timeout=3.5) as resp:
                    body = json.loads(resp.read().decode("utf-8", errors="ignore"))
                uname = str(body.get("name") or "").strip()
                dname = str(body.get("displayName") or uname).strip()
                if uname:
                    with self._lock:
                        self._profiles[uid] = {"username": uname, "display_name": dname}
                        if self._current.user_id == uid:
                            self._current = self._profile_for_uid(uid)
                    self._save_profiles()
            except Exception:
                pass
            finally:
                with self._lock:
                    self._resolving_uids.discard(uid)

        if sync:
            _fetch()
        else:
            threading.Thread(target=_fetch, daemon=True, name=f"ResolveUser_{uid}").start()

    def _match_log_for_pid(self, pid: int, all_roblox_pids: list[int] | None = None) -> Path | None:
        if not self.log_dir.exists():
            return None
        cached = self._pid_log_cache.get(pid)
        if cached is not None and cached.exists():
            return cached

        try:
            candidates: list[tuple[float, float, Path]] = []
            for p in self.log_dir.glob("*_Player_*_last.log"):
                if "crashhandler" in p.name.lower():
                    continue
                st = p.stat()
                l_start = _parse_log_start_utc(p.name) or st.st_ctime
                candidates.append((l_start, st.st_mtime, p))
        except OSError:
            return None

        if not candidates:
            return None

        # Multi-instance exact correlation: pair each active Roblox PID's CreationTime to its log start time!
        pids = sorted(set((all_roblox_pids or []) + ([pid] if pid > 0 else [])))
        pid_starts: list[tuple[float, int]] = []
        for rp in pids:
            ps = get_process_start_utc(rp)
            if ps is not None:
                pid_starts.append((ps, rp))
        pid_starts.sort()

        claimed: set[Path] = set()
        matched_map: dict[int, Path] = {}
        for ps, rp in pid_starts:
            best_p: Path | None = None
            best_dt = 999999.0
            for l_start, _, lp in candidates:
                if lp in claimed:
                    continue
                dt = l_start - ps
                # Roblox creates *_Player_*_last.log ~0..45s after RobloxPlayerBeta.exe starts
                if -5.0 <= dt <= 120.0 and abs(dt) < best_dt:
                    best_dt = abs(dt)
                    best_p = lp
            if best_p is not None:
                claimed.add(best_p)
                matched_map[rp] = best_p

        with self._lock:
            self._pid_log_cache.update(matched_map)

        if pid in matched_map:
            return matched_map[pid]

        # With multiple Roblox instances, an unmatched PID must not inherit another
        # account's newest log. The newest-log fallback is only safe for a single instance.
        if len(pids) > 1:
            return None

        # Fallback (e.g. Microsoft Store UWP client or non-standard launcher): newest modified Player log
        candidates.sort(key=lambda x: x[1], reverse=True)
        return candidates[0][2]

    @property
    def current(self) -> AccountProfile:
        with self._lock:
            return self._current

    def resolve_for_pid(
        self, pid: int, all_roblox_pids: list[int] | None = None, force: bool = False
    ) -> tuple[AccountProfile, bool]:
        """
        Return `(active_profile, switched_account)` for the currently focused Roblox PID.
        Throttled to at most 1 filesystem stat check per 1.5s unless `pid` changed!
        """
        now = time.monotonic()
        if not force and pid == self._last_pid and (now - self._last_poll_mono) < 1.5:
            with self._lock:
                return self._current, False

        self._last_poll_mono = now
        self._last_pid = pid
        self.pid_unresolved = False

        if pid <= 0 or not self.log_dir.exists():
            with self._lock:
                return self._current, False

        log_path = self._match_log_for_pid(pid, all_roblox_pids=all_roblox_pids)
        if log_path is None:
            pids = set((all_roblox_pids or []) + ([pid] if pid > 0 else []))
            self.pid_unresolved = len(pids) > 1
            with self._lock:
                return self._current, False

        try:
            mtime = log_path.stat().st_mtime
        except OSError:
            with self._lock:
                return self._current, False

        cache_key = (str(log_path), mtime)
        with self._lock:
            uid = self._log_uid_cache.get(cache_key)

        if not uid:
            uid = _extract_latest_userid_from_log(log_path)
            if uid:
                with self._lock:
                    # Keep cache tiny (last 16 entries)
                    if len(self._log_uid_cache) > 16:
                        self._log_uid_cache.clear()
                    self._log_uid_cache[cache_key] = uid

        if not uid:
            with self._lock:
                return self._current, False

        self._ensure_username_resolved(uid, sync=False)
        new_prof = self._profile_for_uid(uid)
        with self._lock:
            switched = new_prof.user_id != self._current.user_id
            self._current = new_prof
            return self._current, switched

    # ------------------------------------------------------------------
    # Cross-Account Smart Empire Planner (mtime-cached, ~0.02ms!)
    # ------------------------------------------------------------------

    def analyze_empire(
        self, catalog, mode: str = "physical", max_trades_8h: int = 5
    ) -> dict:
        """
        Inspect all saved account bags (`inv_*.json`) & quotas (`trades_*.jsonl`) together:
          - Identifies which account currently has the strongest Top-4 Trade Power + open 5/8h slots
          - Checks if combining fruits across accounts unlocks a higher-tier Mythical upgrade!
        """
        from .models import format_value
        from .trade_ledger import TradeLedger

        bag_files = sorted(self.accounts_dir.glob("inv_*.json"))
        if not bag_files:
            return {"accounts": [], "best_account": None, "combine_tip": "", "summary_line": ""}

        sig_parts = []
        for bf in bag_files:
            uid = bf.stem.replace("inv_", "")
            tf = self.accounts_dir / f"trades_{uid}.jsonl"
            try:
                b_mt = round(bf.stat().st_mtime, 2)
            except OSError:
                b_mt = 0.0
            try:
                t_mt = round(tf.stat().st_mtime, 2) if tf.exists() else 0.0
            except OSError:
                t_mt = 0.0
            sig_parts.append((uid, b_mt, t_mt))
        cache_key = (mode, max_trades_8h, tuple(sig_parts))
        with self._lock:
            if cache_key == self._empire_cache_key and self._empire_cache_val:
                return self._empire_cache_val

        accounts_info: list[dict] = []
        combined_units: list[tuple[int, str, str]] = []  # (val, item_name, owner_username)

        for bf in bag_files:
            uid = bf.stem.replace("inv_", "")
            prof = self._profile_for_uid(uid)
            try:
                raw = json.loads(bf.read_text(encoding="utf-8"))
                stock = {str(k): max(1, int(v)) for k, v in raw.get("stock", {}).items() if int(v) > 0}
                uname = str(raw.get("account", {}).get("username") or prof.username)
            except Exception:
                continue

            unit_vals: list[int] = []
            total_bfv = 0
            for slug, cnt in stock.items():
                it = catalog.get_by_slug(slug)
                if it is None:
                    continue
                v = it.value_for_mode(mode)
                if v <= 0:
                    continue
                total_bfv += v * cnt
                # Cap at 4 copies per fruit for 4-slot trade power
                for _ in range(min(4, cnt)):
                    unit_vals.append(v)
                combined_units.append((v, it.name, uname))

            unit_vals.sort(reverse=True)
            top4_bfv = sum(unit_vals[:4])
            qs = TradeLedger(self.accounts_dir / f"trades_{uid}.jsonl", max_trades_8h=max_trades_8h).quota_status()
            accounts_info.append(
                {
                    "user_id": uid,
                    "username": uname,
                    "types": len(stock),
                    "units": sum(stock.values()),
                    "total_bfv": total_bfv,
                    "top4_bfv": top4_bfv,
                    "trades_left": qs.trades_left,
                    "max_trades": qs.max_trades_8h,
                }
            )

        if not accounts_info:
            return {"accounts": [], "best_account": None, "combine_tip": "", "summary_line": ""}

        # Best ready account to trade on right now (prioritize >0 trades left, then highest Top-4 BFV)
        best_acc = max(
            accounts_info,
            key=lambda a: (1 if a["trades_left"] > 0 else 0, a["top4_bfv"], a["total_bfv"]),
        )

        # Check if combining top distinct fruits across 2+ accounts unlocks a higher Mythical target!
        combine_tip = ""
        if len(accounts_info) >= 2 and combined_units:
            combined_units.sort(key=lambda x: -x[0])
            top4_comb = combined_units[:4]
            comb_bfv = sum(x[0] for x in top4_comb)
            owners_used = sorted({x[2] for x in top4_comb})
            max_single = max(a["top4_bfv"] for a in accounts_info)

            if len(owners_used) >= 2 and comb_bfv > int(max_single * 1.08):
                # Find strongest catalog fruit reachable with `comb_bfv` (~88%..105% sweet spot)
                targets = sorted(
                    [it for it in catalog.all_items() if it.category == "Fruits" and it.value_for_mode(mode) > max_single],
                    key=lambda it: -it.value_for_mode(mode),
                )
                unlocked = next(
                    (it for it in targets if int(it.value_for_mode(mode) * 0.85) <= comb_bfv),
                    None,
                )
                names_s = " + ".join(x[1] for x in top4_comb)
                accs_s = " & ".join(f"@{u}" for u in owners_used)
                if unlocked is not None:
                    combine_tip = (
                        f"🔀 Combine {accs_s} ({names_s} = {format_value(comb_bfv)}) "
                        f"→ Unlocks {unlocked.name} ({format_value(unlocked.value_for_mode(mode))} BFV)!"
                    )
                else:
                    combine_tip = (
                        f"🔀 Combined Top-4 Power ({accs_s}): {format_value(comb_bfv)} BFV ({names_s})"
                    )

        summary_line = (
            f"👑 Best Ready Bag: @{best_acc['username']} "
            f"(Top-4: {format_value(best_acc['top4_bfv'])} BFV • {best_acc['trades_left']}/{best_acc['max_trades']} trades)"
        )
        res = {
            "accounts": accounts_info,
            "best_account": best_acc,
            "combine_tip": combine_tip,
            "summary_line": summary_line,
        }
        with self._lock:
            self._empire_cache_key = cache_key
            self._empire_cache_val = res
        return res

    def check_cross_account_rescue(
        self,
        their_total: int,
        current_uid: str,
        catalog,
        mode: str = "physical",
        max_trades_8h: int = 5,
    ) -> str:
        """If current account can't afford `their_total`, check if another account (or combined bags) can!"""
        if their_total <= 0:
            return ""
        from .models import format_value

        emp = self.analyze_empire(catalog, mode=mode, max_trades_8h=max_trades_8h)
        accs = emp.get("accounts", [])
        if len(accs) < 2:
            return ""
        need_min = int(their_total * 0.68)
        cur_top4 = next((a["top4_bfv"] for a in accs if a["user_id"] == current_uid), 0)
        for a in accs:
            if a["user_id"] != current_uid and a["trades_left"] > 0 and a["top4_bfv"] >= need_min:
                return (
                    f"💡 Suggestion: @{a['username']} has enough stock for this! "
                    f"(Top-4: {format_value(a['top4_bfv'])} • {a['trades_left']}/{a['max_trades']} trades)"
                )
        combine_tip = (
            emp.get("combine_tip", "")
            if their_total <= int(max((a["top4_bfv"] for a in accs), default=0) * 1.9)
            else ""
        )
        if combine_tip:
            return combine_tip
        if cur_top4 <= 0 and any(a["user_id"] != current_uid and a["top4_bfv"] > 0 for a in accs):
            return "⚠ Active bag has 0 fruits — switch profile or scan Treasure tab!"
        return ""
