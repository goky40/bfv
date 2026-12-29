from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap

from ..advisor import TradeAdvice, TradeVerdict
from ..capture import CaptureRegion
from ..models import (
    DetectedFruit,
    FrameAnalysis,
    FruitItem,
    compute_cash_valuation,
    format_cash_pair,
    format_egp,
    format_value,
)
from ..search_helper import FillQueueSnapshot
from ..trade_ledger import ShieldAlert

# Sentinel transparent chroma-key color (never used in badges/text)
# Win32 COLORREF is 0x00BBGGRR -> RGB(1, 2, 3) == 0x00030201
COLORKEY_R, COLORKEY_G, COLORKEY_B = 1, 2, 3
COLORKEY_REF = (COLORKEY_B << 16) | (COLORKEY_G << 8) | COLORKEY_R
COLORKEY_QCOLOR = QColor(COLORKEY_R, COLORKEY_G, COLORKEY_B)


def _value_color(val: int) -> QColor:
    if val >= 200_000_000:
        return QColor(255, 95, 115)   # Crimson/Rose for Ultra High
    if val >= 50_000_000:
        return QColor(255, 195, 45)   # Gold for High Mythicals / Skins
    if val >= 10_000_000:
        return QColor(90, 230, 155)   # Emerald for Mid Mythicals
    if val >= 1_000_000:
        return QColor(95, 200, 255)   # Cyan for Legendaries
    return QColor(220, 225, 235)      # Clean light grey for lower tiers


def resolve_badge_rect(
    bx: float,
    by: float,
    bw: float,
    bh: float,
    win_w: float,
    win_h: float,
    avoid_rects: list[tuple[int, int, int, int]] | None = None,
    prefer_down: bool = True,
) -> tuple[float, float, float, float]:
    """
    Clamp a fruit badge/cash pill inside the overlay window and nudge it away from
    `avoid_rects` (HUD bar + previously placed badges) so `LAYOUT_OVERLAP` cannot occur.
    """
    max_x = max(4.0, float(win_w) - bw - 4.0)
    max_y = max(4.0, float(win_h) - bh - 4.0)
    x = max(4.0, min(max_x, float(bx)))
    y = max(4.0, min(max_y, float(by)))
    if not avoid_rects:
        return (x, y, bw, bh)

    def _hit(cx: float, cy: float) -> tuple[int, int, int, int] | None:
        for ax, ay, aw, ah in avoid_rects:
            if cx < (ax + aw) and (cx + bw) > ax and cy < (ay + ah) and (cy + bh) > ay:
                return (ax, ay, aw, ah)
        return None

    for _ in range(12):
        ov = _hit(x, y)
        if ov is None:
            break
        ax, ay, aw, ah = ov
        down_y = float(ay + ah + 2.0)
        up_y = float(ay - bh - 2.0)
        if prefer_down:
            if down_y <= max_y and _hit(x, down_y) is None:
                y = down_y
                continue
            if up_y >= 4.0 and _hit(x, up_y) is None:
                y = up_y
                continue
            if down_y <= max_y:
                y = down_y
                continue
            if up_y >= 4.0:
                y = up_y
                continue
        else:
            if up_y >= 4.0 and _hit(x, up_y) is None:
                y = up_y
                continue
            if down_y <= max_y and _hit(x, down_y) is None:
                y = down_y
                continue
            if up_y >= 4.0:
                y = up_y
                continue
            if down_y <= max_y:
                y = down_y
                continue
        # Horizontal fallback if vertical nudging is blocked by screen edges
        right_x = float(ax + aw + 2.0)
        left_x = float(ax - bw - 2.0)
        if right_x <= max_x:
            x = right_x
        elif left_x >= 4.0:
            x = left_x
        else:
            break
    return (x, y, bw, bh)


