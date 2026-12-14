"""Privacy-safe opt-in bridge syncing sanitized bags & hashed device attestation to BFV Hub."""
from __future__ import annotations

import hashlib
import os
import socket
import threading
from pathlib import Path
from typing import Any

import httpx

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
    except Exception:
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
    except Exception:
        host = ""
    seed = f"bfv-hub-v1|{guid or 'fallback'}|{host}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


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
        self.hub_url = hub_url.rstrip("/")
        self.publishable_key = publishable_key
        self._lock = threading.RLock()

    def load_token(self) -> str:
        with self._lock:
            try:
                if self.token_path.exists():
                    return self.token_path.read_text(encoding="utf-8").strip()
            except Exception:
                pass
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

    @staticmethod
    def build_sanitized_payload(
        stock: dict[str, int],
        verified_trades_count: int = 0,
        machine_sig: str | None = None,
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
        }

    def sync_bag(
        self,
        stock: dict[str, int],
        verified_trades_count: int = 0,
        timeout_sec: float = 12.0,
    ) -> tuple[bool, str]:
        token = self.load_token()
        if not token:
            return False, "No Web Hub sync token saved yet. Generate one on the website first."
        if not token.startswith("bfv_sync_"):
            return False, "Invalid sync token format (must start with bfv_sync_)."

        payload = self.build_sanitized_payload(stock, verified_trades_count=verified_trades_count)
        url = f"{self.hub_url}/functions/v1/hub-api"
        headers = {
            "Content-Type": "application/json",
            "apikey": self.publishable_key,
            "x-bfv-sync-token": token,
        }
        try:
            with httpx.Client(timeout=timeout_sec) as client:
                resp = client.post(url, json=payload, headers=headers)
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            if resp.status_code == 403 or data.get("banned"):
                reason = str(data.get("reason") or "Account or device banned")
                return False, f"🚫 Sync rejected: {reason}"
            if resp.status_code >= 400 or not data.get("ok"):
                err = str(data.get("error") or f"HTTP {resp.status_code}")
                return False, f"Sync failed: {err}"
            cnt = int(data.get("synced_types", len(payload["items"])))
            return True, f"✓ Synced {cnt} fruit types to BFV Hub (Desktop Verified)!"
        except Exception as exc:
            return False, f"Network error syncing to BFV Hub: {exc}"
