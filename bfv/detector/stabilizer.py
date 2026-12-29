from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from ..models import DetectedFruit, FrameAnalysis
from .features import _card_features, _iou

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

                if prev_verified and not new_verified and same_pixels or not prev_verified and not new_verified and same_pixels and prev.confidence >= det.confidence - 0.04:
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
            if (
                tr.missed_frames + 1 <= self.grace_frames
                and all(_iou(tr.detection.bbox, nt.detection.bbox) < 0.35 for nt in next_tracks)
            ):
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
