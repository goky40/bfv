from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...config import (
    DEFAULT_HOTKEYS,
    HOTKEY_ACTIONS,
    format_hotkey_spec,
    load_config,
    parse_hotkey_spec,
    update_config_values,
    validate_hotkeys_map,
)


class HotkeysTabMixin:
    """Global hotkey editor tab for AccountControlMenu."""

    def _build_hotkeys_tab(self) -> None:
        """Build Tab 4: Hotkeys customization table with key capture & conflict detection."""
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        self.lbl_hk_status = QLabel("Click 'Change' to capture a new key combo (Esc cancels), or 'Disable' to set OFF.")
        self.lbl_hk_status.setObjectName("Muted")
        self.lbl_hk_status.setWordWrap(True)
        lay.addWidget(self.lbl_hk_status)

        self._hk_draft: dict[str, str] = dict(load_config(self.cfg_path).hotkeys)
        self.hotkey_table = QTableWidget(len(HOTKEY_ACTIONS), 5)
        self.hotkey_table.setHorizontalHeaderLabels(["Action", "Description", "Hotkey", "Change", "Disable"])
        self.hotkey_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.hotkey_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.hotkey_table.setStyleSheet(
            """
            QTableWidget {
                background-color: #0d121c; alternate-background-color: #121a28;
                gridline-color: #223049; color: #eaf2ff; border: 1px solid #283650;
            }
            QHeaderView::section {
                background-color: #182338; color: #ffd666; padding: 4px; border: 1px solid #283650; font-weight: bold;
            }
            """
        )
        hh = self.hotkey_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (2, 3, 4):
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)

        for row, (action, title, desc) in enumerate(HOTKEY_ACTIONS):
            self.hotkey_table.setItem(row, 0, QTableWidgetItem(title))
            self.hotkey_table.setItem(row, 1, QTableWidgetItem(desc))
            hk_cell = QTableWidgetItem(self._hk_draft.get(action, "") or "OFF")
            hk_cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.hotkey_table.setItem(row, 2, hk_cell)

            btn_chg = QPushButton("Change")
            btn_chg.clicked.connect(lambda _=False, a=action: self._on_capture_hotkey(a))
            self.hotkey_table.setCellWidget(row, 3, btn_chg)

            btn_dis = QPushButton("Disable")
            btn_dis.clicked.connect(lambda _=False, a=action: self._on_disable_hotkey(a))
            self.hotkey_table.setCellWidget(row, 4, btn_dis)

        lay.addWidget(self.hotkey_table, 1)

        btn_row = QHBoxLayout()
        btn_reset = QPushButton("Reset Defaults")
        btn_reset.clicked.connect(self._on_reset_hotkeys_defaults)
        btn_row.addWidget(btn_reset)
        btn_row.addStretch(1)
        self.btn_hk_save = QPushButton("✓ Save & Apply")
        self.btn_hk_save.setObjectName("PlayBtn")
        self.btn_hk_save.clicked.connect(self._on_save_hotkeys)
        btn_row.addWidget(self.btn_hk_save)
        lay.addLayout(btn_row)

        self.main_tabs.addTab(tab, "⌨️ Hotkeys")
        self._refresh_hotkeys_table_state()

    def _qt_key_to_spec(self, event) -> tuple[bool, str]:
        """Convert a Qt QKeyEvent into (accepted, canonical_hotkey_spec)."""
        key = event.key()
        if key in (
            Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt,
            Qt.Key.Key_Meta, Qt.Key.Key_AltGr, Qt.Key.Key_unknown,
        ):
            return False, ""
        if key == Qt.Key.Key_Escape:
            return True, "__CANCEL__"

        mods_qt = event.modifiers()
        mods: list[str] = []
        if mods_qt & Qt.KeyboardModifier.ControlModifier:
            mods.append("Ctrl")
        if mods_qt & Qt.KeyboardModifier.AltModifier:
            mods.append("Alt")
        if mods_qt & Qt.KeyboardModifier.ShiftModifier:
            mods.append("Shift")

        key_name = ""
        if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F12:
            key_name = f"F{key - Qt.Key.Key_F1 + 1}"
        elif Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            key_name = chr(ord("A") + (key - Qt.Key.Key_A))
        elif Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            num = chr(ord("0") + (key - Qt.Key.Key_0))
            if mods_qt & Qt.KeyboardModifier.KeypadModifier:
                key_name = f"Numpad{num}"
            else:
                key_name = num
        elif key == Qt.Key.Key_Insert:
            key_name = "Insert"
        elif key == Qt.Key.Key_Home:
            key_name = "Home"
        elif key == Qt.Key.Key_End:
            key_name = "End"
        elif key == Qt.Key.Key_PageUp:
            key_name = "PgUp"
        elif key == Qt.Key.Key_PageDown:
            key_name = "PgDn"
        if not key_name:
            return True, ""
        return True, format_hotkey_spec(mods, key_name)

    def _on_capture_hotkey(self, action: str) -> None:
        if "pause_hotkeys" in self.actions:
            self.actions["pause_hotkeys"]()
        try:
            dlg = QDialog(self)
            dlg.setWindowTitle(f"Press New Hotkey — {action}")
            dlg.setFixedSize(360, 120)
            vl = QVBoxLayout(dlg)
            lbl = QLabel("Press desired key combo now...\n(Press Esc to cancel)")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vl.addWidget(lbl)
            captured = {"spec": ""}

            def _on_key(ev):
                done, spec = self._qt_key_to_spec(ev)
                if not done:
                    return
                if spec == "__CANCEL__":
                    dlg.reject()
                    return
                if not spec:
                    lbl.setText("Unsupported key! Try A-Z, 0-9, F1-F12, Numpad0-9, Home/End/PgUp/PgDn.")
                    return
                ok, _, _, _, err = parse_hotkey_spec(spec)
                if not ok:
                    lbl.setText(f"Rejected: {err}\nTry another combo or Esc.")
                    return
                captured["spec"] = spec
                dlg.accept()

            dlg.keyPressEvent = _on_key  # type: ignore[method-assign]
            if dlg.exec() == QDialog.DialogCode.Accepted and captured["spec"]:
                self._hk_draft[action] = captured["spec"]
                self._refresh_hotkeys_table_state()
        finally:
            if "resume_hotkeys" in self.actions:
                self.actions["resume_hotkeys"]()

    def _on_disable_hotkey(self, action: str) -> None:
        self._hk_draft[action] = ""
        self._refresh_hotkeys_table_state()

    def _on_reset_hotkeys_defaults(self) -> None:
        self._hk_draft = dict(DEFAULT_HOTKEYS)
        self._refresh_hotkeys_table_state()

    def _refresh_hotkeys_table_state(self) -> None:
        ok, norm, dups, errs = validate_hotkeys_map(self._hk_draft)
        self._hk_draft = norm
        dup_actions = {a for pair in dups for a in pair}
        for row, (action, _, _) in enumerate(HOTKEY_ACTIONS):
            val = self._hk_draft.get(action, "")
            cell = self.hotkey_table.item(row, 2)
            if cell is not None:
                cell.setText(val or "OFF")
                if action in dup_actions:
                    cell.setForeground(QColor("#ff6b6b"))
                    cell.setBackground(QColor("#4a1c24"))
                else:
                    cell.setForeground(QColor("#65f2a8") if val else QColor("#9bb0cc"))
                    cell.setBackground(QColor("#0d121c"))
        self.btn_hk_save.setEnabled(ok)
        if not ok:
            self.lbl_hk_status.setText("⚠ Conflict/Error: " + " | ".join(errs[:2]))
            self.lbl_hk_status.setStyleSheet("color: #ff8a8a; font-weight: 600;")
        else:
            self.lbl_hk_status.setText("✓ No conflicts — click 'Save & Apply' to activate live.")
            self.lbl_hk_status.setStyleSheet("color: #9bb0cc;")

    def _on_save_hotkeys(self) -> None:
        ok, norm, _, errs = validate_hotkeys_map(self._hk_draft)
        if not ok:
            QMessageBox.warning(self, "Hotkey Conflict", "\n".join(errs))
            return
        update_config_values(self.cfg_path, {"hotkeys": norm})
        if "reload_config" in self.actions:
            self.actions["reload_config"]()
        self.status_lbl.setText("✓ Saved & applied custom hotkeys live!")
