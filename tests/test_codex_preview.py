"""Validate the portable walkthrough against actual tool output in an empty HOME."""

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab"))
from codex_preview import render  # noqa: E402


class CodexPreview(unittest.TestCase):
    def test_standalone_demo(self):
        page = render()
        self.assertIn("connect-src 'none'", page)
        self.assertNotRegex(
            page, r"__CAPTURE__|PRIVATE_MARKER|/Users/|https?://|localStorage|fetch\("
        )
        self.assertNotRegex(page, r"(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-")
        raw = re.search(r'<script type="application/json" id="capture">(.+?)</script>', page)
        self.assertIsNotNone(raw)
        data = json.loads(raw[1])
        self.assertEqual(len(data["notices"]), 3)
        self.assertTrue(all(r["data"]["simulation"] for r in data["notices"]))
        queries = data["queries"]
        self.assertTrue(all(q["result"]["source"] == "demo" for q in queries))
        status, sanity, schedule, last, drops, clients = (q["result"] for q in queries)
        self.assertEqual((status["state"], status["progress_percent"]), ("running", 40))
        self.assertEqual(sanity["without_reading"], 1)
        self.assertEqual(sanity["readings"][0]["account"], 2)
        self.assertFalse(sanity["readings"][0]["recent"])
        self.assertTrue(schedule["plans"][0]["needs_review"])
        self.assertEqual(last["report"]["unconfirmed"], 1)
        self.assertEqual(drops["report"]["detail"]["accounts"][0]["drops"][0]["quantity"], 5)
        self.assertEqual(clients["clients"]["maa-wpf"]["state"], "polling")