class OverlayPanelsMixin:
    """QPainter rendering panels for LiveOverlayWindow."""

    def _draw_hidden_pill(self, painter: QPainter) -> None:
        pill_x = max(12.0, self.width() - 188.0) if self.state.avoid_roblox_chat else 12.0
        rect = QRectF(pill_x, 10, 176, 26)
        painter.fillRect(rect, QColor(15, 18, 26))
        painter.setPen(QPen(QColor(130, 145, 170), 1))
        painter.drawRect(rect)
        painter.setFont(self._font_hud_small)
        painter.setPen(QColor(215, 225, 240))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "BFV Hidden  [F8] Show")

    def _draw_fruit_badge(
        self,
        painter: QPainter,
        det: DetectedFruit,
        sx: float,
        sy: float,
        mode: str,
        side_tag: str = "",
        is_target: bool = False,
    ) -> None:
        x, y, w, h = det.bbox
        rx, ry, rw, rh = x * sx, y * sy, w * sx, h * sy

        unit_val = det.unit_value(mode)
        total_val = det.total_value(mode)
        if is_target:
            accent = QColor(255, 212, 55)  # Glowing gold highlight on sniped TARGET card!
        elif side_tag == "YOU":
            accent = QColor(85, 205, 255)
        elif side_tag == "THEM":
            accent = QColor(200, 130, 255)
        else:
            accent = _value_color(unit_val)

        # Crisp card highlight outline (thicker gold border when sniping TARGET!)
        painter.setPen(QPen(accent, 3 if is_target else 2))
        painter.drawRect(QRectF(rx + 1, ry + 1, rw - 2, rh - 2))

        unit_txt = format_value(unit_val)
        trend_mark = " ▲" if det.item.is_hot() else (" ▼" if det.item.is_weak() else "")
        target_prefix = "🎯 " if is_target else ""
        bench = self._cash_benchmark()
        cash_val = total_val if not side_tag else unit_val
        cash_txt = format_cash_pair(cash_val, bench) if (bench.is_ready and cash_val > 0) else ""

        if side_tag:
            # Clean compact Trade slot pill docked at BOTTOM over the pink $Beli strip:
            # NEVER hides the green fruit name at top and NEVER overlaps neighboring slots!
            main_txt = f"{target_prefix}{unit_txt}{trend_mark}"
            painter.setFont(self._font_badge)
            fm = self._fm_badge
            text_w = fm.horizontalAdvance(main_txt)
            show_two_rows = bool(cash_txt) and rh >= 66.0
            # Keep the BFV value (e.g. 25M) and its EGP / USDT conversion
            # visually consistent: both use the same scaled font and weight.
            cash_w = fm.horizontalAdvance(cash_txt) if show_two_rows else 0
            badge_w = min(max(44.0, rw - 2.0), max(56.0, max(text_w, cash_w) + 12.0))
            badge_h = min(30.0, max(25.0, rh * 0.34)) if show_two_rows else min(22.0, max(17.0, rh * 0.24))
            bx = rx + (rw - badge_w) / 2.0
            by = ry + rh - badge_h - 1.0
            avoid = ([self._drawn_hud_rect] if self._drawn_hud_rect is not None else []) + self._drawn_badge_rects
            bx, by, badge_w, badge_h = resolve_badge_rect(
                bx, by, badge_w, badge_h, self.width(), self.height(), avoid_rects=avoid, prefer_down=False
            )
            pill_rect = QRectF(bx, by, badge_w, badge_h)
            self._drawn_badge_rects.append((int(bx), int(by), int(badge_w), int(badge_h)))
            painter.fillRect(pill_rect, QColor(14, 18, 26))
            painter.setPen(QPen(accent, 2))
            painter.drawRect(pill_rect)
            if show_two_rows:
                painter.setPen(accent)
                painter.drawText(QRectF(bx + 2, by + 1, badge_w - 4, badge_h * 0.52), Qt.AlignmentFlag.AlignCenter, main_txt)
                painter.setFont(self._font_badge)
                painter.setPen(QColor(135, 248, 185))
                cash_el = fm.elidedText(cash_txt, Qt.TextElideMode.ElideRight, int(badge_w - 6))
                painter.drawText(QRectF(bx + 2, by + badge_h * 0.50, badge_w - 4, badge_h * 0.46), Qt.AlignmentFlag.AlignCenter, cash_el)
            else:
                painter.setPen(accent)
                painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, main_txt)
        else:
            if det.quantity > 1:
                main_txt = f"{unit_txt} ×{det.quantity} = {format_value(total_val)}{trend_mark}"
            else:
                main_txt = f"{unit_txt}{trend_mark}"
            painter.setFont(self._font_badge)
            fm = self._fm_badge
            text_w = fm.horizontalAdvance(main_txt)
            badge_w = max(min(rw - 4, text_w + 18), min(rw + 24, text_w + 18))
            badge_h = 24.0
            bx = rx + (rw - badge_w) / 2.0
            by = max(4.0, ry + 3.0)
            avoid = ([self._drawn_hud_rect] if self._drawn_hud_rect is not None else []) + self._drawn_badge_rects
            bx, by, badge_w, badge_h = resolve_badge_rect(
                bx, by, badge_w, badge_h, self.width(), self.height(), avoid_rects=avoid, prefer_down=True
            )
            pill_rect = QRectF(bx, by, badge_w, badge_h)
            self._drawn_badge_rects.append((int(bx), int(by), int(badge_w), int(badge_h)))
            painter.fillRect(pill_rect, QColor(14, 18, 26))
            painter.setPen(QPen(accent, 2))
            painter.drawRect(pill_rect)
            painter.setPen(accent)
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, main_txt)

            # Bottom EGP / USDT pill on Inventory / Treasure card (never covers fruit center!)
            if cash_txt and rh >= 56.0:
                fm_cash = self._fm_badge
                cw = fm_cash.horizontalAdvance(cash_txt)
                cb_w = min(max(rw - 2.0, 56.0), max(64.0, cw + 12.0))
                cb_h = 16.0
                cb_x = rx + (rw - cb_w) / 2.0
                cb_y = max(by + badge_h + 2.0, ry + rh - cb_h - 2.0)
                avoid_cash = ([self._drawn_hud_rect] if self._drawn_hud_rect is not None else []) + self._drawn_badge_rects
                cb_x, cb_y, cb_w, cb_h = resolve_badge_rect(
                    cb_x, cb_y, cb_w, cb_h, self.width(), self.height(), avoid_rects=avoid_cash, prefer_down=True
                )
                cash_rect = QRectF(cb_x, cb_y, cb_w, cb_h)
                self._drawn_badge_rects.append((int(cb_x), int(cb_y), int(cb_w), int(cb_h)))
                painter.fillRect(cash_rect, QColor(14, 24, 20))
                painter.setPen(QPen(QColor(95, 225, 160), 1))
                painter.drawRect(cash_rect)
                painter.setFont(self._font_badge)
                painter.setPen(QColor(150, 250, 195))
                cash_el = fm_cash.elidedText(cash_txt, Qt.TextElideMode.ElideRight, int(cb_w - 6))
                painter.drawText(cash_rect, Qt.AlignmentFlag.AlignCenter, cash_el)

    def _draw_top_hud(
        self,
        painter: QPainter,
        detections: list[DetectedFruit],
        analysis: FrameAnalysis | None,
        reg: CaptureRegion | None,
    ) -> None:
        mode = self.state.price_mode
        mode_tag = "PERM" if mode == "perm" else "PHYS"
        acc_prefix = f"{self.state.account_label} • " if self.state.account_label else ""
        src_tag = "Roblox" if self.state.roblox_only else "Screen"
        ms_txt = f"{analysis.elapsed_ms:.0f}ms" if analysis else "--"
        tr_tag = " • TRACE" if self.state.trace_on else ""

        if reg is None and self.state.roblox_only:
            title_line = "Waiting for Roblox window...  (or press F7 for Full Screen)"
            sub_line = f"{self.state.sync_status}{tr_tag}  •  [F7] Roblox/Screen  [F9] Sync  [F12] Quit"
            hud_w = 540
        elif self.state.active_tab == "wardrobe" and not self.state.trade_split:
            title_line = "WARDROBE (Cosmetic Skins Only — Not Tradable Fruits)"
            sub_line = (
                f"{acc_prefix}Switch to TREASURE tab to scan & value your tradable fruits • "
                f"Saved Inv: {self.state.inventory_count} • [F8] Hide [F12] Quit"
            )
            hud_w = 660
        elif self.state.trade_split and detections:
            mid_x = (analysis.frame_size[0] / 2.0) if analysis else (self.width() / 2.0)
            left_sum = sum(d.total_value(mode) for d in detections if (d.bbox[0] + d.bbox[2] / 2.0) < mid_x)
            right_sum = sum(d.total_value(mode) for d in detections if (d.bbox[0] + d.bbox[2] / 2.0) >= mid_x)
            diff = right_sum - left_sum
            if abs(diff) <= max(left_sum, right_sum, 1) * 0.05:
                verdict = "FAIR"
            elif diff > 0:
                verdict = f"WIN +{format_value(diff)}"
            else:
                verdict = f"LOSE -{format_value(abs(diff))}"
            bench = self._cash_benchmark()
            l_cash = f" ({format_cash_pair(left_sum, bench)})" if (bench.is_ready and left_sum > 0) else ""
            r_cash = f" ({format_cash_pair(right_sum, bench)})" if (bench.is_ready and right_sum > 0) else ""
            title_line = (
                f"YOU: {format_value(left_sum)}{l_cash}   vs   THEM: {format_value(right_sum)}{r_cash}   |   {verdict}"
            )
            sub_line = (
                f"{acc_prefix}TRADE ({mode_tag}) • {len(detections)} cards • {ms_txt} • "
                f"{self.state.sync_status}{tr_tag} • [F6] Normal [F8] Hide [F9] Sync [F10] Mode [F12] Quit"
            )
            hud_w = 820
        else:
            grand_total = sum(d.total_value(mode) for d in detections)
            total_qty = sum(max(1, d.quantity) for d in detections)
            bench = self._cash_benchmark()
            if self.state.active_tab == "treasure":
                bag_value = format_value(self.state.inventory_bfv)
                if self.state.inventory_unpriced:
                    bag_value += "+?"
                bag_cash = (
                    f" ≈ {format_cash_pair(self.state.inventory_bfv, bench)}"
                    if (bench.is_ready and self.state.inventory_bfv > 0)
                    else ""
                )
                units_txt = f" / {self.state.inventory_units} fruits" if self.state.inventory_units > 0 else ""
                scan_tag = "Complete ✓" if self.state.treasure_scan_status == "Complete" else "Scroll ↓"
                title_line = (
                    f"BAG: {bag_value}{bag_cash}   "
                    f"({self.state.inventory_count} types{units_txt})   [{mode_tag}]  [{scan_tag}]"
                )
                hud_w = 1040
                vis_txt = f"On screen: {len(detections)} cards / {total_qty} fruits ({format_value(grand_total)}) • "
                goal_tag = f"{self.state.goal_step_text} • " if self.state.goal_step_text else ""
                sub_line = (
                    f"{acc_prefix}{vis_txt}{goal_tag}{ms_txt} • {self.state.sync_status}{tr_tag} • "
                    f"[Alt+A] Menu [F5] ResetBag [F8] Hide [F12] Quit"
                )
            else:
                inv_txt = f" • Bag: {self.state.inventory_count}"
                cash_tot = f" ≈ {format_cash_pair(grand_total, bench)}" if (bench.is_ready and grand_total > 0) else ""
                title_line = (
                    f"VISIBLE: {format_value(grand_total)}{cash_tot}   "
                    f"({len(detections)} cards / {total_qty} fruits)   [{mode_tag}]"
                )
                hud_w = 820
                goal_tag = f"{self.state.goal_step_text} • " if self.state.goal_step_text else ""
                sub_line = (
                    f"{acc_prefix}{goal_tag}{src_tag} • {ms_txt}{inv_txt} • {self.state.sync_status}{tr_tag} • "
                    f"[Alt+A] Menu & Prices [F2] Upgrades [F5] ResetBag [F8] Hide [F12] Quit"
                )

        fs = self._font_scale
        hud_w = min(hud_w, max(320, self.width() - 24))
        top_h = max(22.0, round(26.0 * fs))
        sub_h = max(18.0, round(20.0 * fs))
        hud_h = max(50.0, top_h + sub_h + 8.0)
        hx = (self.width() - hud_w) / 2.0
        if self.state.avoid_roblox_chat and self.width() >= 680:
            chat_btn_right = 216.0
            if hx < chat_btn_right:
                max_avail = self.width() - chat_btn_right - 12.0
                if max_avail >= 360.0:
                    hud_w = min(hud_w, max_avail)
                    hx = max(chat_btn_right, (self.width() - hud_w) / 2.0)
        hy = 8.0

        rect = QRectF(hx, hy, hud_w, hud_h)
        self._drawn_hud_rect = (int(hx), int(hy), int(hud_w), int(hud_h))
        painter.fillRect(rect, QColor(14, 18, 26))
        painter.setPen(QPen(QColor(255, 200, 60), 2))
        painter.drawRect(rect)

        painter.setFont(self._font_hud_big)
        painter.setPen(QColor(255, 215, 75))
        fm_hb = self._fm_hud_big
        painter.drawText(
            QRectF(hx + 10, hy + 4, hud_w - 20, top_h),
            Qt.AlignmentFlag.AlignCenter,
            fm_hb.elidedText(title_line, Qt.TextElideMode.ElideRight, int(hud_w - 20)),
        )

        painter.setFont(self._font_hud_small)
        painter.setPen(QColor(185, 198, 215))
        fm_hs = self._fm_hud_small
        painter.drawText(
            QRectF(hx + 10, hy + 4 + top_h, hud_w - 20, sub_h),
            Qt.AlignmentFlag.AlignCenter,
            fm_hs.elidedText(sub_line, Qt.TextElideMode.ElideRight, int(hud_w - 20)),
        )

    def _draw_trade_calculator_hud(
        self,
        painter: QPainter,
        verdict: TradeVerdict,
        detections: list[DetectedFruit],
        analysis: FrameAnalysis | None,
        trade_rect: tuple[float, float, float, float] | None = None,
    ) -> None:
        """
        Render a crisp, docked bloxfruitsvalues.com/calculator-style W/F/L Winner Banner:
          - Docked directly ABOVE the golden TREASURE TRADE box (exact aligned width!)
          - Clean 3-band layout: Winner Verdict + YOU / 40% Beli / THEM + Value Balance Bar
        """
        mode = self.state.price_mode
        mode_tag = "PERM" if mode == "perm" else "PHYS"

        palette = {
            "BIG_WIN": (QColor(14, 54, 34), QColor(70, 240, 145), QColor(95, 255, 165)),
            "WIN": (QColor(14, 48, 30), QColor(85, 235, 150), QColor(110, 250, 170)),
            "FAIR": (QColor(54, 42, 14), QColor(255, 205, 65), QColor(255, 222, 105)),
            "LOSE": (QColor(62, 20, 24), QColor(255, 105, 105), QColor(255, 140, 140)),
            "BIG_LOSE": (QColor(74, 16, 22), QColor(255, 72, 86), QColor(255, 120, 130)),
            "EMPTY": (QColor(22, 28, 40), QColor(125, 165, 215), QColor(200, 220, 245)),
        }
        banner_bg, accent, title_col = palette.get(verdict.code, palette["EMPTY"])

        fs = self._font_scale
        top_band_h = max(24.0, round(28.0 * fs))
        mid_line1_h = max(16.0, round(18.0 * fs))
        mid_line2_h = max(14.0, round(16.0 * fs))
        hud_h = max(76.0, top_band_h + mid_line1_h + mid_line2_h + 22.0)
        if trade_rect is not None:
            tx, ty, tw, _ = trade_rect
            # Quantize minor 4px detection jitter so HUD_RESIZE_OR_JUMP isn't triggered by sub-6px box wobble
            q_tw = round(tw / 8.0) * 8.0
            q_tx = round(tx / 8.0) * 8.0
            q_ty = round(ty / 8.0) * 8.0
            hud_w = min(max(460.0, q_tw), max(460.0, self.width() - 24.0))
            hx = max(10.0, min(self.width() - hud_w - 10.0, q_tx + (q_tw - hud_w) / 2.0))
            hy = max(8.0, q_ty - hud_h - 8.0)
        else:
            hud_w = min(680.0, max(460.0, self.width() - 24.0))
            hx = (self.width() - hud_w) / 2.0
            hy = 10.0

        # Outer clean dark frame
        outer = QRectF(hx, hy, hud_w, hud_h)
        self._drawn_hud_rect = (int(hx), int(hy), int(hud_w), int(hud_h))
        painter.fillRect(outer, QColor(12, 16, 24))
        painter.setPen(QPen(accent, 2))
        painter.drawRect(outer)

        # Row 1: Big Winner Verdict Banner
        bench = self._cash_benchmark()
        top_bar = QRectF(hx + 2, hy + 2, hud_w - 4, top_band_h)
        painter.fillRect(top_bar, banner_bg)
        painter.setFont(self._font_hud_big)
        painter.setPen(title_col)
        fm_big = self._fm_hud_big
        hdr_raw = verdict.headline
        if bench.is_ready and verdict.diff != 0:
            diff_cash = format_cash_pair(verdict.diff, bench, signed=True)
            if diff_cash:
                hdr_raw = f"{hdr_raw}  |  {diff_cash}"
        elided_hdr = fm_big.elidedText(hdr_raw, Qt.TextElideMode.ElideRight, int(hud_w - 16))
        painter.drawText(top_bar, Qt.AlignmentFlag.AlignCenter, elided_hdr)

        # Row 2: Side-by-Side YOU (left) | 40% Beli (center) | THEM (right)
        mid_y = hy + top_band_h + 4.0
        center_w = 138.0
        side_w = max(100.0, (hud_w - center_w - 24.0) / 2.0)

        # Left: YOUR OFFER (+ active account + green READY badge if active!)
        painter.setFont(self._font_badge)
        painter.setPen(QColor(95, 205, 255))
        y_rdy = " [READY ✓]" if self.state.your_ready else ""
        you_lbl = f"YOU ({self.state.account_label})" if self.state.account_label else "YOU"
        fm_you = self._fm_badge
        you_txt = fm_you.elidedText(
            f"{you_lbl}: {format_value(verdict.your_total)}{y_rdy}",
            Qt.TextElideMode.ElideMiddle,
            int(side_w),
        )
        painter.drawText(
            QRectF(hx + 10, mid_y, side_w, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            you_txt,
        )
        painter.setFont(self._font_hud_small)
        painter.setPen(QColor(170, 200, 226))
        y_dem = f" • D{verdict.your_avg_demand:.0f}" if verdict.your_avg_demand > 0 else ""
        q_note = ""
        if self.state.quota_status is not None:
            qs = self.state.quota_status
            q_note = f" • {qs.trades_left}/{qs.max_trades_8h} left"
        y_cash_prefix = (
            format_cash_pair(verdict.your_total, bench)
            if (bench.is_ready and verdict.your_total > 0)
            else "BFV Value"
        )
        fm_you_sub = self._fm_hud_small
        you_sub_el = fm_you_sub.elidedText(
            f"{y_cash_prefix} • {verdict.your_slots}/4{y_dem}{q_note}",
            Qt.TextElideMode.ElideRight,
            int(side_w),
        )
        painter.drawText(
            QRectF(hx + 10, mid_y + 17, side_w, 15),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            you_sub_el,
        )

        # Center pill: Blox Fruits Value Net Diff (warns ONLY if Roblox's in-game cap blocks Accept)
        beli_rect = QRectF(hx + (hud_w - center_w) / 2.0, mid_y + 4, center_w, 24)
        if verdict.beli_ok:
            if verdict.diff > 0:
                b_bg, b_col = QColor(16, 44, 30), QColor(85, 235, 150)
                b_txt = f"BFV +{format_value(verdict.diff)} ✓"
            elif verdict.diff < 0:
                b_bg, b_col = QColor(56, 20, 24), QColor(255, 120, 120)
                b_txt = f"BFV -{format_value(abs(verdict.diff))}"
            else:
                b_bg, b_col = QColor(24, 34, 48), QColor(175, 220, 255)
                b_txt = f"BFV VALUE [{mode_tag}]"
        else:
            beli_lim = int(round(verdict.beli_limit_pct))
            b_bg, b_col = QColor(62, 18, 22), QColor(255, 100, 105)
            b_txt = f"MAX {beli_lim}% LOCK ✗"
        painter.fillRect(beli_rect, b_bg)
        painter.setPen(QPen(b_col, 1.5))
        painter.drawRect(beli_rect)
        painter.setFont(self._font_hud_small)
        painter.setPen(b_col)
        painter.drawText(beli_rect, Qt.AlignmentFlag.AlignCenter, b_txt)

        # Right: THEIR OFFER (+ green READY badge + today profit!)
        right_x = hx + hud_w - side_w - 10
        painter.setFont(self._font_badge)
        painter.setPen(QColor(205, 140, 255))
        t_rdy = "[LAST KNOWN • WAIT]  " if self.state.their_offer_uncertain else ("[READY ✓]  " if self.state.their_ready else "")
        painter.drawText(
            QRectF(right_x, mid_y, side_w, 18),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{t_rdy}{'THEM (LAST KNOWN)' if self.state.their_offer_uncertain else 'THEM'}: {format_value(verdict.their_total)}",
        )
        painter.setFont(self._font_hud_small)
        painter.setPen(QColor(205, 182, 232))
        t_dem = f" • D{verdict.their_avg_demand:.0f}" if verdict.their_avg_demand > 0 else ""
        prof_note = ""
        if self.state.quota_status is not None and self.state.quota_status.today_trades > 0:
            tp = self.state.quota_status.today_profit
            ps = f"+{format_value(tp)}" if tp >= 0 else f"-{format_value(abs(tp))}"
            prof_note = f" • Day {ps}"
        mood_txt = (
            self.state.trade_advice.opponent_mood
            if (self.state.trade_advice is not None and self.state.trade_advice.opponent_mood)
            else "BFV Value"
        )
        t_cash_prefix = (
            f"{format_cash_pair(verdict.their_total, bench)} • "
            if (bench.is_ready and verdict.their_total > 0)
            else ""
        )
        fm_them_sub = self._fm_hud_small
        them_sub_el = fm_them_sub.elidedText(
            f"{t_cash_prefix}{mood_txt} • {verdict.their_slots}/4{t_dem}{prof_note}",
            Qt.TextElideMode.ElideRight,
            int(side_w),
        )
        painter.drawText(
            QRectF(right_x, mid_y + 17, side_w, 15),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            them_sub_el,
        )

        # Row 3: Sleek Visual Balance Bar (7px tall)
        bar_x = hx + 10
        bar_y = hy + 70
        bar_w = hud_w - 20
        bar_h = 7.0
        painter.fillRect(QRectF(bar_x, bar_y, bar_w, bar_h), QColor(28, 34, 46))
        tot = verdict.your_total + verdict.their_total
        if tot > 0:
            left_frac = verdict.your_total / float(tot)
            lw = bar_w * left_frac
            rw = bar_w - lw
            if lw > 1:
                painter.fillRect(QRectF(bar_x, bar_y, lw, bar_h), QColor(72, 185, 255))
            if rw > 1:
                painter.fillRect(QRectF(bar_x + lw, bar_y, rw, bar_h), accent)
        mid_tick = bar_x + bar_w / 2.0
        painter.setPen(QPen(QColor(245, 248, 255), 2))
        painter.drawLine(int(mid_tick), int(bar_y - 2), int(mid_tick), int(bar_y + bar_h + 2))

    def _draw_shield_banner(
        self,
        painter: QPainter,
        shield: ShieldAlert,
        trade_rect: tuple[float, float, float, float] | None = None,
    ) -> None:
        """Render unmistakable crimson Anti-Scam Swap / Accept Danger Shield banner!"""
        sh_h = 54.0
        if trade_rect is not None:
            tx, ty, tw, th = trade_rect
            sh_w = min(max(440.0, tw), self.width() - 24.0)
            sx = max(12.0, min(self.width() - sh_w - 12.0, tx + (tw - sh_w) / 2.0))
            # Place cleanly right above the Accept button / lower trade band so user CANNOT miss it!
            sy = max(100.0, min(self.height() - sh_h - 14.0, ty + th * 0.56))
        else:
            sh_w = min(580.0, self.width() - 24.0)
            sx = (self.width() - sh_w) / 2.0
            sy = self.height() * 0.52

        rect = QRectF(sx, sy, sh_w, sh_h)
        painter.fillRect(rect, QColor(92, 12, 18))
        painter.setPen(QPen(QColor(255, 65, 75), 3))
        painter.drawRect(rect)

        painter.setFont(self._font_hud_big)
        painter.setPen(QColor(255, 235, 120))
        fm_b = self._fm_hud_big
        h_el = fm_b.elidedText(shield.headline, Qt.TextElideMode.ElideRight, int(sh_w - 20))
        painter.drawText(QRectF(sx + 10, sy + 4, sh_w - 20, 26), Qt.AlignmentFlag.AlignCenter, h_el)

        painter.setFont(self._font_hud_small)
        painter.setPen(QColor(255, 200, 200))
        fm_s = self._fm_hud_small
        d_el = fm_s.elidedText(shield.detail, Qt.TextElideMode.ElideRight, int(sh_w - 20))
        painter.drawText(QRectF(sx + 10, sy + 29, sh_w - 20, 20), Qt.AlignmentFlag.AlignCenter, d_el)

    def _draw_ctrlv_space_monitor(
        self,
        painter: QPainter,
        fq: FillQueueSnapshot,
        advice: TradeAdvice | None,
        trade_rect: tuple[float, float, float, float] | None = None,
    ) -> None:
        """
        Left-Docked Live Ctrl+V & Opponent Space Monitor (sits directly next to + Search!):
          1) Shows EXACT fruit currently in Ctrl+V + live state (READY / CHECKING / ADDED / NO SPACE!)
          2) Shows step-by-step fruit icons with ✓ verified checks
          3) Always shows Opponent Storage Intelligence (OK vs Cap N + exact blocked fruits!)
        """
        rejected = list(fq.rejected_fruits)
        if advice is not None:
            for bf in advice.blocked_fruits:
                if bf and bf not in rejected:
                    rejected.append(bf)
        cap_val = fq.receiver_cap if fq.receiver_cap is not None else (
            advice.receiver_capacity if advice is not None else None
        )
        has_space_issue = bool(rejected or cap_val is not None)

        # Show whenever fill_queue is active OR a no-space issue was detected in this trade!
        if not fq.active and not has_space_issue and fq.action_state == "IDLE":
            return

        has_steps = fq.active and len(fq.steps) > 0
        panel_w = 308.0
        hdr_h = 28.0
        body_h = 52.0 if (has_steps or fq.action_state == "STOP_NO_SPACE") else 0.0
        steps_h = 38.0 if has_steps else 0.0
        space_h = 44.0 if has_space_issue else 34.0
        panel_h = hdr_h + body_h + steps_h + space_h + 12.0

        # Dock cleanly to the LEFT of TREASURE TRADE (right beside + Search!)
        # while staying BELOW the top-left Roblox chat window when avoid_roblox_chat is ON.
        bottom_safe_y = max(12.0, self.height() - panel_h - 84.0)
        chat_w, chat_h = self._roblox_chat_rect()[2], self._roblox_chat_rect()[3]
        if trade_rect is not None and (trade_rect[0] - 20.0) >= 250.0:
            tx, ty, _, th = trade_rect
            panel_w = min(panel_w, tx - 20.0)
            px = max(8.0, tx - panel_w - 12.0)
            if self.state.avoid_roblox_chat and px < chat_w:
                chat_clear_y = chat_h + 10.0
                if chat_clear_y <= bottom_safe_y:
                    # Lower-left under Roblox chat & above the Roblox hotbar
                    py = min(bottom_safe_y, max(chat_clear_y, ty + th - panel_h))
                elif self._drawn_advisor_rect is not None:
                    # Very short screen: stack under right-side Advisor panel instead of covering chat
                    ax, ay, aw, ah = self._drawn_advisor_rect
                    alt_y = float(ay + ah + 8.0)
                    if alt_y + panel_h <= self.height() - 12.0:
                        px = float(ax)
                        panel_w = min(panel_w, float(aw))
                        py = alt_y
                    else:
                        py = bottom_safe_y
                else:
                    py = bottom_safe_y
            else:
                py = max(12.0, min(bottom_safe_y, ty))
        else:
            px = 12.0
            py = bottom_safe_y if self.state.avoid_roblox_chat else 76.0

        # Color theme by live state
        st = fq.action_state
        if st in {"NO_SPACE", "STOP_NO_SPACE"}:
            hdr_bg, border_c, hdr_fg = QColor(88, 22, 18), QColor(255, 95, 70), QColor(255, 225, 195)
            hdr_lbl = "⛔ OPPONENT HAS NO SPACE!"
        elif st == "ADDED":
            hdr_bg, border_c, hdr_fg = QColor(14, 72, 42), QColor(75, 245, 150), QColor(185, 255, 215)
            hdr_lbl = "✅ ADDED → SWITCHED TO NEXT!"
        elif st == "CHECKING":
            hdr_bg, border_c, hdr_fg = QColor(68, 52, 14), QColor(255, 210, 70), QColor(255, 238, 165)
            hdr_lbl = "⏳ CHECKING BFV VALUE & SPACE..."
        elif st == "STUCK":
            hdr_bg, border_c, hdr_fg = QColor(74, 46, 12), QColor(255, 175, 55), QColor(255, 228, 165)
            hdr_lbl = "⚠ NOT ENTERING TRADE — CHECK!"
        elif st == "DONE":
            hdr_bg, border_c, hdr_fg = QColor(14, 62, 38), QColor(85, 240, 155), QColor(195, 255, 220)
            hdr_lbl = "✅ ALL FRUITS ADDED!"
        else:
            step_tag = f" [{fq.placed_count + 1}/{fq.total_count}]" if (has_steps and fq.next_step) else ""
            if fq.target_name:
                hdr_bg, border_c, hdr_fg = QColor(58, 44, 12), QColor(255, 210, 60), QColor(255, 240, 170)
                hdr_lbl = f"🎯 TARGET: {fq.target_name}{step_tag}"
            elif fq.next_step is not None and fq.next_step.skip_search:
                hdr_bg, border_c, hdr_fg = QColor(14, 58, 44), QColor(85, 240, 165), QColor(200, 255, 225)
                saved_tag = f" (Saved {fq.searches_saved} Ctrl+V)" if fq.searches_saved > 0 else ""
                hdr_lbl = f"⚡ AI PICKER — NO Ctrl+V{step_tag}{saved_tag}"
            else:
                hdr_bg, border_c, hdr_fg = QColor(16, 42, 66), QColor(75, 215, 255), QColor(205, 245, 255)
                hdr_lbl = f"📋 LIVE Ctrl+V MONITOR{step_tag}"

        outer = QRectF(px, py, panel_w, panel_h)
        painter.fillRect(outer, QColor(12, 16, 24))
        painter.setPen(QPen(border_c, 2.0))
        painter.drawRect(outer)

        # 1) Header Banner
        painter.fillRect(QRectF(px + 2, py + 2, panel_w - 4, hdr_h - 2), hdr_bg)
        painter.setFont(self._font_badge)
        painter.setPen(hdr_fg)
        painter.drawText(
            QRectF(px + 10, py + 2, panel_w - 20, hdr_h - 2),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            hdr_lbl,
        )

        cur_y = py + hdr_h + 4.0

        # 2) Active Ctrl+V Fruit Box (Big icon + exact search word + clear instruction)
        if body_h > 0:
            box_r = QRectF(px + 8, cur_y, panel_w - 16, body_h - 4)
            painter.fillRect(box_r, QColor(18, 25, 38))
            painter.setPen(QPen(border_c, 1.2))
            painter.drawRect(box_r)

            tx_left = px + 14.0
            if fq.next_step is not None:
                self._draw_fruit_icon_tile(
                    painter,
                    fq.next_step.item,
                    tx_left,
                    cur_y + 6.0,
                    size=36,
                    count=1,
                    highlight_gold=True,
                )
                tx_left += 44.0

            avail_w = max(80.0, (px + panel_w - 14.0) - tx_left)
            t1 = fq.status_title or (
                f"Ctrl+V: {fq.next_step.search_text}" if fq.next_step else "Queue Ready"
            )
            t2 = fq.status_sub or "Paste (Ctrl+V / F1) & Click once"

            painter.setFont(self._font_badge)
            painter.setPen(QColor(255, 255, 255))
            fm1 = self._fm_badge
            painter.drawText(
                QRectF(tx_left, cur_y + 4, avail_w, 22),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm1.elidedText(t1, Qt.TextElideMode.ElideRight, int(avail_w)),
            )

            painter.setFont(self._font_tiny)
            sub_col = (
                QColor(255, 195, 145)
                if st in {"NO_SPACE", "STOP_NO_SPACE", "STUCK"}
                else QColor(165, 225, 250)
            )
            painter.setPen(sub_col)
            fm2 = self._fm_tiny
            painter.drawText(
                QRectF(tx_left, cur_y + 26, avail_w, 18),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm2.elidedText(t2, Qt.TextElideMode.ElideRight, int(avail_w)),
            )
            cur_y += body_h

        # 3) Visual Step Strip (1..4 icons with ✓ placed & ▶ active border)
        if steps_h > 0:
            ix = px + 12.0
            iy = cur_y + 3.0
            for step_obj in fq.steps[:4]:
                is_cur = fq.next_step is not None and step_obj.slot_num == fq.next_step.slot_num
                self._draw_fruit_icon_tile(
                    painter,
                    step_obj.item,
                    ix,
                    iy,
                    size=28,
                    count=1,
                    highlight_gold=is_cur,
                )
                if step_obj.placed:
                    chk = QRectF(ix + 13.0, iy + 13.0, 15.0, 15.0)
                    painter.fillRect(chk, QColor(16, 138, 72))
                    painter.setPen(QPen(QColor(145, 255, 185), 1))
                    painter.drawRect(chk)
                    painter.setFont(self._font_tiny)
                    painter.setPen(QColor(255, 255, 255))
                    painter.drawText(chk, Qt.AlignmentFlag.AlignCenter, "✓")
                elif is_cur:
                    painter.setPen(QPen(QColor(80, 230, 255), 2.0))
                    painter.drawRect(QRectF(ix, iy, 28.0, 28.0))
                ix += 34.0

            # Shortcut hint on the right of step icons
            rem_w = max(40.0, (px + panel_w - 10.0) - ix)
            painter.setFont(self._font_tiny)
            painter.setPen(QColor(165, 185, 212))
            painter.drawText(
                QRectF(ix, iy, rem_w, 28.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                "[Alt+X] Skip Full",
            )
            cur_y += steps_h

        # 4) Persistent Opponent Space Intelligence Box (ALWAYS answers: Did we detect he's full?!)
        sp_r = QRectF(px + 8, cur_y + 1, panel_w - 16, space_h - 3)
        if has_space_issue:
            painter.fillRect(sp_r, QColor(64, 24, 16))
            painter.setPen(QPen(QColor(255, 130, 75), 1.5))
            painter.drawRect(sp_r)

            cap_part = f"His Max Cap: {cap_val}" if cap_val else "Storage Full Detected"
            painter.setFont(self._font_tiny)
            painter.setPen(QColor(255, 215, 140))
            painter.drawText(
                QRectF(px + 14, cur_y + 3, panel_w - 28, 18),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                f"📦 DETECTED NO SPACE ✓  ({cap_part})",
            )
            full_list = ", ".join(rejected) if rejected else "Duplicate fruits blocked"
            fm_f = self._fm_tiny
            painter.setPen(QColor(255, 170, 155))
            painter.drawText(
                QRectF(px + 14, cur_y + 21, panel_w - 28, 18),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_f.elidedText(f"⛔ Full / Has it: {full_list}", Qt.TextElideMode.ElideRight, int(panel_w - 28)),
            )
        else:
            painter.fillRect(sp_r, QColor(15, 32, 26))
            painter.setPen(QPen(QColor(65, 175, 120), 1.0))
            painter.drawRect(sp_r)
            painter.setFont(self._font_tiny)
            painter.setPen(QColor(155, 235, 190))
            painter.drawText(
                QRectF(px + 14, cur_y + 2, panel_w - 28, space_h - 5),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                "📦 Opponent Space: OK ✓ (Auto-detects if full)",
            )

    def _draw_market_alert_banner(
        self, painter: QPainter, alert_text: str, top_y: float = 66.0
    ) -> None:
        """Render temporary market price-change notification right under the top HUD."""
        w = min(720, max(360, self.width() - 28))
        h = 26
        x = (self.width() - w) / 2.0
        if self.state.avoid_roblox_chat and self.width() >= 760 and top_y < 100.0:
            chat_btn_right = 216.0
            if x < chat_btn_right:
                w = min(w, self.width() - chat_btn_right - 12.0)
                x = max(chat_btn_right, (self.width() - w) / 2.0)
        y = top_y
        rect = QRectF(x, y, w, h)
        painter.fillRect(rect, QColor(18, 28, 42))
        painter.setPen(QPen(QColor(95, 205, 255), 1.5))
        painter.drawRect(rect)
        painter.setFont(self._font_hud_small)
        painter.setPen(QColor(225, 245, 255))
        fm = self._fm_hud_small
        elided = fm.elidedText(alert_text, Qt.TextElideMode.ElideRight, int(w - 20))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, elided)

    def _get_fruit_pixmap(self, item: FruitItem, size: int = 26) -> QPixmap | None:
        """Load and cache a fruit icon pre-composited onto a dark tile (LWA_COLORKEY safe)."""
        key = (item.slug, size)
        if key in self._icon_cache:
            return self._icon_cache[key]

        src_path: Path | None = None
        if item.local_icon:
            p = Path(item.local_icon)
            if p.exists():
                src_path = p
        if src_path is None:
            p2 = self._icons_dir / f"{item.slug}.png"
            if p2.exists():
                src_path = p2

        if src_path is None:
            self._icon_cache[key] = None
            return None

        raw = QPixmap(str(src_path))
        if raw.isNull():
            self._icon_cache[key] = None
            return None

        inner = max(12, size - 4)
        scaled = raw.scaled(
            inner,
            inner,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        tile = QPixmap(size, size)
        tile.fill(QColor(26, 33, 48))
        tp = QPainter(tile)
        tp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        ox = (size - scaled.width()) // 2
        oy = (size - scaled.height()) // 2
        tp.drawPixmap(ox, oy, scaled)
        tp.end()

        self._icon_cache[key] = tile
        return tile

    def _draw_fruit_icon_tile(
        self,
        painter: QPainter,
        item: FruitItem,
        x: float,
        y: float,
        size: int = 26,
        count: int = 1,
        highlight_gold: bool = False,
    ) -> None:
        """Draw a single fruit icon tile with rarity/value border and optional ×N stack badge."""
        rect = QRectF(x, y, float(size), float(size))
        pm = self._get_fruit_pixmap(item, size=size)
        if pm is not None:
            painter.drawPixmap(int(round(x)), int(round(y)), pm)
        else:
            painter.fillRect(rect, QColor(28, 36, 52))
            painter.setFont(self._font_tiny)
            painter.setPen(QColor(220, 230, 245))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, item.name[:3].upper())

        border_col = QColor(255, 215, 65) if highlight_gold else _value_color(item.physical_value)
        painter.setPen(QPen(border_col, 1.8 if highlight_gold else 1.2))
        painter.drawRect(rect)

        if count > 1:
            badge_w = 16.0 if size >= 24 else 14.0
            badge_h = 11.0
            br = QRectF(x + size - badge_w - 1.0, y + size - badge_h - 1.0, badge_w, badge_h)
            painter.fillRect(br, QColor(12, 16, 24))
            painter.setPen(QPen(QColor(255, 215, 70), 1))
            painter.drawRect(br)
            painter.setFont(self._font_tiny)
            painter.setPen(QColor(255, 225, 95))
            painter.drawText(br, Qt.AlignmentFlag.AlignCenter, f"×{count}")

    def _draw_trade_advisor_panel(
        self,
        painter: QPainter,
        advice: TradeAdvice,
        trade_rect: tuple[float, float, float, float] | None = None,
    ) -> None:
        """
        Render sleek WIN trade suggestions + 40% Beli rule + Trap alerts:
          - Docked neatly to the RIGHT of the golden TREASURE TRADE box whenever space allows
            (so it NEVER covers the Roblox hotbar at the bottom of the screen!).
        """
        # Hide advisor card cleanly if nothing to advise and no patterns yet while trade is empty
        if advice.your_total == 0 and advice.their_total == 0 and not advice.patterns:
            return

        tag_colors = {
            "BUNDLE UP": QColor(60, 238, 215),
            "TARGET": QColor(255, 212, 55),
            "LOWBALL": QColor(255, 175, 65),
            "SWAP WIN": QColor(255, 175, 65),
            "REMOVE": QColor(255, 115, 115),
            "SAFE START": QColor(95, 210, 255),
            "MID BUNDLE": QColor(85, 235, 165),
            "HIGH OFFER": QColor(255, 200, 65),
            "STEP 1": QColor(90, 235, 170),
            "STEP 2": QColor(95, 205, 255),
            "STEP 3": QColor(255, 205, 65),
            "STEP 4": QColor(255, 110, 145),
            "UPGRADE": QColor(255, 215, 70),
            "ASK UPGR": QColor(145, 200, 255),
            "SAFE WIN": QColor(85, 235, 150),
            "MAX WIN": QColor(255, 205, 55),
            "FEW SLOTS": QColor(95, 205, 255),
            "USE EXTRAS": QColor(195, 130, 255),
            "ASK ADD": QColor(255, 120, 110),
        }

        is_upgrade_card = bool(
            advice.patterns and all(p.direction == "upgrade_plan" for p in advice.patterns)
        )
        border_col = (
            QColor(255, 205, 65)
            if is_upgrade_card
            else (
                QColor(80, 230, 145)
                if advice.their_total >= advice.your_total
                else QColor(255, 105, 105)
            )
        )

        # Dock to RIGHT side of TREASURE TRADE box when >= 270px margin exists on the right,
        # OR dock cleanly on top-right when F2 Upgrade Planner is open outside Trade!
        dock_right = False
        standalone_right = False
        if trade_rect is not None:
            tx, ty, tw, th = trade_rect
            right_space = self.width() - (tx + tw) - 22.0
            if right_space >= 270.0:
                dock_right = True
        elif self.state.upgrade_planner_on and not (self.state.trade_split or self.state.auto_trade):
            dock_right = True
            standalone_right = True

        if dock_right:
            if standalone_right:
                panel_w = min(385.0, max(310.0, self.width() * 0.29))
                px = max(12.0, self.width() - panel_w - 14.0)
                py = 72.0
            else:
                assert trade_rect is not None
                tx, ty, tw, _ = trade_rect
                q_tx = round(tx / 8.0) * 8.0
                q_ty = round(ty / 8.0) * 8.0
                q_tw = round(tw / 8.0) * 8.0
                panel_w = min(380.0, self.width() - (q_tx + q_tw) - 22.0)
                px = q_tx + q_tw + 12.0
                py = max(12.0, q_ty)
            fq = self.state.fill_queue
            has_queue = fq is not None and fq.active and len(fq.steps) > 0
            has_blocked = bool(advice.blocked_fruits or advice.receiver_capacity is not None)
            has_worth = bool(advice.worth_warning)
            has_cross = bool(advice.cross_account_tip)
            tactical_sub = advice.take_recommendation or self.state.awareness_status
            has_tact = bool(tactical_sub)
            header_h = 30.0
            tact_h = 18.0 if has_tact else 0.0
            queue_h = 46.0 if has_queue else 0.0
            blocked_h = 22.0 if has_blocked else 0.0
            worth_h = 22.0 if has_worth else 0.0
            cross_h = 22.0 if has_cross else 0.0
            trap_h = 24.0 if advice.trap_warnings else 0.0
            card_h = 70.0
            footer_h = 18.0 if advice.patterns else 0.0
            n_rows = len(advice.patterns)
            panel_h = header_h + tact_h + queue_h + blocked_h + worth_h + cross_h + trap_h + n_rows * card_h + footer_h + 10.0
            if py + panel_h > self.height() - 16.0:
                py = max(12.0, self.height() - panel_h - 16.0)

            rect = QRectF(px, py, panel_w, panel_h)
            self._drawn_advisor_rect = (int(px), int(py), int(panel_w), int(panel_h))
            painter.fillRect(rect, QColor(12, 16, 24))
            painter.setPen(QPen(border_col, 2))
            painter.drawRect(rect)

            # Header
            painter.fillRect(QRectF(px + 2, py + 2, panel_w - 4, header_h - 2), QColor(18, 24, 36))
            painter.setFont(self._font_badge)
            painter.setPen(border_col)
            fm_hdr = self._fm_badge
            hdr_raw = advice.live_ai_verdict or advice.status_headline
            hdr_txt = fm_hdr.elidedText(hdr_raw, Qt.TextElideMode.ElideRight, int(panel_w - 18))
            painter.drawText(
                QRectF(px + 9, py + 2, panel_w - 18, header_h - 2),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                hdr_txt,
            )
            if has_tact:
                painter.setFont(self._font_tiny)
                painter.setPen(QColor(175, 220, 255))
                fm_t = self._fm_tiny
                t_el = fm_t.elidedText(tactical_sub, Qt.TextElideMode.ElideRight, int(panel_w - 18))
                painter.drawText(
                    QRectF(px + 9, py + header_h, panel_w - 18, tact_h),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    t_el,
                )
            header_h = header_h + tact_h

            # Active Live Fill Queue Strip (shows verified ✓ icons + F1 next fruit to type!)
            if has_queue and fq is not None:
                qy = py + header_h + 2.0
                q_rect = QRectF(px + 8, qy, panel_w - 16, queue_h - 4)
                q_bg = QColor(14, 46, 30) if fq.done else QColor(16, 30, 48)
                q_border = QColor(80, 240, 150) if fq.done else QColor(80, 210, 255)
                painter.fillRect(q_rect, q_bg)
                painter.setPen(QPen(q_border, 1.5))
                painter.drawRect(q_rect)

                # Mini verified icon checklist on the left
                qix = px + 14.0
                qiy = qy + 9.0
                for st in fq.steps[:4]:
                    is_next = (fq.next_step is not None and st.slot_num == fq.next_step.slot_num)
                    self._draw_fruit_icon_tile(
                        painter,
                        st.item,
                        qix,
                        qiy,
                        size=24,
                        count=1,
                        highlight_gold=is_next,
                    )
                    if st.placed:
                        # Bright emerald ✓ verified badge!
                        chk = QRectF(qix + 10.0, qiy + 10.0, 14.0, 14.0)
                        painter.fillRect(chk, QColor(16, 130, 68))
                        painter.setPen(QPen(QColor(135, 255, 180), 1))
                        painter.drawRect(chk)
                        painter.setFont(self._font_tiny)
                        painter.setPen(QColor(255, 255, 255))
                        painter.drawText(chk, Qt.AlignmentFlag.AlignCenter, "✓")
                    elif is_next:
                        painter.setPen(QPen(QColor(80, 225, 255), 2.0))
                        painter.drawRect(QRectF(qix, qiy, 24.0, 24.0))
                    qix += 28.0

                # Right side: Live F1 prompt or ALL DONE!
                txt_x = qix + 6.0
                txt_w = max(80.0, (px + panel_w - 14.0) - txt_x)
                if fq.done:
                    painter.setFont(self._font_badge)
                    painter.setPen(QColor(105, 255, 170))
                    painter.drawText(
                        QRectF(txt_x, qy + 3, txt_w, 20),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                        f"✓ ALL {fq.total_count}/{fq.total_count} ADDED!",
                    )
                    painter.setFont(self._font_tiny)
                    painter.setPen(QColor(190, 235, 205))
                    painter.drawText(
                        QRectF(txt_x, qy + 23, txt_w, 15),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                        "Verified in Trade • Alt+0 Clear",
                    )
                elif fq.next_step is not None:
                    nxt = fq.next_step
                    painter.setFont(self._font_badge)
                    if nxt.skip_reason == "TOP_OF_BAG":
                        raw_t1 = f"👆 TOP #{nxt.grid_rank}: Click {nxt.item.name}"
                        raw_t2 = (
                            f"NO Ctrl+V • AI Saved {fq.searches_saved}"
                            if fq.searches_saved > 0
                            else f"Verified {fq.placed_count}/{fq.total_count} • NO Ctrl+V"
                        )
                        c_t1 = QColor(115, 250, 175)
                    elif nxt.skip_reason == "SAME_TILE":
                        raw_t1 = f"👆 Click {nxt.item.name} again"
                        raw_t2 = f"Still open • NO Ctrl+V ({fq.placed_count}/{fq.total_count})"
                        c_t1 = QColor(115, 250, 175)
                    elif nxt.skip_reason == "SHARED_QUERY":
                        raw_t1 = f"⚡ Click {nxt.item.name} now"
                        raw_t2 = f"From '{nxt.search_text}' • NO Ctrl+V"
                        c_t1 = QColor(115, 250, 175)
                    else:
                        raw_t1 = f"Copied: {nxt.search_text}"
                        raw_t2 = f"Verified {fq.placed_count}/{fq.total_count} • [F1] or Ctrl+V"
                        c_t1 = QColor(115, 230, 255)
                    painter.setPen(c_t1)
                    fm_q = self._fm_badge
                    t1 = fm_q.elidedText(
                        raw_t1,
                        Qt.TextElideMode.ElideRight,
                        int(txt_w),
                    )
                    painter.drawText(
                        QRectF(txt_x, qy + 3, txt_w, 20),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                        t1,
                    )
                    painter.setFont(self._font_tiny)
                    painter.setPen(QColor(195, 215, 238))
                    painter.drawText(
                        QRectF(txt_x, qy + 23, txt_w, 15),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                        raw_t2,
                    )

            if has_blocked:
                by = py + header_h + queue_h + 2
                b_rect = QRectF(px + 8, by, panel_w - 16, blocked_h - 3)
                painter.fillRect(b_rect, QColor(58, 36, 12))
                painter.setPen(QPen(QColor(255, 175, 55), 1))
                painter.drawRect(b_rect)
                painter.setFont(self._font_tiny)
                painter.setPen(QColor(255, 215, 125))
                cap_s = f" (Cap {advice.receiver_capacity})" if advice.receiver_capacity else ""
                blk_s = ", ".join(advice.blocked_fruits) if advice.blocked_fruits else "Limited"
                fm_blk = self._fm_tiny
                b_txt_el = fm_blk.elidedText(
                    f"⛔ THEY FULL{cap_s}: {blk_s} — Auto-swapped!",
                    Qt.TextElideMode.ElideRight,
                    int(panel_w - 26),
                )
                painter.drawText(
                    QRectF(px + 13, by, panel_w - 26, blocked_h - 3),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    b_txt_el,
                )

            if has_worth:
                wy = py + header_h + queue_h + blocked_h + 2
                w_rect = QRectF(px + 8, wy, panel_w - 16, worth_h - 3)
                painter.fillRect(w_rect, QColor(52, 42, 12))
                painter.setPen(QPen(QColor(255, 200, 55), 1))
                painter.drawRect(w_rect)
                painter.setFont(self._font_tiny)
                painter.setPen(QColor(255, 228, 120))
                fm_w = self._fm_tiny
                w_el = fm_w.elidedText(f"⏳ {advice.worth_warning}", Qt.TextElideMode.ElideRight, int(panel_w - 26))
                painter.drawText(
                    QRectF(px + 13, wy, panel_w - 26, worth_h - 3),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    w_el,
                )

            if has_cross:
                cxy = py + header_h + queue_h + blocked_h + worth_h + 2
                cx_rect = QRectF(px + 8, cxy, panel_w - 16, cross_h - 3)
                painter.fillRect(cx_rect, QColor(24, 38, 58))
                painter.setPen(QPen(QColor(110, 205, 255), 1))
                painter.drawRect(cx_rect)
                painter.setFont(self._font_tiny)
                painter.setPen(QColor(190, 238, 255))
                fm_cx = self._fm_tiny
                cx_el = fm_cx.elidedText(advice.cross_account_tip, Qt.TextElideMode.ElideRight, int(panel_w - 26))
                painter.drawText(
                    QRectF(px + 13, cxy, panel_w - 26, cross_h - 3),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    cx_el,
                )

            if advice.trap_warnings:
                ty_w = py + header_h + queue_h + blocked_h + worth_h + cross_h + 2
                trap_rect = QRectF(px + 8, ty_w, panel_w - 16, trap_h - 4)
                painter.fillRect(trap_rect, QColor(58, 18, 22))
                painter.setPen(QPen(QColor(255, 100, 100), 1))
                painter.drawRect(trap_rect)
                painter.setFont(self._font_hud_small)
                painter.setPen(QColor(255, 155, 155))
                fm_s = self._fm_hud_small
                w_txt = fm_s.elidedText("⚠ TRAP: " + ", ".join(advice.trap_warnings), Qt.TextElideMode.ElideRight, int(panel_w - 28))
                painter.drawText(QRectF(px + 14, ty_w, panel_w - 28, trap_h - 4), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, w_txt)

            for idx, pat in enumerate(advice.patterns):
                cy = py + header_h + queue_h + blocked_h + worth_h + cross_h + trap_h + idx * card_h + 4
                tag_col = tag_colors.get(pat.tag, QColor(180, 210, 245))
                is_selected = has_queue and fq is not None and fq.pattern_index == idx
                # Subtle card row background (cyan highlight if picked via Alt+1..4!)
                row_bg = QRectF(px + 8, cy, panel_w - 16, card_h - 5)
                painter.fillRect(row_bg, QColor(20, 30, 46) if is_selected else QColor(18, 23, 34))
                painter.setPen(QPen(QColor(80, 220, 255) if is_selected else QColor(42, 52, 72), 1.6 if is_selected else 1))
                painter.drawRect(row_bg)

                # Row 1: [#1] [TAG] [40%/90% ✓]  ...  +Profit WIN / → Target (+Profit)
                num_rect = QRectF(px + 12, cy + 3, 20, 16)
                painter.fillRect(num_rect, QColor(28, 65, 92) if is_selected else QColor(28, 34, 48))
                painter.setPen(QPen(QColor(95, 225, 255) if is_selected else QColor(120, 138, 165), 1))
                painter.drawRect(num_rect)
                painter.setFont(self._font_tiny)
                painter.setPen(QColor(235, 248, 255) if is_selected else QColor(180, 195, 218))
                painter.drawText(num_rect, Qt.AlignmentFlag.AlignCenter, str(idx + 1))

                tag_rect = QRectF(px + 35, cy + 3, 68, 16)
                painter.fillRect(tag_rect, QColor(26, 33, 48))
                painter.setPen(QPen(tag_col, 1.2))
                painter.drawRect(tag_rect)
                painter.setFont(self._font_tiny)
                painter.setPen(tag_col)
                painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, pat.tag)

                beli_rect = QRectF(px + 106, cy + 3, 46, 16)
                if pat.their_total <= 0 and pat.direction == "add_yours":
                    n_sl = sum(cnt for _, cnt in pat.items)
                    b_col = QColor(140, 195, 240)
                    b_txt = f"{n_sl} slot" if n_sl == 1 else f"{n_sl} slots"
                elif pat.beli_ok:
                    b_col = QColor(80, 230, 145)
                    b_txt = f"+{pat.profit_pct:.0f}% ✓" if pat.profit > 0 else "BFV ✓"
                else:
                    b_col = QColor(255, 105, 105)
                    b_txt = "LOCK ✗"
                painter.setPen(QPen(b_col, 1))
                painter.drawRect(beli_rect)
                painter.setPen(b_col)
                painter.drawText(beli_rect, Qt.AlignmentFlag.AlignCenter, b_txt)

                bench = self._cash_benchmark()
                if (pat.direction == "upgrade_plan" or pat.tag == "TARGET") and pat.target_item is not None:
                    p_cash = f" / {format_egp(compute_cash_valuation(pat.profit, bench).fair_egp)}" if (bench.is_ready and pat.profit > 0) else ""
                    profit_txt = f"→ {pat.target_item.name} (+{format_value(pat.profit)}{p_cash})"
                    action_lbl = "SNIPE" if pat.tag == "TARGET" else "GIVE"
                    caption_txt = f"{pat.compact_items_text()} ({format_value(pat.add_value)}) → {pat.target_item.name} ({format_value(pat.their_total)})"
                else:
                    if pat.their_total <= 0 and pat.direction == "add_yours":
                        o_cash = f" ({format_cash_pair(pat.add_value, bench)})" if (bench.is_ready and pat.add_value > 0) else ""
                        profit_txt = f"Offer: {format_value(pat.add_value)}{o_cash}"
                    else:
                        if pat.profit > 0:
                            p_cash = f" ({format_egp(compute_cash_valuation(pat.profit, bench).fair_egp)})" if bench.is_ready else " WIN"
                            acc_s = (
                                f" • ~{int(round(pat.accept_prob * 100))}%"
                                if (pat.accept_prob > 0.0 and pat.direction in {"add_yours", "swap_yours"})
                                else ""
                            )
                            profit_txt = f"+{format_value(pat.profit)}{p_cash}{acc_s}"
                        else:
                            profit_txt = format_value(pat.add_value)
                    if pat.direction == "ask_them":
                        action_lbl = "ASK"
                    elif pat.direction == "swap_yours":
                        action_lbl = "SWAP"
                    elif pat.direction == "remove_yours":
                        action_lbl = "REM"
                    else:
                        action_lbl = "ADD"
                    caption_txt = pat.items_text()

                painter.setFont(self._font_badge)
                painter.setPen(QColor(90, 240, 155) if pat.profit > 0 else QColor(255, 210, 80))
                fm_b = self._fm_badge
                p_elided = fm_b.elidedText(profit_txt, Qt.TextElideMode.ElideRight, int(panel_w - 170))
                painter.drawText(
                    QRectF(px + 156, cy + 2, panel_w - 170, 17),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                    p_elided,
                )

                # Row 2: Visual Fruit Icons Strip (actual fruit pictures!)
                icon_size = 28
                ix = px + 14.0
                iy = cy + 21.0
                # Compact action label pill on left
                lbl_w = 34.0
                lbl_rect = QRectF(ix, iy + 6.0, lbl_w, 16.0)
                painter.fillRect(lbl_rect, QColor(28, 36, 52))
                painter.setFont(self._font_tiny)
                painter.setPen(QColor(175, 195, 220))
                painter.drawText(lbl_rect, Qt.AlignmentFlag.AlignCenter, action_lbl)
                ix += lbl_w + 6.0

                is_tgt_card = (pat.direction == "upgrade_plan" or pat.tag == "TARGET") and pat.target_item is not None
                max_ix = px + panel_w - (58.0 if is_tgt_card else 14.0)
                for j, (it, cnt) in enumerate(pat.items):
                    if j > 0:
                        if ix + 10.0 > max_ix:
                            break
                        painter.setFont(self._font_hud_small)
                        painter.setPen(QColor(145, 160, 185))
                        painter.drawText(QRectF(ix, iy, 10.0, float(icon_size)), Qt.AlignmentFlag.AlignCenter, "+")
                        ix += 10.0
                    if ix + icon_size > max_ix:
                        break
                    self._draw_fruit_icon_tile(painter, it, ix, iy, size=icon_size, count=cnt, highlight_gold=False)
                    ix += icon_size + 3.0

                # For UPGRADE / TARGET cards, draw gold arrow + Target Fruit icon!
                if is_tgt_card and pat.target_item is not None:
                    arrow_x = min(ix + 2.0, px + panel_w - 54.0)
                    painter.setFont(self._font_badge)
                    painter.setPen(QColor(255, 215, 70))
                    painter.drawText(QRectF(arrow_x, iy, 16.0, float(icon_size)), Qt.AlignmentFlag.AlignCenter, "→")
                    self._draw_fruit_icon_tile(
                        painter,
                        pat.target_item,
                        arrow_x + 17.0,
                        iy,
                        size=icon_size,
                        count=1,
                        highlight_gold=True,
                    )

                # Row 3: Compact fruit names + values subtitle right under the icons
                painter.setFont(self._font_tiny)
                painter.setPen(QColor(195, 206, 224))
                fm_t = self._fm_tiny
                cap_elided = fm_t.elidedText(caption_txt, Qt.TextElideMode.ElideRight, int(panel_w - 28))
                painter.drawText(
                    QRectF(px + 14, cy + 51, panel_w - 28, 13),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    cap_elided,
                )

            if footer_h > 0:
                fy = py + panel_h - footer_h - 3.0
                painter.setFont(self._font_tiny)
                painter.setPen(QColor(150, 172, 202))
                painter.drawText(
                    QRectF(px + 10, fy, panel_w - 20, footer_h),
                    Qt.AlignmentFlag.AlignCenter,
                    "1..9 Pick • Ctrl+V/[F1] • Alt+X Skip • Alt+S Log",
                )
            return

        # Fallback bottom wide panel (kept ABOVE Roblox hotbar!)
        row_h = 32
        header_h = 28
        trap_h = 24 if advice.trap_warnings else 0
        pad_y = 10
        n_rows = len(advice.patterns)
        panel_h = header_h + trap_h + n_rows * row_h + pad_y
        panel_w = min(820, max(500, self.width() - 28))

        px = (self.width() - panel_w) / 2.0
        py = max(100.0, self.height() - panel_h - 92.0)

        rect = QRectF(px, py, panel_w, panel_h)
        self._drawn_advisor_rect = (int(px), int(py), int(panel_w), int(panel_h))
        painter.fillRect(rect, QColor(12, 16, 24))
        painter.setPen(QPen(border_col, 2))
        painter.drawRect(rect)

        # Header headline
        painter.setFont(self._font_badge)
        painter.setPen(border_col)
        fm_hdr = self._fm_badge
        hdr_txt = fm_hdr.elidedText(advice.status_headline, Qt.TextElideMode.ElideRight, int(panel_w - 24))
        painter.drawText(
            QRectF(px + 12, py + 4, panel_w - 24, header_h - 2),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            hdr_txt,
        )

        # Trap / Low-Demand warning line if their side has Underpaid / Dropping fruits
        if advice.trap_warnings:
            ty = py + header_h
            trap_rect = QRectF(px + 10, ty + 1, panel_w - 20, trap_h - 3)
            painter.fillRect(trap_rect, QColor(58, 18, 22))
            painter.setPen(QPen(QColor(255, 100, 100), 1))
            painter.drawRect(trap_rect)
            painter.setFont(self._font_hud_small)
            painter.setPen(QColor(255, 155, 155))
            warn_str = "⚠ TRAP / LOW DEMAND ON THEIR SIDE:  " + "  •  ".join(advice.trap_warnings)
            painter.drawText(
                QRectF(px + 18, ty + 1, panel_w - 36, trap_h - 3),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                warn_str,
            )

        for idx, pat in enumerate(advice.patterns):
            ry = py + header_h + trap_h + idx * row_h + 2
            tag_col = tag_colors.get(pat.tag, QColor(180, 210, 245))

            # Pattern tag pill
            tag_rect = QRectF(px + 12, ry + 4, 82, row_h - 10)
            painter.fillRect(tag_rect, QColor(24, 30, 44))
            painter.setPen(QPen(tag_col, 1.5))
            painter.drawRect(tag_rect)
            painter.setFont(self._font_hud_small)
            painter.setPen(tag_col)
            painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, pat.tag)

            # 40%/90% Beli Rule pill right next to tag
            beli_w = 54.0
            beli_rect = QRectF(px + 99, ry + 4, beli_w, row_h - 10)
            if pat.beli_ok:
                b_col = QColor(80, 230, 145)
                b_txt = f"+{pat.profit_pct:.0f}% ✓" if pat.profit > 0 else "BFV ✓"
                b_bg = QColor(16, 40, 28)
            else:
                b_col = QColor(255, 105, 105)
                b_txt = "LOCK ✗"
                b_bg = QColor(52, 18, 22)
            painter.fillRect(beli_rect, b_bg)
            painter.setPen(QPen(b_col, 1.2))
            painter.drawRect(beli_rect)
            painter.setFont(self._font_hud_small)
            painter.setPen(b_col)
            painter.drawText(beli_rect, Qt.AlignmentFlag.AlignCenter, b_txt)

            # Inline fruit icon strip (24×24px)
            icon_sz = 24
            ix = px + 160.0
            iy = ry + 3.0
            for it, cnt in pat.items[:4]:
                self._draw_fruit_icon_tile(painter, it, ix, iy, size=icon_sz, count=cnt, highlight_gold=False)
                ix += icon_sz + 3.0
            if (pat.direction == "upgrade_plan" or pat.tag == "TARGET") and pat.target_item is not None:
                painter.setFont(self._font_badge)
                painter.setPen(QColor(255, 215, 70))
                painter.drawText(QRectF(ix, iy, 14.0, float(icon_sz)), Qt.AlignmentFlag.AlignCenter, "→")
                ix += 15.0
                self._draw_fruit_icon_tile(
                    painter, pat.target_item, ix, iy, size=icon_sz, count=1, highlight_gold=True
                )
                ix += icon_sz + 6.0
            else:
                ix += 4.0

            # Right-side profit summary
            if (pat.direction == "upgrade_plan" or pat.tag == "TARGET") and pat.target_item is not None:
                right_txt = f"→ {pat.target_item.name} (+{format_value(pat.profit)} WIN)"
                combo_line = f"{pat.compact_items_text()} ({format_value(pat.add_value)})"
            elif pat.direction == "ask_them":
                right_txt = f"Them: {format_value(pat.their_total)}  (+{format_value(pat.profit)} WIN)"
                combo_line = f"Ask: {pat.items_text()}"
            elif pat.direction == "swap_yours":
                right_txt = (
                    f"→ {format_value(pat.resulting_your_total)}  "
                    f"(+{format_value(pat.profit)} WIN / {pat.profit_pct:.0f}%)"
                )
                combo_line = f"Swap: {pat.items_text()}"
            elif pat.direction == "remove_yours":
                right_txt = (
                    f"→ {format_value(pat.resulting_your_total)}  "
                    f"(+{format_value(pat.profit)} WIN)"
                    if pat.profit > 0
                    else f"→ {format_value(pat.resulting_your_total)} (FAIR)"
                )
                combo_line = f"Remove: {pat.items_text()}"
            else:
                right_txt = (
                    f"→ {format_value(pat.resulting_your_total)}  "
                    f"(+{format_value(pat.profit)} WIN / {pat.profit_pct:.0f}%)"
                )
                combo_line = f"Add: {pat.items_text()}"

            right_w = 215.0
            right_rect = QRectF(px + panel_w - right_w - 12, ry, right_w, row_h - 2)
            painter.setFont(self._font_badge)
            painter.setPen(QColor(90, 240, 155) if pat.profit > 0 else QColor(255, 210, 80))
            painter.drawText(
                right_rect,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                right_txt,
            )

            # Middle combo fruits text (right after icons)
            mid_w = max(40.0, (px + panel_w - right_w - 18.0) - ix)
            mid_rect = QRectF(ix, ry, mid_w, row_h - 2)
            painter.setFont(self._font_hud_small)
            painter.setPen(QColor(235, 240, 248))
            fm = self._fm_hud_small
            combo_txt = fm.elidedText(
                combo_line,
                Qt.TextElideMode.ElideRight,
                int(mid_rect.width()),
            )
            painter.drawText(
                mid_rect,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                combo_txt,
            )
