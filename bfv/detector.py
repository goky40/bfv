from __future__ import annotations

import queue
import re
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

import cv2
import numpy as np
from rapidfuzz import fuzz, process

from .ml_model import (
    FruitMLClassifier,
    QuantityMLClassifier,
    TradeSlotMLClassifier,
    save_real_qty_crop,
    save_real_training_crop,
)
from .models import DetectedFruit, FrameAnalysis, FruitItem, normalize_name
from .scraper import PriceCatalog


@dataclass
class _IconTemplate:
    item: FruitItem
    bgr_32: np.ndarray      # 32x32 BGR
    mask_32: np.ndarray     # 32x32 binary/uint8 mask (0 or 255)
    hsv_vec: np.ndarray     # L2-normalized flattened H-S histogram


@dataclass
class _CacheEntry:
    card_feat: np.ndarray   # (256,) L2-normalized zero-mean card vector
    qty_feat: np.ndarray    # (64,) L2-normalized smoothed bottom-left corner vector
    has_qty: bool           # True if bottom-left corner has bright white quantity digit strokes
    item: FruitItem
    quantity: int
    confidence: float
    method: str
    raw_ocr: str = ""
    last_used: float = 0.0


def _crop_to_alpha(rgba: np.ndarray) -> np.ndarray:
    alpha = rgba[:, :, 3]
    ys, xs = np.where(alpha > 25)
    if len(xs) == 0 or len(ys) == 0:
        return rgba
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    return rgba[y0:y1, x0:x1]


def _make_template(item: FruitItem) -> _IconTemplate | None:
    if not item.local_icon or not Path(item.local_icon).exists():
        return None
    rgba = cv2.imread(item.local_icon, cv2.IMREAD_UNCHANGED)
    if rgba is None or rgba.ndim != 3:
        return None
    if rgba.shape[2] == 3:
        alpha = np.full((rgba.shape[0], rgba.shape[1], 1), 255, dtype=np.uint8)
        rgba = np.concatenate([rgba, alpha], axis=2)

    tight = _crop_to_alpha(rgba)
    if tight.shape[0] < 8 or tight.shape[1] < 8:
        return None

    # Preserve aspect ratio inside 32x32 canvas (ultra-fast masked matching)
    h, w = tight.shape[:2]
    scale = 32.0 / max(h, w)
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = cv2.resize(tight, (nw, nh), interpolation=cv2.INTER_AREA)

    canvas_bgr = np.zeros((32, 32, 3), dtype=np.uint8)
    canvas_mask = np.zeros((32, 32), dtype=np.uint8)
    ox = (32 - nw) // 2
    oy = (32 - nh) // 2
    canvas_bgr[oy : oy + nh, ox : ox + nw] = resized[:, :, :3]
    canvas_mask[oy : oy + nh, ox : ox + nw] = (resized[:, :, 3] > 40).astype(np.uint8) * 255

    hsv = cv2.cvtColor(canvas_bgr, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], canvas_mask, [24, 16], [0, 180, 0, 256]).flatten().astype(np.float32)
    norm = float(np.linalg.norm(hist))
    if norm > 1e-6:
        hist /= norm

    return _IconTemplate(item=item, bgr_32=canvas_bgr, mask_32=canvas_mask, hsv_vec=hist)


def _norm_gray_vec(patch_bgr: np.ndarray, size: int) -> np.ndarray:
    """Zero-mean L2-normalized grayscale vector (invariant to brightness/glow shifts!)."""
    if patch_bgr.size == 0:
        return np.zeros(size * size, dtype=np.float32)
    small = cv2.resize(patch_bgr, (size, size), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32).reshape(-1)
    gray -= float(gray.mean())
    norm = float(np.linalg.norm(gray))
    if norm > 1e-5:
        gray /= norm
    return gray


def _has_qty_strokes(card_bgr: np.ndarray) -> bool:
    """Fast check whether bottom-left quantity corner contains crisp white digit strokes."""
    h, w = card_bgr.shape[:2]
    corner = card_bgr[int(h * 0.72) : int(h * 0.96), int(w * 0.02) : int(w * 0.26)]
    if corner.size == 0:
        return False
    hsv = cv2.cvtColor(corner, cv2.COLOR_BGR2HSV)
    white = (hsv[:, :, 1] < 72) & (hsv[:, :, 2] > 192)
    ratio = float(white.mean())
    return 0.012 <= ratio <= 0.48


def _card_features(card_bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray, bool]:
    """Compute brightness- & shift-tolerant whole-card feature + smoothed quantity-corner feature."""
    h, w = card_bgr.shape[:2]
    inner = card_bgr[
        int(h * 0.05) : max(1, int(h * 0.95)),
        int(w * 0.05) : max(1, int(w * 0.95)),
    ]
    qty_corner = card_bgr[
        int(h * 0.70) : max(1, int(h * 0.97)),
        int(w * 0.02) : max(1, int(w * 0.28)),
    ]
    if qty_corner.shape[0] >= 5 and qty_corner.shape[1] >= 5:
        qty_corner = cv2.GaussianBlur(qty_corner, (3, 3), 0)
    return _norm_gray_vec(inner, 16), _norm_gray_vec(qty_corner, 8), _has_qty_strokes(card_bgr)


