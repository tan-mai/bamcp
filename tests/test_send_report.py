# TM - #WEEKLY-REVIEW - Weekly review report
"""Tool send_report: route dung kenh BTC, tin > 4096 ky tu duoc tach, category la bi tu choi."""
from __future__ import annotations

import asyncio
import html
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

import notifier  # noqa: E402
import notify_logic as nl  # noqa: E402
from test_notify_channel import HubBase  # noqa: E402


class SendReportTest(HubBase):
    def setUp(self):
        super().setUp()
        self.btc = self.channel("TG BTC Topic", thread=4)
        self.system = self.channel("System", "discord")
        self.store.add_route("BTCUSDT", "*", self.btc["id"], digest=True)    # digest bat, report van phai di ngay
        self.cfg = {"default_channel_id": [self.system["id"]], "digest_include_info": True, "digest_default": True,
                    "quiet_hours": "00:00-23:59"}

    def report(self, symbol="BTCUSDT", category="WEEKLY_REVIEW", title="Test", text="Thử send_report"):
        return asyncio.run(self.hub.send_report(symbol, category, title, text))

    def test_category_in_config(self):
        self.assertEqual(nl.CATEGORIES["WEEKLY_REVIEW"][:3], ("info", "📊", "WEEKLY REVIEW"))
        self.assertIn("WEEKLY_REVIEW", nl.route_categories())

    def test_short_report_sent_once_no_digest(self):
        out = self.report()
        self.assertEqual((out["status"], out["message_count"]), ("SENT", 1))
        self.assertEqual(len(self.sent), 1)                      # khong bi gom tin / gio yen lang
        name, msg = self.sent[0]
        self.assertEqual(name, "TG BTC Topic")                   # route symbol+* -> kenh BTC, khong phai System
        self.assertIn("WEEKLY REVIEW", msg.header)
        self.assertIn("Test", msg.body)
        self.assertIn("Thử send_report", msg.body)
        self.assertEqual(self.statuses("SENT")[0]["category"], "WEEKLY_REVIEW")

    def test_unknown_category_rejected(self):
        for cat in ("ENTRY_TRIGGERED", "OFF_PLAN", "NOPE"):
            out = self.report(category=cat)
            self.assertEqual((out["status"], out["message_count"]), ("FAILED", 0))
            self.assertIn("category", out["error"])
        self.assertEqual(self.sent, [])

    def test_long_report_split_on_line_boundaries(self):
        text = "\n".join(f"Dòng {i}: " + "x & y <z> " * 20 for i in range(60))
        out = self.report(text=text)
        self.assertGreater(out["message_count"], 1)
        self.assertEqual(out["status"], "SENT")
        total = out["message_count"]
        for i, (_, msg) in enumerate(self.sent, start=1):
            self.assertIn(f"({i}/{total})", msg.header)
            payload = notifier.TelegramBotNotifier("123456:AAAAAAAAAAAAAAAAAAAAAA", "-1001").payload(msg)
            self.assertLessEqual(len(payload["text"]), notifier.TELEGRAM_LIMIT)
            self.assertNotIn("…", payload["text"])               # khong bi cat
        joined = "\n".join(m.body for _, m in self.sent)
        self.assertIn("Dòng 59", joined)
        self.assertIn("Dòng 0", joined)

    def test_split_helper(self):
        chunks = nl.split_report("a\n" * 5000, 100, html.escape)
        self.assertTrue(all(len(c) <= 100 for c in chunks))
        long_line = "&" * 1000
        chunks = nl.split_report(long_line, 100, html.escape)
        self.assertTrue(all(len(html.escape(c)) <= 100 for c in chunks))
        self.assertEqual("".join(chunks), long_line)

    def test_empty_text_rejected(self):
        self.assertEqual(self.report(text="  ")["status"], "FAILED")


if __name__ == "__main__":
    unittest.main()
