from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from bfv.account_menu import AccountControlMenu
from bfv.config import load_config, update_config_values
from bfv.i18n import _STRINGS, normalize_lang, tr


class TestI18nAndLanguage(unittest.TestCase):
    def test_en_and_ar_dictionaries_complete_and_clean(self) -> None:
        self.assertEqual(normalize_lang("en"), "en")
        self.assertEqual(normalize_lang("ar"), "ar")
        self.assertEqual(normalize_lang("عربي"), "ar")
        self.assertEqual(normalize_lang("unknown"), "en")

        ar_rx = re.compile(r"[\u0600-\u06FF]")
        en_keys = set(_STRINGS["en"].keys())
        ar_keys = set(_STRINGS["ar"].keys())
        self.assertEqual(en_keys, ar_keys)
        for k in en_keys:
            en_val = tr("en", k)
            ar_val = tr("ar", k)
            self.assertTrue(bool(en_val))
            self.assertTrue(bool(ar_val))
            self.assertIsNone(ar_rx.search(en_val), f"Arabic char leaked into EN key {k}: {en_val}")

    def test_config_ui_language_roundtrip_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_p = Path(tmp) / "config.json"
            cfg0 = load_config(cfg_p)
            self.assertEqual(cfg0.ui_language, "en")

            update_config_values(cfg_p, {"ui_language": "ar"})
            self.assertEqual(load_config(cfg_p).ui_language, "ar")

            update_config_values(cfg_p, {"ui_language": "invalid_xyz"})
            self.assertEqual(load_config(cfg_p).ui_language, "en")

    def test_account_menu_switches_language_live_and_persists(self) -> None:
        _ = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            (tdir / "cache" / "accounts").mkdir(parents=True, exist_ok=True)
            (tdir / "logs").mkdir(parents=True, exist_ok=True)
            menu = AccountControlMenu(base_dir=tdir)
            try:
                self.assertEqual(menu._ui_lang, "en")
                self.assertNotIn("اكتب", menu.ai_cmd_edit.placeholderText())

                menu._apply_ui_language("ar", save=True)
                self.assertEqual(menu._ui_lang, "ar")
                self.assertEqual(menu.layoutDirection(), Qt.LayoutDirection.RightToLeft)
                self.assertEqual(load_config(tdir / "config.json").ui_language, "ar")
                self.assertIn("الحسابات", menu.main_tabs.tabText(0))

                menu.show()
                QApplication.processEvents()
                home_scroll = menu.main_tabs.widget(0)
                self.assertEqual(home_scroll.horizontalScrollBar().maximum(), 0)
                menu.main_tabs.setCurrentIndex(1)
                QApplication.processEvents()
                strat_scroll = menu.main_tabs.widget(1)
                self.assertEqual(strat_scroll.horizontalScrollBar().maximum(), 0)

                menu._apply_ui_language("en", save=True)
                self.assertEqual(menu._ui_lang, "en")
                self.assertEqual(menu.layoutDirection(), Qt.LayoutDirection.LeftToRight)
                self.assertEqual(load_config(tdir / "config.json").ui_language, "en")
                self.assertIn("Accounts", menu.main_tabs.tabText(0))
            finally:
                menu.close()


if __name__ == "__main__":
    unittest.main()
