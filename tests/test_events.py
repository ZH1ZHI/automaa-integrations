"""Events are derived exclusively from public fields of local v1 snapshots."""

import json
import sys
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "automaa"
sys.path[:0] = [str(COMPONENT), str(ROOT)]
from automaa_status import project  # noqa: E402

from automaa_watch.events import Monitor, Policy  # noqa: E402

START = datetime(2026, 5, 28, 20, 26, 40, tzinfo=timezone.utc)
FIXTURE = json.loads((COMPONENT / "demo.json").read_bytes())


def stamp(seconds):
    return (START + timedelta(seconds=seconds)).isoformat()


def sample():
    doc = deepcopy(FIXTURE)
    del doc["active"]
    doc["busy"] = False
    doc["plans"][1]["needsReview"] = False
    doc["history"][0].update(outcome="completed", unconfirmedSteps=0, needsAttention=False)
    return doc


def finish(doc, index, seconds, **changes):
    entry = dict(FIXTURE["history"][0])
    entry.update(
        id=f"{seconds:08x}-1234-4567-89ab-0123456789ab",
        planID=doc["plans"][index]["id"],
        startedAt=stamp(seconds - 4),
        updatedAt=stamp(seconds),
        outcome="completed",
        needsAttention=False,
        failedSteps=0,
        unconfirmedSteps=0,
    )
    entry.update(changes)
    doc["history"].insert(0, entry)
    return entry


