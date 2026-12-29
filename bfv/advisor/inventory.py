from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from ..models import DetectedFruit

class InventoryTracker:
    """Remembers the user's owned fruits automatically as they view/scroll their Inventory."""

    def __init__(self, save_path: Path | str = "cache/my_inventory.json") -> None:
        self.save_path = Path(save_path)
        self.save_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._stock: dict[str, int] = {}
        self.account_meta: dict[str, str] = {}
        self.updated_at: float = 0.0
        self.load()

    def switch_file(
        self, new_path: Path | str, account_meta: dict[str, str] | None = None
    ) -> int:
        """Hot-swap the active account's saved Treasure bag in ~0.1ms without mixing accounts."""
        target = Path(new_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            if account_meta:
                self.account_meta = dict(account_meta)
            if target == self.save_path:
                return len(self._stock)
            self.save_path = target
            self._stock = {}
            self.updated_at = 0.0
            return self.load()

    def load(self) -> int:
        if not self.save_path.exists():
            with self._lock:
                self._stock = {}
                self.updated_at = 0.0
            return 0
        try:
            data = json.loads(self.save_path.read_text(encoding="utf-8"))
            raw = data.get("stock", {})
            with self._lock:
                self._stock = {str(k): max(1, int(v)) for k, v in raw.items() if int(v) > 0}
                self.updated_at = float(data.get("updated_at", 0.0))
                if isinstance(data.get("account"), dict) and not self.account_meta:
                    self.account_meta = {str(k): str(v) for k, v in data["account"].items()}
            return len(self._stock)
        except Exception:
            # Preserve the damaged user file for recovery; never overwrite it here.
            with self._lock:
                self._stock = {}
                self.updated_at = 0.0
            corrupt_path = self.save_path.with_suffix(self.save_path.suffix + ".corrupt")
            try:
                if self.save_path.exists() and not corrupt_path.exists():
                    self.save_path.replace(corrupt_path)
            except OSError:
                pass
            return 0

    def save(self) -> None:
        with self._lock:
            payload: dict = {
                "updated_at": self.updated_at,
                "stock": dict(sorted(self._stock.items())),
            }
            if self.account_meta:
                payload["account"] = dict(self.account_meta)
        tmp = self.save_path.with_name(f"{self.save_path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.save_path)

    def clear(self) -> None:
        with self._lock:
            self._stock.clear()
            self.updated_at = time.time()
        self.save()

    def update_from_detections(self, detections: list[DetectedFruit]) -> bool:
        """Merge strictly OCR/hybrid-verified Treasure detections into the user's remembered stock."""
        changed = False
        with self._lock:
            for d in detections:
                # ONLY trust OCR/hybrid-verified cards from the user's Treasure tab (never unverified guesses!)
                if d.method not in {"hybrid", "ocr"}:
                    continue
                if d.confidence < 0.78:
                    continue
                slug = d.item.slug
                qty = max(1, int(d.quantity))
                prev = self._stock.get(slug)
                if prev is None or prev != qty:
                    self._stock[slug] = qty
                    changed = True
            if changed:
                self.updated_at = time.time()
        if changed:
            self.save()
        return changed

    def sync_item_max_stock(self, slug: str, max_owned: int) -> bool:
        """
        Self-healing stock correction when in-trade `+ Search` proves the user owns at most
        `max_owned` copies of `slug` (e.g. 0 copies left after trading/eating it!).
        """
        cap = max(0, int(max_owned))
        changed = False
        with self._lock:
            cur = self._stock.get(slug, 0)
            if cap <= 0:
                if slug in self._stock:
                    del self._stock[slug]
                    changed = True
            elif cur > cap:
                self._stock[slug] = cap
                changed = True
            if changed:
                self.updated_at = time.time()
        if changed:
            self.save()
        return changed

    def snapshot_stock(self) -> dict[str, int]:
        with self._lock:
            return dict(self._stock)

    def count_distinct(self) -> int:
        with self._lock:
            return len(self._stock)

    def count_total_units(self) -> int:
        with self._lock:
            return sum(self._stock.values())

    def apply_completed_trade(
        self,
        given_counts: dict[str, int],
        received_counts: dict[str, int],
    ) -> bool:
        """Phase 1C: Immediately subtract given fruits & add received fruits after a completed trade."""
        changed = False
        with self._lock:
            for slug, cnt in given_counts.items():
                c = max(0, int(cnt))
                if c <= 0 or slug not in self._stock:
                    continue
                rem = self._stock[slug] - c
                if rem <= 0:
                    del self._stock[slug]
                else:
                    self._stock[slug] = rem
                changed = True
            for slug, cnt in received_counts.items():
                c = max(0, int(cnt))
                if c <= 0:
                    continue
                self._stock[slug] = self._stock.get(slug, 0) + c
                changed = True
            if changed:
                self.updated_at = time.time()
        if changed:
            self.save()
        return changed

    def reconcile_full_sweep(self, seen_stock: dict[str, int], min_distinct: int = 8) -> int:
        """
        Phase 3B: When user scrolls Treasure completely from top -> bottom in one visit,
        remove stale/traded-away slugs that were NOT seen during the complete sweep.
        Returns number of stale fruit types removed.
        """
        if len(seen_stock) < min_distinct:
            return 0
        removed = 0
        changed = False
        with self._lock:
            stale = [sl for sl in list(self._stock.keys()) if sl not in seen_stock]
            for sl in stale:
                del self._stock[sl]
                removed += 1
                changed = True
            for sl, qty in seen_stock.items():
                q = max(1, int(qty))
                if self._stock.get(sl) != q:
                    self._stock[sl] = q
                    changed = True
            if changed:
                self.updated_at = time.time()
        if changed:
            self.save()
        return removed

    def ensure_at_least_from_trade_offer(self, your_offer: list[DetectedFruit]) -> bool:
        """
        Self-healing inventory floor: if verified Left-side trade detections prove the user
        owns at least `qty` of a fruit (e.g. active bag was empty or partial), raise stock floor.
        Never shrinks existing higher stock counts.
        """
        placed: dict[str, int] = {}
        for d in your_offer:
            if d.method not in {"hybrid", "ocr"} or d.confidence < 0.80:
                continue
            sl = d.item.slug
            if sl:
                placed[sl] = placed.get(sl, 0) + max(1, int(d.quantity))
        if not placed:
            return False
        changed = False
        with self._lock:
            for sl, qty in placed.items():
                if qty > self._stock.get(sl, 0):
                    self._stock[sl] = qty
                    changed = True
            if changed:
                self.updated_at = time.time()
        if changed:
            self.save()
        return changed
