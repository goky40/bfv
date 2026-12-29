from __future__ import annotations

import re
import threading
import time

import cv2
import numpy as np

from ..models import normalize_name


class ToastsMixin:
    """Outcome and error toast OCR detectors for FruitDetector."""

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
        if (
            any(k in compact for k in ("tradecompleted", "tradecomplete", "tradesuccess", "completed"))
            and "not" not in compact
            and "cancel" not in compact
        ):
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
