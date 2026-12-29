from __future__ import annotations

import queue
import re
import time

import cv2
import numpy as np

from ..models import DetectedFruit, FrameAnalysis, FruitItem
from .features import _card_features


class TradeWindowMixin:
    """Trade dialog geometry, slot matching, Ready indicators, and Beli strip OCR."""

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
            return not (btn_zone.size == 0 or float(btn_zone.mean()) < 0.12)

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
            return not (btn_zone.size == 0 or float(btn_zone.mean()) < 0.12)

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