class EventTests(unittest.TestCase):
    def setUp(self):
        self.monitor = Monitor()
        self.doc = sample()

    def tick(self, seconds, *, age=0):
        self.doc["generatedAt"] = stamp(seconds - age)
        self.events = self.monitor.observe(project(self.doc), START + timedelta(seconds=seconds))
        return [event.kind for event in self.events]

    def outage(self, seconds, reason="unavailable"):
        self.events = self.monitor.observe(None, START + timedelta(seconds=seconds), error=reason)
        return [event.kind for event in self.events]

    def test_active_review_at_start_then_resume_and_missing_summary(self):
        self.doc = deepcopy(FIXTURE)
        self.assertEqual(self.tick(0), ["plan.review_required"])
        self.assertEqual(self.events[0].data["plan"], 2)
        self.assertEqual(self.events[0].data["unconfirmed_steps"], 1)
        self.assertEqual(self.tick(60), [])
        self.doc["plans"][1]["needsReview"] = False
        self.doc["plans"][1]["number"], self.doc["plans"][0]["number"] = 1, 2
        finish(self.doc, 1, 66, outcome="partial", unconfirmedSteps=1)
        self.assertEqual(self.tick(120), [])
        del self.doc["history"][0]["unconfirmedSteps"]
        self.assertEqual(self.tick(180), [])
        self.doc["history"].clear()
        self.assertEqual(self.tick(240), [])
        finish(self.doc, 1, 260)
        self.assertEqual(self.tick(300), ["plan.review_cleared"])
        self.assertEqual(self.events[0].data["plan"], 1)
        self.assertEqual(self.tick(360), [])

    def test_zero_does_not_clear_independent_manual_review(self):
        self.assertEqual(self.tick(0), [])
        self.doc["plans"][0]["needsReview"] = True
        self.assertEqual(self.tick(1), ["plan.review_required"])
        self.assertEqual(self.events[0].data["unconfirmed_steps"], 0)
        self.assertEqual(self.tick(2), [])
        self.doc["plans"][0]["needsReview"] = False
        self.assertEqual(self.tick(3), ["plan.review_cleared"])

    def test_silent_baseline_and_multiple_terminal_runs_in_one_poll(self):
        self.doc["history"][0].update(outcome="failed", failedSteps=3)
        self.assertEqual(self.tick(0), [])
        finish(self.doc, 0, 14, outcome="partial", failedSteps=1)
        finish(self.doc, 1, 22, outcome="interrupted")
        finish(self.doc, 0, 28)
        self.assertEqual(self.tick(60), ["run.failed", "run.interrupted"])
        self.assertEqual([e.data["plan"] for e in self.events], [1, 2])
        self.assertEqual(self.events[0].data["failed_steps"], 1)
        self.assertEqual(self.tick(120), [])
        finish(self.doc, 0, 133, outcome="failed", failedSteps=2)
        self.assertEqual(self.tick(180), ["run.failed"])

    def test_absent_summary_and_skip_are_not_inferred_failures(self):
        self.tick(0)
        finish(self.doc, 0, 25, completedSteps=0, totalSteps=1)
        self.assertEqual(self.tick(30), [])
        item = finish(self.doc, 0, 56, outcome="partial")
        del item["failedSteps"], item["unconfirmedSteps"]
        self.assertEqual(self.tick(60), ["run.partial"])
        self.assertIsNone(self.events[0].data["failed_steps"])
        self.assertEqual(self.tick(65), [])

    def test_same_second_completion_uses_new_run_and_resists_history_shuffle(self):
        self.tick(0)
        pending = finish(self.doc, 0, 10, outcome="partial", unconfirmedSteps=1)
        self.assertEqual(self.tick(10), ["plan.review_required"])
        done = finish(
            self.doc, 0, 11, startedAt=pending["startedAt"], updatedAt=pending["updatedAt"]
        )
        self.doc["history"][:2] = [pending, done]
        self.assertEqual(self.tick(11), ["plan.review_cleared"])
        self.assertEqual(self.tick(12), [])
        self.doc["history"][:2] = [done, pending]
        self.assertEqual(self.tick(13), [])
        again = finish(
            self.doc,
            0,
            14,
            startedAt=pending["startedAt"],
            updatedAt=pending["updatedAt"],
            outcome="partial",
            unconfirmedSteps=1,
        )
        self.doc["history"][:3] = [done, pending, again]
        self.assertEqual(self.tick(14), ["plan.review_required"])
        self.doc["history"][:3] = [done, again, pending]
        self.assertEqual(self.tick(15), [])

    def test_ambiguous_first_poll_prefers_review_and_later_end_resolves_it(self):
        first = finish(self.doc, 0, 11, outcome="partial", unconfirmedSteps=1)
        other = finish(self.doc, 0, 12, startedAt=first["startedAt"], updatedAt=first["updatedAt"])
        self.assertEqual(self.tick(12), ["plan.review_required"])
        self.doc["history"][:2] = [first, other]
        self.assertEqual(self.tick(13), [])
        other["updatedAt"] = stamp(14)
        self.assertEqual(self.tick(14), ["plan.review_cleared"])

    def test_removing_a_plan_does_not_invent_a_resolution(self):
        self.doc = deepcopy(FIXTURE)
        self.tick(0)
        self.doc["plans"].pop()
        self.assertEqual(self.tick(60), [])
        self.doc["plans"].append(deepcopy(FIXTURE["plans"][1]))
        self.assertEqual(self.tick(120), ["plan.review_required"])

    def test_stale_run_requires_consecutive_evidence_and_real_progress(self):
        self.doc["active"] = dict(FIXTURE["active"], stale=True)
        self.doc["busy"] = True
        self.assertEqual(self.tick(0), [])
        self.assertEqual(self.tick(60), ["run.stale"])
        self.assertEqual(self.tick(120), [])
        active = self.doc.pop("active")
        self.assertEqual(self.tick(180), [])
        self.doc["active"] = dict(active, stale=False, updatedAt=stamp(238))
        self.assertEqual(self.tick(240), ["run.progress_resumed"])
        self.doc["active"]["stale"] = True
        self.assertEqual(self.tick(300), [])
        self.doc["active"]["id"] = "d6fb4ae4-d123-4391-b47c-93ca49afd249"
        self.assertEqual(self.tick(360), [])
        self.assertEqual(self.tick(420), ["run.stale"])
        self.doc.pop("active")
        self.doc["busy"] = False
        self.assertEqual(self.tick(480), [])

    def test_old_regressing_or_future_exports_cannot_clear_incidents(self):
        self.doc["plans"][0]["needsReview"] = True
        self.tick(0)
        self.doc["plans"][0]["needsReview"] = False
        self.assertEqual(self.tick(60, age=80), [])
        self.assertEqual(self.tick(120, age=-120), [])
        self.assertEqual(self.tick(600, age=550), ["source.unavailable"])
        self.assertEqual(self.events[0].data["reason"], "stale")
        self.assertEqual(self.events[0].data["failures"], 3)
        self.assertEqual(self.tick(660, age=600), [])
        self.assertEqual(self.tick(720), ["source.recovered", "plan.review_cleared"])

    def test_outage_once_recovery_once_and_short_outage_is_quiet(self):
        self.tick(0)
        self.assertEqual(self.outage(60), [])
        self.assertEqual(self.tick(120), [])
        self.assertEqual(self.outage(180), [])
        self.assertEqual(self.outage(240, "invalid"), [])
        self.assertEqual(self.outage(300), ["source.unavailable"])
        self.assertEqual(self.outage(360), [])
        self.assertEqual(self.tick(420), ["source.recovered"])
        self.assertEqual(self.tick(480), [])

    def test_revoked_access_is_distinct_from_unreachability(self):
        self.assertEqual(self.outage(0, "auth"), ["source.auth_required"])
        self.assertEqual(self.outage(60, "auth"), [])
        self.assertEqual(self.outage(120), [])
        self.assertEqual(self.tick(180), ["source.recovered"])

    def test_gap_interrupts_stale_confirmation_but_does_not_rearm_an_open_alert(self):
        self.doc["active"] = dict(FIXTURE["active"], stale=True)
        self.doc["busy"] = True
        self.assertEqual(self.tick(0), [])
        self.assertEqual(self.outage(60), [])
        self.assertEqual(self.tick(120), [])
        self.assertEqual(self.tick(180), ["run.stale"])
        self.assertEqual(self.outage(240), [])
        self.assertEqual(self.tick(300), [])
        self.doc["active"]["stale"] = False
        self.assertEqual(self.tick(360), ["run.progress_resumed"])

    def test_no_missed_schedule_after_disabled_monitoring_or_short_read_failure(self):
        for case in ("disabled", "failure"):
            with self.subTest(case=case):
                self.doc = sample()
                self.schedule()
                if case == "disabled":
                    self.monitor.policy = Policy()
                    self.tick(90)
                    self.monitor.policy = Policy(schedule_grace=120)
                else:
                    self.outage(90)
                self.assertEqual(self.tick(190), [])

    def test_identical_stale_export_is_not_a_second_observation(self):
        self.doc["active"] = dict(FIXTURE["active"], stale=True)
        self.doc["busy"] = True
        self.assertEqual(self.tick(0), [])
        self.assertEqual(self.tick(60, age=60), [])
        self.assertEqual(self.tick(120), ["run.stale"])

    def test_older_history_reappearing_after_the_baseline_is_not_a_new_failure(self):
        self.tick(0)
        finish(self.doc, 0, 1, outcome="failed", startedAt=stamp(-600), updatedAt=stamp(-200))
        self.assertEqual(self.tick(60), [])

    def test_only_selected_fields_can_be_sent(self):
        self.tick(0)
        run = finish(
            self.doc,
            0,
            50,
            outcome="failed",
            failedSteps=1,
            reason="secret",
            stepSummary="secret",
            task="secret",
            actor="secret",
        )
        self.doc["plans"][0].update(needsReview=True, name="secret")
        self.assertEqual(self.tick(60), ["run.failed", "plan.review_required"])
        text = json.dumps([e.data for e in self.events])
        for private in ("secret", run["id"], run["planID"].lower(), "account", "sanity"):
            self.assertNotIn(private, text)
        self.assertEqual(self.outage(120, "secret"), [])
        self.outage(180, "secret")
        self.assertEqual(self.outage(240, "secret"), ["source.unavailable"])
        self.assertNotIn("secret", repr(self.events))

    def schedule(self):
        self.monitor = Monitor(Policy(schedule_grace=120))
        self.doc["plans"][0]["nextRunAt"] = stamp(60)
        self.tick(0)
        self.doc["plans"][0]["nextRunAt"] = stamp(86460)

    def test_missed_schedule_requires_fresh_idle_observations_and_recovers(self):
        self.schedule()
        self.assertEqual(self.tick(179), [])
        self.assertEqual(self.tick(180), ["schedule.unobserved"])
        self.assertEqual(self.events[0].data["plan"], 1)
        self.assertEqual(self.tick(300), [])
        finish(self.doc, 0, 355)
        self.assertEqual(self.tick(360), ["schedule.observed"])
        self.assertEqual(self.tick(420), [])

    def test_finished_and_in_progress_runs_both_count_as_evidence(self):
        for running in (False, True):
            with self.subTest(running=running):
                self.doc = sample()
                self.schedule()
                if running:
                    self.doc["active"] = dict(FIXTURE["active"], startedAt=stamp(60))
                    self.doc["busy"] = True
                else:
                    finish(self.doc, 0, 72)
                self.assertEqual(self.tick(180), [])
                self.doc["busy"] = False
                self.doc.pop("active", None)
                self.doc["history"].clear()
                self.assertEqual(self.tick(205), [])

    def test_incomplete_legacy_history_does_not_trigger_a_missed_schedule(self):
        self.schedule()
        item = finish(self.doc, 0, 100)
        del item["id"]
        self.assertEqual(self.tick(180), [])

    def test_unknown_busy_state_delays_judgement(self):
        self.schedule()
        self.doc["busy"] = True
        self.assertEqual(self.tick(185), [])
        self.doc["busy"] = False
        self.assertEqual(self.tick(220), ["schedule.unobserved"])

    def test_rescheduled_cancelled_or_unobserved_period_is_not_a_missed_start(self):
        for case in ("cancelled", "rescheduled", "outage", "long-gap", "history-gap"):
            with self.subTest(case=case):
                self.doc = sample()
                self.schedule()
                if case == "cancelled":
                    self.doc["plans"][0].pop("nextRunAt")
                if case == "rescheduled":
                    self.tick(40)
                if case == "outage":
                    self.outage(60)
                    self.outage(120)
                    self.assertEqual(self.outage(180), ["source.unavailable"])
                    self.assertEqual(self.tick(200), ["source.recovered"])
                if case == "long-gap":
                    self.assertEqual(self.tick(2000), [])
                    continue
                if case == "history-gap":
                    for seconds in range(80, 160, 4):
                        finish(self.doc, 1, seconds)
                    self.doc["history"] = self.doc["history"][:20]
                self.assertEqual(self.tick(240), [])

    def test_sanity_warning_is_plan_scoped_and_unknown_reading_does_not_rearm_it(self):
        self.monitor = Monitor(Policy(sanity_lead=1800))
        self.assertEqual(self.tick(0), ["sanity.near_full"])
        self.assertEqual(self.events[0].data["plan"], 1)
        self.assertEqual(self.events[0].data["covered"], 2)
        self.assertNotIn("account", self.events[0].data)
        readings = self.doc["plans"][0].pop("sanity")
        self.doc["plans"][0]["sanity"] = []
        self.assertEqual(self.tick(60), [])
        self.doc["plans"][0]["sanity"] = readings
        self.assertEqual(self.tick(120), [])
        readings[1]["fullAt"] = stamp(3800)
        self.assertEqual(self.tick(180), [])
        self.assertEqual(self.tick(2000), ["sanity.near_full"])

    def test_skip_sanity_warning_when_running_scheduled_soon_or_reading_is_old(self):
        for case in ("running", "scheduled", "old", "future"):
            with self.subTest(case=case):
                self.doc = sample()
                self.monitor = Monitor(Policy(sanity_lead=1800))
                if case == "running":
                    self.doc["active"] = deepcopy(FIXTURE["active"])
                    self.doc["busy"] = True
                elif case == "scheduled":
                    self.doc["plans"][0]["nextRunAt"] = stamp(1780)
                else:
                    self.doc["plans"][0]["sanity"][1]["observedAt"] = stamp(
                        -90000 if case == "old" else 100
                    )
                self.assertEqual(self.tick(0), [])

    def test_policy_prevents_negative_or_zero_thresholds(self):
        for settings in ({"max_age_seconds": 0}, {"failure_threshold": -1}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                Policy(**settings)
