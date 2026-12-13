from __future__ import annotations

import argparse
import ctypes
import os
import sys
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QTimer, Qt, QUrl
from PySide6.QtGui import QFont
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

DEFAULT_BLOX_FRUITS_URL = "https://www.roblox.com/games/2753915549/Blox-Fruits"
MODERN_CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
WDA_EXCLUDEFROMCAPTURE = 0x00000011
_u32 = ctypes.WinDLL("user32", use_last_error=True)


def _launch_roblox_protocol(uri: str) -> bool:
    """Hand official `roblox-player:...` / `roblox:...` launch URI to Windows ShellExecute."""
    try:
        os.startfile(uri)  # noqa: S606 - strictly restricted to roblox-player: / roblox: schemes
        return True
    except Exception:
        return False


class _SandboxPage(QWebEnginePage):
    """Custom WebEngine page that intercepts `roblox-player:` Play button launches seamlessly."""

    def __init__(
        self,
        profile: QWebEngineProfile,
        parent: QWidget | None,
        on_roblox_launch: Callable[[str], None],
    ) -> None:
        super().__init__(profile, parent)
        self._on_roblox_launch = on_roblox_launch
        self._popup_pages: list[_SandboxPage] = []

    def acceptNavigationRequest(self, url: QUrl, nav_type, is_main_frame: bool) -> bool:
        scheme = url.scheme().lower()
        if scheme in {"roblox-player", "roblox"}:
            uri = url.toString()
            if _launch_roblox_protocol(uri):
                self._on_roblox_launch(uri)
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)

    def createWindow(self, _type) -> QWebEnginePage:
        # Catch popups or protocol-launch helper windows opened by Roblox JS
        child = _SandboxPage(self.profile(), self.parent(), self._on_roblox_launch)

        def _handle_url_change(qurl: QUrl) -> None:
            sc = qurl.scheme().lower()
            if sc in {"roblox-player", "roblox"}:
                uri = qurl.toString()
                if _launch_roblox_protocol(uri):
                    self._on_roblox_launch(uri)
            elif sc in {"http", "https"}:
                self.setUrl(qurl)

        child.urlChanged.connect(_handle_url_change)
        self._popup_pages.append(child)
        if len(self._popup_pages) > 4:
            old = self._popup_pages.pop(0)
            old.deleteLater()
        return child


class InternalSandboxWindow(QWidget):
    """
    100% Self-Contained Internal App Sandbox for a single Roblox Account.
    - No external Chrome/Edge window, no Google Sign-In prompt, completely isolated storage!
    - Frees 100% of RAM/GPU as soon as closed (or automatically 4s after Roblox starts!).
    """

    def __init__(
        self,
        session_dir: Path,
        account_name: str,
        start_url: str = DEFAULT_BLOX_FRUITS_URL,
        auto_close_on_launch: bool = True,
    ) -> None:
        super().__init__(None)
        self.session_dir = Path(session_dir)
        self.storage_dir = self.session_dir / "storage"
        self.cache_dir = self.session_dir / "cache"
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self.account_name = account_name.lstrip("@")
        self.start_url = start_url.strip() or DEFAULT_BLOX_FRUITS_URL

        self.setWindowTitle(f"BFV Internal Sandbox — @{self.account_name}")
        self.resize(1060, 740)
        self.setMinimumSize(780, 540)
        self._apply_theme()

        # Isolated persistent profile ONLY for this account inside our app folder!
        self._profile = QWebEngineProfile(f"bfv_sandbox_{self.session_dir.name}", self)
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

        self._page = _SandboxPage(self._profile, self, self._on_roblox_launched)
        self._view = QWebEngineView(self)
        self._view.setPage(self._page)

        self._build_ui(auto_close_on_launch)
        self._view.setUrl(QUrl(self.start_url))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        try:
            hwnd = int(self.winId())
            _u32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
        except Exception:
            pass

    def _apply_theme(self) -> None:
        self.setStyleSheet(
            """
            QWidget {
                background-color: #0d121c;
                color: #eaf1fc;
                font-family: 'Segoe UI';
                font-size: 13px;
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
                padding: 5px 11px;
                font-weight: 600;
                color: #eaf2ff;
            }
            QPushButton:hover {
                background-color: #2b3e5e;
            }
            QPushButton#HomeBtn {
                background-color: #166e46;
                border: 1px solid #2bd482;
                color: #ffffff;
                font-weight: bold;
            }
            """
        )

    def _build_ui(self, auto_close_on_launch: bool) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        top = QFrame()
        top.setObjectName("TopBar")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(10, 7, 10, 7)
        tl.setSpacing(8)

        badge = QLabel(f"🔒 Sandbox: @{self.account_name}")
        badge.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        badge.setStyleSheet("color: #5ef2a8;")
        tl.addWidget(badge)

        btn_home = QPushButton("🎮 Blox Fruits Page")
        btn_home.setObjectName("HomeBtn")
        btn_home.clicked.connect(lambda: self._view.setUrl(QUrl(self.start_url)))
        tl.addWidget(btn_home)

        btn_reload = QPushButton("🔄")
        btn_reload.setFixedWidth(36)
        btn_reload.clicked.connect(self._view.reload)
        tl.addWidget(btn_reload)

        self.url_bar = QLineEdit(self.start_url)
        self.url_bar.returnPressed.connect(self._go_to_bar_url)
        self._view.urlChanged.connect(lambda q: self.url_bar.setText(q.toString()))
        tl.addWidget(self.url_bar, 1)

        self.chk_autoclose = QCheckBox("Auto-close after Play ▶")
        self.chk_autoclose.setChecked(auto_close_on_launch)
        tl.addWidget(self.chk_autoclose)

        self.status_lbl = QLabel("Session isolated inside BFV")
        self.status_lbl.setStyleSheet("color: #9cb2d1; font-size: 12px;")
        tl.addWidget(self.status_lbl)

        root.addWidget(top)
        root.addWidget(self._view, 1)

    def _go_to_bar_url(self) -> None:
        u = self.url_bar.text().strip()
        if u and not u.startswith(("http://", "https://")):
            u = "https://" + u
        if u:
            self._view.setUrl(QUrl(u))

    def _on_roblox_launched(self, _uri: str) -> None:
        self.status_lbl.setText("🚀 Launching Roblox! Starting Blox Fruits...")
        self.status_lbl.setStyleSheet("color: #5ef2a8; font-weight: bold;")
        if self.chk_autoclose.isChecked():
            # Give cookies/storage 3.5s to flush cleanly, then close sandbox to free 100% RAM!
            QTimer.singleShot(3500, self.close)

    def closeEvent(self, event) -> None:
        try:
            self._view.setPage(None)
            self._page.deleteLater()
            self._profile.deleteLater()
        except Exception:
            pass
        super().closeEvent(event)


def main() -> int:
    parser = argparse.ArgumentParser(description="BFV Isolated Account Sandbox")
    parser.add_argument("--session-dir", required=True, help="Isolated profile directory path")
    parser.add_argument("--account", required=True, help="Account username/label")
    parser.add_argument("--url", default=DEFAULT_BLOX_FRUITS_URL, help="Target Roblox game URL")
    parser.add_argument("--keep-open", action="store_true", help="Do not auto-close after Play")
    args = parser.parse_args()

    app = QApplication(sys.argv)
    win = InternalSandboxWindow(
        session_dir=Path(args.session_dir),
        account_name=args.account,
        start_url=args.url,
        auto_close_on_launch=not args.keep_open,
    )
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
