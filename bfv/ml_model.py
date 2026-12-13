from __future__ import annotations

import json
import random
import time
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np

from .models import FruitItem
from .scraper import PriceCatalog

# Authentic Blox Fruits card background gradients (BGR: top_color, bottom_color, border_color)
RARITY_PALETTES: dict[str, list[tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]]] = {
    "Mythical": [
        ((38, 34, 178), (24, 18, 128), (64, 58, 224)),
        ((46, 36, 196), (26, 20, 140), (74, 62, 238)),
    ],
    "Legendary": [
        ((172, 42, 168), (112, 22, 118), (218, 74, 214)),
        ((188, 52, 145), (124, 28, 102), (230, 82, 186)),
    ],
    "Rare": [
        ((198, 92, 36), (132, 54, 18), (235, 134, 68)),
        ((182, 74, 32), (118, 44, 16), (222, 116, 62)),
    ],
    "Uncommon": [
        ((178, 136, 52), (112, 82, 28), (214, 174, 88)),
        ((106, 158, 56), (62, 104, 30), (146, 196, 88)),
    ],
    "Common": [
        ((118, 116, 120), (74, 72, 78), (154, 152, 158)),
        ((104, 104, 108), (64, 64, 70), (142, 142, 148)),
    ],
    "Gamepass": [
        ((44, 148, 206), (24, 88, 142), (82, 186, 236)),
        ((148, 54, 144), (88, 28, 92), (188, 92, 184)),
        ((66, 68, 76), (38, 40, 48), (112, 114, 124)),
    ],
    "Limited": [
        ((38, 34, 178), (24, 18, 128), (64, 58, 224)),
        ((172, 42, 168), (112, 22, 118), (218, 74, 214)),
        ((198, 92, 36), (132, 54, 18), (235, 134, 68)),
        ((46, 142, 198), (24, 84, 134), (86, 182, 232)),
        ((118, 116, 120), (74, 72, 78), (154, 152, 158)),
    ],
}

FEATURE_DIM = 800 + 96 + 192 + 288  # 1,376 dims


def _compute_hog_48(gray_48: np.ndarray) -> np.ndarray:
    """Fast pure-NumPy/OpenCV 48x48 HOG (6x6 cells of 8x8px, 8 bins, 2x2 L2 block norm -> 800 dims)."""
    gx = cv2.Sobel(gray_48, cv2.CV_32F, 1, 0, ksize=1)
    gy = cv2.Sobel(gray_48, cv2.CV_32F, 0, 1, ksize=1)
    mag = np.sqrt(gx * gx + gy * gy)
    # Unsigned orientation [0, pi) quantized into 8 bins
    ang = (np.arctan2(gy, gx) % np.pi) * (8.0 / np.pi)
    b0 = np.floor(ang).astype(np.int32) % 8
    b1 = (b0 + 1) % 8
    w1 = ang - np.floor(ang)
    w0 = 1.0 - w1

    # Reshape into 6x6 grid of 8x8 cells -> (6, 6, 64)
    mag_c = mag.reshape(6, 8, 6, 8).transpose(0, 2, 1, 3).reshape(6, 6, 64)
    b0_c = b0.reshape(6, 8, 6, 8).transpose(0, 2, 1, 3).reshape(6, 6, 64)
    b1_c = b1.reshape(6, 8, 6, 8).transpose(0, 2, 1, 3).reshape(6, 6, 64)
    w0_c = (mag_c * w0.reshape(6, 8, 6, 8).transpose(0, 2, 1, 3).reshape(6, 6, 64))
    w1_c = (mag_c * w1.reshape(6, 8, 6, 8).transpose(0, 2, 1, 3).reshape(6, 6, 64))

    hist = np.zeros((6, 6, 8), dtype=np.float32)
    for k in range(8):
        hist[:, :, k] = np.where(b0_c == k, w0_c, 0.0).sum(axis=2) + np.where(b1_c == k, w1_c, 0.0).sum(axis=2)

    # 2x2 overlapping block normalization -> 5x5x32 = 800 dims
    blocks = np.concatenate(
        [hist[:-1, :-1, :], hist[:-1, 1:, :], hist[1:, :-1, :], hist[1:, 1:, :]],
        axis=2,
    )
    norms = np.sqrt((blocks * blocks).sum(axis=2, keepdims=True) + 1e-5)
    blocks = np.minimum(blocks / norms, 0.25)
    blocks /= np.sqrt((blocks * blocks).sum(axis=2, keepdims=True) + 1e-5)
    return blocks.reshape(-1).astype(np.float32)


