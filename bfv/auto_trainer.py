from __future__ import annotations

import ctypes
import json
import logging
import random
import threading
import time
from pathlib import Path
from collections.abc import Callable

import cv2

from .detector import FruitDetector
from .ml_model import (
    BG_SLUG,
    FruitMLClassifier,
    QuantityMLClassifier,
    TradeSlotMLClassifier,
    save_real_qty_crop,
    save_real_training_crop,
)
from .scraper import PriceCatalog

THREAD_PRIORITY_LOWEST = -2
_log = logging.getLogger(__name__)
ML_HOLDOUT_SEED = 73129


def _set_lowest_thread_priority() -> None:
    """Keep background ML training at lowest priority so Roblox & overlay stay silky smooth."""
    try:
        k32 = ctypes.windll.kernel32
        k32.SetThreadPriority(k32.GetCurrentThread(), THREAD_PRIORITY_LOWEST)
    except (OSError, AttributeError) as exc:
        _log.debug("Could not lower trainer thread priority: %s", exc)


def audit_ml_models(
    catalog: PriceCatalog,
    fruit_ml: FruitMLClassifier,
    trade_ml: TradeSlotMLClassifier,
    qty_ml: QuantityMLClassifier,
    samples_dir: Path,
    trade_samples_dir: Path,
    qty_samples_dir: Path,
) -> dict:
    """
    Self-audit all 3 ML models against OCR-verified real gameplay crops on disk.
    Checks what the model predicted vs what the TRUE fruit/qty actually was!
    """

    def _audit_slug_dir(clf, root: Path, is_trade: bool = False) -> dict:
        total, correct = 0, 0
        mistakes: list[dict] = []
        if not root.exists() or not clf.is_loaded:
            return {"total": 0, "correct": 0, "acc": 0.0, "mistakes": [], "eval_type": "in_sample",
                    "holdout": {"available": False, "reason": "model_or_samples_unavailable"}}
        classes: list[tuple[str, list[Path]]] = []
        for cls_dir in sorted(root.iterdir()):
            if not cls_dir.is_dir():
                continue
            true_slug = cls_dir.name
            paths = [p for p in sorted(cls_dir.glob("*.png")) if p.is_file()]
            if paths:
                classes.append((true_slug, paths))
        if not classes or any(len(paths) < 3 for _, paths in classes):
            holdout_available = False
            holdout_reason = "at_least_3_real_samples_required_per_class"
            holdout_paths: set[Path] = set()
        else:
            holdout_available = True
            holdout_reason = ""
            holdout_paths = set()
            for class_index, (_, paths) in enumerate(classes):
                shuffled = list(paths)
                random.Random(ML_HOLDOUT_SEED + class_index).shuffle(shuffled)
                holdout_n = max(1, round(len(shuffled) * 0.20))
                holdout_n = min(holdout_n, len(shuffled) - 1)
                holdout_paths.update(shuffled[:holdout_n])
        hold_total = hold_correct = 0
        for cls_dir in sorted(root.iterdir()):
            if not cls_dir.is_dir():
                continue
            true_slug = cls_dir.name
            for img_p in sorted(cls_dir.glob("*.png")):
                crop = cv2.imread(str(img_p))
                if crop is None or crop.size == 0:
                    continue
                total += 1
                if is_trade:
                    pred_item, conf = clf.predict_item(crop, catalog)
                    pred_slug = pred_item.slug if pred_item is not None else "none"
                else:
                    top = clf.predict_topk(crop, k=1)
                    pred_slug, conf = top[0] if top else ("none", 0.0)
                if pred_slug == true_slug:
                    correct += 1
                    if img_p in holdout_paths:
                        hold_correct += 1
                else:
                    mistakes.append(
                        {
                            "file": img_p.name,
                            "truth": true_slug,
                            "predicted": pred_slug or "none",
                            "conf": round(float(conf), 3),
                        }
                    )
                if img_p in holdout_paths:
                    hold_total += 1
        acc = (100.0 * correct / total) if total > 0 else 100.0
        holdout = {"available": holdout_available, "total": hold_total, "correct": hold_correct,
                   "acc": round(100.0 * hold_correct / hold_total, 2) if hold_total else None}
        if not holdout_available:
            holdout["reason"] = holdout_reason
        return {"total": total, "correct": correct, "acc": round(acc, 2), "mistakes": mistakes,
                "eval_type": "in_sample", "holdout": holdout}

    def _audit_qty_dir(clf: QuantityMLClassifier, root: Path) -> dict:
        total, correct = 0, 0
        mistakes: list[dict] = []
        if not root.exists() or not clf.is_loaded:
            return {"total": 0, "correct": 0, "acc": 0.0, "mistakes": [], "eval_type": "in_sample",
                    "holdout": {"available": False, "reason": "model_or_samples_unavailable"}}
        classes: list[tuple[str, list[Path]]] = []
        for cls_dir in sorted(root.iterdir()):
            if not cls_dir.is_dir():
                continue
            paths = [p for p in sorted(cls_dir.glob("*.png")) if p.is_file()]
            if paths:
                classes.append((cls_dir.name, paths))
        if not classes or any(len(paths) < 3 for _, paths in classes):
            holdout_available = False
            holdout_reason = "at_least_3_real_samples_required_per_class"
            holdout_paths: set[Path] = set()
        else:
            holdout_available = True
            holdout_reason = ""
            holdout_paths = set()
            for class_index, (_, paths) in enumerate(classes):
                shuffled = list(paths)
                random.Random(ML_HOLDOUT_SEED + class_index).shuffle(shuffled)
                holdout_n = min(max(1, round(len(shuffled) * 0.20)), len(shuffled) - 1)
                holdout_paths.update(shuffled[:holdout_n])
        hold_total = hold_correct = 0
        for cls_dir in sorted(root.iterdir()):
            if not cls_dir.is_dir():
                continue
            try:
                true_q = int(cls_dir.name.lstrip("xX"))
            except ValueError:
                continue
            for img_p in sorted(cls_dir.glob("*.png")):
                crop = cv2.imread(str(img_p))
                if crop is None or crop.size == 0:
                    continue
                total += 1
                pred_q, conf = clf.predict(crop)
                if pred_q == true_q:
                    correct += 1
                    if img_p in holdout_paths:
                        hold_correct += 1
                else:
                    mistakes.append(
                        {
                            "file": img_p.name,
                            "truth": true_q,
                            "predicted": pred_q,
                            "conf": round(float(conf), 3),
                        }
                    )
                if img_p in holdout_paths:
                    hold_total += 1
        acc = (100.0 * correct / total) if total > 0 else 100.0
        holdout = {"available": holdout_available, "total": hold_total, "correct": hold_correct,
                   "acc": round(100.0 * hold_correct / hold_total, 2) if hold_total else None}
        if not holdout_available:
            holdout["reason"] = holdout_reason
        return {"total": total, "correct": correct, "acc": round(acc, 2), "mistakes": mistakes,
                "eval_type": "in_sample", "holdout": holdout}

    f_res = _audit_slug_dir(fruit_ml, samples_dir, is_trade=False)
    t_res = _audit_slug_dir(trade_ml, trade_samples_dir, is_trade=True)
    q_res = _audit_qty_dir(qty_ml, qty_samples_dir)
    total_mistakes = len(f_res["mistakes"]) + len(t_res["mistakes"]) + len(q_res["mistakes"])
    return {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "eval_type": "in_sample",
        "holdout_seed": ML_HOLDOUT_SEED,
        "fruits": f_res,
        "trade": t_res,
        "qty": q_res,
        "total_mistakes": total_mistakes,
    }


