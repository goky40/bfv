"""Privacy-safe opt-in bridge syncing sanitized bags & hashed device attestation to BFV Hub."""
from __future__ import annotations

import hashlib
import http.server
import json
import logging
import os
import platform
import socket
import threading
import webbrowser
from pathlib import Path
from typing import Any
from collections.abc import Callable

import httpx

_log = logging.getLogger(__name__)
APP_VERSION = "3.0.0"
DEFAULT_HUB_URL = "https://rmwvzgikfcelwdgbvsmg.supabase.co"
DEFAULT_HUB_PUBLISHABLE_KEY = "sb_publishable_ScaUNbo0WPbOB0kTEWtiQQ_te-pAwsZ"
DEFAULT_WEB_PAGE_URL = "https://goky40.github.io/bfv/"


def _read_windows_machine_guid() -> str:
    """Read Windows MachineGuid read-only (never returned raw; hashed locally below)."""
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            0,
            winreg.KEY_READ,
        ) as key:
            val, _ = winreg.QueryValueEx(key, "MachineGuid")
            return str(val or "").strip()
    except (OSError, ImportError):
        return ""


def compute_machine_signature() -> str:
    """
    Compute a deterministic, non-reversible local machine SHA-256 digest for anti-scam
    attestation. Raw OS GUIDs are NEVER transmitted; the Edge Function applies a second
    server-side HMAC-SHA256 with secret pepper.
    """
    guid = _read_windows_machine_guid()
    host = ""
    try:
        host = socket.gethostname().strip().lower()
    except OSError:
        host = ""
    seed = f"bfv-hub-v1|{guid or 'fallback'}|{host}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def get_desktop_device_label() -> str:
    try:
        node = platform.node().strip() or "Windows-PC"
        return f"BFV App ({node})"[:60]
    except (OSError, RuntimeError):
        return "BFV Windows App"