def _l2_norm(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    if n > 1e-6:
        return v / n
    return v


def extract_card_features(card_bgr: np.ndarray) -> np.ndarray:
    """
    Extract a rich 1,376-dim illumination-robust visual feature vector from a fruit card (<0.2ms):
      1. Multi-block HOG (800 dims)  -> fruit silhouette, edges, horns, flames, face geometry
      2. 4x4 Spatial CIELAB mean/std (96 dims) -> spatial color & contrast layout
      3. 2x2 Quadrant HSV H-S hist (192 dims) -> multi-tone fruit color distribution
      4. 12x12 Spatial LAB chromaticity A/B (288 dims) -> background-lighting-invariant color map
    """
    if card_bgr is None or card_bgr.size == 0:
        return np.zeros(FEATURE_DIM, dtype=np.float32)

    h, w = card_bgr.shape[:2]
    # Focus on the inner icon area while keeping margin for varied box crops
    inner = card_bgr[
        int(h * 0.08) : max(2, int(h * 0.90)),
        int(w * 0.08) : max(2, int(w * 0.92)),
    ]
    if inner.size == 0:
        inner = card_bgr

    # 1) HOG on 48x48 grayscale (800 dims)
    gray_48 = cv2.cvtColor(
        cv2.resize(inner, (48, 48), interpolation=cv2.INTER_AREA),
        cv2.COLOR_BGR2GRAY,
    )
    hog_feat = _l2_norm(_compute_hog_48(gray_48)) * 1.15

    # Center icon crop (excludes top "Blox Fruit" and bottom name/qty text)
    core = card_bgr[
        int(h * 0.14) : max(2, int(h * 0.82)),
        int(w * 0.10) : max(2, int(w * 0.90)),
    ]
    if core.size == 0:
        core = inner

    core_32 = cv2.resize(core, (32, 32), interpolation=cv2.INTER_AREA)
    lab_32 = cv2.cvtColor(core_32, cv2.COLOR_BGR2LAB).astype(np.float32)

    # 2) 4x4 spatial LAB mean + std (16 * 6 = 96 dims)
    cells = lab_32.reshape(4, 8, 4, 8, 3).transpose(0, 2, 1, 3, 4).reshape(16, 64, 3)
    c_mean = (cells.mean(axis=1) - 128.0) / 64.0
    c_std = cells.std(axis=1) / 64.0
    lab_grid = np.concatenate([c_mean, c_std], axis=1).reshape(-1).astype(np.float32)
    lab_grid = _l2_norm(lab_grid) * 0.95

    # 3) 2x2 Quadrant HSV H-S histogram (4 * 12 * 4 = 192 dims)
    hsv_32 = cv2.cvtColor(core_32, cv2.COLOR_BGR2HSV)
    q_hists = []
    for qy in (0, 16):
        for qx in (0, 16):
            quad = hsv_32[qy : qy + 16, qx : qx + 16]
            qh = cv2.calcHist([quad], [0, 1], None, [12, 4], [0, 180, 0, 256]).reshape(-1)
            q_hists.append(qh)
    hsv_quad = np.concatenate(q_hists).astype(np.float32)
    hsv_quad = _l2_norm(hsv_quad) * 0.90

    # 4) 12x12 Spatial LAB chromaticity (A & B channels = 288 dims, brightness-invariant!)
    lab_12 = cv2.cvtColor(
        cv2.resize(core, (12, 12), interpolation=cv2.INTER_AREA),
        cv2.COLOR_BGR2LAB,
    ).astype(np.float32)
    ab_map = (lab_12[:, :, 1:3] - 128.0).reshape(-1)
    ab_map = _l2_norm(ab_map) * 1.00

    feat = np.concatenate([hog_feat, lab_grid, hsv_quad, ab_map]).astype(np.float32)
    return _l2_norm(feat)


# ------------------------------------------------------------------
# Authentic Blox Fruits Card Synthesizer (for ML training on all 93 items)
# ------------------------------------------------------------------
def _crop_icon_rgba(rgba: np.ndarray) -> np.ndarray:
    alpha = rgba[:, :, 3]
    ys, xs = np.where(alpha > 20)
    if len(xs) == 0 or len(ys) == 0:
        return rgba
    return rgba[int(ys.min()) : int(ys.max()) + 1, int(xs.min()) : int(xs.max()) + 1]


def _render_card_bg(size: int, top_bgr: tuple[int, int, int], bot_bgr: tuple[int, int, int], border_bgr: tuple[int, int, int], rng: random.Random) -> np.ndarray:
    t = np.linspace(0.0, 1.0, size, dtype=np.float32)[:, None, None]
    c0 = np.array(top_bgr, dtype=np.float32) + rng.uniform(-14, 14)
    c1 = np.array(bot_bgr, dtype=np.float32) + rng.uniform(-14, 14)
    grad = np.clip((1.0 - t) * c0 + t * c1, 0, 255)
    bg = np.repeat(grad, size, axis=1).astype(np.uint8)

    # Subtle radial center glow like Blox Fruits cards
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    dist = np.sqrt(((xx - size * 0.5) / (size * 0.65)) ** 2 + ((yy - size * 0.5) / (size * 0.65)) ** 2)
    vig = np.clip(1.12 - 0.35 * dist, 0.72, 1.15)[:, :, None]
    bg = np.clip(bg.astype(np.float32) * vig, 0, 255).astype(np.uint8)

    # Crisp colored inner border
    b_col = tuple(int(np.clip(c + rng.randint(-12, 12), 0, 255)) for c in border_bgr)
    thick = max(2, int(round(size * 0.025)))
    cv2.rectangle(bg, (thick, thick), (size - thick - 1, size - thick - 1), b_col, thick)
    return bg


def synthesize_card_sample(
    item: FruitItem,
    icon_rgba: np.ndarray,
    rng: random.Random,
) -> np.ndarray:
    """Generate a realistic augmented Blox Fruits inventory/trade card image."""
    size = rng.choice([120, 148, 180, 220])
    palettes = RARITY_PALETTES.get(item.rarity, RARITY_PALETTES["Limited"])
    # 15% of the time sample a random palette (handles trade slot backgrounds / dark UI / hover tint)
    if rng.random() < 0.15:
        all_p = [p for plist in RARITY_PALETTES.values() for p in plist]
        top_bgr, bot_bgr, border_bgr = rng.choice(all_p)
    else:
        top_bgr, bot_bgr, border_bgr = rng.choice(palettes)

    card = _render_card_bg(size, top_bgr, bot_bgr, border_bgr, rng)

    # Composite fruit icon with realistic scale + position jitter
    ih, iw = icon_rgba.shape[:2]
    icon_scale = rng.uniform(0.70, 0.90) * size / float(max(ih, iw))
    nw = max(12, int(round(iw * icon_scale)))
    nh = max(12, int(round(ih * icon_scale)))
    interp = cv2.INTER_AREA if icon_scale < 1.0 else cv2.INTER_LINEAR
    rz = cv2.resize(icon_rgba, (nw, nh), interpolation=interp)

    cx = size // 2 + int(round(rng.uniform(-0.055, 0.055) * size))
    cy = int(round(size * rng.uniform(0.47, 0.54)))
    x0 = cx - nw // 2
    y0 = cy - nh // 2

    # Clip to canvas safely
    sx0, sy0 = max(0, -x0), max(0, -y0)
    dx0, dy0 = max(0, x0), max(0, y0)
    dx1, dy1 = min(size, x0 + nw), min(size, y0 + nh)
    cw, ch = dx1 - dx0, dy1 - dy0
    if cw > 0 and ch > 0:
        sub = rz[sy0 : sy0 + ch, sx0 : sx0 + cw]
        alpha = (sub[:, :, 3:4].astype(np.float32) / 255.0)
        fg = sub[:, :, :3].astype(np.float32)
        bg = card[dy0:dy1, dx0:dx1].astype(np.float32)
        card[dy0:dy1, dx0:dx1] = np.clip(fg * alpha + bg * (1.0 - alpha), 0, 255).astype(np.uint8)

    # Authentic white-with-black-outline card text overlays
    font = cv2.FONT_HERSHEY_SIMPLEX
    f_scale_top = size / 340.0
    if rng.random() < 0.85:
        tx, ty = int(size * 0.06), int(size * 0.14)
        cv2.putText(card, "Blox Fruit", (tx, ty), font, f_scale_top, (15, 15, 15), max(2, int(size * 0.022)), cv2.LINE_AA)
        cv2.putText(card, "Blox Fruit", (tx, ty), font, f_scale_top, (245, 245, 248), max(1, int(size * 0.011)), cv2.LINE_AA)

    if rng.random() < 0.88:
        name_txt = item.name[:14]
        f_scale_name = size / 270.0
        (tw, th), _ = cv2.getTextSize(name_txt, font, f_scale_name, max(1, int(size * 0.012)))
        nx = max(int(size * 0.25), size - tw - int(size * 0.05))
        ny = int(size * 0.93)
        cv2.putText(card, name_txt, (nx, ny), font, f_scale_name, (12, 12, 12), max(2, int(size * 0.025)), cv2.LINE_AA)
        cv2.putText(card, name_txt, (nx, ny), font, f_scale_name, (248, 248, 252), max(1, int(size * 0.012)), cv2.LINE_AA)

    if rng.random() < 0.55:
        qty_txt = str(rng.choice([2, 3, 4, 5, 6, 7, 8, 9, 12]))
        f_scale_q = size / 280.0
        qx, qy = int(size * 0.06), int(size * 0.93)
        cv2.putText(card, qty_txt, (qx, qy), font, f_scale_q, (12, 12, 12), max(2, int(size * 0.025)), cv2.LINE_AA)
        cv2.putText(card, qty_txt, (qx, qy), font, f_scale_q, (250, 250, 252), max(1, int(size * 0.012)), cv2.LINE_AA)

    # Simulate slight crop jitter (border trimmed/expanded by up to 4%)
    if rng.random() < 0.70:
        m = int(size * rng.uniform(0.0, 0.045))
        if m > 0:
            x1 = rng.randint(0, m)
            y1 = rng.randint(0, m)
            x2 = size - rng.randint(0, m)
            y2 = size - rng.randint(0, m)
            if x2 - x1 > 40 and y2 - y1 > 40:
                card = card[y1:y2, x1:x2]

    # Photometric augmentations: brightness, contrast, hover glow, downscale blur, sensor noise
    alpha_c = rng.uniform(0.84, 1.18)
    beta_b = rng.uniform(-24.0, 24.0)
    card = np.clip(card.astype(np.float32) * alpha_c + beta_b, 0, 255).astype(np.uint8)

    if rng.random() < 0.30:
        card = cv2.GaussianBlur(card, (3, 3), rng.uniform(0.3, 0.9))
    if rng.random() < 0.35:
        noise = np.random.default_rng(rng.randint(0, 10_000_000)).integers(-6, 7, card.shape)
        card = np.clip(card.astype(np.int16) + noise, 0, 255).astype(np.uint8)

    return card


BG_SLUG = "__background__"
QTY_FEATURE_DIM = 400 + 400 + 4  # 804 dims (centered 20x20 digit mask + 20x20 Sobel + 4 geometry stats)
QTY_CLASSES = list(range(1, 21))  # 1 (no digit) .. 20


def synthesize_background_sample(rng: random.Random) -> np.ndarray:
    """Generate diverse Hard Negative non-fruit patches (3D walls, sky, buttons, UI, hotbar)."""
    size = rng.choice([120, 148, 180])
    kind = rng.randint(0, 5)
    if kind == 0:
        # Solid/gradient 3D wall, grass, sky, ocean, or dark panel
        c0 = np.array([rng.randint(15, 235), rng.randint(15, 235), rng.randint(15, 235)], dtype=np.float32)
        c1 = np.clip(c0 + np.array([rng.randint(-45, 45) for _ in range(3)]), 0, 255)
        t = np.linspace(0.0, 1.0, size, dtype=np.float32)[:, None, None]
        img = np.repeat((1.0 - t) * c0 + t * c1, size, axis=1).astype(np.uint8)
    elif kind == 1:
        # Roblox HUD button / hotbar / sidebar tab with border & random text
        c0 = tuple(rng.randint(25, 220) for _ in range(3))
        c1 = tuple(int(np.clip(v + rng.randint(-30, 30), 0, 255)) for v in c0)
        b_col = tuple(rng.randint(40, 245) for _ in range(3))
        img = _render_card_bg(size, c0, c1, b_col, rng)
        txt = rng.choice(["Items", "Shop", "Menu", "Stats", "Quest", "Safe", "Backpack", "Wardrobe", "1", "2", "3", "4"])
        cv2.putText(img, txt, (int(size * 0.12), int(size * 0.62)), cv2.FONT_HERSHEY_SIMPLEX, size / 240.0, (240, 240, 240), 2, cv2.LINE_AA)
    elif kind == 2:
        # 3D room architecture: walls + window/door rectangles
        bg_c = tuple(rng.randint(35, 195) for _ in range(3))
        img = np.full((size, size, 3), bg_c, dtype=np.uint8)
        for _ in range(rng.randint(2, 5)):
            x0, y0 = rng.randint(0, size // 2), rng.randint(0, size // 2)
            x1, y1 = rng.randint(x0 + 16, size), rng.randint(y0 + 16, size)
            col = tuple(rng.randint(20, 235) for _ in range(3))
            cv2.rectangle(img, (x0, y0), (x1, y1), col, -1)
    elif kind == 3:
        # Textured random noise / foliage / water surface
        np_rng = np.random.default_rng(rng.randint(0, 10_000_000))
        base = np_rng.integers(20, 220, (size // 4, size // 4, 3), dtype=np.uint8)
        img = cv2.resize(base, (size, size), interpolation=cv2.INTER_LINEAR)
    elif kind == 4:
        # Empty colored rarity card (no fruit icon inside — simulates empty trade/inventory slot!)
        all_p = [p for plist in RARITY_PALETTES.values() for p in plist]
        top_bgr, bot_bgr, border_bgr = rng.choice(all_p)
        img = _render_card_bg(size, top_bgr, bot_bgr, border_bgr, rng)
    else:
        # High-contrast lines / diagonal shapes / chat box fragments
        img = np.full((size, size, 3), rng.randint(20, 80), dtype=np.uint8)
        for _ in range(rng.randint(3, 8)):
            p1 = (rng.randint(0, size), rng.randint(0, size))
            p2 = (rng.randint(0, size), rng.randint(0, size))
            col = tuple(rng.randint(50, 250) for _ in range(3))
            cv2.line(img, p1, p2, col, rng.randint(2, 10))
            if rng.random() < 0.5:
                cv2.circle(img, p1, rng.randint(8, size // 3), col, -1)

    if rng.random() < 0.4:
        img = cv2.GaussianBlur(img, (3, 3), rng.uniform(0.4, 1.2))
    return img


def augment_real_sample(card_bgr: np.ndarray, rng: random.Random) -> np.ndarray:
    """Create mild realistic variations of an actual Roblox screenshot card crop."""
    h, w = card_bgr.shape[:2]
    out = card_bgr.copy()
    if rng.random() < 0.75 and min(h, w) > 50:
        m = max(1, int(min(h, w) * 0.04))
        x1, y1 = rng.randint(0, m), rng.randint(0, m)
        x2, y2 = w - rng.randint(0, m), h - rng.randint(0, m)
        if x2 - x1 > 32 and y2 - y1 > 32:
            out = out[y1:y2, x1:x2]
    alpha_c = rng.uniform(0.88, 1.14)
    beta_b = rng.uniform(-18.0, 18.0)
    out = np.clip(out.astype(np.float32) * alpha_c + beta_b, 0, 255).astype(np.uint8)
    if rng.random() < 0.30:
        out = cv2.GaussianBlur(out, (3, 3), 0.5)
    return out


# ------------------------------------------------------------------
# Lightweight Softmax Neural Classifier (Pure NumPy, <0.2ms inference)
# ------------------------------------------------------------------
class FruitMLClassifier:
    """
    Trained multi-class ML classifier for Blox Fruits cards.
    - Warm-started with globally optimal L2-Regularized Ridge Regression,
      then fine-tuned with AdamW Cross-Entropy Softmax for sharp calibrated probabilities.
    - Inference is a single (1376,) @ (1376, C) matmul (~0.02ms) + feature extract (~0.18ms).
    """

    def __init__(self, model_path: Path | str = "cache/fruit_ml_model.npz") -> None:
        self.model_path = Path(model_path)
        self.W: np.ndarray | None = None        # (D, C) float32
        self.b: np.ndarray | None = None        # (C,) float32
        self.feat_mean: np.ndarray | None = None  # (D,) float32
        self.feat_std: np.ndarray | None = None   # (D,) float32
        self.slugs: list[str] = []
        self.meta: dict = {}
        self.is_loaded: bool = False
        self.load()

    def load(self) -> bool:
        if not self.model_path.exists():
            self.is_loaded = False
            return False
        try:
            data = np.load(self.model_path, allow_pickle=False)
            self.W = data["W"].astype(np.float32)
            self.b = data["b"].astype(np.float32)
            self.feat_mean = data["feat_mean"].astype(np.float32)
            self.feat_std = data["feat_std"].astype(np.float32)
            self.slugs = [str(s) for s in data["slugs"]]
            meta_raw = str(data["meta_json"]) if "meta_json" in data else "{}"
            self.meta = json.loads(meta_raw)
            self.is_loaded = (
                self.W.ndim == 2
                and self.W.shape[0] == FEATURE_DIM
                and self.W.shape[1] == len(self.slugs)
                and len(self.slugs) > 0
            )
            return self.is_loaded
        except Exception:
            self.is_loaded = False
            return False

    def save(self) -> None:
        assert self.W is not None and self.b is not None
        assert self.feat_mean is not None and self.feat_std is not None
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.model_path.with_name(self.model_path.stem + "_tmp.npz")
        np.savez_compressed(
            tmp,
            W=self.W.astype(np.float32),
            b=self.b.astype(np.float32),
            feat_mean=self.feat_mean.astype(np.float32),
            feat_std=self.feat_std.astype(np.float32),
            slugs=np.array(self.slugs, dtype="<U64"),
            meta_json=np.array(json.dumps(self.meta, ensure_ascii=False)),
        )
        tmp.replace(self.model_path)

    def predict_topk(self, card_bgr: np.ndarray, k: int = 3) -> list[tuple[str, float]]:
        if not self.is_loaded or self.W is None or self.b is None:
            return []
        feat = extract_card_features(card_bgr)
        x = (feat - self.feat_mean) / self.feat_std  # type: ignore[operator]
        logits = x @ self.W + self.b
        logits = logits - float(logits.max())
        exps = np.exp(logits)
        probs = exps / float(exps.sum() + 1e-9)
        top_k = min(k, len(self.slugs))
        idxs = np.argpartition(probs, -top_k)[-top_k:]
        idxs = idxs[np.argsort(probs[idxs])[::-1]]
        return [(self.slugs[int(i)], float(probs[int(i)])) for i in idxs]

    def predict_item(
        self, card_bgr: np.ndarray, catalog: PriceCatalog
    ) -> tuple[FruitItem | None, float]:
        top = self.predict_topk(card_bgr, k=2)
        if not top:
            return None, 0.0
        slug, prob = top[0]
        # Reject if trained Hard-Negative background class wins or has substantial probability!
        if slug == BG_SLUG:
            return None, 0.0
        for s2, p2 in top:
            if s2 == BG_SLUG and p2 >= 0.30:
                return None, 0.0
        item = catalog.get_by_slug(slug)
        return item, prob

    @classmethod
    def train(
        cls,
        catalog: PriceCatalog,
        model_path: Path | str = "cache/fruit_ml_model.npz",
        samples_dir: Path | str = "cache/training_samples",
        synth_per_class: int = 36,
        epochs: int = 65,
        seed: int = 42,
        verbose: bool = True,
    ) -> tuple[FruitMLClassifier, dict]:
        """
        Train the multi-class FruitMLClassifier on:
          1. Synthetic authentic Roblox cards rendered from ALL cached official icons, AND
          2. Real gameplay/screenshot card crops stored in `samples_dir/<slug>/*.png`.
        """
        t0 = time.perf_counter()
        rng = random.Random(seed)
        np_rng = np.random.default_rng(seed)

        items = [
            it
            for it in catalog.all_items()
            if it.local_icon and Path(it.local_icon).exists()
        ]
        items.sort(key=lambda it: it.slug)
        slugs = [it.slug for it in items] + [BG_SLUG]
        slug_to_idx = {s: i for i, s in enumerate(slugs)}
        bg_idx = slug_to_idx[BG_SLUG]
        n_classes = len(slugs)
        if len(items) == 0:
            raise RuntimeError("No cached fruit icons found in catalog; sync prices/icons first.")

        X_train_list: list[np.ndarray] = []
        y_train_list: list[int] = []
        w_train_list: list[float] = []
        X_val_list: list[np.ndarray] = []
        y_val_list: list[int] = []

        # 1) Generate synthetic augmented cards for all 93 items (split train / val cleanly)
        val_per_class = max(4, synth_per_class // 6)
        train_per_class = synth_per_class - val_per_class

        for ci, it in enumerate(items):
            rgba = cv2.imread(it.local_icon, cv2.IMREAD_UNCHANGED)
            if rgba is None or rgba.ndim != 3:
                continue
            if rgba.shape[2] == 3:
                alpha = np.full((rgba.shape[0], rgba.shape[1], 1), 255, dtype=np.uint8)
                rgba = np.concatenate([rgba, alpha], axis=2)
            tight = _crop_icon_rgba(rgba)

            for _ in range(train_per_class):
                card = synthesize_card_sample(it, tight, rng)
                X_train_list.append(extract_card_features(card))
                y_train_list.append(ci)
                w_train_list.append(1.0)

            for _ in range(val_per_class):
                card = synthesize_card_sample(it, tight, rng)
                X_val_list.append(extract_card_features(card))
                y_val_list.append(ci)

        # 1b) Generate Hard Negative '__background__' samples (3D walls, sky, UI buttons, empty slots)
        bg_train_n = max(260, train_per_class * 8)
        bg_val_n = max(40, val_per_class * 6)
        for _ in range(bg_train_n):
            neg = synthesize_background_sample(rng)
            X_train_list.append(extract_card_features(neg))
            y_train_list.append(bg_idx)
            w_train_list.append(1.2)
        for _ in range(bg_val_n):
            neg = synthesize_background_sample(rng)
            X_val_list.append(extract_card_features(neg))
            y_val_list.append(bg_idx)

        # 2) Incorporate real captured/screenshot samples (with 4x higher sample weight!)
        sdir = Path(samples_dir)
        real_count = 0
        if sdir.exists():
            for class_dir in sorted(sdir.iterdir()):
                if not class_dir.is_dir():
                    continue
                ci = slug_to_idx.get(class_dir.name)
                if ci is None:
                    continue
                for img_file in sorted(class_dir.glob("*.png")) + sorted(class_dir.glob("*.jpg")):
                    img = cv2.imread(str(img_file))
                    if img is None or img.size == 0:
                        continue
                    real_count += 1
                    # Base real crop + 4 mild augmentations
                    X_train_list.append(extract_card_features(img))
                    y_train_list.append(ci)
                    w_train_list.append(4.0)
                    for _ in range(4):
                        aug = augment_real_sample(img, rng)
                        X_train_list.append(extract_card_features(aug))
                        y_train_list.append(ci)
                        w_train_list.append(2.5)

        X_tr = np.vstack(X_train_list).astype(np.float32)
        y_tr = np.array(y_train_list, dtype=np.int64)
        sw_tr = np.array(w_train_list, dtype=np.float32)
        X_va = np.vstack(X_val_list).astype(np.float32)
        y_va = np.array(y_val_list, dtype=np.int64)

        if verbose:
            print(
                f"[ML] Dataset ready in {time.perf_counter() - t0:.2f}s: "
                f"{len(X_tr)} train ({real_count} real crops), {len(X_va)} val, {n_classes} classes, dim={X_tr.shape[1]}"
            )

        # Standardize features cleanly
        feat_mean = X_tr.mean(axis=0).astype(np.float32)
        feat_std = np.maximum(X_tr.std(axis=0), 1e-4).astype(np.float32)
        Xn_tr = (X_tr - feat_mean) / feat_std
        Xn_va = (X_va - feat_mean) / feat_std

        D = Xn_tr.shape[1]
        C = n_classes

        # Step 1: Globally optimal closed-form Ridge Regression warm start
        t_fit = time.perf_counter()
        Y_oh = np.zeros((len(y_tr), C), dtype=np.float32)
        Y_oh[np.arange(len(y_tr)), y_tr] = 1.0
        # Apply sample weights
        sqrt_w = np.sqrt(sw_tr)[:, None]
        Xw = Xn_tr * sqrt_w
        Yw = Y_oh * sqrt_w
        reg = 120.0
        A = (Xw.T @ Xw) + reg * np.eye(D, dtype=np.float32)
        B = Xw.T @ Yw
        W = np.linalg.solve(A, B).astype(np.float32) * 4.5
        b = np.zeros(C, dtype=np.float32)

        # Step 2: Mini-batch AdamW Cross-Entropy Softmax Fine-Tuning for calibrated probabilities!
        mW = np.zeros_like(W)
        vW = np.zeros_like(W)
        mb = np.zeros_like(b)
        vb = np.zeros_like(b)
        beta1, beta2, eps = 0.9, 0.999, 1e-8
        weight_decay = 8e-4
        batch_size = 256
        base_lr = 0.012
        step = 0
        N = len(Xn_tr)

        best_va_acc = -1.0
        best_W = W.copy()
        best_b = b.copy()

        for ep in range(epochs):
            # Cosine LR decay
            lr = base_lr * 0.5 * (1.0 + np.cos(np.pi * ep / float(max(1, epochs))))
            perm = np_rng.permutation(N)
            for start in range(0, N, batch_size):
                idx = perm[start : start + batch_size]
                xb = Xn_tr[idx]
                yb = y_tr[idx]
                wb = sw_tr[idx]
                w_sum = float(wb.sum()) + 1e-6

                logits = xb @ W + b
                logits -= logits.max(axis=1, keepdims=True)
                exps = np.exp(logits)
                probs = exps / (exps.sum(axis=1, keepdims=True) + 1e-9)

                # Weighted cross-entropy gradient
                grad_logits = probs
                grad_logits[np.arange(len(yb)), yb] -= 1.0
                grad_logits *= (wb[:, None] / w_sum)

                gW = (xb.T @ grad_logits) + weight_decay * W
                gb = grad_logits.sum(axis=0)

                step += 1
                mW = beta1 * mW + (1.0 - beta1) * gW
                vW = beta2 * vW + (1.0 - beta2) * (gW * gW)
                mb = beta1 * mb + (1.0 - beta1) * gb
                vb = beta2 * vb + (1.0 - beta2) * (gb * gb)

                mW_h = mW / (1.0 - beta1**step)
                vW_h = vW / (1.0 - beta2**step)
                mb_h = mb / (1.0 - beta1**step)
                vb_h = vb / (1.0 - beta2**step)

                W -= lr * mW_h / (np.sqrt(vW_h) + eps)
                b -= lr * mb_h / (np.sqrt(vb_h) + eps)

            # Evaluate every 5 epochs + final epoch
            if (ep + 1) % 5 == 0 or ep == epochs - 1:
                va_logits = Xn_va @ W + b
                va_pred = np.argmax(va_logits, axis=1)
                va_acc = float((va_pred == y_va).mean())
                if va_acc >= best_va_acc:
                    best_va_acc = va_acc
                    best_W = W.copy()
                    best_b = b.copy()

        tr_pred = np.argmax(Xn_tr @ best_W + best_b, axis=1)
        tr_acc = float((tr_pred == y_tr).mean())
        total_sec = time.perf_counter() - t0

        metrics = {
            "n_classes": n_classes,
            "train_samples": int(len(X_tr)),
            "val_samples": int(len(X_va)),
            "real_samples": int(real_count),
            "train_acc": round(tr_acc * 100.0, 2),
            "val_acc": round(best_va_acc * 100.0, 2),
            "fit_sec": round(time.perf_counter() - t_fit, 2),
            "total_sec": round(total_sec, 2),
            "trained_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

        if verbose:
            print(
                f"[ML] Training complete in {total_sec:.2f}s | "
                f"Train Acc: {metrics['train_acc']:.2f}% | Val Acc: {metrics['val_acc']:.2f}%"
            )

        clf = cls.__new__(cls)
        clf.model_path = Path(model_path)
        clf.W = best_W
        clf.b = best_b
        clf.feat_mean = feat_mean
        clf.feat_std = feat_std
        clf.slugs = slugs
        clf.meta = metrics
        clf.is_loaded = True
        clf.save()
        return clf, metrics


def save_real_training_crop(
    card_bgr: np.ndarray,
    slug: str,
    samples_dir: Path | str = "cache/training_samples",
    max_per_class: int = 8,
) -> bool:
    """
    Save an OCR-verified real Roblox card crop for future ML fine-tuning.
    Deduplicates visually identical crops so only diverse lighting/sizes are stored.
    """
    if card_bgr is None or card_bgr.size == 0 or not slug:
        return False
    h, w = card_bgr.shape[:2]
    if min(h, w) < 48:
        return False

    cdir = Path(samples_dir) / slug
    cdir.mkdir(parents=True, exist_ok=True)
    existing = sorted(cdir.glob("*.png"))
    if len(existing) >= max_per_class:
        return False

    # Compare against existing crops using compact 16x16 cosine similarity to avoid duplicates
    cur_s = cv2.cvtColor(cv2.resize(card_bgr, (16, 16), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.float32).reshape(-1)
    cur_s -= float(cur_s.mean())
    n = float(np.linalg.norm(cur_s))
    if n > 1e-5:
        cur_s /= n

    for p in existing:
        ex = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
        if ex is None:
            continue
        ex_s = cv2.resize(ex, (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32).reshape(-1)
        ex_s -= float(ex_s.mean())
        en = float(np.linalg.norm(ex_s))
        if en > 1e-5:
            ex_s /= en
        if float(np.dot(cur_s, ex_s)) >= 0.96:
            return False

    out_path = cdir / f"crop_{int(time.time() * 1000)}_{len(existing)}.png"
    cv2.imwrite(str(out_path), card_bgr)
    return True


# ------------------------------------------------------------------
# Model 2: Instant Quantity Digit ML Classifier (1..20 in <0.15ms!)
# ------------------------------------------------------------------
def extract_qty_features(card_bgr: np.ndarray) -> np.ndarray:
    """
    Extract an 804-dim translation- & scale-invariant feature vector from the bottom-left quantity corner:
      1. Isolate crisp white digit strokes (V > 175, S < 90)
      2. Tight-crop to the digit's bounding box & center-fit into 20x20 canvas (translation/scale invariant!)
      3. 20x20 centered white mask (400) + 20x20 Sobel edges (400) + 4 geometry ratios (fill, aspect, w_rel, h_rel)
    """
    if card_bgr is None or card_bgr.size == 0:
        return np.zeros(QTY_FEATURE_DIM, dtype=np.float32)
    h, w = card_bgr.shape[:2]
    corner = card_bgr[int(h * 0.68) : max(2, int(h * 0.98)), int(w * 0.01) : max(2, int(w * 0.36))]
    if corner.size == 0:
        return np.zeros(QTY_FEATURE_DIM, dtype=np.float32)

    ch, cw = corner.shape[:2]
    hsv = cv2.cvtColor(corner, cv2.COLOR_BGR2HSV).astype(np.float32)
    v_score = np.clip((hsv[:, :, 2] - 165.0) / 85.0, 0.0, 1.0)
    s_score = np.clip((95.0 - hsv[:, :, 1]) / 75.0, 0.0, 1.0)
    wmap = (v_score * s_score).astype(np.float32)

    ys, xs = np.where(wmap > 0.35)
    fill_ratio = float(len(xs)) / float(max(1, ch * cw))
    if len(xs) < 6 or fill_ratio < 0.008 or fill_ratio > 0.55:
        # Clean empty-corner signature (qty == 1)
        out = np.zeros(QTY_FEATURE_DIM, dtype=np.float32)
        out[-4] = -1.0
        return out

    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    bw, bh = x1 - x0, y1 - y0
    tight = wmap[y0:y1, x0:x1]

    # Center-fit preserving aspect ratio inside 18x18 inside a 20x20 padded canvas
    sc = 18.0 / float(max(bw, bh, 1))
    nw = max(1, min(18, int(round(bw * sc))))
    nh = max(1, min(18, int(round(bh * sc))))
    rz = cv2.resize(tight, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((20, 20), dtype=np.float32)
    ox = (20 - nw) // 2
    oy = (20 - nh) // 2
    canvas[oy : oy + nh, ox : ox + nw] = rz

    gx = cv2.Sobel(canvas, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(canvas, cv2.CV_32F, 0, 1, ksize=3)
    edge_map = np.sqrt(gx * gx + gy * gy).astype(np.float32)

    geom = np.array(
        [
            1.0,
            min(2.5, bw / float(max(1, bh))) / 2.5,
            bw / float(max(1, cw)),
            bh / float(max(1, ch)),
        ],
        dtype=np.float32,
    )
    f1 = _l2_norm(canvas.reshape(-1)) * 1.20
    f2 = _l2_norm(edge_map.reshape(-1)) * 0.85
    f3 = geom * 0.65
    return _l2_norm(np.concatenate([f1, f2, f3]).astype(np.float32))


def _synthesize_qty_card(qty: int, rng: random.Random) -> np.ndarray:
    """Render a realistic card bottom-left corner with bold white outlined quantity (or none for qty=1)."""
    size = rng.choice([140, 180, 210])
    all_p = [p for plist in RARITY_PALETTES.values() for p in plist]
    top_bgr, bot_bgr, border_bgr = rng.choice(all_p)
    card = _render_card_bg(size, top_bgr, bot_bgr, border_bgr, rng)

    # Add random colored blob mimicking fruit edge behind bottom-left corner
    if rng.random() < 0.75:
        col = tuple(rng.randint(10, 210) for _ in range(3))
        cv2.circle(
            card,
            (int(size * rng.uniform(0.28, 0.55)), int(size * rng.uniform(0.62, 0.85))),
            int(size * rng.uniform(0.18, 0.34)),
            col,
            -1,
        )

    if qty > 1:
        txt = str(qty)
        font = rng.choice([cv2.FONT_HERSHEY_SIMPLEX, cv2.FONT_HERSHEY_DUPLEX])
        f_scale = (size / rng.uniform(210.0, 275.0)) * (0.92 if qty >= 10 else 1.0)
        qx = int(size * rng.uniform(0.04, 0.09))
        qy = int(size * rng.uniform(0.90, 0.96))
        out_th = max(2, int(size * rng.uniform(0.024, 0.036)))
        in_th = max(1, int(size * rng.uniform(0.011, 0.018)))
        cv2.putText(card, txt, (qx, qy), font, f_scale, (10, 10, 10), out_th, cv2.LINE_AA)
        cv2.putText(card, txt, (qx, qy), font, f_scale, (248, 248, 252), in_th, cv2.LINE_AA)

    if rng.random() < 0.65:
        m = max(1, int(size * 0.035))
        card = card[rng.randint(0, m) : size - rng.randint(0, m), rng.randint(0, m) : size - rng.randint(0, m)]
    if rng.random() < 0.35:
        card = cv2.GaussianBlur(card, (3, 3), 0.5)
    return card


def save_real_qty_crop(
    card_bgr: np.ndarray,
    qty: int,
    qty_samples_dir: Path | str = "cache/qty_samples",
    max_per_qty: int = 12,
) -> bool:
    """Save an OCR-verified card crop labeled by quantity (1..20) for QuantityMLClassifier."""
    if card_bgr is None or card_bgr.size == 0 or not (1 <= qty <= 20):
        return False
    h, w = card_bgr.shape[:2]
    if min(h, w) < 60:
        return False
    cdir = Path(qty_samples_dir) / str(qty)
    cdir.mkdir(parents=True, exist_ok=True)
    existing = sorted(cdir.glob("*.png"))
    if len(existing) >= max_per_qty:
        return False
    out_path = cdir / f"q{qty}_{int(time.time() * 1000)}_{len(existing)}.png"
    cv2.imwrite(str(out_path), card_bgr)
    return True


class QuantityMLClassifier:
    """Instant (<0.15ms) ML quantity classifier for Blox Fruits stacks (1..20)."""

    def __init__(self, model_path: Path | str = "cache/qty_ml_model.npz") -> None:
        self.model_path = Path(model_path)
        self.W: np.ndarray | None = None
        self.b: np.ndarray | None = None
        self.feat_mean: np.ndarray | None = None
        self.feat_std: np.ndarray | None = None
        self.classes: list[int] = list(QTY_CLASSES)
        self.meta: dict = {}
        self.is_loaded: bool = False
        self.load()

    def load(self) -> bool:
        if not self.model_path.exists():
            self.is_loaded = False
            return False
        try:
            data = np.load(self.model_path, allow_pickle=False)
            self.W = data["W"].astype(np.float32)
            self.b = data["b"].astype(np.float32)
            self.feat_mean = data["feat_mean"].astype(np.float32)
            self.feat_std = data["feat_std"].astype(np.float32)
            self.classes = [int(c) for c in data["classes"]]
            self.meta = json.loads(str(data["meta_json"])) if "meta_json" in data else {}
            self.is_loaded = (
                self.W.ndim == 2
                and self.W.shape[0] == QTY_FEATURE_DIM
                and self.W.shape[1] == len(self.classes)
            )
            return self.is_loaded
        except Exception:
            self.is_loaded = False
            return False

    def save(self) -> None:
        assert self.W is not None and self.b is not None
        assert self.feat_mean is not None and self.feat_std is not None
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.model_path.with_name(self.model_path.stem + "_tmp.npz")
        np.savez_compressed(
            tmp,
            W=self.W.astype(np.float32),
            b=self.b.astype(np.float32),
            feat_mean=self.feat_mean.astype(np.float32),
            feat_std=self.feat_std.astype(np.float32),
            classes=np.array(self.classes, dtype=np.int32),
            meta_json=np.array(json.dumps(self.meta, ensure_ascii=False)),
        )
        tmp.replace(self.model_path)

    def predict(self, card_bgr: np.ndarray) -> tuple[int, float]:
        if not self.is_loaded or self.W is None or self.b is None:
            return 1, 0.0
        feat = extract_qty_features(card_bgr)
        x = (feat - self.feat_mean) / self.feat_std  # type: ignore[operator]
        logits = x @ self.W + self.b
        logits -= float(logits.max())
        exps = np.exp(logits)
        probs = exps / float(exps.sum() + 1e-9)
        idx = int(np.argmax(probs))
        return self.classes[idx], float(probs[idx])

    @classmethod
    def train(
        cls,
        model_path: Path | str = "cache/qty_ml_model.npz",
        qty_samples_dir: Path | str = "cache/qty_samples",
        synth_per_class: int = 90,
        epochs: int = 55,
        seed: int = 123,
        verbose: bool = True,
    ) -> tuple[QuantityMLClassifier, dict]:
        t0 = time.perf_counter()
        rng = random.Random(seed)
        np_rng = np.random.default_rng(seed)

        classes = list(QTY_CLASSES)
        c_to_idx = {c: i for i, c in enumerate(classes)}
        C = len(classes)

        X_tr_l: list[np.ndarray] = []
        y_tr_l: list[int] = []
        w_tr_l: list[float] = []
        X_va_l: list[np.ndarray] = []
        y_va_l: list[int] = []

        val_n = max(10, synth_per_class // 6)
        tr_n = synth_per_class - val_n

        for ci, q in enumerate(classes):
            # Extra diversity for qty=1 (no digit)
            n_t = tr_n * 2 if q == 1 else tr_n
            for _ in range(n_t):
                X_tr_l.append(extract_qty_features(_synthesize_qty_card(q, rng)))
                y_tr_l.append(ci)
                w_tr_l.append(1.0)
            for _ in range(val_n):
                X_va_l.append(extract_qty_features(_synthesize_qty_card(q, rng)))
                y_va_l.append(ci)

        # Incorporate real gameplay quantity crops (5x sample weight!)
        qdir = Path(qty_samples_dir)
        real_count = 0
        if qdir.exists():
            for sub in sorted(qdir.iterdir()):
                if not sub.is_dir() or not sub.name.isdigit():
                    continue
                q_val = int(sub.name)
                if q_val not in c_to_idx:
                    continue
                ci = c_to_idx[q_val]
                for img_f in sorted(sub.glob("*.png")) + sorted(sub.glob("*.jpg")):
                    img = cv2.imread(str(img_f))
                    if img is None or img.size == 0:
                        continue
                    real_count += 1
                    X_tr_l.append(extract_qty_features(img))
                    y_tr_l.append(ci)
                    w_tr_l.append(5.0)
                    for _ in range(6):
                        X_tr_l.append(extract_qty_features(augment_real_sample(img, rng)))
                        y_tr_l.append(ci)
                        w_tr_l.append(3.5)

        X_tr = np.vstack(X_tr_l).astype(np.float32)
        y_tr = np.array(y_tr_l, dtype=np.int64)
        sw_tr = np.array(w_tr_l, dtype=np.float32)
        X_va = np.vstack(X_va_l).astype(np.float32)
        y_va = np.array(y_va_l, dtype=np.int64)

        feat_mean = X_tr.mean(axis=0).astype(np.float32)
        feat_std = np.maximum(X_tr.std(axis=0), 1e-4).astype(np.float32)
        Xn_tr = (X_tr - feat_mean) / feat_std
        Xn_va = (X_va - feat_mean) / feat_std

        D = Xn_tr.shape[1]
        Y_oh = np.zeros((len(y_tr), C), dtype=np.float32)
        Y_oh[np.arange(len(y_tr)), y_tr] = 1.0
        sqrt_w = np.sqrt(sw_tr)[:, None]
        Xw = Xn_tr * sqrt_w
        Yw = Y_oh * sqrt_w
        W = np.linalg.solve((Xw.T @ Xw) + 80.0 * np.eye(D, dtype=np.float32), Xw.T @ Yw).astype(np.float32) * 4.0
        b = np.zeros(C, dtype=np.float32)

        mW, vW = np.zeros_like(W), np.zeros_like(W)
        mb, vb = np.zeros_like(b), np.zeros_like(b)
        step = 0
        best_va = -1.0
        best_W, best_b = W.copy(), b.copy()
        N = len(Xn_tr)

        for ep in range(epochs):
            lr = 0.012 * 0.5 * (1.0 + np.cos(np.pi * ep / float(max(1, epochs))))
            perm = np_rng.permutation(N)
            for start in range(0, N, 256):
                idx = perm[start : start + 256]
                xb, yb, wb = Xn_tr[idx], y_tr[idx], sw_tr[idx]
                w_sum = float(wb.sum()) + 1e-6
                logits = xb @ W + b
                logits -= logits.max(axis=1, keepdims=True)
                exps = np.exp(logits)
                probs = exps / (exps.sum(axis=1, keepdims=True) + 1e-9)
                gl = probs
                gl[np.arange(len(yb)), yb] -= 1.0
                gl *= (wb[:, None] / w_sum)
                gW = (xb.T @ gl) + 8e-4 * W
                gb = gl.sum(axis=0)
                step += 1
                mW = 0.9 * mW + 0.1 * gW
                vW = 0.999 * vW + 0.001 * (gW * gW)
                mb = 0.9 * mb + 0.1 * gb
                vb = 0.999 * vb + 0.001 * (gb * gb)
                W -= lr * (mW / (1.0 - 0.9**step)) / (np.sqrt(vW / (1.0 - 0.999**step)) + 1e-8)
                b -= lr * (mb / (1.0 - 0.9**step)) / (np.sqrt(vb / (1.0 - 0.999**step)) + 1e-8)
            if (ep + 1) % 5 == 0 or ep == epochs - 1:
                va_acc = float((np.argmax(Xn_va @ W + b, axis=1) == y_va).mean())
                if va_acc >= best_va:
                    best_va = va_acc
                    best_W, best_b = W.copy(), b.copy()

        tr_acc = float((np.argmax(Xn_tr @ best_W + best_b, axis=1) == y_tr).mean())
        metrics = {
            "classes": C,
            "train_samples": int(len(X_tr)),
            "val_samples": int(len(X_va)),
            "real_samples": int(real_count),
            "train_acc": round(tr_acc * 100.0, 2),
            "val_acc": round(best_va * 100.0, 2),
            "total_sec": round(time.perf_counter() - t0, 2),
        }
        if verbose:
            print(
                f"[Qty-ML] Trained in {metrics['total_sec']:.2f}s | "
                f"Real={real_count} | Train={metrics['train_acc']:.2f}% | Val={metrics['val_acc']:.2f}%"
            )

        clf = cls.__new__(cls)
        clf.model_path = Path(model_path)
        clf.W, clf.b = best_W, best_b
        clf.feat_mean, clf.feat_std = feat_mean, feat_std
        clf.classes = classes
        clf.meta = metrics
        clf.is_loaded = True
        clf.save()
        return clf, metrics



# ------------------------------------------------------------------
# Model 3: Instant TREASURE TRADE Slot ML Classifier (<0.2ms/slot!)
# ------------------------------------------------------------------
def extract_trade_slot_features(slot_bgr: np.ndarray) -> np.ndarray:
    """
    Extract 1,376-dim features strictly from the center fruit icon region of a TREASURE TRADE slot
    (excludes green top name bar and pink bottom price bar -> pure white-bg icon features!).
    """
    if slot_bgr is None or slot_bgr.size == 0:
        return np.zeros(FEATURE_DIM, dtype=np.float32)
    h, w = slot_bgr.shape[:2]
    center = slot_bgr[
        int(h * 0.20) : max(2, int(h * 0.80)),
        int(w * 0.08) : max(2, int(w * 0.92)),
    ]
    if center.size == 0:
        center = slot_bgr
    return extract_card_features(center)


def synthesize_trade_slot_sample(
    item: FruitItem,
    icon_rgba: np.ndarray,
    rng: random.Random,
) -> np.ndarray:
    """Generate a realistic Blox Fruits TREASURE TRADE slot (green top bar + white bg + pink bottom bar)."""
    w = rng.choice([96, 112, 136, 168])
    h = int(round(w * rng.uniform(0.80, 0.92)))

    # Pure white / light-gray center background like Blox Fruits Trade slots
    v_bg = rng.randint(222, 248)
    slot = np.full((h, w, 3), (v_bg, v_bg, v_bg), dtype=np.uint8)
    # Subtle vertical gradient
    grad = np.linspace(0.0, rng.uniform(-14.0, 6.0), h, dtype=np.float32)[:, None, None]
    slot = np.clip(slot.astype(np.float32) + grad, 0, 255).astype(np.uint8)

    # Top green name bar (y = 0..20%) + bottom magenta price bar (y = 81..100%)
    top_h = max(12, int(round(h * rng.uniform(0.18, 0.22))))
    bot_y = min(h - 10, int(round(h * rng.uniform(0.79, 0.83))))
    slot[:top_h, :] = (rng.randint(40, 75), rng.randint(200, 238), rng.randint(35, 70))
    slot[bot_y:, :] = (rng.randint(195, 235), rng.randint(20, 65), rng.randint(215, 250))

    # Composite centered fruit icon inside white center area
    mid_h = max(16, bot_y - top_h)
    ih, iw = icon_rgba.shape[:2]
    icon_sc = rng.uniform(0.76, 0.96) * min(mid_h, w * 0.72) / float(max(ih, iw))
    nw = max(10, int(round(iw * icon_sc)))
    nh = max(10, int(round(ih * icon_sc)))
    rz = cv2.resize(icon_rgba, (nw, nh), interpolation=cv2.INTER_AREA if icon_sc < 1.0 else cv2.INTER_LINEAR)

    cx = w // 2 + int(round(rng.uniform(-0.05, 0.05) * w))
    cy = top_h + mid_h // 2 + int(round(rng.uniform(-0.04, 0.04) * mid_h))
    x0, y0 = cx - nw // 2, cy - nh // 2
    sx0, sy0 = max(0, -x0), max(0, -y0)
    dx0, dy0 = max(0, x0), max(0, y0)
    dx1, dy1 = min(w, x0 + nw), min(h, y0 + nh)
    cw, ch = dx1 - dx0, dy1 - dy0
    if cw > 0 and ch > 0:
        sub = rz[sy0 : sy0 + ch, sx0 : sx0 + cw]
        alpha = sub[:, :, 3:4].astype(np.float32) / 255.0
        fg = sub[:, :, :3].astype(np.float32)
        bg = slot[dy0:dy1, dx0:dx1].astype(np.float32)
        slot[dy0:dy1, dx0:dx1] = np.clip(fg * alpha + bg * (1.0 - alpha), 0, 255).astype(np.uint8)

    # Slight crop jitter & photometric noise
    if rng.random() < 0.65:
        m = max(1, int(min(h, w) * 0.035))
        slot = slot[rng.randint(0, m) : h - rng.randint(0, m), rng.randint(0, m) : w - rng.randint(0, m)]
    alpha_c = rng.uniform(0.88, 1.14)
    beta_b = rng.uniform(-16.0, 16.0)
    slot = np.clip(slot.astype(np.float32) * alpha_c + beta_b, 0, 255).astype(np.uint8)
    if rng.random() < 0.30:
        slot = cv2.GaussianBlur(slot, (3, 3), 0.5)
    return slot


class TradeSlotMLClassifier:
    """
    Instant (<0.2ms) ML classifier dedicated to white-background TREASURE TRADE slots.
    Trained on synthetic authentic Trade slots for all 93 items + real gameplay Trade crops.
    """

    def __init__(self, model_path: Path | str = "cache/trade_ml_model.npz") -> None:
        self.model_path = Path(model_path)
        self.W: np.ndarray | None = None
        self.b: np.ndarray | None = None
        self.feat_mean: np.ndarray | None = None
        self.feat_std: np.ndarray | None = None
        self.slugs: list[str] = []
        self.meta: dict = {}
        self.is_loaded: bool = False
        self.load()

    def load(self) -> bool:
        if not self.model_path.exists():
            self.is_loaded = False
            return False
        try:
            data = np.load(self.model_path, allow_pickle=False)
            self.W = data["W"].astype(np.float32)
            self.b = data["b"].astype(np.float32)
            self.feat_mean = data["feat_mean"].astype(np.float32)
            self.feat_std = data["feat_std"].astype(np.float32)
            self.slugs = [str(s) for s in data["slugs"]]
            self.meta = json.loads(str(data["meta_json"])) if "meta_json" in data else {}
            self.is_loaded = (
                self.W.ndim == 2
                and self.W.shape[0] == FEATURE_DIM
                and self.W.shape[1] == len(self.slugs)
                and len(self.slugs) > 0
            )
            return self.is_loaded
        except Exception:
            self.is_loaded = False
            return False

    def save(self) -> None:
        assert self.W is not None and self.b is not None
        assert self.feat_mean is not None and self.feat_std is not None
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.model_path.with_name(self.model_path.stem + "_tmp.npz")
        np.savez_compressed(
            tmp,
            W=self.W.astype(np.float32),
            b=self.b.astype(np.float32),
            feat_mean=self.feat_mean.astype(np.float32),
            feat_std=self.feat_std.astype(np.float32),
            slugs=np.array(self.slugs, dtype="<U64"),
            meta_json=np.array(json.dumps(self.meta, ensure_ascii=False)),
        )
        tmp.replace(self.model_path)

    def predict_item(
        self, slot_bgr: np.ndarray, catalog: PriceCatalog
    ) -> tuple[FruitItem | None, float]:
        if not self.is_loaded or self.W is None or self.b is None:
            return None, 0.0
        feat = extract_trade_slot_features(slot_bgr)
        x = (feat - self.feat_mean) / self.feat_std  # type: ignore[operator]
        logits = x @ self.W + self.b
        logits -= float(logits.max())
        exps = np.exp(logits)
        probs = exps / float(exps.sum() + 1e-9)
        idx = int(np.argmax(probs))
        return catalog.get_by_slug(self.slugs[idx]), float(probs[idx])

    @classmethod
    def train(
        cls,
        catalog: PriceCatalog,
        model_path: Path | str = "cache/trade_ml_model.npz",
        trade_samples_dir: Path | str = "cache/trade_samples",
        synth_per_class: int = 28,
        epochs: int = 55,
        seed: int = 77,
        verbose: bool = True,
    ) -> tuple[TradeSlotMLClassifier, dict]:
        t0 = time.perf_counter()
        rng = random.Random(seed)
        np_rng = np.random.default_rng(seed)

        items = [
            it
            for it in catalog.all_items()
            if it.local_icon and Path(it.local_icon).exists()
        ]
        items.sort(key=lambda it: it.slug)
        slugs = [it.slug for it in items]
        slug_to_idx = {s: i for i, s in enumerate(slugs)}
        C = len(slugs)
        if C == 0:
            raise RuntimeError("No cached fruit icons found for TradeSlotMLClassifier.")

        X_tr_l: list[np.ndarray] = []
        y_tr_l: list[int] = []
        w_tr_l: list[float] = []
        X_va_l: list[np.ndarray] = []
        y_va_l: list[int] = []

        val_n = max(4, synth_per_class // 6)
        tr_n = synth_per_class - val_n

        for ci, it in enumerate(items):
            rgba = cv2.imread(it.local_icon, cv2.IMREAD_UNCHANGED)
            if rgba is None or rgba.ndim != 3:
                continue
            if rgba.shape[2] == 3:
                alpha = np.full((rgba.shape[0], rgba.shape[1], 1), 255, dtype=np.uint8)
                rgba = np.concatenate([rgba, alpha], axis=2)
            tight = _crop_icon_rgba(rgba)

            for _ in range(tr_n):
                X_tr_l.append(extract_trade_slot_features(synthesize_trade_slot_sample(it, tight, rng)))
                y_tr_l.append(ci)
                w_tr_l.append(1.0)
            for _ in range(val_n):
                X_va_l.append(extract_trade_slot_features(synthesize_trade_slot_sample(it, tight, rng)))
                y_va_l.append(ci)

        # Incorporate real gameplay TREASURE TRADE crops (5x sample weight!)
        tdir = Path(trade_samples_dir)
        real_count = 0
        if tdir.exists():
            for class_dir in sorted(tdir.iterdir()):
                if not class_dir.is_dir():
                    continue
                ci = slug_to_idx.get(class_dir.name)
                if ci is None:
                    continue
                for img_f in sorted(class_dir.glob("*.png")) + sorted(class_dir.glob("*.jpg")):
                    img = cv2.imread(str(img_f))
                    if img is None or img.size == 0:
                        continue
                    real_count += 1
                    X_tr_l.append(extract_trade_slot_features(img))
                    y_tr_l.append(ci)
                    w_tr_l.append(5.0)
                    for _ in range(5):
                        X_tr_l.append(extract_trade_slot_features(augment_real_sample(img, rng)))
                        y_tr_l.append(ci)
                        w_tr_l.append(3.5)

        X_tr = np.vstack(X_tr_l).astype(np.float32)
        y_tr = np.array(y_tr_l, dtype=np.int64)
        sw_tr = np.array(w_tr_l, dtype=np.float32)
        X_va = np.vstack(X_va_l).astype(np.float32)
        y_va = np.array(y_va_l, dtype=np.int64)

        feat_mean = X_tr.mean(axis=0).astype(np.float32)
        feat_std = np.maximum(X_tr.std(axis=0), 1e-4).astype(np.float32)
        Xn_tr = (X_tr - feat_mean) / feat_std
        Xn_va = (X_va - feat_mean) / feat_std

        D = Xn_tr.shape[1]
        Y_oh = np.zeros((len(y_tr), C), dtype=np.float32)
        Y_oh[np.arange(len(y_tr)), y_tr] = 1.0
        sqrt_w = np.sqrt(sw_tr)[:, None]
        Xw = Xn_tr * sqrt_w
        Yw = Y_oh * sqrt_w
        W = np.linalg.solve((Xw.T @ Xw) + 100.0 * np.eye(D, dtype=np.float32), Xw.T @ Yw).astype(np.float32) * 4.5
        b = np.zeros(C, dtype=np.float32)

        mW, vW = np.zeros_like(W), np.zeros_like(W)
        mb, vb = np.zeros_like(b), np.zeros_like(b)
        step = 0
        best_va = -1.0
        best_W, best_b = W.copy(), b.copy()
        N = len(Xn_tr)

        for ep in range(epochs):
            lr = 0.012 * 0.5 * (1.0 + np.cos(np.pi * ep / float(max(1, epochs))))
            perm = np_rng.permutation(N)
            for start in range(0, N, 256):
                idx = perm[start : start + 256]
                xb, yb, wb = Xn_tr[idx], y_tr[idx], sw_tr[idx]
                w_sum = float(wb.sum()) + 1e-6
                logits = xb @ W + b
                logits -= logits.max(axis=1, keepdims=True)
                exps = np.exp(logits)
                probs = exps / (exps.sum(axis=1, keepdims=True) + 1e-9)
                gl = probs
                gl[np.arange(len(yb)), yb] -= 1.0
                gl *= (wb[:, None] / w_sum)
                gW = (xb.T @ gl) + 8e-4 * W
                gb = gl.sum(axis=0)
                step += 1
                mW = 0.9 * mW + 0.1 * gW
                vW = 0.999 * vW + 0.001 * (gW * gW)
                mb = 0.9 * mb + 0.1 * gb
                vb = 0.999 * vb + 0.001 * (gb * gb)
                W -= lr * (mW / (1.0 - 0.9**step)) / (np.sqrt(vW / (1.0 - 0.999**step)) + 1e-8)
                b -= lr * (mb / (1.0 - 0.9**step)) / (np.sqrt(vb / (1.0 - 0.999**step)) + 1e-8)
            if (ep + 1) % 5 == 0 or ep == epochs - 1:
                va_acc = float((np.argmax(Xn_va @ W + b, axis=1) == y_va).mean())
                if va_acc >= best_va:
                    best_va = va_acc
                    best_W, best_b = W.copy(), b.copy()

        tr_acc = float((np.argmax(Xn_tr @ best_W + best_b, axis=1) == y_tr).mean())
        metrics = {
            "n_classes": C,
            "train_samples": int(len(X_tr)),
            "val_samples": int(len(X_va)),
            "real_samples": int(real_count),
            "train_acc": round(tr_acc * 100.0, 2),
            "val_acc": round(best_va * 100.0, 2),
            "total_sec": round(time.perf_counter() - t0, 2),
        }
        if verbose:
            print(
                f"[Trade-ML] Trained in {metrics['total_sec']:.2f}s | "
                f"Real={real_count} | Train={metrics['train_acc']:.2f}% | Val={metrics['val_acc']:.2f}%"
            )

        clf = cls.__new__(cls)
        clf.model_path = Path(model_path)
        clf.W, clf.b = best_W, best_b
        clf.feat_mean, clf.feat_std = feat_mean, feat_std
        clf.slugs = slugs
        clf.meta = metrics
        clf.is_loaded = True
        clf.save()
        return clf, metrics