def harvest_screenshot_file(
    img_path: Path,
    detector: FruitDetector,
    samples_dir: Path,
    qty_samples_dir: Path,
    trade_samples_dir: Path,
) -> tuple[int, int, int]:
    """
    Auto-detect whether `img_path` is a TREASURE TRADE screenshot or a Treasure Inventory screenshot,
    and harvest clean labeled crops for ALL 3 ML models:
      Returns (n_treasure_fruits, n_trade_slots, n_bg_negatives).
    """
    if not img_path.exists():
        return 0, 0, 0
    frame = cv2.imread(str(img_path))
    if frame is None or frame.size == 0:
        return 0, 0, 0

    h, w = frame.shape[:2]
    res = detector.analyze_frame(frame, sync_ocr=True)
    n_inv, n_trade, n_bg = 0, 0, 0

    if res.active_tab == "trade":
        for d in res.detections:
            if d.method in {"hybrid", "ocr"} and d.confidence >= 0.85:
                x, y, bw, bh = d.bbox
                crop = frame[y : y + bh, x : x + bw]
                if save_real_training_crop(crop, d.item.slug, samples_dir=trade_samples_dir):
                    n_trade += 1
        return n_inv, n_trade, n_bg

    # Treasure / Inventory screenshot
    card_boxes = [d.bbox for d in res.detections]
    for d in res.detections:
        if d.method in {"hybrid", "ocr"} and d.confidence >= 0.85:
            x, y, bw, bh = d.bbox
            crop = frame[y : y + bh, x : x + bw]
            if save_real_training_crop(crop, d.item.slug, samples_dir=samples_dir):
                n_inv += 1
            save_real_qty_crop(crop, d.quantity, qty_samples_dir=qty_samples_dir)

    if card_boxes:
        patch_sz = max(90, int(min(h, w) * 0.16))
        step = max(60, patch_sz // 2)
        for py in range(0, h - patch_sz, step):
            for px in range(0, w - patch_sz, step):
                overlaps = False
                for (bx, by, bw, bh) in card_boxes:
                    if not (px + patch_sz <= bx or px >= bx + bw or py + patch_sz <= by or py >= by + bh):
                        overlaps = True
                        break
                if overlaps:
                    continue
                patch = frame[py : py + patch_sz, px : px + patch_sz]
                if save_real_training_crop(patch, BG_SLUG, samples_dir=samples_dir, max_per_class=50):
                    n_bg += 1
    return n_inv, n_trade, n_bg


class AutoMLTrainer:
    """
    Runs quietly in the background WHILE run.bat is live:
      1. Watches `screenshots/` for new Trade or Treasure screenshots and auto-harvests them.
      2. Watches live gameplay real-sample counts (Trade + Treasure + Quantities) and auto-retrains
         all 3 ML models at lowest CPU priority once enough new samples accumulate (or on F4!).
      3. Watches disk model timestamps so running `train_ml.bat` externally ALSO hot-reloads live
         into the running overlay with ZERO restart!
    """

    def __init__(
        self,
        base_dir: Path,
        catalog: PriceCatalog,
        detector: FruitDetector,
        is_busy_fn: Callable[[], bool] | None = None,
        on_status: Callable[[str], None] | None = None,
        auto_threshold: int = 12,
        cooldown_sec: float = 180.0,
    ) -> None:
        self.base_dir = Path(base_dir)
        self.cache_dir = self.base_dir / "cache"
        self.shots_dir = self.base_dir / "screenshots"
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.cache_dir / "harvested_shots.json"

        self.catalog = catalog
        self.detector = detector
        self.is_busy_fn = is_busy_fn or (lambda: False)
        self.on_status = on_status
        self.auto_threshold = max(4, int(auto_threshold))
        self.cooldown_sec = float(cooldown_sec)

        self._stop_event = threading.Event()
        self._manual_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_train_ts: float = 0.0
        self.is_training: bool = False
        self._harvested: set[str] = self._load_ledger()
        self.audit_report_path = self.cache_dir / "ml_audit_report.json"

    def _count_newer_disk_samples(self) -> int:
        """Count real OCR-verified crops on disk that are newer than their trained .npz model."""
        pairs = [
            (self.detector.samples_dir, self.cache_dir / "fruit_ml_model.npz"),
            (self.detector.trade_samples_dir, self.cache_dir / "trade_ml_model.npz"),
            (self.detector.qty_samples_dir, self.cache_dir / "qty_ml_model.npz"),
        ]
        newer = 0
        for sdir, mpath in pairs:
            if not sdir.exists():
                continue
            model_mtime = mpath.stat().st_mtime if mpath.exists() else 0.0
            try:
                for p in sdir.rglob("*.png"):
                    if p.stat().st_mtime > model_mtime + 1.0:
                        newer += 1
            except OSError as exc:
                _log.debug("Failed scanning training dir %s: %s", sdir, exc)
        return newer

    def _load_ledger(self) -> set[str]:
        if not self.ledger_path.exists():
            return set()
        try:
            data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            return set(str(x) for x in data.get("files", []))
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            return set()

    def _save_ledger(self) -> None:
        try:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.ledger_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"files": sorted(self._harvested)}, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            tmp.replace(self.ledger_path)
        except OSError as exc:
            _log.debug("Failed saving trainer ledger: %s", exc)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="AutoMLTrainer")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._manual_event.set()

    def trigger_retrain_now(self) -> None:
        """Triggered by F4 hotkey while run.bat is running."""
        self._manual_event.set()

    def _notify(self, msg: str) -> None:
        if self.on_status:
            try:
                self.on_status(msg)
            except Exception as exc:
                _log.debug("Trainer status callback failed: %s", exc)

    def _scan_new_screenshots(self) -> int:
        if not self.shots_dir.exists():
            return 0
        new_files: list[Path] = []
        for ext in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
            for p in sorted(self.shots_dir.glob(ext)):
                key = f"{p.name}:{int(p.stat().st_mtime)}"
                if key not in self._harvested:
                    new_files.append(p)
        if not new_files:
            return 0

        added_total = 0
        for p in new_files:
            if self._stop_event.is_set():
                break
            ni, nt, nb = harvest_screenshot_file(
                p,
                self.detector,
                self.detector.samples_dir,
                self.detector.qty_samples_dir,
                self.detector.trade_samples_dir,
            )
            added_total += ni + nt
            key = f"{p.name}:{int(p.stat().st_mtime)}"
            self._harvested.add(key)
        self._save_ledger()
        return added_total

    def _run_training(self, reason: str) -> None:
        if self.is_training:
            return
        self.is_training = True
        try:
            if len(self.catalog.all_items()) == 0:
                return
            self._notify(f"AI Self-Audit + ML Training ({reason})... keep playing!")
            before_audit = audit_ml_models(
                self.catalog,
                self.detector.ml_model,
                self.detector.trade_ml,
                self.detector.qty_ml,
                self.detector.samples_dir,
                self.detector.trade_samples_dir,
                self.detector.qty_samples_dir,
            )
            _, fm = FruitMLClassifier.train(
                catalog=self.catalog,
                model_path=self.cache_dir / "fruit_ml_model.npz",
                samples_dir=self.detector.samples_dir,
                synth_per_class=36,
                epochs=60,
                verbose=False,
            )
            if self._stop_event.is_set():
                return
            _, qm = QuantityMLClassifier.train(
                model_path=self.cache_dir / "qty_ml_model.npz",
                qty_samples_dir=self.detector.qty_samples_dir,
                synth_per_class=90,
                epochs=60,
                verbose=False,
            )
            if self._stop_event.is_set():
                return
            _, tm = TradeSlotMLClassifier.train(
                catalog=self.catalog,
                model_path=self.cache_dir / "trade_ml_model.npz",
                trade_samples_dir=self.detector.trade_samples_dir,
                synth_per_class=28,
                epochs=60,
                verbose=False,
            )
            self.detector.reload_ml_models()
            after_audit = audit_ml_models(
                self.catalog,
                self.detector.ml_model,
                self.detector.trade_ml,
                self.detector.qty_ml,
                self.detector.samples_dir,
                self.detector.trade_samples_dir,
                self.detector.qty_samples_dir,
            )
            fixed = max(0, before_audit["total_mistakes"] - after_audit["total_mistakes"])
            try:
                report = {
                    "eval_type": "in_sample",
                    "holdout_seed": ML_HOLDOUT_SEED,
                    "reason": reason,
                    "mistakes_before": before_audit["total_mistakes"],
                    "mistakes_after": after_audit["total_mistakes"],
                    "mistakes_fixed": fixed,
                    "before": before_audit,
                    "after": after_audit,
                    "metrics": {"fruits": fm, "trade": tm, "qty": qm},
                }
                tmp = self.audit_report_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self.audit_report_path)
            except OSError as exc:
                _log.debug("Failed writing trainer audit report: %s", exc)
            with self.detector._lock:
                self.detector.new_samples_count = 0
            self._last_train_ts = time.monotonic()
            fix_txt = f"Fixed {fixed} mistakes! " if fixed > 0 else ""
            self._notify(
                f"AI UPDATED! {fix_txt}Trade {before_audit['trade']['acc']:.0f}%→{after_audit['trade']['acc']:.0f}% • "
                f"Fruits {after_audit['fruits']['acc']:.0f}% • Qty {after_audit['qty']['acc']:.0f}%"
            )
        except Exception as e:
            self._notify(f"ML background train skipped: {e}")
        finally:
            self.is_training = False

    def _loop(self) -> None:
        _set_lowest_thread_priority()
        cv2.setNumThreads(1)
        # Initial delay so startup & Roblox launch stay instant and cool
        self._manual_event.wait(timeout=15.0)

        while not self._stop_event.is_set():
            manual = self._manual_event.is_set()
            if manual:
                self._manual_event.clear()

            # 1) Hot-reload if user ran train_ml.bat in a separate window while run.bat is open!
            if self.detector.check_hot_reload():
                self._notify("ML Models HOT-RELOADED from disk (no restart needed!)")

            # 2) Auto-harvest any new Trade or Treasure screenshots dropped in screenshots/
            new_from_shots = self._scan_new_screenshots()

            # 3) Decide whether to run live background retraining
            now = time.monotonic()
            live_new = self.detector.new_samples_count
            cooldown_ready = self._last_train_ts == 0.0 or (now - self._last_train_ts) >= self.cooldown_sec
            disk_newer = self._count_newer_disk_samples() if cooldown_ready else 0
            missing_any = not (
                self.detector.ml_model.is_loaded
                and self.detector.qty_ml.is_loaded
                and self.detector.trade_ml.is_loaded
            )

            should_train = False
            reason = ""
            if manual:
                should_train = True
                reason = "F4 manual"
            elif missing_any:
                should_train = True
                reason = "initial setup"
            elif new_from_shots > 0:
                should_train = True
                reason = f"+{new_from_shots} screenshot crops"
            elif disk_newer >= 25 and cooldown_ready and not self.is_busy_fn():
                should_train = True
                reason = f"+{disk_newer} untrained real crops"
            elif live_new >= self.auto_threshold and cooldown_ready and not self.is_busy_fn():
                should_train = True
                reason = f"+{live_new} live gameplay crops"

            if should_train:
                self._run_training(reason)

            self._manual_event.wait(timeout=3.0)