class WebSyncClient:
    """Pushes sanitized inventory snapshots to BFV Hub (`hub-api` Edge Function)."""

    def __init__(
        self,
        cache_dir: Path | str,
        hub_url: str = DEFAULT_HUB_URL,
        publishable_key: str = DEFAULT_HUB_PUBLISHABLE_KEY,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.token_path = self.cache_dir / "web_sync_token.txt"
        self.state_path = self.cache_dir / "web_hub_state.json"
        self.hub_url = hub_url.rstrip("/")
        self.publishable_key = publishable_key
        self._lock = threading.RLock()

    def load_token(self) -> str:
        with self._lock:
            try:
                if self.token_path.exists():
                    return self.token_path.read_text(encoding="utf-8").strip()
            except OSError as exc:
                _log.debug("Failed reading web sync token: %s", exc)
            return ""

    def save_token(self, token: str) -> None:
        clean = str(token or "").strip()
        with self._lock:
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            if not clean:
                if self.token_path.exists():
                    self.token_path.unlink(missing_ok=True)
                return
            tmp = self.token_path.with_name(f"{self.token_path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
            tmp.write_text(clean + "\n", encoding="utf-8")
            tmp.replace(self.token_path)

    def load_state(self) -> dict[str, Any]:
        with self._lock:
            try:
                if self.state_path.exists():
                    return json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                _log.debug("Failed reading web sync state: %s", exc)
            return {}

    def save_state(self, state: dict[str, Any]) -> None:
        with self._lock:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_name(f"{self.state_path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
            tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            tmp.replace(self.state_path)

    @staticmethod
    def build_sanitized_payload(
        stock: dict[str, int],
        verified_trades_count: int = 0,
        machine_sig: str | None = None,
        device_label: str | None = None,
    ) -> dict[str, Any]:
        """Build strictly sanitized bag payload (only fruit slug/qty + hashed machine sig)."""
        items = [
            {"slug": str(slug).strip().lower(), "qty": int(qty)}
            for slug, qty in sorted(stock.items())
            if str(slug).strip() and int(qty or 0) > 0
        ]
        return {
            "action": "sync_bag",
            "items": items,
            "verified_trades_count": max(0, int(verified_trades_count or 0)),
            "desktop_machine_sig": machine_sig if machine_sig is not None else compute_machine_signature(),
            "device_label": device_label or get_desktop_device_label(),
        }

    def _post_hub_api(
        self,
        payload: dict[str, Any],
        *,
        require_token: bool = True,
        timeout_sec: float = 12.0,
    ) -> tuple[bool, dict[str, Any], str]:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "apikey": self.publishable_key,
        }
        if require_token:
            token = self.load_token()
            if not token:
                return False, {}, "No Web Hub sync token saved yet. Click 'Sign in with Gmail' first."
            if not token.startswith("bfv_sync_"):
                return False, {}, "Invalid sync token format (must start with bfv_sync_)."
            headers["x-bfv-sync-token"] = token

        url = f"{self.hub_url}/functions/v1/hub-api"
        try:
            with httpx.Client(timeout=timeout_sec) as client:
                resp = client.post(url, json=payload, headers=headers)
            data = (
                resp.json()
                if resp.headers.get("content-type", "").startswith("application/json")
                else {}
            )
            if not isinstance(data, dict):
                data = {}
            if resp.status_code == 403 or data.get("banned"):
                reason = str(data.get("reason") or "Account or device banned")
                return False, data, f"🚫 Rejected by BFV Hub: {reason}"
            if resp.status_code >= 400 or not data.get("ok"):
                err = str(data.get("error") or f"HTTP {resp.status_code}")
                return False, data, f"BFV Hub error: {err}"
            return True, data, "OK"
        except (httpx.HTTPError, OSError, ValueError) as exc:
            return False, {}, f"Network error contacting BFV Hub: {exc}"

    def sync_bag(
        self,
        stock: dict[str, int],
        verified_trades_count: int = 0,
        timeout_sec: float = 12.0,
    ) -> tuple[bool, str]:
        payload = self.build_sanitized_payload(stock, verified_trades_count=verified_trades_count)
        ok, data, err_msg = self._post_hub_api(payload, require_token=True, timeout_sec=timeout_sec)
        if not ok:
            return False, err_msg.replace("BFV Hub error:", "Sync failed:")

        state = {
            "email_normalized": str(data.get("email_normalized") or ""),
            "device_code": str(data.get("device_code") or ""),
            "wallet_egp": float(data.get("wallet_egp") or 0),
            "wallet_usdt": float(data.get("wallet_usdt") or 0),
            "devices_count": len(data.get("devices") or []),
            "devices": data.get("devices") or [],
            "latest_release": data.get("latest_release") or {},
        }
        self.save_state(state)

        cnt = int(data.get("synced_types", len(payload["items"])))
        dev = state["device_code"] or "DEV-OK"
        rel = state["latest_release"]
        upd_note = ""
        if isinstance(rel, dict) and rel.get("version") and str(rel["version"]) != APP_VERSION:
            upd_note = f" • ⬆ Update v{rel['version']} available!"
        return True, f"✓ Synced {cnt} fruit types ({dev}){upd_note}"

    @staticmethod
    def _sanitize_trade_slots(slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for entry in (slots or [])[:4]:
            if not isinstance(entry, dict):
                continue
            slug = str(entry.get("slug") or "").strip().lower()
            qty = max(1, min(10, int(entry.get("qty") or 1)))
            mode = "perm" if str(entry.get("mode") or "").lower() == "perm" else "physical"
            if slug:
                out.append({"slug": slug, "qty": qty, "mode": mode})
        return out

    def publish_listing(
        self,
        offering: list[dict[str, Any]],
        wanting: list[dict[str, Any]] | None = None,
        notes: str = "",
        open_to_offers: bool = True,
        listing_type: str = "trade",
        mode: str = "physical",
        timeout_sec: float = 12.0,
    ) -> tuple[bool, dict[str, Any], str]:
        """Publish a verified trade listing directly to BFV Hub via `hub-api`."""
        off_clean = self._sanitize_trade_slots(offering)
        want_clean = self._sanitize_trade_slots(wanting or [])
        if not off_clean:
            return False, {}, "Select at least one fruit/item to offer."
        payload = {
            "action": "publish_hub_listing",
            "listing_type": listing_type,
            "mode": "perm" if mode == "perm" else "physical",
            "offering": off_clean,
            "wanting": want_clean,
            "notes": str(notes or "").strip()[:240],
            "open_to_offers": bool(open_to_offers),
            "desktop_machine_sig": compute_machine_signature(),
            "device_label": get_desktop_device_label(),
        }
        ok, data, msg = self._post_hub_api(payload, require_token=True, timeout_sec=timeout_sec)
        if not ok:
            return False, data, msg
        lid = data.get("listing_id")
        ver = "Bag Verified ✓" if data.get("bag_verified") else "Active"
        return True, data, f"✓ Published deal #{lid} on BFV Hub ({ver})"

    def submit_offer(
        self,
        listing_id: int,
        offered: list[dict[str, Any]],
        note: str = "",
        mode: str = "physical",
        timeout_sec: float = 12.0,
    ) -> tuple[bool, dict[str, Any], str]:
        """Submit a trade offer on an active BFV Hub listing directly from desktop."""
        clean_id = int(listing_id or 0)
        off_clean = self._sanitize_trade_slots(offered)
        if clean_id <= 0 or not off_clean:
            return False, {}, "Invalid listing or empty offer items."
        payload = {
            "action": "submit_hub_offer",
            "listing_id": clean_id,
            "offered": off_clean,
            "note": str(note or "").strip()[:240],
            "mode": "perm" if mode == "perm" else "physical",
            "desktop_machine_sig": compute_machine_signature(),
            "device_label": get_desktop_device_label(),
        }
        ok, data, msg = self._post_hub_api(payload, require_token=True, timeout_sec=timeout_sec)
        if not ok:
            return False, data, msg
        oid = data.get("offer_id")
        return True, data, f"✓ Sent offer #{oid} to BFV Hub listing #{clean_id}!"

    def fetch_hub_listings(
        self,
        limit: int = 30,
        timeout_sec: float = 10.0,
    ) -> tuple[bool, list[dict[str, Any]], str]:
        """Fetch active BFV Hub listings (public read via `hub-api`)."""
        ok, data, msg = self._post_hub_api(
            {"action": "list_hub_trades", "limit": max(1, min(50, int(limit or 30)))},
            require_token=False,
            timeout_sec=timeout_sec,
        )
        if not ok:
            return False, [], msg
        rows = data.get("listings")
        if not isinstance(rows, list):
            rows = []
        return True, rows, f"Loaded {len(rows)} active BFV Hub listing(s)"

    def connect_via_gmail_browser(
        self,
        on_done: Callable[[bool, str], None],
        timeout_sec: float = 120.0,
    ) -> None:
        """
        Open BFV Hub in the browser with a local loopback callback (`127.0.0.1:<port>`)
        so signing in with Google/Gmail links this Windows PC's Device ID automatically.
        """
        client_ref = self

        class _CallbackHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_OPTIONS(self) -> None:
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(min(length, 16384))
                try:
                    data = json.loads(raw.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
                    data = {}
                tok = str(data.get("sync_token") or "").strip()
                email = str(data.get("email") or "").strip()
                dev_code = str(data.get("device_code") or "").strip()
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
                if tok.startswith("bfv_sync_"):
                    client_ref.save_token(tok)
                    st = client_ref.load_state()
                    st["email_normalized"] = email
                    if dev_code:
                        st["device_code"] = dev_code
                    client_ref.save_state(st)
                    server_ref._received = (True, f"✓ Connected Gmail ({email or 'Google'}) • {dev_code or 'Ready'}")
                else:
                    server_ref._received = (False, "Invalid token received from browser")

        class _Server(http.server.HTTPServer):
            _received: tuple[bool, str] | None = None

        server_ref = _Server(("127.0.0.1", 0), _CallbackHandler)
        port = server_ref.server_address[1]
        server_ref.timeout = 0.5

        def _worker() -> None:
            import time as _time

            webbrowser.open(f"{DEFAULT_WEB_PAGE_URL}?desktop_port={port}")
            deadline = _time.monotonic() + timeout_sec
            try:
                while _time.monotonic() < deadline and server_ref._received is None:
                    server_ref.handle_request()
            finally:
                try:
                    server_ref.server_close()
                except OSError as exc:
                    _log.debug("Callback server close error: %s", exc)
            res = server_ref._received or (False, "Timed out waiting for browser Gmail login")
            on_done(*res)

        threading.Thread(target=_worker, daemon=True).start()