def _card_signature(card_bgr: np.ndarray) -> bytes:
    """Coarse perceptual hash (retained for compatibility and fast dedup)."""
    small = cv2.resize(card_bgr, (10, 10), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    # 9x10 horizontal gradient bits (dHash) -> 90 bits, invariant to brightness shifts
    diff = (gray[:, 1:] > gray[:, :-1]).astype(np.uint8)
    return np.packbits(diff.reshape(-1)).tobytes()


def _iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / max(1, union)


class FruitDetector:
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
            amap = self._alias_map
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
            if 1 <= val <= 999 and c >= 0.62 and (val <= 30 or c >= 0.88):
                if c > best_conf:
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
            if float(np.dot(pf_c, card_feat)) >= 0.90:
                if not has_qty or float(np.dot(pf_q, qty_feat)) >= 0.72:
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
    # Step 0A: Detect Blox Fruits 'TREASURE TRADE' Window & 2x2+2x2 Slots
    # ------------------------------------------------------------------
    @staticmethod
    def detect_trade_window(
        frame_bgr: np.ndarray,
        prev_box: tuple[int, int, int, int] | None = None,
    ) -> tuple[int, int, int, int] | None:
        """
        Detect the golden-bordered 'TREASURE TRADE' window across 720p/1080p/1440p/4K:
          - Border-thickness-independent edge continuity check (works for thin 4px 4K borders!)
          - Pass A: External bright-gold contour
          - Pass B: Wall-proof black 'TREASURE TRADE' header-hole finder (immune even when
            bright yellow Cafe/Mansion walls touch the outer gold border!)
          - Pass C1/C2: Chat-safe detector tolerant of top-left Roblox Chat overlay (translucent or opaque)
        Returns (tx, ty, tw, th) in original frame pixels, or None if not open.
        """
        fh, fw = frame_bgr.shape[:2]
        if fh < 200 or fw < 300:
            return None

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
        gmask = (
            (hsv[:, :, 0] >= 17)
            & (hsv[:, :, 0] <= 36)
            & (hsv[:, :, 1] >= 120)
            & (hsv[:, :, 2] >= 175)
        ).astype(np.uint8) * 255
        dim_gmask = (
            (hsv[:, :, 0] >= 16)
            & (hsv[:, :, 0] <= 38)
            & (hsv[:, :, 1] >= 95)
            & (hsv[:, :, 2] >= 62)
        ).astype(np.uint8) * 255
        # Accept/Cancel buttons (yellow) OR Accepted countdown button (green)
        btn_ok_mask = (
            (gmask > 0)
            | ((hsv[:, :, 0] >= 40) & (hsv[:, :, 0] <= 85) & (hsv[:, :, 1] >= 100) & (hsv[:, :, 2] >= 130))
        )

        def _validate_box(x: int, y: int, bw: int, bh: int) -> bool:
            if bw < int(sw * 0.20) or bh < int(sh * 0.25):
                return False
            if x < 0 or y < 0 or x + bw > sw or y + bh > sh:
                return False
            asp = bw / float(max(1, bh))
            if not (1.02 <= asp <= 1.75):
                return False

            # Border-thickness-independent edge continuity: checks fraction of each edge's length
            # that has gold inside the outer 10px strip (stays ~0.95-1.00 even on thin 4K borders!)
            b = max(6, min(14, int(min(bw, bh) * 0.038)))
            edges = sorted([
                float((gmask[y : y + b, x : x + bw] > 0).any(axis=0).mean()),
                float((gmask[y + bh - b : y + bh, x : x + bw] > 0).any(axis=0).mean()),
                float((gmask[y : y + bh, x : x + b] > 0).any(axis=1).mean()),
                float((gmask[y : y + bh, x + bw - b : x + bw] > 0).any(axis=1).mean()),
            ])
            if edges[0] < 0.60 or edges[1] < 0.80:
                return False

            # Pure-black 'TREASURE TRADE' top title bar (y = 3%..13%)
            hdr_v = hsv[
                y + int(bh * 0.03) : y + max(4, int(bh * 0.13)),
                x + int(bw * 0.05) : x + int(bw * 0.95),
                2,
            ]
            if hdr_v.size == 0 or float((hdr_v < 50).mean()) < 0.58:
                return False

            # Dark interior of the trade panel
            pad = max(8, b)
            inner_v = hsv[y + pad : y + bh - pad, x + pad : x + bw - pad, 2]
            if inner_v.size == 0 or float((inner_v < 65).mean()) < 0.24:
                return False

            # Accept / Cancel buttons at bottom-center (y: 70%..95%, x: 28%..72%)
            btn_zone = btn_ok_mask[
                y + int(bh * 0.70) : y + int(bh * 0.95),
                x + int(bw * 0.28) : x + int(bw * 0.72),
            ]
            if btn_zone.size == 0 or float(btn_zone.mean()) < 0.12:
                return False
            return True

        def _validate_box_chat_safe(x: int, y: int, bw: int, bh: int) -> bool:
            if bw < int(sw * 0.20) or bh < int(sh * 0.25):
                return False
            if x < 0 or y < 0 or x + bw > sw or y + bh > sh:
                return False
            asp = bw / float(max(1, bh))
            if not (1.02 <= asp <= 1.75):
                return False

            b = max(6, min(14, int(min(bw, bh) * 0.038)))
            bot_edge = float((gmask[y + bh - b : y + bh, x : x + bw] > 0).any(axis=0).mean())
            right_edge = float((gmask[y : y + bh, x + bw - b : x + bw] > 0).any(axis=1).mean())
            if bot_edge < 0.78 or right_edge < 0.78:
                return False

            top_right_half = float((gmask[y : y + b, x + bw // 2 : x + bw] > 0).any(axis=0).mean())
            left_bot_half = float((gmask[y + bh // 2 : y + bh, x : x + b] > 0).any(axis=1).mean())
            dim_top = float((dim_gmask[y : y + b, x : x + bw] > 0).any(axis=0).mean())
            dim_left = float((dim_gmask[y : y + bh, x : x + b] > 0).any(axis=1).mean())
            if not ((top_right_half >= 0.72 and left_bot_half >= 0.72) or (dim_top >= 0.55 and dim_left >= 0.55)):
                return False

            # Right half of 'TREASURE TRADE' dark title bar stays uncovered by top-left chat
            hdr_v_right = hsv[
                y + int(bh * 0.03) : y + max(4, int(bh * 0.13)),
                x + int(bw * 0.48) : x + int(bw * 0.95),
                2,
            ]
            if hdr_v_right.size == 0 or float((hdr_v_right < 55).mean()) < 0.55:
                return False

            pad = max(8, b)
            inner_v = hsv[y + pad : y + bh - pad, x + pad : x + bw - pad, 2]
            if inner_v.size == 0 or float((inner_v < 65).mean()) < 0.24:
                return False

            btn_zone = btn_ok_mask[
                y + int(bh * 0.70) : y + int(bh * 0.95),
                x + int(bw * 0.28) : x + int(bw * 0.72),
            ]
            if btn_zone.size == 0 or float(btn_zone.mean()) < 0.12:
                return False
            return True

        best_box: tuple[int, int, int, int] | None = None
        best_area = 0

        # Pass A: Direct external gold contour (fast path)
        contours, _ = cv2.findContours(gmask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            x, y, bw, bh = cv2.boundingRect(c)
            if _validate_box(x, y, bw, bh) and bw * bh > best_area:
                best_area = bw * bh
                best_box = (x, y, bw, bh)

        # Pass B: Wall-proof black 'TREASURE TRADE' header-hole finder!
        # Immune even when bright yellow Cafe/Mansion walls merge with the outer gold border.
        if best_box is None:
            non_gold = cv2.bitwise_not(gmask)
            hc, _ = cv2.findContours(non_gold, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
            for c in hc:
                hx, hy, hw, hh = cv2.boundingRect(c)
                if hw < int(sw * 0.18) or hh < 12 or hh > int(sh * 0.14):
                    continue
                hasp = hw / float(max(1, hh))
                if not (4.5 <= hasp <= 16.0):
                    continue
                sub_v = hsv[hy : hy + hh, hx : hx + hw, 2]
                if float((sub_v < 50).mean()) < 0.62:
                    continue
                b_est = max(4, int(round(hw * 0.018)))
                tx = max(0, hx - b_est)
                ty = max(0, hy - b_est)
                tw = min(sw - tx, hw + 2 * b_est)
                y_lo = min(sh - 2, ty + int(tw * 0.62))
                y_hi = min(sh - 1, ty + int(tw * 0.94))
                if y_hi <= y_lo:
                    continue
                row_g = (gmask[y_lo:y_hi, tx : tx + tw] > 0).mean(axis=1)
                hits = np.where(row_g >= 0.70)[0]
                if len(hits) == 0:
                    continue
                bot_y = y_lo + int(hits[-1]) + 1
                for hi_idx in reversed(hits):
                    cand_y = y_lo + int(hi_idx)
                    above_v = hsv[
                        max(0, cand_y - 12) : max(1, cand_y - 2),
                        tx + b_est : tx + tw - b_est,
                        2,
                    ]
                    if above_v.size > 0 and float((above_v < 60).mean()) >= 0.38:
                        bot_y = min(sh, cand_y + b_est)
                        break
                th = bot_y - ty
                if _validate_box(tx, ty, tw, th) and tw * th > best_area:
                    best_area = tw * th
                    best_box = (tx, ty, tw, th)

        # Pass C1: Chat-safe re-validation of previous trade box when Roblox Chat dims top-left corner
        if best_box is None and prev_box is not None:
            px, py, pw, ph = prev_box
            sx = max(0, int(round(px * scale)))
            sy = max(0, int(round(py * scale)))
            sbw = min(sw - sx, int(round(pw * scale)))
            sbh = min(sh - sy, int(round(ph * scale)))
            if sbw > 0 and sbh > 0 and _validate_box_chat_safe(sx, sy, sbw, sbh):
                best_box = (sx, sy, sbw, sbh)
                best_area = sbw * sbh

        # Pass C2: Chat-already-open discovery via bright L/C contour or dimmed gold union
        if best_box is None:
            for c in contours:
                x, y, bw, bh = cv2.boundingRect(c)
                if _validate_box_chat_safe(x, y, bw, bh) and bw * bh > best_area:
                    best_area = bw * bh
                    best_box = (x, y, bw, bh)

        if best_box is None:
            union_mask = cv2.bitwise_or(gmask, dim_gmask)
            uc, _ = cv2.findContours(union_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for c in uc:
                x, y, bw, bh = cv2.boundingRect(c)
                if _validate_box_chat_safe(x, y, bw, bh) and bw * bh > best_area:
                    best_area = bw * bh
                    best_box = (x, y, bw, bh)

        if best_box is None:
            return None

        tx = max(0, int(round(best_box[0] / scale)))
        ty = max(0, int(round(best_box[1] / scale)))
        tw = min(fw - tx, int(round(best_box[2] / scale)))
        th = min(fh - ty, int(round(best_box[3] / scale)))
        return (tx, ty, tw, th)

    @staticmethod
    def _is_occupied_trade_slot(slot_bgr: np.ndarray) -> bool:
        """
        True ONLY for an occupied fruit/skin/gamepass slot inside TREASURE TRADE:
          - Rejects dark empty slots (mean V < 95)
          - Rejects the pure-white '+' add-fruit button (top 22% has no colored name bar)
          - Accepts occupied slots with a colored top name bar (bright green / purple / gold)
        """
        if slot_bgr is None or slot_bgr.size == 0:
            return False
        h, w = slot_bgr.shape[:2]
        if h < 28 or w < 28:
            return False
        hsv = cv2.cvtColor(slot_bgr, cv2.COLOR_BGR2HSV)
        # Empty dark charcoal slot has V ~ 30-45; occupied slot has bright white center (V ~ 160+)
        center_v = hsv[int(h * 0.24) : int(h * 0.78), int(w * 0.10) : int(w * 0.90), 2]
        if center_v.size == 0 or float(center_v.mean()) < 95.0:
            return False
        # Top name bar (y = 2%..22%) is saturated green (or rarity/special color), unlike white '+' slot!
        top_bar = hsv[int(h * 0.02) : max(2, int(h * 0.22)), int(w * 0.06) : int(w * 0.94)]
        if top_bar.size == 0:
            return False
        sat_frac = float(((top_bar[:, :, 1] >= 75) & (top_bar[:, :, 2] >= 90)).mean())
        return sat_frac >= 0.35

    @classmethod
    def _prepare_trade_slot(
        cls, slot_bgr: np.ndarray, side_ready: bool, allow_dimmed: bool = False
    ) -> np.ndarray | None:
        """
        Validate an occupied TREASURE TRADE slot and automatically restore full brightness
        when Blox Fruits dims a side's cards under 'Ready!' (~42% V), mutual countdown (~25% V),
        or translucent Roblox Chat overlap (`allow_dimmed=True`)!
        """
        if cls._is_occupied_trade_slot(slot_bgr):
            return slot_bgr
        if (not side_ready and not allow_dimmed) or slot_bgr is None or slot_bgr.size == 0:
            return None
        h, w = slot_bgr.shape[:2]
        if h < 28 or w < 28:
            return None
        hsv = cv2.cvtColor(slot_bgr, cv2.COLOR_BGR2HSV)
        center_v = hsv[int(h * 0.24) : int(h * 0.78), int(w * 0.10) : int(w * 0.90), 2]
        if center_v.size == 0:
            return None
        cv_mean = float(center_v.mean())
        # Under Ready! shade, empty dark slots sit at V=10..22; occupied cards sit at V=46..94
        if cv_mean < 38.0:
            return None
        top_bar = hsv[int(h * 0.02) : max(2, int(h * 0.22)), int(w * 0.06) : int(w * 0.94)]
        if top_bar.size == 0:
            return None
        # Dimmed '+' button has S ~ 29 (desaturated gray); dimmed fruit card keeps saturated green bar (S >= 85)!
        dim_sat = float(((top_bar[:, :, 1] >= 80) & (top_bar[:, :, 2] >= 25)).mean())
        if dim_sat < 0.45:
            return None
        ref_v = max(24.0, float(np.percentile(top_bar[:, :, 2], 75)))
        gain = min(4.35, max(1.75, 188.0 / ref_v))
        restored = cv2.convertScaleAbs(slot_bgr, alpha=gain, beta=0)
        return restored if cls._is_occupied_trade_slot(restored) else None

    def match_trade_slot_visual(self, slot_bgr: np.ndarray) -> tuple[FruitItem | None, float]:
        """Match the centered fruit icon inside a white-background TREASURE TRADE slot."""
        with self._lock:
            templates = self._templates
        if not templates or slot_bgr.size == 0:
            return None, 0.0
        h, w = slot_bgr.shape[:2]
        # Exclude green top name bar (0..22%) and pink bottom price bar (78..100%)
        roi = slot_bgr[int(h * 0.20) : int(h * 0.80), int(w * 0.08) : int(w * 0.92)]
        if roi.size == 0:
            return None, 0.0
        roi_40 = cv2.resize(roi, (40, 40), interpolation=cv2.INTER_AREA)

        best_item: FruitItem | None = None
        best_score = -1.0
        for tpl in templates:
            res = cv2.matchTemplate(roi_40, tpl.bgr_32, cv2.TM_CCOEFF_NORMED, mask=tpl.mask_32)
            res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
            sc = float(res.max())
            if sc > best_score:
                best_score = sc
                best_item = tpl.item
        return best_item, max(0.0, min(1.0, best_score))

    def read_trade_slot_ocr(self, slot_bgr: np.ndarray) -> tuple[FruitItem | None, float, str]:
        """Read crisp black fruit name inside the bright green TOP bar of a TREASURE TRADE slot (~32ms!)."""
        ocr = self._get_ocr()
        if ocr is None or slot_bgr.size == 0:
            return None, 0.0, ""
        h, w = slot_bgr.shape[:2]
        bar = slot_bgr[1 : max(4, int(h * 0.23)), 2 : max(4, w - 2)]
        if bar.size == 0:
            return None, 0.0, ""

        # Fast path (~32ms, 35x faster than full det+cls+rec!): single-line recognition directly on top bar
        try:
            rec_res, _ = ocr(bar, use_det=False, use_cls=False, use_rec=True)
            if rec_res:
                texts = [str(r[0]).strip() for r in rec_res if len(r) >= 1 and str(r[0]).strip()]
                combined = " ".join(texts).strip()
                item, score = self._match_text_to_item(combined)
                if item is not None and score >= 0.80:
                    return item, score, " | ".join(texts)
        except Exception:
            pass

        # Fallback: full det+rec on upscaled padded top bar for multi-line or clipped names
        top_bar = slot_bgr[0 : max(4, int(h * 0.26)), int(w * 0.01) : int(w * 0.99)]
        sh, sw = top_bar.shape[:2]
        if sw < 260:
            up = 260.0 / float(sw)
            top_bar = cv2.resize(
                top_bar,
                (int(round(sw * up)), int(round(sh * up))),
                interpolation=cv2.INTER_CUBIC,
            )
        border_col = tuple(int(c) for c in np.median(top_bar[:3, :, :].reshape(-1, 3), axis=0))
        padded = cv2.copyMakeBorder(top_bar, 10, 10, 12, 12, cv2.BORDER_CONSTANT, value=border_col)
        result, _ = ocr(padded)
        if not result:
            return None, 0.0, ""
        texts = [str(txt).strip() for _, txt, _ in result if str(txt).strip()]
        combined = " ".join(texts).strip()
        item, score = self._match_text_to_item(combined)
        return item, score, " | ".join(texts)

    def _run_toast_ocr_sync(self, crop: np.ndarray) -> tuple[str, int | None]:
        """Run OCR on the tightly cropped red toast banner and parse fruit slug + receiver cap."""
        ocr = self._get_ocr()
        if ocr is None:
            return "", None
        # Only downscale very tall 4K crops (>56px) so crisp 1080p/720p text isn't blurred!
        ch, cw = crop.shape[:2]
        if ch > 56:
            sc = 52.0 / float(ch)
            crop = cv2.resize(crop, (max(60, int(round(cw * sc))), 52), interpolation=cv2.INTER_AREA)
        try:
            with self._ocr_lock:
                res, _ = ocr(crop)
        except Exception:
            return "", None
        if not res:
            return "", None

        # Sort OCR text boxes left-to-right so split phrases never join backwards!
        try:
            res_sorted = sorted(
                res,
                key=lambda r: min(pt[0] for pt in r[0]) if (r and r[0]) else 0.0,
            )
        except Exception:
            res_sorted = res

        full_text = " ".join(str(t) for _, t, _ in res_sorted).strip()
        low = full_text.lower()
        compact = re.sub(r"\s+", "", low)
        # Only act on RECEIVER storage-full / already-owned errors (not "You cannot..." which is YOUR side)
        if not any(k in compact for k in ("receiver", "theirfruit", "otherplayer", "theircapacity")):
            return "", None
        if not any(k in compact for k in ("cannot", "exceed", "capacity", "storage", "alreadyowns", "alreadyhas")):
            return "", None

        self.last_receiver_full_toast = True
        cap: int | None = None
        m_cap = re.search(r"capacity\s*of\s*(\d+)", low)
        if m_cap:
            try:
                cap = max(1, int(m_cap.group(1)))
            except ValueError:
                cap = None

        blocked_slug = ""
        m_fruit = re.search(
            r'cannot\s*rece[A-Za-z0-9]{1,5}\s*["\'\u201c\u201d]\s*([A-Za-z0-9\-\(\)\s\+]{2,32}?)\s*["\'\u201c\u201d]',
            full_text,
            flags=re.IGNORECASE,
        ) or re.search(
            r'cannot\s*rece[A-Za-z0-9]{1,5}\s*["\'\u201c\u201d]?\s*([A-Za-z0-9\-\(\)\s\+]{2,32}?)\s*["\'\u201c\u201d]?\s*(?:because|exceed|capacity)',
            full_text,
            flags=re.IGNORECASE,
        )
        if m_fruit:
            raw_name = m_fruit.group(1).strip(" \"'\u201c\u201d.")
            matched, score = self._match_text_to_item(raw_name)
            if matched is not None and score >= 0.72:
                blocked_slug = matched.slug

        # Fallback: if OCR dropped quotes or mangled 'receive', scan directly for catalog fruit names!
        if not blocked_slug:
            norm_toast = normalize_name(full_text)
            padded = f" {norm_toast} "
            for it in sorted(self.catalog.all_items(), key=lambda x: -len(x.name)):
                cand_norm = normalize_name(it.name)
                if len(cand_norm) >= 3 and f" {cand_norm} " in padded:
                    blocked_slug = it.slug
                    break

        if blocked_slug or cap is not None:
            return blocked_slug, cap
        return "", None

    def _check_ready_strip(self, side_key: str, roi_bgr: np.ndarray, sync: bool = False) -> bool:
        """
        Check whether a TREASURE TRADE bottom status strip says 'Ready!' vs 'Not ready.'.
        Uses a 16x4 grayscale pixel-diff cache (~0.02ms when unchanged) + fast rec-only OCR
        when pixels change so we verify actual text ('Ready!') instead of guessing color!
        """
        if roi_bgr.size == 0 or roi_bgr.shape[0] < 8 or roi_bgr.shape[1] < 20:
            return False
        gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
        thumb = cv2.resize(gray, (16, 4), interpolation=cv2.INTER_AREA).astype(np.float32)

        prev = self._ready_strip_cache.get(side_key)
        if prev is not None and float(np.abs(thumb - prev[0]).mean()) < 3.5:
            return prev[1]

        # Fast emerald-green fallback check (~0.03ms)
        rhsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
        g_frac = float(
            (
                (rhsv[:, :, 0] >= 40)
                & (rhsv[:, :, 0] <= 88)
                & (rhsv[:, :, 1] >= 85)
                & (rhsv[:, :, 2] >= 130)
            ).mean()
        )
        is_ready = g_frac >= 0.022
        ocr_verified = False

        # Verify actual text via fast rec-only OCR (~30ms ONLY on frames where strip changed!)
        # Note: in Blox Fruits, 'Ready!' is ALWAYS bright green text (g_frac >= 0.010), whereas
        # 'Not ready.' is pure white (g_frac == 0.0) — requiring green pixels prevents 'ot ready' false positives!
        if self.enable_ocr and (sync or self._ocr is not None):
            ocr = self._get_ocr() if sync else self._ocr
            if ocr is not None and self._ocr_lock.acquire(blocking=sync):
                try:
                    ocr_verified = True
                    rec_out, _ = ocr(roi_bgr, use_det=False, use_cls=False, use_rec=True)
                    if rec_out:
                        txt = " ".join(str(r[0]) for r in rec_out if r).lower()
                        compact = re.sub(r"[^a-z]", "", txt)
                        if "notready" in compact or "not" in compact:
                            is_ready = False
                        elif "ready" in compact and g_frac >= 0.010:
                            is_ready = True
                        elif g_frac < 0.012:
                            is_ready = False
                except Exception:
                    pass
                finally:
                    self._ocr_lock.release()

        if ocr_verified or not self.enable_ocr:
            self._ready_strip_cache[side_key] = (thumb, is_ready)
        return is_ready

    def _read_live_beli_strip(self, roi_bgr: np.ndarray, sync: bool = False) -> int | None:
        """
        Read bottom-left 'Value: $X' in TREASURE TRADE (~0.02ms cached when unchanged!).
        Crucially, this strip stays 100% visible EVEN WHILE the '+' Search picker covers the Left slots,
        allowing Ctrl+V to advance to the NEXT fruit the exact instant you left-click a fruit in Search!
        """
        if roi_bgr.size == 0 or roi_bgr.shape[0] < 8 or roi_bgr.shape[1] < 24:
            return None
        gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
        thumb = cv2.resize(gray, (20, 4), interpolation=cv2.INTER_AREA).astype(np.float32)

        if self._beli_strip_cache is not None:
            prev_th, prev_val = self._beli_strip_cache
            if float(np.abs(thumb - prev_th).mean()) < 3.0 and prev_val is not None:
                return prev_val

        val_out: int | None = None
        if self.enable_ocr and (sync or self._ocr is not None):
            ocr = self._get_ocr() if sync else self._ocr
            if ocr is not None and self._ocr_lock.acquire(blocking=sync):
                try:
                    rec_out, _ = ocr(roi_bgr, use_det=False, use_cls=False, use_rec=True)
                    if rec_out:
                        txt = " ".join(str(r[0]) for r in rec_out if r)
                        # Common OCR for '$0' is 'so' / 's0' / '$o' / '$0'
                        after_col = txt.split(":", 1)[-1] if ":" in txt else txt
                        digits = re.sub(r"[^0-9]", "", after_col)
                        if digits:
                            val_out = int(digits)
                        elif any(z in after_col.lower() for z in ("so", "s0", "$o", " o")):
                            val_out = 0
                except Exception:
                    pass
                finally:
                    self._ocr_lock.release()

        if val_out is not None:
            self._beli_strip_cache = (thumb, val_out)
        return val_out

    def _run_outcome_toast_ocr_sync(self, strip_bgr: np.ndarray) -> str:
        """Read top-screen notification strip to confirm 'Trade completed!' vs 'Trade cancelled!'."""
        ocr = self._get_ocr()
        if ocr is None or strip_bgr.size == 0:
            return ""
        sh, sw = strip_bgr.shape[:2]
        if sh > 68:
            sc = 64.0 / float(sh)
            strip_bgr = cv2.resize(
                strip_bgr, (max(120, int(round(sw * sc))), 64), interpolation=cv2.INTER_AREA
            )
        try:
            with self._ocr_lock:
                res, _ = ocr(strip_bgr)
        except Exception:
            return ""
        if not res:
            return ""
        full = " ".join(str(t) for _, t, _ in res).lower()
        compact = re.sub(r"[^a-z]", "", full)
        if any(k in compact for k in ("tradecancel", "cancelled", "canceled")):
            return "cancelled"
        if any(k in compact for k in ("tradecompleted", "tradecomplete", "tradesuccess", "completed")):
            if "not" not in compact and "cancel" not in compact:
                return "completed"
        return ""

    def detect_trade_outcome_toast(self, frame_bgr: np.ndarray, sync: bool = False) -> str:
        """
        Called ONLY during the brief post-trade watch window (0ms during normal play!).
        Checks top notification band for Roblox's real 'Trade completed!' confirmation message
        before any trade is logged or inventory is modified!
        Returns 'completed', 'cancelled', or ''.
        """
        if not self.enable_ocr:
            return ""
        fh, fw = frame_bgr.shape[:2]
        if fh < 200 or fw < 300:
            return ""
        strip = frame_bgr[int(fh * 0.03) : int(fh * 0.20), int(fw * 0.14) : int(fw * 0.86)]
        if strip.size == 0:
            return ""

        if sync:
            out = self._run_outcome_toast_ocr_sync(strip)
            if out:
                self._last_outcome_result = (out, time.monotonic())
            return out

        now = time.monotonic()
        cached_val, cached_ts = self._last_outcome_result
        if cached_val and (now - cached_ts) <= 2.5:
            # Consume once so a single message never double-logs!
            self._last_outcome_result = ("", 0.0)
            return cached_val

        if not self._outcome_ocr_busy and (now - self._last_outcome_ocr_ts) >= 0.16:
            self._outcome_ocr_busy = True
            self._last_outcome_ocr_ts = now
            strip_copy = strip.copy()

            def _bg_outcome() -> None:
                try:
                    out = self._run_outcome_toast_ocr_sync(strip_copy)
                    if out:
                        self._last_outcome_result = (out, time.monotonic())
                finally:
                    self._outcome_ocr_busy = False

            threading.Thread(target=_bg_outcome, daemon=True, name="TradeOutcomeOCR").start()

        return ""

    def detect_trade_error_toast(
        self, frame_bgr: np.ndarray, sync: bool = False
    ) -> tuple[str, int | None]:
        """
        Detect Blox Fruits' red top toast notification when the other player lacks Fruit Storage:
          e.g. 'Receiver cannot receive "Phoenix" because it would exceed their fruit capacity of 1.'
        In live mode (sync=False), runs OCR in a background thread so the capture loop NEVER freezes (<0.5ms)!
        Returns (blocked_fruit_slug, receiver_capacity_or_None).
        """
        if not self.enable_ocr:
            return "", None
        fh, fw = frame_bgr.shape[:2]
        if fh < 200 or fw < 300:
            return "", None

        y0, y1 = int(fh * 0.045), int(fh * 0.145)
        x0, x1 = int(fw * 0.12), int(fw * 0.88)
        strip = frame_bgr[y0:y1, x0:x1]
        if strip.size == 0:
            return "", None

        # Ultra-fast red pixel gate (~0.2ms on downscaled strip)
        sh, sw = strip.shape[:2]
        small = cv2.resize(strip, (max(120, sw // 2), max(24, sh // 2)), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        red_mask = (
            ((hsv[:, :, 0] <= 11) | (hsv[:, :, 0] >= 169))
            & (hsv[:, :, 1] >= 105)
            & (hsv[:, :, 2] >= 145)
        )
        red_frac = float(red_mask.mean())
        if red_frac < 0.006:
            self.last_red_toast_visible = False
            self.last_receiver_full_toast = False
            self._last_toast_result = ("", None)
            return "", None

        self.last_red_toast_visible = red_frac >= 0.008
        ys, xs = np.where(red_mask)
        if len(xs) < 20:
            return "", None
        scale_x = sw / float(small.shape[1])
        scale_y = sh / float(small.shape[0])
        rx0 = max(0, int(xs.min() * scale_x) - 14)
        rx1 = min(sw, int(xs.max() * scale_x) + 14)
        ry0 = max(0, int(ys.min() * scale_y) - 10)
        ry1 = min(sh, int(ys.max() * scale_y) + 10)
        crop = strip[ry0:ry1, rx0:rx1]
        if crop.size == 0:
            return "", None

        if sync:
            res = self._run_toast_ocr_sync(crop)
            if res[0] or res[1] is not None:
                self._last_toast_result = res
            return res

        now = time.monotonic()
        if not self._toast_ocr_busy and (now - self._last_toast_ocr_ts) >= 0.20:
            self._toast_ocr_busy = True
            self._last_toast_ocr_ts = now
            crop_copy = crop.copy()

            def _bg_toast() -> None:
                try:
                    res = self._run_toast_ocr_sync(crop_copy)
                    if res[0] or res[1] is not None:
                        self._last_toast_result = res
                finally:
                    self._toast_ocr_busy = False

            threading.Thread(target=_bg_toast, daemon=True, name="ToastOCR").start()

        return self._last_toast_result

    def _analyze_trade_window(
        self,
        frame_bgr: np.ndarray,
        trade_box: tuple[int, int, int, int],
        sync_ocr: bool,
        t0: float,
    ) -> FrameAnalysis:
        """Extract and identify all occupied slots inside the TREASURE TRADE 2x2 + 2x2 grid."""
        orig_h, orig_w = frame_bgr.shape[:2]
        tx, ty, tw, th = trade_box
        split_x = tx + tw / 2.0

        # Exact 2 rows x 4 columns (2 Left = YOU, 2 Right = THEM) inside TREASURE TRADE
        row_ys = (ty + int(round(th * 0.183)), ty + int(round(th * 0.448)))
        col_xs = (
            tx + int(round(tw * 0.018)),
            tx + int(round(tw * 0.256)),
            tx + int(round(tw * 0.502)),
            tx + int(round(tw * 0.740)),
        )
        slot_w = max(24, int(round(tw * 0.236)))
        slot_h = max(24, int(round(th * 0.256)))

        # OCR-verified Ready! status check on Left & Right bottom status strips (~0.02ms cached!):
        ry0 = max(0, ty + int(round(th * 0.745)))
        ry1 = min(orig_h, ty + int(round(th * 0.825)))
        l_strip = frame_bgr[ry0:ry1, max(0, tx + int(round(tw * 0.020))) : min(orig_w, tx + int(round(tw * 0.335)))]
        r_strip = frame_bgr[ry0:ry1, max(0, tx + int(round(tw * 0.665))) : min(orig_w, tx + int(round(tw * 0.980)))]
        your_ready = self._check_ready_strip("left", l_strip, sync=sync_ocr)
        their_ready = self._check_ready_strip("right", r_strip, sync=sync_ocr)

        # Detect whether Roblox Chat is darkening the top-left gold border (x: 0..42%)
        chat_top_left_occluded = False
        b_chk = max(8, int(round(min(tw, th) * 0.038)))
        tl_border = frame_bgr[max(0, ty) : min(orig_h, ty + b_chk), max(0, tx) : min(orig_w, tx + int(round(tw * 0.42)))]
        tr_border = frame_bgr[max(0, ty) : min(orig_h, ty + b_chk), max(0, tx + int(round(tw * 0.55))) : min(orig_w, tx + tw)]
        if tl_border.size > 0 and tr_border.size > 0:
            tl_h = cv2.cvtColor(tl_border, cv2.COLOR_BGR2HSV)
            tr_h = cv2.cvtColor(tr_border, cv2.COLOR_BGR2HSV)
            tl_gold = float((((tl_h[:, :, 0] >= 17) & (tl_h[:, :, 0] <= 36) & (tl_h[:, :, 1] >= 120) & (tl_h[:, :, 2] >= 175)).any(axis=0)).mean())
            tr_gold = float((((tr_h[:, :, 0] >= 17) & (tr_h[:, :, 0] <= 36) & (tr_h[:, :, 1] >= 120) & (tr_h[:, :, 2] >= 175)).any(axis=0)).mean())
            chat_top_left_occluded = (tl_gold < 0.55 and tr_gold >= 0.72)

        # Detect if the user clicked '+' on the Left side to open the in-trade Fruit Picker
        # (supports BOTH populated picker tiles AND an empty dark picker when searched fruit has 0 left in bag!)
        left_top = frame_bgr[
            ty + int(round(th * 0.175)) : ty + int(round(th * 0.232)),
            tx + int(round(tw * 0.025)) : tx + int(round(tw * 0.480)),
        ]
        left_picker_open = False
        picker_scrolling = False
        picker_empty_results = False
        picker_query_text = ""
        if left_top.size > 0 and not your_ready:
            lt_hsv = cv2.cvtColor(left_top, cv2.COLOR_BGR2HSV)
            dark_search = float((lt_hsv[:, :, 2] < 88).mean()) >= 0.65
            left_bot = frame_bgr[
                ty + int(round(th * 0.28)) : ty + int(round(th * 0.68)),
                tx + int(round(tw * 0.025)) : tx + int(round(tw * 0.480)),
            ]
            lb_v = (
                cv2.cvtColor(left_bot, cv2.COLOR_BGR2HSV)[:, :, 2]
                if left_bot.size > 0
                else np.empty((0,), dtype=np.uint8)
            )
            has_picker_tiles = lb_v.size > 0 and float(lb_v.mean()) >= 88.0
            has_yline = 0.0
            if dark_search and (chat_top_left_occluded or not has_picker_tiles):
                yl = frame_bgr[
                    ty + int(round(th * 0.226)) : ty + int(round(th * 0.248)),
                    tx + int(round(tw * 0.025)) : tx + int(round(tw * 0.480)),
                ]
                if yl.size > 0:
                    yl_hsv = cv2.cvtColor(yl, cv2.COLOR_BGR2HSV)
                    has_yline = float(
                        (
                            (yl_hsv[:, :, 0] >= 14)
                            & (yl_hsv[:, :, 0] <= 34)
                            & (yl_hsv[:, :, 1] >= 110)
                            & (yl_hsv[:, :, 2] >= 120)
                        ).mean()
                    )
            has_empty_search = False
            if dark_search and not has_picker_tiles and lb_v.size > 0:
                dark_desat = float(((lt_hsv[:, :, 2] < 78) & (lt_hsv[:, :, 1] < 65)).mean())
                if dark_desat >= 0.58 and has_yline >= 0.04 and float(np.percentile(lb_v, 98)) <= 56.0:
                    has_empty_search = True
            if chat_top_left_occluded:
                left_picker_open = dark_search and (has_yline >= 0.04) and (has_picker_tiles or has_empty_search)
            else:
                left_picker_open = dark_search and (has_picker_tiles or has_empty_search)
            picker_empty_results = bool(left_picker_open and has_empty_search and not has_picker_tiles)
            if picker_empty_results and self.enable_ocr:
                q_crop = frame_bgr[
                    ty + int(round(th * 0.173)) : ty + int(round(th * 0.233)),
                    tx + int(round(tw * 0.055)) : tx + int(round(tw * 0.460)),
                ]
                ocr = self._get_ocr() if sync_ocr else self._ocr
                if q_crop.size > 0 and ocr is not None and self._ocr_lock.acquire(blocking=sync_ocr):
                    try:
                        up_q = cv2.resize(
                            q_crop,
                            (q_crop.shape[1] * 2, q_crop.shape[0] * 2),
                            interpolation=cv2.INTER_CUBIC,
                        )
                        rec_q, _ = ocr(up_q, use_det=False, use_cls=False, use_rec=True)
                        if rec_q:
                            picker_query_text = " ".join(str(r[0]) for r in rec_q if r).strip()
                    except Exception:
                        pass
                    finally:
                        self._ocr_lock.release()
            if left_picker_open and left_bot.size > 0:
                try:
                    p_gray = cv2.cvtColor(left_bot, cv2.COLOR_BGR2GRAY)
                    p_thumb = cv2.resize(p_gray, (32, 24), interpolation=cv2.INTER_AREA).astype(np.float32)
                    if self._prev_picker_thumb is not None:
                        p_diff = float(np.mean(np.abs(p_thumb - self._prev_picker_thumb)))
                        if p_diff >= 4.5:
                            picker_scrolling = True
                    self._prev_picker_thumb = p_thumb
                except Exception:
                    pass
            else:
                self._prev_picker_thumb = None
        else:
            self._prev_picker_thumb = None

        # Detect Blox Fruits red top storage-full error toast (non-blocking in live mode -> <0.5ms!)
        blocked_slug, receiver_cap = self.detect_trade_error_toast(frame_bgr, sync=sync_ocr)

        # Read bottom-left 'Value: $X' (stays visible even while + Search picker is open!)
        vy0 = max(0, ty + int(round(th * 0.815)))
        vy1 = min(orig_h, ty + int(round(th * 0.892)))
        v_strip = frame_bgr[vy0:vy1, max(0, tx + int(round(tw * 0.020))) : min(orig_w, tx + int(round(tw * 0.415)))]
        your_live_beli = self._read_live_beli_strip(v_strip, sync=sync_ocr)

        detections: list[DetectedFruit] = []
        occupied_count = 0

        for row_i, sy in enumerate(row_ys):
            for col_i, sx in enumerate(col_xs):
                # Skip scanning Left slots while the in-trade Search/Fruit-Picker menu covers them!
                if left_picker_open and col_i < 2:
                    continue
                x0, y0 = max(0, sx), max(0, sy)
                x1, y1 = min(orig_w, sx + slot_w), min(orig_h, sy + slot_h)
                raw_slot = frame_bgr[y0:y1, x0:x1]
                side_is_ready = (your_ready or their_ready) if (your_ready and their_ready) else (your_ready if col_i < 2 else their_ready)
                allow_chat_dim = bool(chat_top_left_occluded and col_i < 2 and row_i == 0)
                slot = self._prepare_trade_slot(raw_slot, side_ready=side_is_ready, allow_dimmed=allow_chat_dim)
                if slot is None:
                    continue
                occupied_count += 1
                ox, oy, ow, oh = x0, y0, x1 - x0, y1 - y0

                # Trade slots NEVER have a stack quantity (qty is always 1).
                # Use stricter 0.96 cosine threshold because all Trade slots share ~75% identical
                # green-top / white-bg / pink-bottom layout (prevents Love <-> Control cross-hits!).
                card_feat, qty_feat, _ = _card_features(slot)
                cached = self._cache_lookup(card_feat, qty_feat, has_qty=False, card_thresh=0.96)
                if cached is not None:
                    detections.append(
                        DetectedFruit(
                            bbox=(ox, oy, ow, oh),
                            item=cached.item,
                            quantity=1,
                            confidence=cached.confidence,
                            method=cached.method,
                            raw_ocr=cached.raw_ocr,
                        )
                    )
                    continue

                if sync_ocr and self.enable_ocr:
                    ocr_item, ocr_conf, raw_ocr = self.read_trade_slot_ocr(slot)
                    vis_item, vis_conf = (
                        (None, 0.0) if (ocr_item is not None and ocr_conf >= 0.85) else self.match_trade_slot_visual(slot)
                    )
                    item, conf, method = self._fuse(vis_item, vis_conf, ocr_item, ocr_conf)
                    if item is not None:
                        self._cache_put(card_feat, qty_feat, False, item, 1, conf, method, raw_ocr)
                        detections.append(
                            DetectedFruit(
                                bbox=(ox, oy, ow, oh),
                                item=item,
                                quantity=1,
                                confidence=conf,
                                method=method,
                                raw_ocr=raw_ocr,
                            )
                        )
                else:
                    if self.enable_ocr:
                        with self._lock:
                            if not self._is_pending(card_feat, qty_feat, False):
                                try:
                                    self._ocr_queue.put_nowait((card_feat, qty_feat, False, slot.copy(), True))
                                    self._pending_feats.append((card_feat, qty_feat, False))
                                except queue.Full:
                                    pass
                    # Instant Frame-1 Trade ML prediction (<0.3ms!) while fast rec-only OCR confirms (~32ms)
                    with self._lock:
                        tml = self.trade_ml
                    if tml.is_loaded:
                        t_item, t_prob = tml.predict_item(slot, self.catalog)
                        if t_item is not None and t_prob >= 0.60:
                            detections.append(
                                DetectedFruit(
                                    bbox=(ox, oy, ow, oh),
                                    item=t_item,
                                    quantity=1,
                                    confidence=t_prob,
                                    method="visual-live",
                                )
                            )

        self.last_raw_box_count = occupied_count
        return FrameAnalysis(
            detections=detections,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            frame_size=(orig_w, orig_h),
            active_tab="trade",
            trade_split_x=split_x,
            trade_box=trade_box,
            left_picker_open=left_picker_open,
            picker_scrolling=picker_scrolling,
            picker_empty_results=picker_empty_results,
            picker_query_text=picker_query_text,
            blocked_trade_fruit=blocked_slug,
            receiver_capacity=receiver_cap,
            red_toast_visible=self.last_red_toast_visible,
            receiver_full_toast=self.last_receiver_full_toast,
            your_ready=your_ready,
            their_ready=their_ready,
            your_live_beli=your_live_beli,
        )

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
            return "single_page"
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
            sub_boxes = self.find_card_boxes(frame_bgr[ry0:ry1, rx0:rx1])
            boxes = [(bx + rx0, by + ry0, bw, bh) for (bx, by, bw, bh) in sub_boxes]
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


@dataclass
class _TrackedCard:
    detection: DetectedFruit
    card_feat: np.ndarray | None = None
    qty_feat: np.ndarray | None = None
    has_qty: bool = False
    missed_frames: int = 0


class DetectionStabilizer:
    """
    Temporal anti-flicker & slot-locking filter:
    - Locks OCR/hybrid verified cards by perceptual feature so transient visual-live guesses
      or slight brightness/animation changes NEVER flip a card's fruit or reset its quantity!
    - Clears immediately when Inventory / Trade panel closes or scrolls to different cards.
    """

    def __init__(self, grace_frames: int = 4, jitter_px: int = 6) -> None:
        self.grace_frames = grace_frames
        self.jitter_px = jitter_px
        self._tracks: list[_TrackedCard] = []
        self._prev_thumb: np.ndarray | None = None
        self._zero_streak: int = 0
        self.last_frame_diff: float = 0.0
        # Temporal trade-window lock (prevents 1-frame Trade <-> Inventory HUD flicker!)
        self._last_trade_box: tuple[int, int, int, int] | None = None
        self._last_trade_split_x: float = 0.0
        self._trade_miss_streak: int = 0

    def reset(self) -> None:
        self._tracks.clear()
        self._prev_thumb = None
        self._zero_streak = 0
        self.last_frame_diff = 0.0
        self._last_trade_box = None
        self._last_trade_split_x = 0.0
        self._trade_miss_streak = 0

    @staticmethod
    def _extract_slot_feats(
        frame_bgr: np.ndarray, bbox: tuple[int, int, int, int]
    ) -> tuple[np.ndarray | None, np.ndarray | None, bool]:
        fh, fw = frame_bgr.shape[:2]
        x, y, w, h = bbox
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(fw, x + w), min(fh, y + h)
        if x1 - x0 < 16 or y1 - y0 < 16:
            return None, None, False
        return _card_features(frame_bgr[y0:y1, x0:x1])

    @staticmethod
    def _same_card_pixels(
        tr: _TrackedCard,
        new_c: np.ndarray | None,
        new_q: np.ndarray | None,
        new_hq: bool,
    ) -> bool:
        if tr.card_feat is None or tr.qty_feat is None or new_c is None or new_q is None:
            return False
        if tr.has_qty != new_hq:
            return False
        c_sim = float(np.dot(tr.card_feat, new_c))
        if c_sim < 0.89:
            return False
        if not new_hq:
            return True
        q_sim = float(np.dot(tr.qty_feat, new_q))
        return q_sim >= 0.86

    def update(self, frame_bgr: np.ndarray, raw: FrameAnalysis) -> FrameAnalysis:
        fh, fw = frame_bgr.shape[:2]
        sy = max(1, fh // 36)
        sx = max(1, fw // 64)
        thumb = frame_bgr[::sy, ::sx, 1].astype(np.float32)

        if self._prev_thumb is not None and self._prev_thumb.shape == thumb.shape:
            diff = float(np.abs(thumb - self._prev_thumb).mean())
        else:
            diff = 0.0
        self._prev_thumb = thumb
        self.last_frame_diff = diff

        # Instant clear when user switches to a non-Treasure tab (Wardrobe/Backpack/Stash/Build)!
        if raw.active_tab in {"wardrobe", "backpack", "stash", "build"}:
            self._tracks.clear()
            self._zero_streak = 0
            self._last_trade_box = None
            self._trade_miss_streak = 0
            return raw

        # Temporal Trade-Window Lock (eliminates Trade <-> Inventory HUD flicker on brief blinks!)
        eff_tab = raw.active_tab
        eff_trade_box = raw.trade_box
        eff_split_x = raw.trade_split_x

        if raw.active_tab == "trade" and raw.trade_box is not None:
            # Lock trade_box firmly across Pass-A <-> Pass-B switches (up to 48px pos / 72px size)
            # so docked Top Banner & Right Advisor NEVER jump back and forth!
            if self._last_trade_box is not None:
                px, py, pw, ph = self._last_trade_box
                nx, ny, nw, nh = raw.trade_box
                if (
                    abs(nx - px) <= 48
                    and abs(ny - py) <= 48
                    and abs(nw - pw) <= 72
                    and abs(nh - ph) <= 72
                ):
                    eff_trade_box = self._last_trade_box
                    eff_split_x = self._last_trade_split_x
            self._last_trade_box = eff_trade_box
            self._last_trade_split_x = eff_split_x
            self._trade_miss_streak = 0
        elif self._last_trade_box is not None:
            if raw.active_tab == "treasure":
                self._last_trade_box = None
                self._trade_miss_streak = 0
            else:
                self._trade_miss_streak += 1
                # Hold Trade mode cleanly during brief 1-4 frame blinks / hover / add-fruit popup
                if diff < 14.0 and self._trade_miss_streak <= 5:
                    eff_tab = "trade"
                    eff_trade_box = self._last_trade_box
                    eff_split_x = self._last_trade_split_x
                else:
                    self._last_trade_box = None
                    self._trade_miss_streak = 0

        # Instant clear when Inventory / Trade panel closes:
        if len(raw.detections) == 0 and eff_tab != "trade":
            self._zero_streak += 1
            if diff >= 6.5 or self._zero_streak >= 3 or (len(self._tracks) >= 3 and diff >= 3.5):
                self._tracks.clear()
                return FrameAnalysis(
                    detections=[],
                    elapsed_ms=raw.elapsed_ms,
                    frame_size=raw.frame_size,
                    active_tab=eff_tab,
                    trade_split_x=eff_split_x,
                    trade_box=eff_trade_box,
                )
        else:
            self._zero_streak = 0

        used_tracks: set[int] = set()
        next_tracks: list[_TrackedCard] = []

        for det in raw.detections:
            new_c, new_q, new_hq = self._extract_slot_feats(frame_bgr, det.bbox)

            best_idx = -1
            best_iou = 0.0
            for idx, tr in enumerate(self._tracks):
                if idx in used_tracks:
                    continue
                ov = _iou(det.bbox, tr.detection.bbox)
                if ov > best_iou:
                    best_iou = ov
                    best_idx = idx

            if best_idx >= 0 and best_iou >= 0.45:
                used_tracks.add(best_idx)
                tr = self._tracks[best_idx]
                prev = tr.detection

                px, py, pw, ph = prev.bbox
                nx, ny, nw, nh = det.bbox
                if (
                    abs(nx - px) <= self.jitter_px
                    and abs(ny - py) <= self.jitter_px
                    and abs(nw - pw) <= self.jitter_px
                    and abs(nh - ph) <= self.jitter_px
                ):
                    stable_bbox = prev.bbox
                else:
                    stable_bbox = det.bbox

                same_pixels = self._same_card_pixels(tr, new_c, new_q, new_hq)
                prev_verified = prev.method in {"hybrid", "ocr"}
                new_verified = det.method in {"hybrid", "ocr"}

                if prev_verified and not new_verified and same_pixels:
                    merged = DetectedFruit(
                        bbox=stable_bbox,
                        item=prev.item,
                        quantity=prev.quantity,
                        confidence=prev.confidence,
                        method=prev.method,
                        raw_ocr=prev.raw_ocr,
                    )
                    next_tracks.append(
                        _TrackedCard(
                            detection=merged,
                            card_feat=tr.card_feat,
                            qty_feat=tr.qty_feat,
                            has_qty=tr.has_qty,
                            missed_frames=0,
                        )
                    )
                elif not prev_verified and not new_verified and same_pixels and prev.confidence >= det.confidence - 0.04:
                    merged = DetectedFruit(
                        bbox=stable_bbox,
                        item=prev.item,
                        quantity=prev.quantity,
                        confidence=prev.confidence,
                        method=prev.method,
                        raw_ocr=prev.raw_ocr,
                    )
                    next_tracks.append(
                        _TrackedCard(
                            detection=merged,
                            card_feat=tr.card_feat,
                            qty_feat=tr.qty_feat,
                            has_qty=tr.has_qty,
                            missed_frames=0,
                        )
                    )
                else:
                    merged = DetectedFruit(
                        bbox=stable_bbox,
                        item=det.item,
                        quantity=det.quantity,
                        confidence=det.confidence,
                        method=det.method,
                        raw_ocr=det.raw_ocr,
                    )
                    next_tracks.append(
                        _TrackedCard(
                            detection=merged,
                            card_feat=new_c,
                            qty_feat=new_q,
                            has_qty=new_hq,
                            missed_frames=0,
                        )
                    )
            else:
                next_tracks.append(
                    _TrackedCard(
                        detection=det,
                        card_feat=new_c,
                        qty_feat=new_q,
                        has_qty=new_hq,
                        missed_frames=0,
                    )
                )

        # Keep recently-seen cards alive during brief cursor hover / animation / lighting shifts
        # whenever the pixels at that slot STILL match the locked card (drops immediately on scroll/close!)
        for idx, tr in enumerate(self._tracks):
            if idx in used_tracks:
                continue
            if tr.missed_frames + 1 <= self.grace_frames:
                if all(_iou(tr.detection.bbox, nt.detection.bbox) < 0.35 for nt in next_tracks):
                    cur_c, cur_q, cur_hq = self._extract_slot_feats(frame_bgr, tr.detection.bbox)
                    if self._same_card_pixels(tr, cur_c, cur_q, cur_hq) or (diff < 12.0 and tr.missed_frames == 0):
                        next_tracks.append(
                            _TrackedCard(
                                detection=tr.detection,
                                card_feat=tr.card_feat,
                                qty_feat=tr.qty_feat,
                                has_qty=tr.has_qty,
                                missed_frames=tr.missed_frames + 1,
                            )
                        )

        self._tracks = next_tracks
        stable_dets = [t.detection for t in self._tracks]
        # Preserve scanner metadata added to FrameAnalysis; rebuilding the object field-by-field
        # silently dropped picker_empty_results / picker_query_text and disabled bag sync.
        return replace(
            raw,
            detections=stable_dets,
            active_tab=eff_tab,
            trade_split_x=eff_split_x,
            trade_box=eff_trade_box,
            picker_scrolling=bool(getattr(raw, "picker_scrolling", False)),
            picker_empty_results=bool(getattr(raw, "picker_empty_results", False)),
            picker_query_text=str(getattr(raw, "picker_query_text", "") or ""),
        )
