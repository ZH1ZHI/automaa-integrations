"""A completed run can still carry a reminder. No report request is needed."""

import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path

from plugin_fixture import install_plugin

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "custom_components/automaa"), str(ROOT)]
install_plugin()
from advice import Advice  # noqa: E402
from automaa_status import project  # noqa: E402

from astrbot_plugin_automaa.brief import Brief, digest  # noqa: E402
from astrbot_plugin_automaa.cards import _day  # noqa: E402
from astrbot_plugin_automaa.notifications import format_notice  # noqa: E402
from astrbot_plugin_automaa.reports import details  # noqa: E402
from automaa_watch.outbox import checkpoint  # noqa: E402


class CompletionNotice(unittest.TestCase):
    def setUp(self):
        before, idle, after = json.loads(
            (ROOT / "tests/fixtures/automaa-v1-beta8.json").read_bytes()
        )
        self.idle = project(idle)
        self.doc = after
        self.run = after["history"][0]
        self.run.update(
            needsAttention=True,
            failedSteps=0,
            unconfirmedSteps=0,
            hasReport=True,
            reason="private sample",
            stepSummary="private sample",
        )
        self.key = self.run["planID"].lower()

    def test_completion_and_attention_are_independent(self):
        status = project(self.doc)
        self.assertTrue(status.history[0].has_report)
        self.assertTrue(status.history[0].needs_attention)
        self.assertFalse(status.plans[self.key].needs_review)
        for query in ("异常", "历史", "上次", "方案", "今日"):
            with self.subTest(query=query):
                reply = details(status, query)
                self.assertIn("有提醒", reply)
                self.assertNotIn("private", reply)
        view = Brief(status.generated, False, status, "", ())
        self.assertIn("有提醒", digest(view))
        top, _, rows, _, _ = _day(view)
        self.assertEqual(top.sign, "🟡")
        self.assertIn("有提醒", rows[0].value)
        self.assertIn("完成", rows[0].value)

    def test_read_only_notice_once_and_no_sensitive_fields(self):
        status = project(self.doc)
        with checkpoint(None, "sample", "offline") as q:
            for s in (self.idle, status, status):
                q.capture(s, s.generated)
            self.assertEqual(len(q.pending), 1)
            event = q.pending[0]
            self.assertEqual(event["type"], "plan.review_required")
            self.assertEqual(event["data"], dict(plan=1, needs_review=False, unconfirmed_steps=0))
            self.assertIn("有提醒", format_notice(event))
            self.assertNotIn("private", json.dumps(event))
            self.assertNotIn(self.key, json.dumps(event))
        with checkpoint(None, "sample", "offline") as q:
            q.capture(status, status.generated)
            self.assertEqual(q.pending, [])

    def test_new_notice_does_not_also_announce_a_clear_or_change_plan_review(self):
        doc = deepcopy(self.doc)
        doc["history"] = []
        doc["generatedAt"] = self.idle.generated.isoformat()
        doc["plans"][0]["needsReview"] = True
        before = project(doc)
        after = project(self.doc)
        with checkpoint(None, "sample", "offline") as q:
            q.capture(before, before.generated)
            q.capture(after, after.generated)
            self.assertEqual([e["type"] for e in q.pending], ["plan.review_required"] * 2)
            self.assertTrue(q.pending[0]["data"]["needs_review"])
            self.assertFalse(q.pending[1]["data"]["needs_review"])

    def test_alert_survives_ha_quiet_and_restarts(self):
        ha = Advice("file", ["attention"])
        ha.observe(self.idle, self.idle.generated, {})
        status = project(self.doc)
        self.assertEqual(ha.observe(status, status.generated, {}, quiet=True), [])
        self.assertEqual(ha.get("attention", self.key).state, "notice")
        reloaded = Advice("file", ["attention"])
        reloaded.restore(ha.checkpoint())
        events = reloaded.observe(status, status.generated, {})
        self.assertEqual([e["type"] for e in events], ["attention.digest"])
        self.assertIn("notice", str(events))
        self.assertEqual(reloaded.observe(status, status.generated, {}), [])

    def test_legacy_or_partial_does_not_create_a_second_notification(self):
        for field in ("needsAttention", "hasReport"):
            self.run.pop(field)
        self.assertFalse(project(self.doc).history[0].needs_attention)
        for patch in (
            {},
            {"needsAttention": "true"},
            {"outcome": "partial", "needsAttention": True, "failedSteps": 1},
        ):
            doc = deepcopy(self.doc)
            doc["history"][0].update(patch)
            status = project(doc)
            with checkpoint(None, "sample", "offline") as q:
                q.capture(self.idle, self.idle.generated)
                q.capture(status, status.generated)
                self.assertEqual(
                    [e["type"] for e in q.pending], ["run.failed"] if "outcome" in patch else []
                )
