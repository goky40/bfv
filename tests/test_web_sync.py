from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from bfv.web_sync import APP_VERSION, WebSyncClient, compute_machine_signature, get_desktop_device_label


class TestWebSync(unittest.TestCase):
    def test_machine_signature_is_sha256_and_redacts_raw_guid(self) -> None:
        with patch("bfv.web_sync._read_windows_machine_guid", return_value="RAW-SECRET-GUID-9999"):
            sig1 = compute_machine_signature()
            sig2 = compute_machine_signature()
        self.assertEqual(sig1, sig2)
        self.assertEqual(len(sig1), 64)
        self.assertNotIn("RAW-SECRET-GUID-9999", sig1)

    def test_token_roundtrip_and_sanitized_payload_zero_pii(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = WebSyncClient(Path(tmp) / "cache")
            self.assertEqual(client.load_token(), "")
            client.save_token("bfv_sync_abc123")
            self.assertEqual(client.load_token(), "bfv_sync_abc123")

            payload = client.build_sanitized_payload(
                {"kitsune": 1, "dough": 2, "rocket": 0},
                verified_trades_count=7,
                machine_sig="a" * 64,
            )
            dump = json.dumps(payload)
            self.assertEqual(payload["action"], "sync_bag")
            self.assertEqual(len(payload["items"]), 2)
            self.assertEqual(payload["verified_trades_count"], 7)
            self.assertNotIn("cookie", dump.lower())
            self.assertNotIn("c:\\", dump.lower())

    def test_sync_bag_handles_ok_and_banned_403(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = WebSyncClient(Path(tmp) / "cache")
            ok_no_tok, msg_no_tok = client.sync_bag({"kitsune": 1})
            self.assertFalse(ok_no_tok)
            self.assertIn("token", msg_no_tok.lower())

            client.save_token("bfv_sync_valid_demo")

            mock_resp_ok = MagicMock()
            mock_resp_ok.status_code = 200
            mock_resp_ok.headers = {"content-type": "application/json"}
            mock_resp_ok.json.return_value = {"ok": True, "synced_types": 2}

            with patch("bfv.web_sync.httpx.Client") as m_cli:
                m_cli.return_value.__enter__.return_value.post.return_value = mock_resp_ok
                ok, msg = client.sync_bag({"kitsune": 1, "dough": 1}, verified_trades_count=3)
            self.assertTrue(ok)
            self.assertIn("2", msg)

            mock_resp_ban = MagicMock()
            mock_resp_ban.status_code = 403
            mock_resp_ban.headers = {"content-type": "application/json"}
            mock_resp_ban.json.return_value = {"ok": False, "banned": True, "reason": "Scam confirmed"}

            with patch("bfv.web_sync.httpx.Client") as m_cli:
                m_cli.return_value.__enter__.return_value.post.return_value = mock_resp_ban
                ok_b, msg_b = client.sync_bag({"kitsune": 1})
            self.assertFalse(ok_b)
            self.assertIn("Scam confirmed", msg_b)

    def test_publish_listing_submit_offer_and_fetch_hub_listings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = WebSyncClient(Path(tmp) / "cache")
            client.save_token("bfv_sync_valid_demo")

            mock_pub = MagicMock()
            mock_pub.status_code = 200
            mock_pub.headers = {"content-type": "application/json"}
            mock_pub.json.return_value = {"ok": True, "listing_id": 77, "bag_verified": True}

            with patch("bfv.web_sync.httpx.Client") as m_cli:
                post_fn = m_cli.return_value.__enter__.return_value.post
                post_fn.return_value = mock_pub
                ok_p, data_p, msg_p = client.publish_listing(
                    offering=[{"slug": "kitsune", "qty": 1, "mode": "physical"}],
                    wanting=[{"slug": "dough", "qty": 1, "mode": "physical"}],
                    notes="Fast trade",
                )
                sent_pub = post_fn.call_args.kwargs["json"]
            self.assertTrue(ok_p)
            self.assertEqual(data_p["listing_id"], 77)
            self.assertIn("#77", msg_p)
            self.assertEqual(sent_pub["action"], "publish_hub_listing")

            mock_offer = MagicMock()
            mock_offer.status_code = 200
            mock_offer.headers = {"content-type": "application/json"}
            mock_offer.json.return_value = {"ok": True, "offer_id": 19, "dm_room_key": "dm:a:b"}

            with patch("bfv.web_sync.httpx.Client") as m_cli:
                post_fn = m_cli.return_value.__enter__.return_value.post
                post_fn.return_value = mock_offer
                ok_o, data_o, msg_o = client.submit_offer(
                    77,
                    offered=[{"slug": "dough", "qty": 1, "mode": "physical"}],
                    note="Can join now",
                )
                sent_off = post_fn.call_args.kwargs["json"]
            self.assertTrue(ok_o)
            self.assertEqual(data_o["offer_id"], 19)
            self.assertIn("#19", msg_o)
            self.assertEqual(sent_off["action"], "submit_hub_offer")

            mock_list = MagicMock()
            mock_list.status_code = 200
            mock_list.headers = {"content-type": "application/json"}
            mock_list.json.return_value = {
                "ok": True,
                "listings": [{"id": 77, "offering_json": [{"slug": "kitsune", "qty": 1}], "wanting_json": []}],
            }

            with patch("bfv.web_sync.httpx.Client") as m_cli:
                m_cli.return_value.__enter__.return_value.post.return_value = mock_list
                ok_l, rows_l, _ = client.fetch_hub_listings(limit=10)
            self.assertTrue(ok_l)
            self.assertEqual(len(rows_l), 1)
            self.assertEqual(rows_l[0]["id"], 77)


if __name__ == "__main__":
    unittest.main()
