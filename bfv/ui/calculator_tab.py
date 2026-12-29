"""PySide6 W/F/L Trade Calculator tab mirroring BFV Hub web `#/calculator`."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..advisor import _is_special_item, _trade_beli_price
from ..calc_engine import (
    MAX_CALC_SLOTS,
    CalcBeliCheck,
    CalcSlot,
    build_calc_share_url,
    compute_mixed_beli_check_and_fillers,
    evaluate_calculator_trade,
    matches_item_query,
)
from ..config import load_config
from ..i18n import normalize_lang
from ..models import CashBenchmark, FruitItem, format_egp, format_usdt, format_value
from ..scraper import PriceCatalog, _is_banner_dimensions

_VERDICT_LABELS: dict[str, dict[str, tuple[str, str, str]]] = {
    "en": {
        "BIG_WIN": ("BIG WIN", "#0e3a24", "#4ff5a0"),
        "WIN": ("WIN", "#0e3320", "#65f2a8"),
        "SMALL_WIN": ("SMALL WIN", "#102e20", "#8ef7c1"),
        "FAIR": ("FAIR", "#382c10", "#ffd666"),
        "SMALL_LOSS": ("SMALL LOSS", "#3d1e1b", "#ffa299"),
        "LOSS": ("LOSS", "#47171a", "#ff7b7b"),
        "BIG_LOSS": ("BIG LOSS", "#571216", "#ff5260"),
    },
    "ar": {
        "BIG_WIN": ("مكسب كبير", "#0e3a24", "#4ff5a0"),
        "WIN": ("مكسب", "#0e3320", "#65f2a8"),
        "SMALL_WIN": ("مكسب بسيط", "#102e20", "#8ef7c1"),
        "FAIR": ("عادل", "#382c10", "#ffd666"),
        "SMALL_LOSS": ("خسارة بسيطة", "#3d1e1b", "#ffa299"),
        "LOSS": ("خسارة", "#47171a", "#ff7b7b"),
        "BIG_LOSS": ("خسارة كبيرة", "#571216", "#ff5260"),
    },
}

_ICON_PIXMAP_CACHE: dict[tuple[str, int, str], QPixmap | None] = {}


def load_local_icon_pixmap(item: FruitItem, icons_dir: Path, size: int = 34) -> QPixmap | None:
    """Load & cache local fruit icon pixmap (with banner guard & web/public fallback)."""
    slug = (item.slug or "").strip().lower()
    cache_key = (slug, size, str(icons_dir))
    if cache_key in _ICON_PIXMAP_CACHE:
        return _ICON_PIXMAP_CACHE[cache_key]

    candidates: list[Path] = []
    if item.local_icon:
        candidates.append(Path(item.local_icon))
    if slug:
        candidates.append(icons_dir / f"{slug}.png")
        if slug.endswith("-fruit"):
            candidates.append(icons_dir / f"{slug[:-6]}.png")
        repo_icons = Path(__file__).resolve().parent.parent.parent / "web" / "public" / "icons"
        candidates.append(repo_icons / f"{slug}.png")

    result: QPixmap | None = None
    for path in candidates:
        if not path.exists():
            continue
        pm = QPixmap(str(path))
        if pm.isNull() or _is_banner_dimensions(pm.width(), pm.height()):
            continue
        result = pm.scaled(
            size,
            size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        break
    if len(_ICON_PIXMAP_CACHE) > 512:
        _ICON_PIXMAP_CACHE.clear()
    _ICON_PIXMAP_CACHE[cache_key] = result
    return result


class WflMeterWidget(QWidget):
    """Painted horizontal W/F/L balance bar matching the web calculator meter."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pct: float = 50.0
        self._pointer_color = QColor("#ffd666")
        self.setFixedHeight(16)

    def set_diff_pct(self, diff_pct: float, accent_hex: str) -> None:
        self._pct = max(0.0, min(100.0, 50.0 + float(diff_pct)))
        self._pointer_color = QColor(accent_hex)
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        track_y = 4.0
        track_h = h - 8.0
        painter.fillRect(QRectF(0, track_y, w * 0.42, track_h), QColor("#571c22"))
        painter.fillRect(QRectF(w * 0.42, track_y, w * 0.16, track_h), QColor("#5a4718"))
        painter.fillRect(QRectF(w * 0.58, track_y, w * 0.42, track_h), QColor("#154a30"))
        painter.setPen(QPen(QColor("#334155"), 1))
        painter.drawRect(QRectF(0.5, track_y, w - 1.0, track_h))
        mid_x = w / 2.0
        painter.setPen(QPen(QColor("#cbd5e1"), 2))
        painter.drawLine(int(mid_x), 1, int(mid_x), int(h - 1))
        px = max(4.0, min(w - 4.0, (self._pct / 100.0) * w))
        painter.setBrush(self._pointer_color)
        painter.setPen(QPen(QColor("#0b0f17"), 1.5))
        painter.drawEllipse(QRectF(px - 6.0, 2.0, 12.0, 12.0))
        painter.end()


