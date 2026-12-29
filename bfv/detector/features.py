from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from ..models import FruitItem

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
