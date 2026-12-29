#!/usr/bin/env python3
"""Headless smoke check: imports all modules & instantiates core Qt windows offscreen."""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _check_imports() -> list[str]:
    bfv_dir = REPO_ROOT / "bfv"
    modules = ["main", "live_runner", "doctor"]
    for p in sorted(bfv_dir.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        rel = p.relative_to(REPO_ROOT).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts.pop()
        if parts:
            modules.append(".".join(parts))

    loaded: list[str] = []
    for mod in modules:
        importlib.import_module(mod)
        loaded.append(mod)
    return loaded


def _check_qt_instantiation() -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert app is not None

    from bfv.account_menu import AccountControlMenu
    from bfv.overlay import LiveOverlayWindow
    from bfv.scraper import PriceCatalog

    with tempfile.TemporaryDirectory(prefix="bfv_smoke_") as tmpdir:
        tmp = Path(tmpdir)
        overlay = LiveOverlayWindow()
        assert overlay.is_screenshot_reveal_active() is False
        cat = PriceCatalog(cache_dir=tmp / "cache", refresh_interval_sec=None)
        menu = AccountControlMenu(
            base_dir=tmp,
            actions={},
            state_getter=lambda: {},
            catalog_getter=lambda: cat,
        )
        assert menu.main_tabs.count() >= 6
        overlay.deleteLater()
        menu.deleteLater()


def _check_main_method_refs() -> None:
    import main

    required = (
        "_is_overlay_busy",
        "_open_calculator_from_tray",
        "_open_ai_hunter_from_tray",
        "_toggle_allow_screenshots",
        "_check_config_hot_reload",
        "_capture_tick",
        "_build_tray_menu",
    )
    for name in required:
        assert callable(getattr(main.LiveOverlayApp, name, None)), f"Missing LiveOverlayApp.{name}"


def _check_detector_smoke() -> None:
    import numpy as np

    from bfv.detector import FruitDetector
    from bfv.scraper import PriceCatalog

    dummy = np.zeros((240, 320, 3), dtype=np.uint8)
    assert FruitDetector.detect_trade_window(dummy, prev_box=None) is None
    tab, roi = FruitDetector.detect_items_tab(dummy)
    assert tab == "" and roi is None
    with tempfile.TemporaryDirectory(prefix="bfv_det_") as tmpdir:
        cat = PriceCatalog(cache_dir=Path(tmpdir) / "cache", refresh_interval_sec=None)
        det = FruitDetector(catalog=cat, enable_ocr=False)
        analysis = det.analyze_frame(dummy, sync_ocr=False, trade_mode=False)
        assert analysis is not None


def main() -> int:
    loaded = _check_imports()
    _check_main_method_refs()
    _check_detector_smoke()
    _check_qt_instantiation()
    print(f"SMOKE_OK: {len(loaded)} modules imported, main refs, detector & offscreen Qt windows OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