class CalcItemPickerDialog(QDialog):
    """Searchable EN/AR item picker dialog with icons and Physical/Perm toggle."""

    def __init__(
        self,
        parent: QWidget,
        items: list[FruitItem],
        icons_dir: Path,
        title: str,
        ui_lang: str,
    ) -> None:
        super().__init__(parent)
        self._items = items
        self._icons_dir = icons_dir
        self._lang = normalize_lang(ui_lang)
        self.selected_item: FruitItem | None = None
        self.selected_mode: str = "physical"

        self.setWindowTitle(title)
        self.resize(520, 560)
        self.setStyleSheet(
            "QDialog { background-color: #0d121c; color: #eaf2ff; }"
            "QLineEdit, QComboBox { background-color: #141c2b; border: 1px solid #30425f; "
            "border-radius: 5px; padding: 6px 8px; color: #eaf2ff; }"
            "QListWidget { background-color: #101724; border: 1px solid #283650; border-radius: 6px; color: #eaf2ff; }"
            "QListWidget::item { padding: 6px; border-bottom: 1px solid #1c2638; }"
            "QListWidget::item:selected { background-color: #1e3b5c; color: #ffd666; }"
        )
        self._build_ui()
        self._populate()
        self.search_edit.setFocus()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        top = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "ابحث بالعربي أو الإنجليزي..." if self._lang == "ar" else "Search English or Arabic..."
        )
        self.search_edit.textChanged.connect(self._populate)
        top.addWidget(self.search_edit, 2)

        self.cat_combo = QComboBox()
        self.cat_combo.addItems(["All", "Fruits", "Skins", "Limiteds", "Gamepasses"])
        self.cat_combo.currentIndexChanged.connect(self._populate)
        top.addWidget(self.cat_combo)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Physical" if self._lang == "en" else "عادية", "physical")
        self.mode_combo.addItem("Perm" if self._lang == "en" else "دائمة", "perm")
        self.mode_combo.currentIndexChanged.connect(self._populate)
        top.addWidget(self.mode_combo)
        lay.addLayout(top)

        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(self._accept_selected)
        lay.addWidget(self.list_widget, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = QPushButton("إلغاء" if self._lang == "ar" else "Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_add = QPushButton("✓ إضافة" if self._lang == "ar" else "✓ Add Item")
        btn_add.setObjectName("AddBtn")
        btn_add.clicked.connect(self._accept_selected)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_add)
        lay.addLayout(btn_row)

    def _populate(self) -> None:
        query = self.search_edit.text()
        cat_flt = self.cat_combo.currentText()
        mode = str(self.mode_combo.currentData() or "physical")
        matched = [
            it
            for it in self._items
            if (cat_flt == "All" or it.category == cat_flt)
            and not (mode == "perm" and (_is_special_item(it) or it.perm_value <= 0))
            and matches_item_query(it, query)
        ]
        matched.sort(key=lambda x: (-x.value_for_mode(mode), x.name.lower()))

        self.list_widget.clear()
        for it in matched:
            val = it.value_for_mode(mode)
            beli_str = f" • Beli ${format_value(_trade_beli_price(it))}" if mode == "physical" else ""
            dem = it.perm_demand if (mode == "perm" and getattr(it, "perm_demand", 0) > 0) else it.demand
            li = QListWidgetItem(
                f"{it.name}  [{it.category}]  —  {format_value(val)} BFV  (D{dem}/10){beli_str}"
            )
            li.setData(Qt.ItemDataRole.UserRole, it.slug)
            pm = load_local_icon_pixmap(it, self._icons_dir, size=26)
            if pm is not None:
                li.setIcon(QIcon(pm))
            self.list_widget.addItem(li)
        if self.list_widget.count() > 0:
            self.list_widget.setCurrentRow(0)

    def _accept_selected(self) -> None:
        cur = self.list_widget.currentItem()
        if cur is None:
            return
        slug = str(cur.data(Qt.ItemDataRole.UserRole) or "")
        found = next((x for x in self._items if x.slug == slug), None)
        if found is None:
            return
        mode = str(self.mode_combo.currentData() or "physical")
        if _is_special_item(found) or found.perm_value <= 0:
            mode = "physical"
        self.selected_item = found
        self.selected_mode = mode
        self.accept()


class TradeCalculatorWidget(QWidget):
    """Native W/F/L Trade Calculator mirroring `https://goky40.github.io/bfv/#/calculator`."""

    def __init__(
        self,
        base_dir: Path,
        catalog_getter: Callable[[], PriceCatalog],
        status_callback: Callable[[str], None] | None = None,
        lang: str = "en",
    ) -> None:
        super().__init__()
        self._base_dir = Path(base_dir)
        self._cfg_path = self._base_dir / "config.json"
        self._icons_dir = self._base_dir / "cache" / "icons"
        self._catalog_getter = catalog_getter
        self._status_callback = status_callback
        self._lang = normalize_lang(lang)
        self._font_scale = 1.0
        self._give_slots: list[CalcSlot] = []
        self._get_slots: list[CalcSlot] = []
        self._build_ui()
        self.refresh_data()

    def _tr(self, en: str, ar: str) -> str:
        return ar if self._lang == "ar" else en

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        lay.addWidget(self._build_board_card())
        lay.addWidget(self._build_verdict_card())
        lay.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll)
        self._apply_texts()

    def _build_board_card(self) -> QFrame:
        hdr_card = QFrame()
        hdr_card.setObjectName("Card")
        hc_lay = QVBoxLayout(hdr_card)
        hc_lay.setContentsMargins(10, 10, 10, 10)
        hc_lay.setSpacing(8)

        top_row = QHBoxLayout()
        title_col = QVBoxLayout()
        self.lbl_title = QLabel()
        self.lbl_title.setStyleSheet("color: #ffd666; font-weight: 800;")
        self.lbl_sub = QLabel()
        self.lbl_sub.setObjectName("Muted")
        self.lbl_sub.setWordWrap(True)
        title_col.addWidget(self.lbl_title)
        title_col.addWidget(self.lbl_sub)
        top_row.addLayout(title_col, 1)

        self.btn_swap = QPushButton()
        self.btn_swap.clicked.connect(self._on_swap)
        self.btn_clear = QPushButton()
        self.btn_clear.setObjectName("DangerBtn")
        self.btn_clear.clicked.connect(self._on_clear)
        self.btn_copy_link = QPushButton()
        self.btn_copy_link.clicked.connect(self._on_copy_link)
        self.btn_open_web = QPushButton()
        self.btn_open_web.setObjectName("AddBtn")
        self.btn_open_web.clicked.connect(self._on_open_web)
        for btn in (self.btn_swap, self.btn_clear, self.btn_copy_link, self.btn_open_web):
            top_row.addWidget(btn)
        hc_lay.addLayout(top_row)

        board_row = QHBoxLayout()
        board_row.setSpacing(10)
        self._give_panel, self._give_header_lbl, self._give_count_lbl, self._give_grid, self._give_totals_lbl = (
            self._make_side_panel("give")
        )
        self._get_panel, self._get_header_lbl, self._get_count_lbl, self._get_grid, self._get_totals_lbl = (
            self._make_side_panel("get")
        )
        board_row.addWidget(self._give_panel, 1)
        board_row.addWidget(self._get_panel, 1)
        hc_lay.addLayout(board_row)
        return hdr_card

    def _build_verdict_card(self) -> QFrame:
        verd_card = QFrame()
        verd_card.setObjectName("Card")
        vc_lay = QVBoxLayout(verd_card)
        vc_lay.setContentsMargins(12, 10, 12, 10)
        vc_lay.setSpacing(8)

        v_top = QHBoxLayout()
        self.lbl_verdict_pill = QLabel()
        self.lbl_verdict_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_diff_pct = QLabel()
        self.lbl_diff_pct.setStyleSheet("font-weight: 800; color: #f8fafc;")
        self.lbl_flip_profit = QLabel()
        self.lbl_flip_profit.setStyleSheet("font-weight: 700; color: #ffd666;")
        self.lbl_flip_profit.setWordWrap(True)
        v_top.addWidget(self.lbl_verdict_pill)
        v_top.addWidget(self.lbl_diff_pct)
        v_top.addStretch(1)
        v_top.addWidget(self.lbl_flip_profit)
        vc_lay.addLayout(v_top)

        self.meter = WflMeterWidget()
        vc_lay.addWidget(self.meter)

        self.lbl_compare_strip = QLabel()
        self.lbl_compare_strip.setObjectName("Muted")
        self.lbl_compare_strip.setWordWrap(True)
        vc_lay.addWidget(self.lbl_compare_strip)

        self.beli_box = QFrame()
        self.beli_lay = QVBoxLayout(self.beli_box)
        self.beli_lay.setContentsMargins(10, 8, 10, 8)
        self.beli_lay.setSpacing(6)
        self.lbl_beli_status = QLabel()
        self.lbl_beli_status.setWordWrap(True)
        self.beli_lay.addWidget(self.lbl_beli_status)
        self.filler_row = QHBoxLayout()
        self.filler_row.setSpacing(6)
        self.beli_lay.addLayout(self.filler_row)
        vc_lay.addWidget(self.beli_box)
        return verd_card

    def _make_side_panel(self, side: str):
        accent = "#f59e0b" if side == "give" else "#34d399"
        panel = QFrame()
        panel.setStyleSheet(
            f"QFrame {{ background-color: #101724; border: 1px solid {accent}66; border-radius: 8px; }}"
        )
        p_lay = QVBoxLayout(panel)
        p_lay.setContentsMargins(10, 8, 10, 8)
        p_lay.setSpacing(8)

        hdr_row = QHBoxLayout()
        hdr_lbl = QLabel()
        hdr_lbl.setStyleSheet(f"color: {accent}; font-weight: 800; border: none;")
        cnt_lbl = QLabel("0/4")
        cnt_lbl.setStyleSheet(
            "color: #cbd5e1; background: #1e293b; border: 1px solid #334155; "
            "border-radius: 4px; padding: 2px 7px; font-weight: 700;"
        )
        hdr_row.addWidget(hdr_lbl)
        hdr_row.addStretch(1)
        hdr_row.addWidget(cnt_lbl)
        p_lay.addLayout(hdr_row)

        grid = QGridLayout()
        grid.setSpacing(7)
        p_lay.addLayout(grid, 1)

        totals_lbl = QLabel()
        totals_lbl.setWordWrap(True)
        totals_lbl.setStyleSheet(
            "color: #dbeafe; background: #0c121e; border: 1px solid #24334d; "
            "border-radius: 5px; padding: 6px 8px;"
        )
        p_lay.addWidget(totals_lbl)
        return panel, hdr_lbl, cnt_lbl, grid, totals_lbl

    def _apply_texts(self) -> None:
        self.lbl_title.setText(self._tr("🧮 W/F/L Trade Calculator", "🧮 حاسبة التداول الاحترافية (W/F/L)"))
        self.lbl_sub.setText(
            self._tr(
                "Build 4v4 trades, toggle Physical/Perm, check the 40% Beli rule & EGP/USDT cash diff — matches BFV Hub #/calculator.",
                "احسب صفقات 4 ضد 4، بدّل بين العادية والدائمة، افحص شرط 40% Beli وفرق السعر بالجنيه والدولار — مطابقة لحاسبة الموقع.",
            )
        )
        self.btn_swap.setText(self._tr("⇄ Swap", "⇄ عكس"))
        self.btn_clear.setText(self._tr("🧹 Clear", "🧹 مسح"))
        self.btn_copy_link.setText(self._tr("🔗 Copy Web Link", "🔗 نسخ رابط الموقع"))
        self.btn_open_web.setText(self._tr("🌐 Open #/calculator", "🌐 فتح في الموقع"))
        self._give_header_lbl.setText(self._tr("YOU GIVE", "أنت تعطي"))
        self._get_header_lbl.setText(self._tr("YOU GET", "أنت تحصل"))

    def apply_language(self, new_lang: str) -> None:
        self._lang = normalize_lang(new_lang)
        self._apply_texts()
        self.refresh_data()

    def apply_font_scale(self, scale: float) -> None:
        self._font_scale = max(0.75, min(1.5, float(scale)))
        base_px = max(10, round(12 * self._font_scale))
        title_px = max(12, round(15 * self._font_scale))
        self.lbl_title.setStyleSheet(f"color: #ffd666; font-weight: 800; font-size: {title_px}px;")
        self.lbl_diff_pct.setStyleSheet(f"font-weight: 800; color: #f8fafc; font-size: {title_px}px;")
        self.lbl_flip_profit.setStyleSheet(f"font-weight: 700; color: #ffd666; font-size: {base_px}px;")

    def _get_benchmark(self, cat: PriceCatalog) -> CashBenchmark:
        cfg = load_config(self._cfg_path)
        kit = cat.get_by_slug("kitsune")
        return CashBenchmark(
            kitsune_bfv=kit.physical_value if kit else 0,
            anchor_price_egp=float(cfg.anchor_price_egp),
            usdt_to_egp=float(cfg.usdt_to_egp),
        )

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            child = layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.deleteLater()

    def _build_slot_card(self, side: str, idx: int, slot: CalcSlot | None) -> QWidget:
        if slot is None:
            btn = QPushButton(self._tr("＋\nAdd Slot", "＋\nإضافة عنصر"))
            btn.setMinimumHeight(92)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setStyleSheet(
                "QPushButton { background: #0c121d; border: 1px dashed #3b4e6d; border-radius: 7px; "
                "color: #94a3b8; font-weight: 600; } "
                "QPushButton:hover { border-color: #ffd666; color: #ffd666; background: #141e30; }"
            )
            btn.clicked.connect(lambda _=False, s=side: self._open_picker(s))
            return btn

        it = slot.item
        mode = slot.clean_mode()
        val = it.value_for_mode(mode)
        item_beli = 0 if mode == "perm" else _trade_beli_price(it)
        can_toggle_perm = not _is_special_item(it) and it.perm_value > 0

        card = QFrame()
        card.setMinimumHeight(92)
        card.setStyleSheet("QFrame { background: #162033; border: 1px solid #304466; border-radius: 7px; }")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(7, 6, 7, 6)
        cl.setSpacing(4)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        icon_lbl = QLabel()
        icon_lbl.setFixedSize(32, 32)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setStyleSheet("border: none; background: #0e1522; border-radius: 4px;")
        pm = load_local_icon_pixmap(it, self._icons_dir, size=30)
        if pm is not None:
            icon_lbl.setPixmap(pm)
        else:
            icon_lbl.setText(it.name[:2].upper())
            icon_lbl.setStyleSheet(
                "border: 1px solid #334155; background: #1c273b; color: #ffd666; font-weight: 800; border-radius: 4px;"
            )
        row1.addWidget(icon_lbl)

        name_lbl = QLabel(it.name)
        name_lbl.setWordWrap(True)
        name_lbl.setStyleSheet("border: none; color: #f1f5f9; font-weight: 700;")
        row1.addWidget(name_lbl, 1)

        btn_rm = QPushButton("×")
        btn_rm.setFixedSize(22, 22)
        btn_rm.setStyleSheet(
            "QPushButton { background: #3b1d22; border: 1px solid #ef444466; color: #fca5a5; "
            "border-radius: 4px; padding: 0; font-weight: 800; } "
            "QPushButton:hover { background: #7f1d1d; color: #fff; }"
        )
        btn_rm.clicked.connect(lambda _=False, s=side, i=idx: self._remove_slot(s, i))
        row1.addWidget(btn_rm, 0, Qt.AlignmentFlag.AlignTop)
        cl.addLayout(row1)

        row2 = QHBoxLayout()
        val_lbl = QLabel(format_value(val) if val > 0 else "—")
        val_lbl.setStyleSheet("border: none; color: #ffd666; font-weight: 800;")
        row2.addWidget(val_lbl)
        row2.addStretch(1)

        btn_mode = QPushButton(self._tr("Perm", "دائمة") if mode == "perm" else self._tr("Physical", "عادية"))
        btn_mode.setEnabled(can_toggle_perm)
        btn_mode.setStyleSheet(
            "QPushButton { background: #4a3a10; border: 1px solid #ffd666; color: #ffd666; "
            "border-radius: 4px; padding: 2px 6px; font-weight: 700; }"
            if mode == "perm"
            else "QPushButton { background: #1e293b; border: 1px solid #475569; color: #cbd5e1; "
            "border-radius: 4px; padding: 2px 6px; font-weight: 600; }"
        )
        btn_mode.clicked.connect(lambda _=False, s=side, i=idx: self._toggle_slot_mode(s, i))
        row2.addWidget(btn_mode)
        cl.addLayout(row2)

        beli_lbl = QLabel(f"Beli: ${format_value(item_beli)}" if item_beli > 0 else "Beli: $0")
        beli_lbl.setStyleSheet("border: none; color: #94a3b8;")
        cl.addWidget(beli_lbl)
        return card

    def _render_side(
        self,
        side: str,
        slots: list[CalcSlot],
        grid: QGridLayout,
        cnt_lbl: QLabel,
        totals_lbl: QLabel,
        bfv_total: int,
        egp_total: float,
        usdt_total: float,
        beli_total: int,
        avg_dem: float,
    ) -> None:
        cnt_lbl.setText(f"{len(slots)}/{MAX_CALC_SLOTS}")
        self._clear_layout(grid)
        for idx in range(MAX_CALC_SLOTS):
            slot = slots[idx] if idx < len(slots) else None
            grid.addWidget(self._build_slot_card(side, idx, slot), idx // 2, idx % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        cash_txt = f"{format_egp(egp_total)} ({format_usdt(usdt_total)})" if egp_total > 0 else "—"
        dem_txt = f"{avg_dem:.1f}/10" if avg_dem > 0 else "—"
        totals_lbl.setText(
            f"BFV: {format_value(bfv_total)}   •   Cash: {cash_txt}\n"
            f"Beli: ${format_value(beli_total)}   •   {self._tr('Avg Demand', 'متوسط الطلب')}: {dem_txt}"
        )

    def _render_beli_banner(self, beli: CalcBeliCheck) -> None:
        self._clear_layout(self.filler_row)
        if beli.beli_ok:
            self.beli_box.setStyleSheet(
                "QFrame { background: #102a1f; border: 1px solid #2bd48266; border-radius: 7px; }"
            )
            if beli.bypass_reason == "perm_or_special":
                msg = self._tr(
                    "✅ Beli cap bypassed — Perm or Special/Gamepass item allows up to 100% difference.",
                    "✅ تم تجاوز شرط Beli — وجود عنصر دائم أو خاص/Gamepass يسمح بفرق حتى 100%.",
                )
            else:
                msg = self._tr(
                    f"✅ Passes the 40% Beli rule ({beli.beli_diff_pct:.0f}% ≤ 40%)  •  Beli: ${format_value(beli.beli_give)} vs ${format_value(beli.beli_get)}",
                    f"✅ يحقق شرط 40% Beli ({beli.beli_diff_pct:.0f}% ≤ 40%)  •  Beli: ${format_value(beli.beli_give)} مقابل ${format_value(beli.beli_get)}",
                )
            self.lbl_beli_status.setStyleSheet("border: none; color: #86efac; font-weight: 700;")
            self.lbl_beli_status.setText(msg)
            return

        self.beli_box.setStyleSheet(
            "QFrame { background: #342111; border: 1px solid #f59e0b88; border-radius: 7px; }"
        )
        side_txt = (
            self._tr("You Give needs", "جانب (أنت تعطي) يحتاج")
            if beli.lower_side == "give"
            else self._tr("You Get needs", "جانب (أنت تحصل) يحتاج")
        )
        self.lbl_beli_status.setStyleSheet("border: none; color: #fcd34d; font-weight: 700;")
        self.lbl_beli_status.setText(
            f"⚠️ {self._tr('Fails 40% Beli rule', 'مخالف لشرط 40% Beli')} ({beli.beli_diff_pct:.0f}% > 40%) — "
            f"{side_txt} +${format_value(beli.min_beli_needed)} Beli  "
            f"(${format_value(beli.beli_give)} vs ${format_value(beli.beli_get)})"
        )
        target_slots = self._give_slots if beli.lower_side == "give" else self._get_slots
        if len(target_slots) >= MAX_CALC_SLOTS:
            hint = QLabel(
                self._tr(
                    "Side is full (4/4) — swap a low-Beli fruit with a higher-Beli filler.",
                    "الجانب ممتلئ (4/4) — استبدل فاكهة منخفضة Beli بفاكهة أعلى.",
                )
            )
            hint.setStyleSheet("border: none; color: #fbbf24;")
            self.filler_row.addWidget(hint)
            return
        if beli.suggested_fillers:
            lbl_f = QLabel(self._tr("Suggested fillers:", "إضافات مقترحة:"))
            lbl_f.setStyleSheet("border: none; color: #e2e8f0;")
            self.filler_row.addWidget(lbl_f)
            for fo in beli.suggested_fillers:
                b_f = QPushButton(
                    f"+ {fo.item.name} (${format_value(fo.beli_price)} / {format_value(fo.physical_value)})"
                )
                pm = load_local_icon_pixmap(fo.item, self._icons_dir, size=18)
                if pm is not None:
                    b_f.setIcon(QIcon(pm))
                b_f.setStyleSheet(
                    "QPushButton { background: #14532d; border: 1px solid #4ade80; color: #dcfce7; "
                    "border-radius: 5px; padding: 4px 8px; font-weight: 600; }"
                    "QPushButton:hover { background: #166534; }"
                )
                b_f.clicked.connect(
                    lambda _=False, s=beli.lower_side, fi=fo.item: self._append_slot(s, fi, "physical")
                )
                self.filler_row.addWidget(b_f)
            self.filler_row.addStretch(1)

    def refresh_data(self) -> None:
        cat = self._catalog_getter()
        bench = self._get_benchmark(cat)
        ev = evaluate_calculator_trade(self._give_slots, self._get_slots, bench)
        beli = compute_mixed_beli_check_and_fillers(self._give_slots, self._get_slots, cat.all_items())

        self._render_side(
            "give", self._give_slots, self._give_grid, self._give_count_lbl, self._give_totals_lbl,
            ev.give_bfv, ev.give_egp, ev.give_usdt, beli.beli_give, ev.give_demand,
        )
        self._render_side(
            "get", self._get_slots, self._get_grid, self._get_count_lbl, self._get_totals_lbl,
            ev.get_bfv, ev.get_egp, ev.get_usdt, beli.beli_get, ev.get_demand,
        )

        v_lbl, v_bg, v_fg = _VERDICT_LABELS[self._lang][ev.verdict]
        self.lbl_verdict_pill.setText(v_lbl)
        self.lbl_verdict_pill.setStyleSheet(
            f"background: {v_bg}; border: 1.5px solid {v_fg}; color: {v_fg}; "
            "border-radius: 6px; padding: 4px 12px; font-weight: 800;"
        )
        self.lbl_diff_pct.setText(f"{'+' if ev.diff_pct >= 0 else ''}{ev.diff_pct:.1f}%")

        cash_diff_txt = ""
        if bench.is_ready and (ev.give_bfv > 0 or ev.get_bfv > 0):
            se = "+" if ev.diff_egp >= 0 else "-"
            su = "+" if ev.diff_usdt >= 0 else "-"
            cash_diff_txt = f"  ({se}{format_egp(abs(ev.diff_egp))} / {su}{format_usdt(abs(ev.diff_usdt))})"
        self.lbl_flip_profit.setStyleSheet(f"font-weight: 700; color: {'#65f2a8' if ev.diff_bfv >= 0 else '#ff7b7b'};")
        self.lbl_flip_profit.setText(
            f"{self._tr('Flip Profit', 'ربح التداول')}: {'+' if ev.diff_bfv >= 0 else '-'}{format_value(abs(ev.diff_bfv))} BFV{cash_diff_txt}"
        )
        self.meter.set_diff_pct(ev.diff_pct, v_fg)
        self.lbl_compare_strip.setText(
            f"{self._tr('Give Total', 'إجمالي تعطي')}: {format_value(ev.give_bfv)}  ({ev.give_demand:.1f}/10)   |   "
            f"{self._tr('Get Total', 'إجمالي تحصل')}: {format_value(ev.get_bfv)}  ({ev.get_demand:.1f}/10)"
        )
        self._render_beli_banner(beli)

    def _notify(self, text: str) -> None:
        if self._status_callback is not None:
            self._status_callback(text)

    def _open_picker(self, side: str) -> None:
        slots = self._give_slots if side == "give" else self._get_slots
        if len(slots) >= MAX_CALC_SLOTS:
            return
        items = self._catalog_getter().all_items()
        if not items:
            self._notify(self._tr("Price catalog is still loading...", "جاري تحميل قائمة الأسعار..."))
            return
        title = (
            self._tr("Pick Item — You Give", "اختر عنصراً — أنت تعطي")
            if side == "give"
            else self._tr("Pick Item — You Get", "اختر عنصراً — أنت تحصل")
        )
        dlg = CalcItemPickerDialog(self, items, self._icons_dir, title, self._lang)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_item is not None:
            self._append_slot(side, dlg.selected_item, dlg.selected_mode)

    def _append_slot(self, side: str, item: FruitItem, mode: str) -> None:
        slots = self._give_slots if side == "give" else self._get_slots
        if len(slots) >= MAX_CALC_SLOTS:
            return
        clean_mode = "perm" if (mode == "perm" and not _is_special_item(item) and item.perm_value > 0) else "physical"
        slots.append(CalcSlot(item=item, mode=clean_mode, qty=1))
        self.refresh_data()

    def _remove_slot(self, side: str, idx: int) -> None:
        slots = self._give_slots if side == "give" else self._get_slots
        if 0 <= idx < len(slots):
            slots.pop(idx)
            self.refresh_data()

    def _toggle_slot_mode(self, side: str, idx: int) -> None:
        slots = self._give_slots if side == "give" else self._get_slots
        if 0 <= idx < len(slots):
            slot = slots[idx]
            if not _is_special_item(slot.item) and slot.item.perm_value > 0:
                slot.mode = "physical" if slot.clean_mode() == "perm" else "perm"
                self.refresh_data()

    def _on_swap(self) -> None:
        self._give_slots, self._get_slots = self._get_slots, self._give_slots
        self.refresh_data()

    def _on_clear(self) -> None:
        self._give_slots.clear()
        self._get_slots.clear()
        self.refresh_data()

    def _on_copy_link(self) -> None:
        url = build_calc_share_url(self._give_slots, self._get_slots)
        QApplication.clipboard().setText(url)
        self._notify(self._tr(f"📋 Copied calculator link: {url}", f"📋 تم نسخ رابط الحاسبة: {url}"))

    def _on_open_web(self) -> None:
        QDesktopServices.openUrl(QUrl(build_calc_share_url(self._give_slots, self._get_slots)))
