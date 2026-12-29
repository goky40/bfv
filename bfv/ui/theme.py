from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidgetItem


def build_menu_stylesheet(font_scale: float = 1.0) -> str:
    s = max(0.75, min(1.5, float(font_scale)))
    base_px = max(10, round(13 * s))
    sec_px = max(11, round(14 * s))
    muted_px = max(9, round(12 * s))
    btn_px = max(10, round(13 * s))
    return f"""
    QWidget {{
        background-color: #0e131d;
        color: #e8eef7;
        font-family: 'Segoe UI';
        font-size: {base_px}px;
    }}
    QFrame#Card {{
        background-color: #161e2e;
        border: 1px solid #283650;
        border-radius: 8px;
    }}
    QLabel#SectionTitle {{
        color: #ffd15c;
        font-size: {sec_px}px;
        font-weight: bold;
    }}
    QLabel#Muted {{
        color: #9bb0cc;
        font-size: {muted_px}px;
    }}
    QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {{
        background-color: #0c111a;
        border: 1px solid #2e405e;
        border-radius: 5px;
        padding: 5px 8px;
        color: #f0f5fc;
        font-size: {base_px}px;
    }}
    QPushButton#CashMenuBtn {{
        background-color: #3d2e10;
        border: 1px solid #ffd15c;
        color: #ffe8a3;
        font-weight: bold;
        padding: 6px 12px;
        font-size: {btn_px}px;
    }}
    QPushButton#CashMenuBtn:hover {{
        background-color: #523d14;
    }}
    QPushButton {{
        background-color: #1f2b40;
        border: 1px solid #354a6e;
        border-radius: 6px;
        padding: 6px 12px;
        font-weight: 600;
        color: #eaf2ff;
        font-size: {btn_px}px;
    }}
    QPushButton:hover {{
        background-color: #2a3a57;
        border-color: #5580c2;
    }}
    QPushButton#PlayBtn {{
        background-color: #16794b;
        border: 1px solid #2ad882;
        color: #ffffff;
        font-weight: bold;
        padding: 6px 14px;
    }}
    QPushButton#PlayBtn:hover {{
        background-color: #1e9960;
    }}
    QPushButton#AddBtn {{
        background-color: #1b4b7a;
        border: 1px solid #4aa3ff;
        color: #ffffff;
    }}
    QPushButton#DangerBtn {{
        background-color: #4a1c24;
        border: 1px solid #d95362;
        color: #ffd7dc;
    }}
    QPushButton#DangerBtn:hover {{
        background-color: #662430;
    }}
    QCheckBox {{
        spacing: 8px;
        font-weight: 600;
        font-size: {base_px}px;
    }}
    QTableWidget {{
        background-color: #0e131d;
        alternate-background-color: #131a27;
        gridline-color: #243044;
        border: 1px solid #283650;
    }}
    QHeaderView::section {{
        background-color: #182338;
        color: #ffd666;
        padding: 5px;
        border: 1px solid #283650;
        font-weight: bold;
        font-size: {base_px}px;
    }}
    """


class _NumericSortItem(QTableWidgetItem):
    """Table item that sorts numerically by UserRole without calling C++ super().__lt__."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        if other is None:
            return False
        a = self.data(Qt.ItemDataRole.UserRole)
        b = other.data(Qt.ItemDataRole.UserRole)
        if (
            isinstance(a, (int, float))
            and not isinstance(a, bool)
            and isinstance(b, (int, float))
            and not isinstance(b, bool)
        ):
            return float(a) < float(b)
        return (self.text() or "").lower() < (other.text() or "").lower()
