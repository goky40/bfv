from __future__ import annotations

import queue
import re
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from rapidfuzz import fuzz, process

from ..ml_model import (
    FruitMLClassifier,
    QuantityMLClassifier,
    TradeSlotMLClassifier,
    save_real_qty_crop,
    save_real_training_crop,
)
from ..models import DetectedFruit, FrameAnalysis, FruitItem, normalize_name
from ..scraper import PriceCatalog
from .features import (
    _CacheEntry,
    _IconTemplate,
    _card_features,
    _has_qty_strokes,
    _iou,
    _make_template,
)
from .toasts import ToastsMixin
from .trade_window import TradeWindowMixin

class FruitDetector(TradeWindowMixin, ToastsMixin):
    """Real-time hybrid fruit card detector (Visual Icon Matching + Async OCR Refinement)."""

    def __init__(
        self,
        catalog: PriceCatalog,
        enable_ocr: bool = True,
        memory_path: Path | str | None = None,
    ) -> None:
        self.catalog = catalog
        self.enable_ocr = enable_ocr
        self.memory_path = (
            Path(memory_path)
            if memory_path is not None
            else (Path(catalog.cache_dir) / "card_memory.npz")
        )
        self.samples_dir = Path(catalog.cache_dir) / "training_samples"
        self.qty_samples_dir = Path(catalog.cache_dir) / "qty_samples"
        self.trade_samples_dir = Path(catalog.cache_dir) / "trade_samples"
        self.ml_model = FruitMLClassifier(Path(catalog.cache_dir) / "fruit_ml_model.npz")
        self.qty_ml = QuantityMLClassifier(Path(catalog.cache_dir) / "qty_ml_model.npz")
        self.trade_ml = TradeSlotMLClassifier(Path(catalog.cache_dir) / "trade_ml_model.npz")
        self._model_mtimes: dict[str, float] = self._snapshot_model_mtimes()
        self.new_samples_count: int = 0
        self._last_toast_ocr_ts: float = 0.0
        self._last_toast_result: tuple[str, int | None] = ("", None)
        self._toast_ocr_busy: bool = False
        self.last_red_toast_visible: bool = False
        self.last_receiver_full_toast: bool = False
        self._ready_strip_cache: dict[str, tuple[np.ndarray, bool]] = {}
        self._beli_strip_cache: tuple[np.ndarray, int | None] | None = None
        self._outcome_ocr_busy: bool = False
        self._last_outcome_ocr_ts: float = 0.0
        self._last_outcome_result: tuple[str, float] = ("", 0.0)

        self._lock = threading.RLock()
        self._templates: list[_IconTemplate] = []
        self._template_by_slug: dict[str, _IconTemplate] = {}
        self._hist_matrix: np.ndarray | None = None
        self._alias_choices: list[str] = []
        self._alias_map: dict[str, FruitItem] = {}
        self._alias_candidates: dict[str, list[FruitItem]] = {}
        self.cache_version: int = 0
        self.last_raw_box_count: int = 0

        # Brightness-, scroll-, and jitter-tolerant learned card memory (persisted to disk!)
        self._cache_entries: list[_CacheEntry] = []
        self._cache_card_mat: np.ndarray | None = None
        self._cache_qty_mat: np.ndarray | None = None
        self._cache_has_qty: np.ndarray | None = None
        self._max_cache = 320
        self._memory_dirty = False
        self._last_memory_save = 0.0

        # Lazy-loaded RapidOCR engine (runs in background worker or sync test)
        self._ocr = None
        self._ocr_lock = threading.Lock()
        self._prev_picker_thumb: np.ndarray | None = None
        self._last_detected_trade_box: tuple[int, int, int, int] | None = None
        self._ocr_queue: queue.Queue[tuple[np.ndarray, np.ndarray, bool, np.ndarray, bool]] = queue.Queue(maxsize=96)
        self._pending_feats: list[tuple[np.ndarray, np.ndarray, bool]] = []
        self._treasure_ocr_buffer: list[DetectedFruit] = []
        self._in_treasure_mode: bool = False
        self._stop_event = threading.Event()
        self._ocr_thread: threading.Thread | None = None

        self.rebuild_index()
        self.load_card_memory()

    def _get_ocr(self):
        if not self.enable_ocr:
            return None
        with self._ocr_lock:
            if self._ocr is None:
                from rapidocr_onnxruntime import RapidOCR

                # Pin ONNX Runtime to 1 thread so background OCR NEVER steals CPU cores from Roblox!
                self._ocr = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
            return self._ocr

    def start_ocr_worker(self) -> None:
        if not self.enable_ocr:
            return
        if self._ocr_thread and self._ocr_thread.is_alive():
            return
        self._stop_event.clear()
        self._ocr_thread = threading.Thread(target=self._ocr_loop, daemon=True, name="OCRWorker")
        self._ocr_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self.save_card_memory(force=True)
        try:
            empty = np.empty((0,), dtype=np.float32)
            self._ocr_queue.put_nowait((empty, empty, False, np.empty((0, 0), dtype=np.uint8), False))
        except queue.Full:
            pass

    def clear_cache(self, delete_disk: bool = False) -> None:
        with self._lock:
            self._cache_entries.clear()
            self._cache_card_mat = None
            self._cache_qty_mat = None
            self._cache_has_qty = None
            self._pending_feats.clear()
            self._memory_dirty = False
        if delete_disk and self.memory_path.exists():
            try:
                self.memory_path.unlink()
            except Exception:
                pass

    def load_card_memory(self) -> int:
        """Load previously learned card fingerprints from disk so cards are recognized instantly."""
        if not self.memory_path.exists():
            return 0
        try:
            data = np.load(self.memory_path, allow_pickle=False)
            c_mat = data["card_feats"].astype(np.float32)
            q_mat = data["qty_feats"].astype(np.float32)
            has_q = data["has_qty"].astype(bool)
            slugs = data["slugs"]
            qtys = data["qtys"]
            confs = data["confs"]
            methods = data["methods"]
            if c_mat.ndim != 2 or c_mat.shape[1] != 256 or q_mat.ndim != 2 or q_mat.shape[1] != 64:
                return 0
            now = time.monotonic()
            loaded: list[_CacheEntry] = []
            for i in range(len(slugs)):
                m_str = str(methods[i])
                c_val = float(confs[i])
                # Reject any legacy low-confidence visual-only hallucinations
                if m_str not in {"hybrid", "ocr"} and not (m_str == "visual" and c_val >= 0.88):
                    continue
                item = self.catalog.get_by_slug(str(slugs[i]))
                if item is None:
                    continue
                loaded.append(
                    _CacheEntry(
                        card_feat=c_mat[i],
                        qty_feat=q_mat[i],
                        has_qty=bool(has_q[i]),
                        item=item,
                        quantity=max(1, int(qtys[i])),
                        confidence=c_val,
                        method=m_str,
                        last_used=now,
                    )
                )
            with self._lock:
                self._cache_entries = loaded[-self._max_cache :]
                self._rebuild_cache_matrices_locked()
            return len(self._cache_entries)
        except Exception:
            return 0

    def save_card_memory(self, force: bool = False) -> None:
        """Persist verified card fingerprints to disk so future runs/scrolls hit cache in <1ms."""
        now = time.monotonic()
        with self._lock:
            if not self._memory_dirty:
                return
            if not force and (now - self._last_memory_save) < 3.0:
                return
            entries = [
                e
                for e in self._cache_entries
                if e.method in {"hybrid", "ocr"} or (e.method == "visual" and e.confidence >= 0.88)
            ]
            if not entries:
                self._memory_dirty = False
                return
            c_mat = np.vstack([e.card_feat for e in entries]).astype(np.float32)
            q_mat = np.vstack([e.qty_feat for e in entries]).astype(np.float32)
            has_q = np.array([e.has_qty for e in entries], dtype=np.bool_)
            slugs = np.array([e.item.slug for e in entries], dtype="<U64")
            qtys = np.array([e.quantity for e in entries], dtype=np.int32)
            confs = np.array([e.confidence for e in entries], dtype=np.float32)
            methods = np.array([e.method for e in entries], dtype="<U16")
            self._memory_dirty = False
            self._last_memory_save = now
        try:
            self.memory_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.memory_path.with_name(self.memory_path.stem + "_tmp.npz")
            np.savez_compressed(
                tmp,
                card_feats=c_mat,
                qty_feats=q_mat,
                has_qty=has_q,
                slugs=slugs,
                qtys=qtys,
                confs=confs,
                methods=methods,
            )
            tmp.replace(self.memory_path)
        except Exception:
            pass

    def _snapshot_model_mtimes(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for name, m in (("fruit", self.ml_model), ("qty", self.qty_ml), ("trade", self.trade_ml)):
            try:
                out[name] = m.model_path.stat().st_mtime if m.model_path.exists() else 0.0
            except Exception:
                out[name] = 0.0
        return out

    def reload_ml_models(self) -> dict[str, bool]:
        """Atomically hot-reload all 3 ML models from disk while run.bat is live (zero restart!)."""
        new_fruit = FruitMLClassifier(self.ml_model.model_path)
        new_qty = QuantityMLClassifier(self.qty_ml.model_path)
        new_trade = TradeSlotMLClassifier(self.trade_ml.model_path)
        with self._lock:
            if new_fruit.is_loaded:
                self.ml_model = new_fruit
            if new_qty.is_loaded:
                self.qty_ml = new_qty
            if new_trade.is_loaded:
                self.trade_ml = new_trade
            self._model_mtimes = self._snapshot_model_mtimes()
        return {
            "fruit": self.ml_model.is_loaded,
            "qty": self.qty_ml.is_loaded,
            "trade": self.trade_ml.is_loaded,
        }

    def check_hot_reload(self) -> bool:
        """Check if train_ml.bat or AutoMLTrainer saved newer model weights; reload live if changed."""
        cur = self._snapshot_model_mtimes()
        if cur != self._model_mtimes:
            self.reload_ml_models()
            return True
        return False

    def rebuild_index(self) -> int:
        items = self.catalog.all_items()
        templates: list[_IconTemplate] = []
        for it in items:
            tpl = _make_template(it)
            if tpl is not None:
                templates.append(tpl)

        amap = self.catalog.alias_map()
        candidates: dict[str, list[FruitItem]] = {}
        for it in items:
            for alias in (it.aliases or [normalize_name(it.name), normalize_name(it.slug)]):
                key = normalize_name(alias)
                if key:
                    candidates.setdefault(key, []).append(it)
        hist_mat = (
            np.vstack([t.hsv_vec for t in templates]).astype(np.float32)
            if templates
            else None
        )
        with self._lock:
            self._templates = templates
            self._template_by_slug = {t.item.slug: t for t in templates}
            self._hist_matrix = hist_mat
            self._alias_map = amap
            self._alias_candidates = candidates
            self._alias_choices = sorted(candidates)
            # Refresh live FruitItem references inside existing memory without forgetting learned cards!
            refreshed: list[_CacheEntry] = []
            for e in self._cache_entries:
                fresh = self.catalog.get_by_slug(e.item.slug)
                if fresh is not None:
                    e.item = fresh
                    refreshed.append(e)
            self._cache_entries = refreshed
            self._rebuild_cache_matrices_locked()
            self._pending_feats.clear()
        return len(templates)

    # ------------------------------------------------------------------
    # Step 1: Fast Card Box Detection (OpenCV + Valley Gutter Splitting)
    # ------------------------------------------------------------------
    @staticmethod
    def _find_best_gutter(
        sub_v: np.ndarray,
        axis: int,
        min_side: int,
    ) -> tuple[int, float] | None:
        """
        Find the strongest edge-to-edge inter-card gutter along `axis` (0 = vertical x, 1 = horizontal y).
        Uses the 75th percentile along each line: bright card top/bottom borders keep p75 > 150
        inside any single card (preventing false splits on dark fruit icons), whereas a true
        gutter between two cards stays dark edge-to-edge (p75 < 115) with bright borders on both sides.
        """
        length = sub_v.shape[1] if axis == 0 else sub_v.shape[0]
        # Allow trimming thin partially-scrolled edge rows/cols (>= 14px) while keeping full cards intact
        margin = max(14, min(int(min_side * 0.68), int(length * 0.14)))
        if length <= margin * 2:
            return None

        # Subsample the orthogonal axis by 2x for ~4x faster percentile calculation
        sampled = sub_v[::2, :] if axis == 0 else sub_v[:, ::2]
        if sampled.size == 0:
            sampled = sub_v

        p75 = np.percentile(sampled, 75, axis=axis).astype(np.float32)
        mean_v = sampled.mean(axis=axis).astype(np.float32)

        # Vectorized local neighbor comparison (3..8px away on both sides)
        cs = np.concatenate([[0.0], np.cumsum(p75)])
        idx = np.arange(margin, length - margin)
        l0 = np.maximum(0, idx - 8)
        l1 = np.maximum(1, idx - 2)
        r0 = np.minimum(length - 1, idx + 3)
        r1 = np.minimum(length, idx + 9)
        left_p = (cs[l1] - cs[l0]) / np.maximum(1, l1 - l0)
        right_p = (cs[r1] - cs[r0]) / np.maximum(1, r1 - r0)

        cur_p = p75[idx]
        cur_m = mean_v[idx]
        min_drop = np.minimum(left_p - cur_p, right_p - cur_p)

        # True gutter: dark edge-to-edge (cur_p < 115 & cur_m < 98) AND either very dark
        # or a crisp dark valley between two bright card borders (min_drop >= 22)
        valid = (cur_p < 115.0) & (cur_m < 98.0) & ((cur_p < 78.0) | (min_drop >= 22.0))
        if not np.any(valid):
            return None

        scores = np.where(valid, (130.0 - cur_p) + 0.8 * np.maximum(0.0, min_drop), -1.0)
        best_rel = int(np.argmax(scores))
        return int(idx[best_rel]), float(scores[best_rel])

    @staticmethod
    def _split_fused_block(
        v_ch: np.ndarray,
        s_ch: np.ndarray,
        box: tuple[int, int, int, int],
        min_side: int,
        max_single_side: int,
        depth: int = 0,
    ) -> list[tuple[int, int, int, int]]:
        """Recursively split a fused multi-card block along edge-to-edge inter-card valleys."""
        x, y, w, h = box
        if depth >= 6:
            return [box]

        sub_v = v_ch[y : y + h, x : x + w]
        if sub_v.size == 0:
            return [box]

        # Check horizontal/vertical gutters whenever a dimension could contain >= 2 cards
        # OR a full card + partially scrolled neighboring row/column (1.18 * min_side)
        x_hit = (
            FruitDetector._find_best_gutter(sub_v, axis=0, min_side=min_side)
            if w >= min_side * 1.18
            else None
        )
        y_hit = (
            FruitDetector._find_best_gutter(sub_v, axis=1, min_side=min_side)
            if h >= min_side * 1.18
            else None
        )

        if x_hit is None and y_hit is None:
            return [box]

        do_vertical = False
        if x_hit is not None and y_hit is not None:
            if w > h * 1.25:
                do_vertical = True
            elif h > w * 1.25:
                do_vertical = False
            else:
                do_vertical = x_hit[1] >= y_hit[1]
        elif x_hit is not None:
            do_vertical = True

        parts: list[tuple[int, int, int, int]] = []
        if do_vertical and x_hit is not None:
            cut = x_hit[0]
            for b in ((x, y, cut, h), (x + cut, y, w - cut, h)):
                if b[2] >= min_side * 0.78:
                    parts.extend(
                        FruitDetector._split_fused_block(v_ch, s_ch, b, min_side, max_single_side, depth + 1)
                    )
        elif y_hit is not None:
            cut = y_hit[0]
            for b in ((x, y, w, cut), (x, y + cut, w, h - cut)):
                if b[3] >= min_side * 0.78:
                    parts.extend(
                        FruitDetector._split_fused_block(v_ch, s_ch, b, min_side, max_single_side, depth + 1)
                    )

        return parts if parts else [box]

    @staticmethod
    def _tighten_card_box(
        mask: np.ndarray, box: tuple[int, int, int, int]
    ) -> tuple[int, int, int, int]:
        """Trim dark gutter margins from a split box so bbox hugs the card cleanly."""
        x, y, w, h = box
        sub = mask[y : y + h, x : x + w]
        if sub.size == 0:
            return box
        col_cov = (sub > 0).mean(axis=0)
        row_cov = (sub > 0).mean(axis=1)
        xs = np.where(col_cov >= 0.25)[0]
        ys = np.where(row_cov >= 0.25)[0]
        if len(xs) < 10 or len(ys) < 10:
            return box
        nx = x + int(xs[0])
        ny = y + int(ys[0])
        nw = int(xs[-1] - xs[0]) + 1
        nh = int(ys[-1] - ys[0]) + 1
        return (nx, ny, nw, nh)

    def find_card_boxes(self, frame_bgr: np.ndarray) -> list[tuple[int, int, int, int]]:
        """Detect square Blox Fruits inventory / trade cards in the frame."""
        fh, fw = frame_bgr.shape[:2]
        if fh < 60 or fw < 60:
            return []

        # Single crisp detection scale (1280px max dim preserves 2px gutters cleanly!)
        max_dim = 1280
        scale = 1.0
        if max(fh, fw) > max_dim:
            scale = max_dim / float(max(fh, fw))
            small = cv2.resize(
                frame_bgr,
                (int(round(fw * scale)), int(round(fh * scale))),
                interpolation=cv2.INTER_AREA,
            )
        else:
            small = frame_bgr

        sh, sw = small.shape[:2]
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        _, s_ch, v_ch = cv2.split(hsv)

        # Include colored cards (Mythical/Legendary/Rare/Uncommon) AND gray Common cards (V >= 92)
        mask = (((s_ch >= 52) & (v_ch >= 66)) | (v_ch >= 92)).astype(np.uint8) * 255
        k_erode = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
        mask_sep = cv2.erode(mask, k_erode, iterations=1)

        contours, _ = cv2.findContours(mask_sep, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        min_side = max(36, int(min(sh, sw) * 0.055))
        max_single_side = int(min(sh, sw) * 0.55)

        split_boxes: list[tuple[int, int, int, int]] = []
        for cnt in contours:
            x, y, w, h = cv2.boundingRect(cnt)
            if w < min_side or h < min_side:
                continue
            # Undo 3x3 erosion margin (1-2px)
            x0 = max(0, x - 2)
            y0 = max(0, y - 2)
            w0 = min(sw - x0, w + 4)
            h0 = min(sh - y0, h + 4)

            aspect = w0 / float(max(1, h0))
            if (
                w0 > max_single_side
                or h0 > max_single_side
                or aspect > 1.22
                or aspect < 0.82
                or (w0 >= min_side * 1.65 and h0 >= min_side * 1.65)
            ):
                pieces = self._split_fused_block(v_ch, s_ch, (x0, y0, w0, h0), min_side, max_single_side)
                for p in pieces:
                    split_boxes.append(self._tighten_card_box(mask, p))
            else:
                split_boxes.append((x0, y0, w0, h0))

        raw_boxes: list[tuple[int, int, int, int]] = []
        for (x, y, w, h) in split_boxes:
            if w < min_side or h < min_side or w > max_single_side or h > max_single_side:
                continue
            aspect = w / float(h)
            if not (0.76 <= aspect <= 1.32):
                continue
            fill = float((mask[y : y + h, x : x + w] > 0).mean())
            if fill < 0.28:
                continue
            ox = max(0, int(round(x / scale)))
            oy = max(0, int(round(y / scale)))
            ow = min(fw - ox, int(round(w / scale)))
            oh = min(fh - oy, int(round(h / scale)))
            if ow >= 28 and oh >= 28:
                raw_boxes.append((ox, oy, ow, oh))

        if not raw_boxes:
            return []

        # Remove nested inner-icon contours strictly inside a parent card box
        raw_boxes.sort(key=lambda b: b[2] * b[3], reverse=True)
        outer_boxes: list[tuple[int, int, int, int]] = []
        for b in raw_boxes:
            bx, by, bw, bh = b
            cx, cy = bx + bw / 2.0, by + bh / 2.0
            inside_larger = False
            for k in outer_boxes:
                kx, ky, kw, kh = k
                if (kx <= cx <= kx + kw and ky <= cy <= ky + kh) and (bw * bh < kw * kh * 0.80):
                    inside_larger = True
                    break
                if _iou(b, k) >= 0.40:
                    inside_larger = True
                    break
            if not inside_larger:
                outer_boxes.append(b)

        # Size consistency filter when >= 3 cards are present (drops tiny stray UI buttons)
        if len(outer_boxes) >= 3:
            med_w = float(np.median([b[2] for b in outer_boxes]))
            med_h = float(np.median([b[3] for b in outer_boxes]))
            consistent = [
                b
                for b in outer_boxes
                if (0.70 * med_w <= b[2] <= 1.34 * med_w)
                and (0.70 * med_h <= b[3] <= 1.34 * med_h)
            ]
            if consistent:
                outer_boxes = consistent

        # 2D Grid Completion (horizontal rows + vertical columns):
        # If >= 3 cards form a 2D grid and an interior/row slot was missed (e.g. very dark fruit),
        # recover that exact (col_x, row_y, med_w, med_h) slot if it contains real card visuals!
        if len(outer_boxes) >= 3:
            med_w_i = int(round(float(np.median([b[2] for b in outer_boxes]))))
            med_h_i = int(round(float(np.median([b[3] for b in outer_boxes]))))

            def _cluster_1d(vals: list[int], tol: float) -> list[int]:
                clusters: list[list[int]] = []
                for v in sorted(vals):
                    if not clusters or abs(v - float(np.mean(clusters[-1]))) > tol:
                        clusters.append([v])
                    else:
                        clusters[-1].append(v)
                return [int(round(float(np.mean(c)))) for c in clusters]

            col_xs = _cluster_1d([b[0] for b in outer_boxes], med_w_i * 0.35)
            row_ys = _cluster_1d([b[1] for b in outer_boxes], med_h_i * 0.35)
            if len(col_xs) >= 2 and len(row_ys) >= 2:
                recovered: list[tuple[int, int, int, int]] = []
                for gy in row_ys:
                    for gx in col_xs:
                        if gx < 0 or gy < 0 or gx + med_w_i > fw or gy + med_h_i > fh:
                            continue
                        cand = (gx, gy, med_w_i, med_h_i)
                        if any(_iou(cand, eb) >= 0.25 for eb in outer_boxes):
                            continue
                        patch = frame_bgr[gy : gy + med_h_i, gx : gx + med_w_i]
                        if patch.size == 0:
                            continue
                        p_gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
                        # Real card has icon/text contrast (std >= 20) and isn't blank dark panel
                        if float(p_gray.mean()) >= 46.0 and float(p_gray.std()) >= 20.0:
                            recovered.append(cand)
                if recovered:
                    outer_boxes.extend(recovered)

        # Sort in reading order (top-to-bottom rows, left-to-right)
        if outer_boxes:
            row_tol = max(20, int(np.median([b[3] for b in outer_boxes]) * 0.45))
            outer_boxes.sort(key=lambda b: (b[1] // row_tol, b[0]))

        return outer_boxes

    # ------------------------------------------------------------------
    # Step 2: Fast Visual Matching (ML Classifier + OOD Masked 32x32 TM Gate)
    # ------------------------------------------------------------------
    def match_visual(self, card_bgr: np.ndarray, in_treasure: bool = False) -> tuple[FruitItem | None, float]:
        with self._lock:
            templates = self._templates
            tpl_by_slug = self._template_by_slug
            hist_mat = self._hist_matrix

        h, w = card_bgr.shape[:2]
        roi = card_bgr[int(h * 0.08) : int(h * 0.90), int(w * 0.08) : int(w * 0.92)]
        if roi.size == 0:
            return None, 0.0
        roi_40 = cv2.resize(roi, (40, 40), interpolation=cv2.INTER_AREA)

        ml_item: FruitItem | None = None
        ml_prob = 0.0
        ml_tm = 0.0
        if self.ml_model.is_loaded:
            ml_item, ml_prob = self.ml_model.predict_item(card_bgr, self.catalog)
            if ml_item is not None:
                # Out-of-Distribution (OOD) silhouette verification (~0.04ms!):
                # Inside the verified Treasure grid, animated/blocky icons like Creation & Blizzard
                # can differ in angle from the static 2D website PNG (ml_tm ~0.18-0.27) while
                # FruitMLClassifier is 99.9% certain from real gameplay crops!
                tpl = tpl_by_slug.get(ml_item.slug)
                if tpl is not None:
                    res = cv2.matchTemplate(roi_40, tpl.bgr_32, cv2.TM_CCOEFF_NORMED, mask=tpl.mask_32)
                    res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
                    ml_tm = float(res.max())
                else:
                    ml_tm = 0.0

                if ml_prob >= 0.72 and ml_tm >= 0.34:
                    return ml_item, ml_prob
                if in_treasure and ml_prob >= 0.88 and ml_tm >= 0.14:
                    return ml_item, ml_prob
                if ml_prob >= 0.96 and ml_tm >= 0.18:
                    return ml_item, ml_prob
                # Reject Softmax hallucination on non-fruit 3D patches
                min_tm = 0.14 if in_treasure else 0.28
                if ml_tm < min_tm:
                    ml_item = None
                    ml_prob = 0.0

        if not templates or hist_mat is None:
            return ml_item, ml_prob

        roi_hsv = cv2.cvtColor(roi_40, cv2.COLOR_BGR2HSV)

        # Estimate the card's rarity background color from the outer 3px ring of roi_40
        # so the red/purple/blue card background doesn't drown out the fruit's HSV histogram!
        ring = np.concatenate(
            [
                roi_hsv[:3, :, :].reshape(-1, 3),
                roi_hsv[-3:, :, :].reshape(-1, 3),
                roi_hsv[:, :3, :].reshape(-1, 3),
                roi_hsv[:, -3:, :].reshape(-1, 3),
            ],
            axis=0,
        )
        bg_h = float(np.median(ring[:, 0]))
        bg_s = float(np.median(ring[:, 1]))
        dh = np.abs(roi_hsv[:, :, 0].astype(np.float32) - bg_h)
        dh = np.minimum(dh, 180.0 - dh)
        ds = np.abs(roi_hsv[:, :, 1].astype(np.float32) - bg_s)
        fg_mask = ((dh > 14.0) | (ds > 45.0)).astype(np.uint8) * 255
        if int((fg_mask > 0).sum()) < 160:
            fg_mask = None

        roi_hist = (
            cv2.calcHist([roi_hsv], [0, 1], fg_mask, [24, 16], [0, 180, 0, 256])
            .flatten()
            .astype(np.float32)
        )
        norm = float(np.linalg.norm(roi_hist))
        if norm > 1e-6:
            roi_hist /= norm

        sims = hist_mat @ roi_hist
        # Wider top_k (42) still runs in <0.7ms and guarantees dark/purple fruits on red cards are tested!
        top_k = min(42, len(templates))
        if top_k < len(templates):
            cand_indices = np.argpartition(sims, -top_k)[-top_k:]
        else:
            cand_indices = np.arange(len(templates))

        best_item: FruitItem | None = None
        best_score = -1.0

        for idx in cand_indices:
            tpl = templates[int(idx)]
            res = cv2.matchTemplate(roi_40, tpl.bgr_32, cv2.TM_CCOEFF_NORMED, mask=tpl.mask_32)
            res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
            tm_score = float(res.max())
            hist_score = float(sims[int(idx)])
            score = 0.82 * tm_score + 0.18 * max(0.0, hist_score)
            if score > best_score:
                best_score = score
                best_item = tpl.item

        tm_score_clamped = max(0.0, min(1.0, best_score))
        if ml_item is not None and best_item is not None:
            if ml_item.slug == best_item.slug and ml_tm >= 0.30:
                return ml_item, min(1.0, max(ml_prob, tm_score_clamped) + 0.14)
            if ml_prob >= 0.52 and ml_tm >= 0.34 and ml_prob >= tm_score_clamped:
                return ml_item, ml_prob
        elif ml_item is not None and ml_prob >= 0.55 and ml_tm >= 0.34:
            return ml_item, ml_prob
        return best_item, tm_score_clamped

    # ------------------------------------------------------------------
    # Step 3: Targeted OCR for Fruit Name & Quantity (Full-Res Crops!)
    # ------------------------------------------------------------------
    def _match_text_to_item(self, text: str) -> tuple[FruitItem | None, float]:
        norm = normalize_name(text)
        if not norm or len(norm) < 2:
            return None, 0.0

        cleaned = re.sub(r"\b(blox|fruit|fruits|permanent|perm|physical)\b", " ", norm)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned:
            return None, 0.0

        with self._lock:
            choices = self._alias_choices
            alias_candidates = self._alias_candidates

        exact = alias_candidates.get(cleaned, [])
        exact_by_slug = {item.slug: item for item in exact}
        if len(exact_by_slug) == 1:
            return next(iter(exact_by_slug.values())), 1.0
        if len(exact_by_slug) > 1:
            return None, 0.0

        if not choices:
            return None, 0.0

        def strict_scorer(s1: str, s2: str, **kwargs) -> float:
            r1 = fuzz.ratio(s1, s2)
            r2 = fuzz.token_sort_ratio(s1, s2)
            return 0.65 * r1 + 0.35 * r2

        prefix_matches: dict[str, FruitItem] = {}
        for alias, items in alias_candidates.items():
            if alias.startswith(cleaned) or (len(cleaned) >= 4 and cleaned.startswith(alias)):
                for item in items:
                    prefix_matches[item.slug] = item
        if len(prefix_matches) == 1:
            return next(iter(prefix_matches.values())), 0.96
        if len(prefix_matches) > 1:
            return None, 0.0

        ranked = process.extract(cleaned, choices, scorer=strict_scorer, limit=12)
        by_slug: dict[str, tuple[FruitItem, float]] = {}
        for alias, score, _ in ranked:
            for item in alias_candidates.get(alias, []):
                prev = by_slug.get(item.slug)
                if prev is None or score > prev[1]:
                    by_slug[item.slug] = (item, float(score))
        sorted_hits = sorted(by_slug.values(), key=lambda pair: (-pair[1], pair[0].slug))
        if sorted_hits and sorted_hits[0][1] >= 74.0:
            runner_up = sorted_hits[1][1] if len(sorted_hits) > 1 else 0.0
            if sorted_hits[0][1] - runner_up >= 8.0:
                return sorted_hits[0][0], sorted_hits[0][1] / 100.0
        return None, 0.0

    def _has_quantity_pixels(self, card_bgr: np.ndarray) -> bool:
        """Check whether bottom-left quantity corner contains crisp white digit strokes."""
        return _has_qty_strokes(card_bgr)

    def _read_quantity_corner_ocr(self, ocr, card_bgr: np.ndarray) -> int | None:
        """Dedicated magnified OCR pass on JUST the bottom-left digit corner when strip OCR missed it."""
        h, w = card_bgr.shape[:2]
        corner = card_bgr[int(h * 0.68) : int(h * 0.98), int(w * 0.01) : int(w * 0.30)]
        if corner.size == 0:
            return None
        ch, cw = corner.shape[:2]
        target = 110.0
        up = max(1.5, target / float(max(1, min(ch, cw))))
        mag = cv2.resize(
            corner,
            (int(round(cw * up)), int(round(ch * up))),
            interpolation=cv2.INTER_CUBIC,
        )
        # Pad with dark border so RapidOCR's text detector cleanly isolates single digits!
        padded = cv2.copyMakeBorder(mag, 16, 16, 16, 16, cv2.BORDER_CONSTANT, value=(15, 15, 15))
        res, _ = ocr(padded)
        if not res:
            return None

        best_val: int | None = None
        best_conf = 0.0
        for _, txt, conf in res:
            t = str(txt).strip()
            digits = re.sub(r"[^0-9]", "", t)
            if not digits or len(digits) > 3 or len(t) > 4:
                continue
            c = float(conf)
            val = int(digits)
            if 1 <= val <= 999 and c >= 0.62 and (val <= 30 or c >= 0.88) and c > best_conf:
                best_conf = c
                best_val = val
        return best_val

    def read_card_ocr(self, card_bgr: np.ndarray) -> tuple[FruitItem | None, float, int, str]:
        """Run targeted OCR on the bottom region of a single card to read name + quantity."""
        ocr = self._get_ocr()
        if ocr is None:
            return None, 0.0, 1, ""

        h, w = card_bgr.shape[:2]
        # Bottom 46% contains both the quantity (left) and name / multi-line skin name (right)
        y_start = int(h * 0.54)
        strip = card_bgr[y_start : int(h * 0.99), int(w * 0.01) : int(w * 0.99)]
        if strip.size == 0:
            return None, 0.0, 1, ""

        # Upscale small crops so italic outlined text & digits read super cleanly
        sh, sw = strip.shape[:2]
        if sw < 260:
            up = 260.0 / float(sw)
            strip = cv2.resize(strip, (int(round(sw * up)), int(round(sh * up))), interpolation=cv2.INTER_CUBIC)
            sh, sw = strip.shape[:2]

        has_qty_px = self._has_quantity_pixels(card_bgr)
        result, _ = ocr(strip)
        if not result:
            qty_fallback = self._read_quantity_corner_ocr(ocr, card_bgr) if has_qty_px else None
            return None, 0.0, qty_fallback or 1, ""

        qty = 1
        qty_found = False
        name_parts: list[tuple[float, float, str]] = []
        raw_texts: list[str] = []

        for box, txt, conf in result:
            txt_clean = str(txt).strip()
            if not txt_clean:
                continue
            raw_texts.append(txt_clean)
            xs = [pt[0] for pt in box]
            ys = [pt[1] for pt in box]
            cx = (min(xs) + max(xs)) / 2.0 / float(sw)
            cy = (min(ys) + max(ys)) / 2.0 / float(sh)

            # Bottom-left pure integer -> quantity!
            digits_only = re.sub(r"[^0-9]", "", txt_clean)
            if (
                cx < 0.30
                and cy > 0.30
                and digits_only
                and len(digits_only) <= 3
                and len(txt_clean) <= 4
                and float(conf) >= 0.65
                and has_qty_px
            ):
                val = int(digits_only)
                if 1 <= val <= 999 and (val <= 30 or float(conf) >= 0.90):
                    qty = val
                    qty_found = True
                    continue

            # Ignore top-left "Blox Fruit" if it bled into the crop
            if "blox" in txt_clean.lower():
                continue

            name_parts.append((cy, cx, txt_clean))

        # Sort multi-line names like "Hellfire" (top) + "(Gas)" (bottom) in reading order
        name_parts.sort(key=lambda t: (round(t[0], 1), t[1]))
        combined_name = " ".join(p[2] for p in name_parts).strip()

        # Check if full combined_name already matches a Gamepass (e.g. "2x Mastery", "1 Fruit Storage")
        direct_item, direct_score = self._match_text_to_item(combined_name)
        if direct_item is not None and direct_score >= 0.90:
            item, score = direct_item, direct_score
        else:
            # Check if quantity slipped into combined name (e.g. "2 Spirit" or "2Spirit")
            m_lead = re.match(r"^(\d{1,2})\s*([A-Za-z(].+)$", combined_name)
            if m_lead and not qty_found and has_qty_px and not m_lead.group(2).lower().startswith("x "):
                cand_q = int(m_lead.group(1))
                rest_item, rest_score = self._match_text_to_item(m_lead.group(2))
                if rest_item is not None and rest_score >= max(0.74, direct_score):
                    if 1 <= cand_q <= 30:
                        qty = cand_q
                        qty_found = True
                    item, score = rest_item, rest_score
                else:
                    item, score = direct_item, direct_score
            else:
                item, score = direct_item, direct_score

        # Dedicated magnified fallback for bottom-left quantity digit if strip OCR missed it!
        if not qty_found and has_qty_px:
            q2 = self._read_quantity_corner_ocr(ocr, card_bgr)
            if q2 is not None and q2 > 1:
                qty = q2

        return item, score, qty, " | ".join(raw_texts)

    # ------------------------------------------------------------------
    # Background OCR Refinement Worker (Zero Frame Blocking)
    # ------------------------------------------------------------------
    def _is_pending(self, card_feat: np.ndarray, qty_feat: np.ndarray, has_qty: bool) -> bool:
        for pf_c, pf_q, pf_hq in self._pending_feats:
            if pf_hq != has_qty:
                continue
            if float(np.dot(pf_c, card_feat)) >= 0.90 and (not has_qty or float(np.dot(pf_q, qty_feat)) >= 0.72):
                return True
        return False

    def drain_treasure_ocr_results(self) -> list[DetectedFruit]:
        """Return and clear async OCR detections finished while scanning Treasure (prevents missed scroll rows)."""
        with self._lock:
            if not self._treasure_ocr_buffer:
                return []
            out = list(self._treasure_ocr_buffer)
            self._treasure_ocr_buffer.clear()
            return out

    def _remove_pending(self, card_feat: np.ndarray) -> None:
        for i, (pf_c, _, _) in enumerate(self._pending_feats):
            if pf_c is card_feat or float(np.dot(pf_c, card_feat)) >= 0.99:
                self._pending_feats.pop(i)
                return

    def _ocr_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                card_feat, qty_feat, has_qty, card_bgr, is_trade = self._ocr_queue.get(timeout=0.5)
            except queue.Empty:
                self.save_card_memory(force=False)
                continue
            if self._stop_event.is_set() or card_bgr.size == 0:
                break
            try:
                if is_trade:
                    ocr_item, ocr_conf, raw_ocr = self.read_trade_slot_ocr(card_bgr)
                    vis_item, vis_conf = (
                        (None, 0.0)
                        if (ocr_item is not None and ocr_conf >= 0.85)
                        else self.match_trade_slot_visual(card_bgr)
                    )
                    qty = 1
                else:
                    ocr_item, ocr_conf, qty, raw_ocr = self.read_card_ocr(card_bgr)
                    vis_item, vis_conf = self.match_visual(card_bgr)
                chosen_item, chosen_conf, method = self._fuse(
                    vis_item, vis_conf, ocr_item, ocr_conf
                )
                if chosen_item is not None:
                    self._cache_put(
                        card_feat,
                        qty_feat,
                        has_qty,
                        chosen_item,
                        qty,
                        chosen_conf,
                        method,
                        raw_ocr,
                    )
                    if (
                        not is_trade
                        and self._in_treasure_mode
                        and method in {"hybrid", "ocr"}
                        and chosen_conf >= 0.78
                    ):
                        with self._lock:
                            self._treasure_ocr_buffer.append(
                                DetectedFruit(
                                    bbox=(0, 0, 0, 0),
                                    item=chosen_item,
                                    quantity=qty,
                                    confidence=chosen_conf,
                                    method=method,
                                    raw_ocr=raw_ocr,
                                )
                            )
                            if len(self._treasure_ocr_buffer) > 64:
                                self._treasure_ocr_buffer = self._treasure_ocr_buffer[-64:]
                    # Hard-example mining: when ML guessed wrong/unsure but OCR verified truth,
                    # save extra copies (max_per_class=24) & bump counter +2 so AutoML fixes it fast!
                    ml_disagreed = (
                        ocr_item is not None
                        and ocr_conf >= 0.85
                        and (vis_item is None or vis_item.slug != ocr_item.slug)
                    )
                    cap_cls = 24 if ml_disagreed else 14
                    bump = 2 if ml_disagreed else 1
                    if is_trade and method in {"hybrid", "ocr"} and chosen_conf >= 0.85:
                        if save_real_training_crop(
                            card_bgr,
                            chosen_item.slug,
                            samples_dir=self.trade_samples_dir,
                            max_per_class=cap_cls,
                        ):
                            with self._lock:
                                self.new_samples_count += bump
                    elif not is_trade and method in {"hybrid", "ocr"} and chosen_conf >= 0.88:
                        s1 = save_real_training_crop(
                            card_bgr,
                            chosen_item.slug,
                            samples_dir=self.samples_dir,
                            max_per_class=cap_cls,
                        )
                        s2 = save_real_qty_crop(card_bgr, qty, qty_samples_dir=self.qty_samples_dir)
                        if s1 or s2:
                            with self._lock:
                                self.new_samples_count += bump
                    self.save_card_memory(force=False)
            except Exception:
                pass
            finally:
                with self._lock:
                    self._remove_pending(card_feat)

    @staticmethod
    def _fuse(
        vis_item: FruitItem | None,
        vis_conf: float,
        ocr_item: FruitItem | None,
        ocr_conf: float,
    ) -> tuple[FruitItem | None, float, str]:
        if ocr_item is not None and vis_item is not None and ocr_item.slug == vis_item.slug:
            return ocr_item, min(1.0, max(ocr_conf, vis_conf) + 0.1), "hybrid"
        if ocr_item is not None and ocr_conf >= 0.84:
            return ocr_item, ocr_conf, "ocr"
        if ocr_item is not None and ocr_conf >= 0.76:
            return ocr_item, ocr_conf, "ocr"
        # Require strong OOD-verified visual confidence when OCR found no text (e.g. Dough)
        if vis_item is not None and vis_conf >= 0.62:
            return vis_item, vis_conf, "visual"
        return None, 0.0, "none"

    def _rebuild_cache_matrices_locked(self) -> None:
        if not self._cache_entries:
            self._cache_card_mat = None
            self._cache_qty_mat = None
            self._cache_has_qty = None
            return
        self._cache_card_mat = np.vstack([e.card_feat for e in self._cache_entries]).astype(np.float32)
        self._cache_qty_mat = np.vstack([e.qty_feat for e in self._cache_entries]).astype(np.float32)
        self._cache_has_qty = np.array([e.has_qty for e in self._cache_entries], dtype=np.bool_)

    def _cache_lookup(
        self,
        card_feat: np.ndarray,
        qty_feat: np.ndarray,
        has_qty: bool,
        card_thresh: float = 0.90,
        qty_thresh: float = 0.90,
    ) -> _CacheEntry | None:
        with self._lock:
            if (
                self._cache_card_mat is None
                or self._cache_qty_mat is None
                or self._cache_has_qty is None
            ):
                return None
            card_sims = self._cache_card_mat @ card_feat
            qty_ok = self._cache_has_qty == has_qty
            if has_qty:
                qty_sims = self._cache_qty_mat @ qty_feat
                valid = qty_ok & (card_sims >= card_thresh) & (qty_sims >= qty_thresh)
                combined = np.where(valid, 0.72 * card_sims + 0.28 * qty_sims, -1.0)
            else:
                valid = qty_ok & (card_sims >= card_thresh)
                combined = np.where(valid, card_sims, -1.0)
            if not np.any(valid):
                return None
            best_idx = int(np.argmax(combined))
            entry = self._cache_entries[best_idx]
            entry.last_used = time.monotonic()
            return entry

    def _cache_put(
        self,
        card_feat: np.ndarray,
        qty_feat: np.ndarray,
        has_qty: bool,
        item: FruitItem,
        qty: int,
        conf: float,
        method: str,
        raw_ocr: str = "",
    ) -> None:
        now = time.monotonic()
        with self._lock:
            # Update existing matching entry in-place if very close
            if (
                self._cache_card_mat is not None
                and self._cache_qty_mat is not None
                and self._cache_has_qty is not None
            ):
                card_sims = self._cache_card_mat @ card_feat
                same_hq = self._cache_has_qty == has_qty
                if has_qty:
                    qty_sims = self._cache_qty_mat @ qty_feat
                    hits = np.where(same_hq & (card_sims >= 0.94) & (qty_sims >= 0.80))[0]
                else:
                    hits = np.where(same_hq & (card_sims >= 0.94))[0]
                if len(hits) > 0:
                    idx = int(hits[int(np.argmax(card_sims[hits]))])
                    self._cache_entries[idx] = _CacheEntry(
                        card_feat=card_feat,
                        qty_feat=qty_feat,
                        has_qty=has_qty,
                        item=item,
                        quantity=qty,
                        confidence=conf,
                        method=method,
                        raw_ocr=raw_ocr,
                        last_used=now,
                    )
                    self._rebuild_cache_matrices_locked()
                    self.cache_version += 1
                    self._memory_dirty = True
                    return

            self._cache_entries.append(
                _CacheEntry(
                    card_feat=card_feat,
                    qty_feat=qty_feat,
                    has_qty=has_qty,
                    item=item,
                    quantity=qty,
                    confidence=conf,
                    method=method,
                    raw_ocr=raw_ocr,
                    last_used=now,
                )
            )
            if len(self._cache_entries) > self._max_cache:
                oldest = min(range(len(self._cache_entries)), key=lambda i: self._cache_entries[i].last_used)
                self._cache_entries.pop(oldest)
            self._rebuild_cache_matrices_locked()
            self.cache_version += 1
            self._memory_dirty = True

    # ------------------------------------------------------------------
    # Step 0B: Detect Blox Fruits Items Window Sidebar Tab
    # (Backpack / Treasure / Wardrobe / Stash / Build)
    # ------------------------------------------------------------------
    @staticmethod
    def detect_items_tab(
        frame_bgr: np.ndarray,
    ) -> tuple[str, tuple[int, int, int, int] | None]:
        """
        Identify which tab is active in the Blox Fruits 'Items' window left sidebar,
        and return (active_tab, items_body_roi_in_orig_coords):
          - Slot 0: 'backpack' (swords/guns/accessories — NOT tradable fruits)
          - Slot 1: 'treasure' (stored tradable Blox Fruits & fruit skins — VALID!)
          - Slot 2: 'wardrobe' (unlocked cosmetic fruit skins — NOT tradable inventory!)
          - Slot 3: 'stash'    (materials/scrolls — NOT tradable fruits)
          - Slot 4: 'build'    (build presets — NOT tradable fruits)
        Returns ('', None) if the Items window sidebar is not present (e.g. Trade screen or cropped image).
        """
        fh, fw = frame_bgr.shape[:2]
        if fh < 200 or fw < 300:
            return "", None

        # Fast downscale (~0.5ms) for bright-yellow UI detection
        max_dim = 960
        scale = 1.0
        if max(fh, fw) > max_dim:
            scale = max_dim / float(max(fh, fw))
            small = cv2.resize(
                frame_bgr,
                (int(round(fw * scale)), int(round(fh * scale))),
                interpolation=cv2.INTER_AREA,
            )
        else:
            small = frame_bgr

        sh, sw = small.shape[:2]
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        # Signature Blox Fruits bright yellow header & active tab highlight
        ymask = (
            (hsv[:, :, 0] >= 18)
            & (hsv[:, :, 0] <= 36)
            & (hsv[:, :, 1] >= 90)
            & (hsv[:, :, 2] >= 190)
        ).astype(np.uint8) * 255

        contours, _ = cv2.findContours(ymask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        # 1) Locate the wide bright-yellow 'Items' header bar (aspect >= 4.0, width >= 32% of screen)
        header: tuple[int, int, int, int] | None = None
        best_hdr_w = 0
        for c in contours:
            x, y, bw, bh = cv2.boundingRect(c)
            if bw < int(sw * 0.32) or bh < 16 or bh > int(sh * 0.14):
                continue
            asp = bw / float(max(1, bh))
            if asp < 4.0:
                continue
            fill = float((ymask[y : y + bh, x : x + bw] > 0).mean())
            if fill >= 0.65 and bw > best_hdr_w:
                best_hdr_w = bw
                header = (x, y, bw, bh)

        if header is None:
            return "", None

        hx, hy, hw, hh = header
        hdr_bottom = hy + hh

        # 2) Locate the square bright-yellow active sidebar tab directly to the LEFT of the header
        tab_box: tuple[int, int, int, int] | None = None
        best_tab_score = 0.0
        min_tab = max(24, int(hh * 0.85))
        max_tab = max(min_tab + 20, int(hh * 2.6))

        for c in contours:
            x, y, bw, bh = cv2.boundingRect(c)
            if bw < min_tab or bh < min_tab or bw > max_tab or bh > max_tab:
                continue
            if (x + bw) > (hx + 18) or x < max(0, hx - int(max_tab * 1.9)):
                continue
            if y < hy:
                continue
            asp = bw / float(max(1, bh))
            if not (0.72 <= asp <= 1.42):
                continue
            fill = float((ymask[y : y + bh, x : x + bw] > 0).mean())
            if fill < 0.45:
                continue
            sc = fill * (bw * bh)
            if sc > best_tab_score:
                best_tab_score = sc
                tab_box = (x, y, bw, bh)

        if tab_box is None:
            return "", None

        tx, ty, tw, th = tab_box
        tab_cy = ty + th / 2.0

        # Map the Items window body ROI back to original frame coordinates so 3D world/walls/hotbar
        # outside the Items window are 100% excluded from card detection!
        rx0 = max(0, int(round(hx / scale)) - 6)
        ry0 = max(0, int(round(hdr_bottom / scale)))
        rx1 = min(fw, int(round((hx + hw) / scale)) + 6)
        ry1 = min(fh, int(round((hdr_bottom + hw * 0.82) / scale)))
        items_roi = (rx0, ry0, rx1, ry1) if (rx1 - rx0 >= 120 and ry1 - ry0 >= 120) else None

        # Scale-invariant vertical slot index relative to the Items header bottom:
        # Backpack ~0.5, Treasure ~1.55, Wardrobe ~2.60, Stash ~3.68, Build ~4.75
        slot_f = (tab_cy - float(hdr_bottom)) / float(max(1, th))
        if slot_f < 1.05:
            return "backpack", items_roi
        if slot_f < 2.10:
            return "treasure", items_roi
        if slot_f < 3.15:
            return "wardrobe", items_roi
        if slot_f < 4.20:
            return "stash", items_roi
        return "build", items_roi

    # ------------------------------------------------------------------
    # Main Per-Frame Entry Point
    # ------------------------------------------------------------------
    @staticmethod
    def _detect_treasure_scroll_pos(
        frame_bgr: np.ndarray, items_roi: tuple[int, int, int, int] | None,
        visible_cards: int = 0,
    ) -> str:
        """Detect Treasure scrollbar position and conservatively identify one-page bags."""
        if items_roi is None:
            return ""
        rx0, ry0, rx1, ry1 = items_roi
        rw, rh = rx1 - rx0, ry1 - ry0
        if rw < 150 or rh < 150:
            return ""
        sy0 = ry0 + int(rh * 0.14)
        sy1 = ry1 - int(rh * 0.03)
        sx0 = max(rx0, rx1 - max(18, int(rw * 0.035)))
        sx1 = max(sx0 + 4, rx1 - 3)
        track = frame_bgr[sy0:sy1, sx0:sx1]
        if track.size == 0 or track.shape[0] < 30:
            return ""
        gray = cv2.cvtColor(track, cv2.COLOR_BGR2GRAY)
        row_bright = (gray > 105).mean(axis=1)
        thumb_rows = np.where(row_bright >= 0.25)[0]
        if len(thumb_rows) < 6:
            # Only treat as single_page when <= 4 cards are visible (a 5-8 card top row may have more rows below)
            return "single_page" if 0 < visible_cards <= 4 else ""
        th_h = float(track.shape[0])
        top_frac = float(thumb_rows[0]) / th_h
        bot_frac = float(thumb_rows[-1]) / th_h
        if top_frac <= 0.10 and bot_frac >= 0.88:
            # Bright rails/borders can span the full track height on scrollable bags;
            # only treat as single_page when <= 4 cards are visible.
            return "single_page" if 0 < visible_cards <= 4 else ""
        if top_frac <= 0.10:
            return "top"
        if bot_frac >= 0.88:
            return "bottom"
        return "mid"

    def analyze_frame(
        self,
        frame_bgr: np.ndarray,
        sync_ocr: bool = False,
        trade_mode: bool = False,
    ) -> FrameAnalysis:
        t0 = time.perf_counter()
        orig_h, orig_w = frame_bgr.shape[:2]

        # Step 0A: Check if Blox Fruits 'TREASURE TRADE' window is open!
        trade_box = self.detect_trade_window(frame_bgr, prev_box=self._last_detected_trade_box)
        if trade_box is not None:
            self._last_detected_trade_box = trade_box
            self._in_treasure_mode = False
            return self._analyze_trade_window(frame_bgr, trade_box, sync_ocr=sync_ocr, t0=t0)
        self._last_detected_trade_box = None

        # Step 0B: Check whether the Blox Fruits Items window is open on a NON-Treasure tab
        # (Wardrobe = cosmetic skins, Backpack = swords/accessories, Stash = materials, Build = presets).
        # ONLY 'treasure' (or Trade screen where active_tab == '') contains tradable fruits!
        active_tab, items_roi = self.detect_items_tab(frame_bgr)
        if active_tab in {"wardrobe", "backpack", "stash", "build"}:
            self._in_treasure_mode = False
            self.last_raw_box_count = 0
            return FrameAnalysis(
                detections=[],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                frame_size=(orig_w, orig_h),
                active_tab=active_tab,
            )

        # When inside the Treasure window, restrict card detection strictly to the Items body ROI
        # so 3D walls, windows, sidebar icons, and hotbar buttons NEVER trigger false positives!
        in_treasure = active_tab == "treasure" and items_roi is not None
        self._in_treasure_mode = bool(in_treasure)
        if in_treasure and items_roi is not None:
            rx0, ry0, rx1, ry1 = items_roi
            roi_h = ry1 - ry0
            sub_boxes = self.find_card_boxes(frame_bgr[ry0:ry1, rx0:rx1])
            if len(sub_boxes) >= 3:
                med_h = float(np.median([bh for (_, _, _, bh) in sub_boxes]))
                # Skip cards clipped by the scroll viewport's top/bottom border (e.g. half-cut Spike x15 -> misread as x1)
                sub_boxes = [
                    (bx, by, bw, bh)
                    for (bx, by, bw, bh) in sub_boxes
                    if not ((by <= 4 or (by + bh) >= (roi_h - 4)) and bh < 0.90 * med_h)
                ]
            boxes = [(bx + rx0, by + ry0, bw, bh) for (bx, by, bw, bh) in sub_boxes]
        elif not trade_mode and orig_w >= 1200 and orig_h >= 650:
            # Normal 3D gameplay (no Trade box, no Treasure tab, no manual F6 Trade Mode):
            # skip expensive full-4K card contour scan to cut idle CPU dramatically.
            self.last_raw_box_count = 0
            return FrameAnalysis(
                detections=[],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                frame_size=(orig_w, orig_h),
                active_tab=active_tab,
            )
        else:
            boxes = self.find_card_boxes(frame_bgr)
        detections: list[DetectedFruit] = []
        lone_box = len(boxes) == 1
        # Outside Treasure and without manual F6 Trade Mode (e.g. standing in 3D world!),
        # NEVER show unverified visual-live guesses — only OCR/hybrid-verified real fruit cards!
        strict_gameplay_guard = (not in_treasure) and (not trade_mode)

        for (ox, oy, ow, oh) in boxes:
            card = frame_bgr[oy : oy + oh, ox : ox + ow]
            if card.size == 0:
                continue

            card_feat, qty_feat, has_qty = _card_features(card)
            cached = self._cache_lookup(card_feat, qty_feat, has_qty)
            if cached is not None:
                if strict_gameplay_guard and cached.method not in {"hybrid", "ocr"}:
                    continue
                if lone_box and cached.method not in {"hybrid", "ocr"} and cached.confidence < 0.72:
                    continue
                detections.append(
                    DetectedFruit(
                        bbox=(ox, oy, ow, oh),
                        item=cached.item,
                        quantity=cached.quantity,
                        confidence=cached.confidence,
                        method=cached.method,
                        raw_ocr=cached.raw_ocr,
                    )
                )
                continue

            vis_item, vis_conf = self.match_visual(card, in_treasure=(active_tab == "treasure"))

            if sync_ocr and self.enable_ocr:
                ocr_item, ocr_conf, qty, raw_ocr = self.read_card_ocr(card)
                item, conf, method = self._fuse(vis_item, vis_conf, ocr_item, ocr_conf)
                if item is not None:
                    if strict_gameplay_guard and method not in {"hybrid", "ocr"}:
                        continue
                    self._cache_put(card_feat, qty_feat, has_qty, item, qty, conf, method, raw_ocr)
                    detections.append(
                        DetectedFruit(
                            bbox=(ox, oy, ow, oh),
                            item=item,
                            quantity=qty,
                            confidence=conf,
                            method=method,
                            raw_ocr=raw_ocr,
                        )
                    )
            else:
                # In Treasure, queue ALL detected card boxes inside items_roi for OCR so unseen/scrolled
                # fruits or skins are NEVER dropped by the visual pre-filter!
                ocr_gate = 0.0 if in_treasure else (0.52 if trade_mode else 0.58)
                if self.enable_ocr and (in_treasure or (vis_item is not None and vis_conf >= ocr_gate)):
                    with self._lock:
                        if not self._is_pending(card_feat, qty_feat, has_qty):
                            try:
                                self._ocr_queue.put_nowait((card_feat, qty_feat, has_qty, card.copy(), False))
                                self._pending_feats.append((card_feat, qty_feat, has_qty))
                            except queue.Full:
                                pass

                if strict_gameplay_guard:
                    # Wait for OCR verification before showing anything during free 3D gameplay!
                    continue

                min_vis = 0.45 if in_treasure else (0.68 if lone_box else 0.58)
                if vis_item is not None and vis_conf >= min_vis:
                    # Instant Frame-1 ML quantity prediction (<0.15ms) while inside Treasure!
                    pred_qty = 1
                    if in_treasure and self.qty_ml.is_loaded and has_qty:
                        q_ml, q_prob = self.qty_ml.predict(card)
                        if q_prob >= 0.65:
                            pred_qty = q_ml
                    detections.append(
                        DetectedFruit(
                            bbox=(ox, oy, ow, oh),
                            item=vis_item,
                            quantity=pred_qty,
                            confidence=vis_conf,
                            method="visual-live",
                        )
                    )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.last_raw_box_count = len(boxes)
        scroll_pos = (
            self._detect_treasure_scroll_pos(
                frame_bgr, items_roi,
                sum(1 for d in detections if d.method in {"hybrid", "ocr"} and d.confidence >= 0.78),
            )
            if active_tab == "treasure"
            else ""
        )
        return FrameAnalysis(
            detections=detections,
            elapsed_ms=elapsed_ms,
            frame_size=(orig_w, orig_h),
            active_tab=active_tab,
            treasure_scroll_pos=scroll_pos,
        )
