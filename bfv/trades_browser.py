"""In-app persistent QtWebEngine browser for `/trades`, BFV Hub, OAuth sign-in, and deal chat."""
from __future__ import annotations

from pathlib import Path
from collections.abc import Callable

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .sandbox_browser import MODERN_CHROME_UA
from .web_sync import DEFAULT_WEB_PAGE_URL

DEFAULT_EXTERNAL_TRADES_URL = "https://bloxfruitsvalues.com/trades"
DEFAULT_HUB_TRADES_URL = f"{DEFAULT_WEB_PAGE_URL.rstrip('/')}/#/trades"


class TradesBrowserWindow(QWidget):
    """
    Persistent in-app trade & chat browser window (`cache/web_profiles/trades_browser`).

    Lets the user sign in normally once to `bloxfruitsvalues.com/trades` or `BFV Hub`
    and stay signed in to post listings, send offers, and reply in chat inside BFV
    without switching windows or touching/extracting browser cookies in code.
    """

    def __init__(
        self,
        profile_dir: Path,
        start_url: str = DEFAULT_EXTERNAL_TRADES_URL,
        offer_text_getter: Callable[[], str] | None = None,
    ) -> None:
        super().__init__(None)
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
        from PySide6.QtWebEngineWidgets import QWebEngineView

        self.profile_dir = Path(profile_dir)
        self.storage_dir = self.profile_dir / "storage"
        self.cache_dir = self.profile_dir / "cache"
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self._offer_text_getter = offer_text_getter
        self._quick_offer_text: str = ""
        self._popup_windows: list[QWidget] = []

        self.setWindowTitle("BFV — In-App Trades & Chat Browser")
        self.resize(1120, 760)
        self.setMinimumSize(820, 560)
        self._apply_theme()

        self._profile = QWebEngineProfile("bfv_trades_browser", self)
        self._profile.setPersistentStoragePath(str(self.storage_dir))
        self._profile.setCachePath(str(self.cache_dir))
        self._profile.setHttpUserAgent(MODERN_CHROME_UA)
        self._profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
        )

        settings = self._profile.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)

        window_ref = self

        class _PopupAwarePage(QWebEnginePage):
            def createWindow(self, _type) -> QWebEnginePage:  # type: ignore[override]
                popup = QWidget(window_ref, Qt.WindowType.Window)
                popup.setWindowTitle("BFV Browser Sign-In / Popup")
                popup.resize(560, 680)
                lay = QVBoxLayout(popup)
                lay.setContentsMargins(0, 0, 0, 0)
                p_view = QWebEngineView(popup)
                p_page = _PopupAwarePage(window_ref._profile, p_view)
                p_view.setPage(p_page)
                lay.addWidget(p_view)

                def _cleanup_popup() -> None:
                    if popup in window_ref._popup_windows:
                        window_ref._popup_windows.remove(popup)
                    popup.close()

                p_page.windowCloseRequested.connect(_cleanup_popup)
                window_ref._popup_windows.append(popup)
                if len(window_ref._popup_windows) > 4:
                    old = window_ref._popup_windows.pop(0)
                    old.close()
                popup.show()
                return p_page

        self._page = _PopupAwarePage(self._profile, self)
        self._view = QWebEngineView(self)
        self._view.setPage(self._page)

        self._build_ui(start_url)
        self.open_url(start_url)

    def _apply_theme(self) -> None:
        self.setStyleSheet(
            """
            QWidget {
                background-color: #0d121c;
                color: #eaf1fc;
                font-family: 'Segoe UI';
                font-size: 12px;
            }
            QFrame#TopBar {
                background-color: #151e2e;
                border-bottom: 1px solid #2a3b59;
            }
            QLineEdit {
                background-color: #0b0f17;
                border: 1px solid #2a3b59;
                border-radius: 5px;
                padding: 4px 8px;
                color: #dbe7fa;
            }
            QPushButton {
                background-color: #1f2d44;
                border: 1px solid #385078;
                border-radius: 5px;
                padding: 4px 9px;
                font-weight: 600;
                color: #eaf2ff;
            }
            QPushButton:hover { background-color: #2b3e5e; }
            QPushButton#HubBtn {
                background-color: #166e46;
                border: 1px solid #2bd482;
                color: #ffffff;
            }
            QPushButton#CopyBtn {
                background-color: #362d66;
                border: 1px solid #7c67e6;
                color: #ffffff;
            }
            """
        )

    def _build_ui(self, start_url: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        top = QFrame()
        top.setObjectName("TopBar")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(8, 6, 8, 6)
        tl.setSpacing(6)

        btn_back = QPushButton("◀")
        btn_back.setFixedWidth(30)
        btn_back.setToolTip("Back")
        btn_back.clicked.connect(self._view.back)
        tl.addWidget(btn_back)

        btn_reload = QPushButton("🔄")
        btn_reload.setFixedWidth(32)
        btn_reload.setToolTip("Reload page")
        btn_reload.clicked.connect(self._view.reload)
        tl.addWidget(btn_reload)

        btn_ext = QPushButton("🌐 /trades")
        btn_ext.setToolTip("Open bloxfruitsvalues.com/trades")
        btn_ext.clicked.connect(lambda: self.open_url(DEFAULT_EXTERNAL_TRADES_URL))
        tl.addWidget(btn_ext)

        btn_hub = QPushButton("🏠 BFV Hub")
        btn_hub.setObjectName("HubBtn")
        btn_hub.setToolTip("Open your BFV Hub Trades & Deal Chat")
        btn_hub.clicked.connect(lambda: self.open_url(DEFAULT_HUB_TRADES_URL))
        tl.addWidget(btn_hub)

        self.url_bar = QLineEdit(start_url)
        self.url_bar.returnPressed.connect(self._go_to_bar_url)
        self._view.urlChanged.connect(lambda q: self.url_bar.setText(q.toString()))
        tl.addWidget(self.url_bar, 1)

        self.btn_copy_offer = QPushButton("📋 Copy Best Offer")
        self.btn_copy_offer.setObjectName("CopyBtn")
        self.btn_copy_offer.setToolTip("Copy your bag-verified offer / ad text to paste directly into site offer or chat")
        self.btn_copy_offer.clicked.connect(self._on_copy_best_offer)
        tl.addWidget(self.btn_copy_offer)

        btn_chrome = QPushButton("↗ Browser")
        btn_chrome.setToolTip("Open current page in default system browser")
        btn_chrome.clicked.connect(lambda: QDesktopServices.openUrl(self._view.url()))
        tl.addWidget(btn_chrome)

        root.addWidget(top)

        hint_bar = QFrame()
        hint_bar.setStyleSheet("background-color: #101724; border-bottom: 1px solid #202d44;")
        hl = QHBoxLayout(hint_bar)
        hl.setContentsMargins(10, 3, 10, 3)
        self.status_lbl = QLabel(
            "Sign in once to post listings, send offers & chat inside BFV (cookies stay locally in QtWebEngine)."
        )
        self.status_lbl.setFont(QFont("Segoe UI", 9))
        self.status_lbl.setStyleSheet("color: #9cb2d1;")
        hl.addWidget(self.status_lbl, 1)
        root.addWidget(hint_bar)

        root.addWidget(self._view, 1)

    def _go_to_bar_url(self) -> None:
        raw = self.url_bar.text().strip()
        if raw and not raw.startswith(("http://", "https://")):
            raw = "https://" + raw
        if raw:
            self.open_url(raw)

    def set_quick_offer_text(self, text: str) -> None:
        self._quick_offer_text = str(text or "").strip()

    def _on_copy_best_offer(self) -> None:
        txt = self._quick_offer_text
        if not txt and callable(self._offer_text_getter):
            try:
                txt = str(self._offer_text_getter() or "").strip()
            except Exception:
                txt = ""
        if not txt:
            self.status_lbl.setText("No active offer text yet — run Scan Bag / Scan Live /trades first.")
            return
        QApplication.clipboard().setText(txt)
        self.status_lbl.setText(f"📋 Copied to clipboard — paste in offer or chat: {txt[:90]}")

    def open_url(self, url: str) -> None:
        clean = str(url or "").strip() or DEFAULT_EXTERNAL_TRADES_URL
        self.url_bar.setText(clean)
        self._view.setUrl(QUrl(clean))

    def closeEvent(self, event) -> None:  # type: ignore[override]
        for pop in list(self._popup_windows):
            try:
                pop.close()
            except Exception:
                pass
        self._popup_windows.clear()
        super().closeEvent(event)
