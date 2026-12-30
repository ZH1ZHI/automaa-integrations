"""Checks for the upstream report probe itself. They do not need Swift or AutoMAA."""

import json
import unittest
from pathlib import Path

from upstream_reports import replay_report, verify_reports


class ReportProbe(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pair = json.loads((Path(__file__).parent / "fixtures/automaa-v1-report.json").read_bytes())
        self.sample = {
            "envelope": {"status": pair["status"], "device": {"canControl": False}},
            "code": 200,
            "report": pair["report"],
        }

    async def test_all_seven_beta8_exchanges_without_swift(self):
        fixture = Path(__file__).parent / "fixtures/automaa-v1-reports-beta8.json"
        samples = json.loads(fixture.read_bytes())
        await verify_reports(samples)
        # The newest run has no detail. A stray success response must not pass the probe.
        samples["missing"].update(code=200, report=self.sample["report"])
        with self.assertRaisesRegex(ValueError, "missing"):
            await verify_reports(samples)

    async def test_extra_response_headers_never_enter_the_saved_sample(self):
        self.sample["headers"] = {"Set-Cookie": "test"}
        with self.assertRaisesRegex(ValueError, "response"):
            await replay_report(self.sample)

    async def test_completed_run_with_warning_survives_both_projections(self):
        view, text = await replay_report(self.sample)
        self.assertTrue(view.needs_attention)
        self.assertEqual(view.outcome, "completed")
        self.assertIn("已完成，有提醒", text)
        self.assertIn("账号 1 · 官服", text)

    async def test_private_fixture_marker_never_enters_the_exchange(self):
        self.sample["report"]["extra"] = "probe-private-selector"
        with self.assertRaisesRegex(ValueError, "private"):
            await replay_report(self.sample)

    async def test_unexpected_auth_or_missing_detail_is_detected(self):
        self.sample["envelope"]["device"]["canControl"] = True
        with self.assertRaisesRegex(ValueError, "read-only"):
            await replay_report(self.sample)
        self.sample["envelope"]["device"]["canControl"] = False
        self.sample["code"] = 404
        with self.assertRaisesRegex(ValueError, "response"):
            await replay_report(self.sample)

    async def test_missing_scenarios_are_not_a_success(self):
        for sample in (None, {}, {"warning": self.sample}):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                await verify_reports(sample)
