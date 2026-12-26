"""Run without HA or AstrBot installed."""

import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "automaa"
sys.path.insert(0, str(COMPONENT))
from automaa_status import InvalidStatus, project, read_snapshot  # noqa: E402

A = "ff2fbb4c-85d3-4a5b-a57b-c83045540e8c"
B = "9f30f970-c65f-42a7-89f8-fa0931ca1f17"


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((COMPONENT / "demo.json").read_text())
        self.plan = self.data["plans"][0]
        self.latest = self.data["history"][0]

    def test_same_local_and_http_results_no_credentials(self):
        expected = read_snapshot(COMPONENT / "demo.json")
        result = project(
            {
                "device": {"name": "private-device"},
                "revision": "sensitive",
                "status": dict(self.data, extraField="secret"),
            }
        )
        self.assertEqual(expected, result)
        for private in ("private-device", "sensitive", "secret"):
            self.assertNotIn(private, repr(result))
        self.assertEqual((result.state, result.progress, result.active_plan), ("running", 40, A))
        self.assertEqual(result.active_account, 2)
        self.assertEqual(result.next_run.isoformat(), "2026-05-28T23:30:00+00:00")

    def test_recent_runs_keep_only_the_fields_needed_for_event_correlation(self):
        self.latest.update(reason="secret", stepSummary="private")
        self.data["active"]["task"] = "user-defined"
        self.data["history"].append(dict(self.latest, id="0b9eda07-06ef-44d9-801e-8f06698170e1"))
        snapshot = project(self.data)
        self.assertTrue(snapshot.history_complete)
        self.assertEqual(len(snapshot.history), 3)
        self.assertEqual(snapshot.active.id, "ae6b707e-00ac-4da2-bfd0-a0a133eee5ba")
        self.assertEqual(snapshot.active.plan_id, A)
        self.assertEqual(snapshot.active.started_at.minute, 26)
        run = snapshot.history[0]
        self.assertEqual(run.plan_id, B)
        self.assertEqual(run.updated_at.minute, 13)
        self.assertEqual((run.outcome, run.failed, run.unconfirmed), ("partial", 0, 1))
        for word in ("secret", "private", "user-defined"):
            self.assertNotIn(word, repr((snapshot.active, snapshot.history)))

    def test_legacy_entries_without_ids_still_contribute_counts(self):
        del self.latest["id"]
        self.data["active"].pop("startedAt")
        snapshot = project(self.data)
        self.assertEqual(snapshot.plans[B].unconfirmed, 1)
        self.assertFalse(snapshot.history_complete)
        self.assertEqual(len(snapshot.history), 1)
        self.assertIsNone(snapshot.active)
        self.assertEqual(snapshot.state, "running")

    def test_bad_run_identifiers_and_non_utc_timestamps_are_invalid(self):
        for update in ({"id": "secret"}, {"startedAt": "n/a"}, {"updatedAt": "2026-01-01"}):
            with self.subTest(change=update), self.assertRaises(InvalidStatus):
                project(dict(self.data, history=[dict(self.latest, **update)]))

    def test_stopping_and_stale_do_not_mean_finished(self):
        self.data["active"].update(stopping=True, stale=True)
        s = project(self.data)
        self.assertEqual(s.state, "stopping")
        self.assertTrue(s.stale)

    def test_occupied_without_details(self):
        del self.data["active"]
        self.assertEqual(project(self.data).state, "busy")
        self.data.update(busy=False, plans=[], history=[])
        s = project(self.data)
        self.assertEqual(s.state, "idle")
        self.assertIsNone(s.progress)
        self.assertIsNone(s.next_run)

    def test_earliest_full_all_fields_from_same_account(self):
        plan = project(self.data).plans[A]
        r = plan.reading
        self.assertEqual((r.number, r.observed, r.estimated, r.maximum), (2, 100, 130, 135))
        self.assertEqual(r.full_at.isoformat(), "2026-05-28T20:56:40+00:00")
        self.assertEqual(r.observed_at.hour, 17)
        self.assertEqual((plan.covered, plan.accounts), (2, 2))
        self.assertIsNone(project(self.data).plans[B].reading)

    def test_legacy_without_eta_never_invents_estimate(self):
        self.plan["sanity"] = [self.plan["sanity"][1]]
        del self.plan["sanity"][0]["fullAt"], self.plan["sanity"][0]["estimatedCurrent"]
        p = project(self.data).plans[A]
        self.assertEqual((p.covered, p.reading.number, p.reading.observed), (1, 2, 100))
        self.assertIsNone(p.reading.full_at)
        self.assertIsNone(p.reading.estimated)

    def test_per_plan_latest_result_not_global_or_current_review(self):
        self.data["history"].append(
            dict(self.latest, outcome="failed", failedSteps=1, unconfirmedSteps=0)
        )
        self.data["plans"][1]["needsReview"] = False
        s = project(self.data)
        self.assertEqual(s.plans[A].outcome, "completed")
        p = s.plans[B]
        self.assertEqual((p.outcome, p.failed, p.unconfirmed), ("partial", 0, 1))
        self.assertTrue(p.pending)
        self.assertFalse(p.needs_review)

    def test_failure_unnecessary_and_no_summary(self):
        for outcome, failed, unconfirmed in (
            ("partial", 1, 0),
            ("completed", 0, 0),
            ("partial", None, None),
        ):
            with self.subTest(outcome=outcome, failed=failed):
                self.latest.update(
                    outcome=outcome, failedSteps=failed, unconfirmedSteps=unconfirmed
                )
                if failed is None:
                    del self.latest["failedSteps"], self.latest["unconfirmedSteps"]
                p = project(self.data).plans[B]
                self.assertEqual((p.failed, p.unconfirmed), (failed, unconfirmed))
                self.assertIs(p.pending, None if failed is None else False)

    def test_pending_survives_repeat_resume_and_missing_data_until_explicit_zero(self):
        s = project(self.data)
        self.assertTrue(s.plans[B].pending)
        self.assertEqual(project(self.data, previous=s), s)
        self.latest["id"] = "68db5f7c-36bd-45f6-966e-e1aab414821c"
        self.data["plans"][1]["number"], self.plan["number"] = 1, 2
        s = project(self.data, previous=s)
        self.assertTrue(s.plans[B].pending)
        self.assertFalse(s.plans[A].pending)
        self.data["history"].clear()
        s = project(self.data, previous=s)
        self.assertTrue(s.plans[B].pending)
        self.assertIsNone(s.plans[B].unconfirmed)
        self.assertIsNone(s.plans[A].pending)
        self.data["history"] = [dict(self.latest, unconfirmedSteps=0)]
        self.assertFalse(project(self.data, previous=s).plans[B].pending)

    def test_bad_input_fails_closed(self):
        for change in (
            {"schemaVersion": True},
            {"schemaVersion": 2},
            {"busy": 0},
            {"busy": False},
            {"plans": [self.plan, self.plan]},
            {"generatedAt": "2026-12-25"},
            {"plans": None},
            {"history": [dict(self.latest, failedSteps=-1)]},
            {"history": [dict(self.latest, unconfirmedSteps=True)]},
            {"history": [dict(self.latest, outcome="odd")]},
            {"active": dict(self.data["active"], progress=float("nan"))},
            {"active": dict(self.data["active"], progress=1.2)},
            {"active": dict(self.data["active"], outcome="completed")},
            {"plans": [dict(self.plan, id="invalid")]},
        ):
            with self.subTest(field=list(change)), self.assertRaises(InvalidStatus):
                project(dict(self.data, **change))
        for value in ([], {}, None, {"status": {}}):
            with self.assertRaises(InvalidStatus):
                project(value)

    def test_invalid_or_duplicate_reading_cannot_create_false_full_alarm(self):
        for change in ({"maximum": 0}, {"current": -1}, {"accountNumber": 1}, {"accountNumber": 3}):
            d = deepcopy(self.data)
            d["plans"][0]["sanity"][1].update(change)
            with self.assertRaises(InvalidStatus):
                project(d)
