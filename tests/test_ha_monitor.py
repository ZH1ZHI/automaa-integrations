"""Synthetic v1 observations for native Home Assistant schedule and health monitoring."""

import json
import sys
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "automaa"
sys.path.insert(0, str(COMPONENT))
from automaa_status import project  # noqa: E402
from monitor import Monitor  # noqa: E402

START = datetime(2026, 4, 18, tzinfo=timezone.utc)
SAMPLE = json.loads((COMPONENT / "demo.json").read_bytes())
A, B = (row["id"].lower() for row in SAMPLE["plans"])


def at(seconds):
    return START + timedelta(seconds=seconds)


def stamp(seconds):
    return at(seconds).isoformat()


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.monitor = Monitor("remote")
        self.doc = deepcopy(SAMPLE)
        self.doc.pop("active")
        self.doc["busy"] = False
        self.doc["history"] = []
        self.doc["plans"][0]["nextRunAt"] = stamp(0)
        self.doc["plans"][1].pop("nextRunAt", None)
        self.events = []

    def tick(self, seconds, *, age=0, **context):
        self.doc["generatedAt"] = stamp(seconds - age)
        snapshot = None if "error" in context else project(self.doc)
        self.events = self.monitor.observe(snapshot, at(seconds), **context)
        return [event["type"] for event in self.events]

    def step(self, start, end):
        for minute in range(start, end):
            self.assertEqual(self.tick(minute * 60), [])

    def arm(self):
        self.assertEqual(self.tick(-60), [])
        self.assertEqual(self.monitor.plans[A].state, "watching")
        self.assertEqual(self.monitor.plans[B].state, "unscheduled")
        self.doc["plans"][0]["nextRunAt"] = stamp(86400)

    def record(self, start, *, plan=A, active=False, index=0):
        row = dict(SAMPLE["active"] if active else SAMPLE["history"][1])
        row.update(
            id=f"{index:08x}-c112-482b-bb07-1f19159cbb80",
            planID=plan,
            startedAt=stamp(start),
            updatedAt=stamp(start + 1),
        )
        if active:
            self.doc.update(active=row, busy=True)
        else:
            self.doc["history"].append(row)
        return row

    def restart(self):
        data = json.loads(json.dumps(self.monitor.checkpoint()))
        self.monitor = Monitor("remote")
        self.monitor.restore(data)

    def test_fast_completion_before_grace_and_no_terminal_spam(self):
        self.arm()
        self.step(0, 5)
        self.record(60)
        self.step(5, 9)
        self.restart()
        self.step(9, 18)
        self.assertEqual(self.monitor.plans[A].state, "observed")
        self.assertEqual(self.monitor.plans[A].observed_at, at(60))

    def test_start_just_at_due_counts_even_when_schedule_disappears(self):
        self.arm()
        self.record(0, active=True)
        del self.doc["plans"][0]["nextRunAt"]
        self.step(1, 4)
        self.assertEqual(self.monitor.plans[A].state, "observed")

    def test_unobserved_once_then_late_recovery_with_reordered_plans(self):
        self.arm()
        self.step(0, 15)
        self.assertEqual(self.monitor.plans[A].state, "grace")
        self.assertEqual(self.tick(900), ["schedule.unobserved"])
        self.assertEqual(
            self.events[0],
            dict(type="schedule.unobserved", source="remote", plan=1, scheduled_at=stamp(0)),
        )
        self.restart()
        self.step(16, 21)
        self.doc["plans"][0]["number"], self.doc["plans"][1]["number"] = 2, 1
        self.doc["plans"].reverse()
        self.record(1230)
        self.assertEqual(self.tick(1260), ["schedule.observed"])
        self.assertEqual(self.events[0]["plan"], 2)
        self.assertEqual(self.events[0]["observed_at"], stamp(1230))
        self.step(22, 25)
        self.assertEqual(self.monitor.plans[A].state, "observed")

    def test_other_plan_and_busy_without_details_defer(self):
        self.arm()
        self.record(-120, plan=B, active=True)
        self.step(0, 16)
        self.assertEqual(self.monitor.plans[A].state, "deferred")
        self.doc.pop("active")
        self.step(16, 19)
        self.assertEqual(self.monitor.plans[A].state, "deferred")
        self.doc["busy"] = False
        self.assertEqual(self.tick(1140), ["schedule.unobserved"])

    def test_small_clock_lead_cannot_turn_a_visible_start_into_an_alert(self):
        self.arm()
        self.step(0, 15)
        self.record(900)
        self.assertEqual(self.tick(900, age=-3), [])
        self.assertEqual(self.monitor.plans[A].state, "observed")

    def test_known_run_before_due_does_not_match(self):
        self.arm()
        self.record(-30)
        self.step(0, 15)
        self.assertEqual(self.tick(900), ["schedule.unobserved"])

    def test_reschedule_cancel_or_remove(self):
        self.arm()
        self.doc["plans"][0]["nextRunAt"] = stamp(3600)
        self.tick(-30)
        self.step(0, 20)
        self.assertEqual(self.monitor.plans[A].due, at(3600))
        del self.doc["plans"][0]["nextRunAt"]
        self.assertEqual(self.tick(1210), [])
        self.assertEqual(self.monitor.plans[A].state, "unscheduled")
        self.doc["plans"].pop(0)
        self.assertEqual(self.tick(1220), [])
        self.assertNotIn(A, self.monitor.plans)

    def test_no_retroactive_alert_when_new_or_cancelled_after_due(self):
        self.step(0, 18)
        self.assertNotEqual(self.monitor.plans[A].state, "unobserved")
        self.setUp()
        self.arm()
        self.step(0, 3)
        del self.doc["plans"][0]["nextRunAt"]
        self.step(3, 18)
        self.assertEqual(self.monitor.plans[A].state, "unscheduled")

    def test_no_alert_on_partial_or_truncated_history_even_when_reordered(self):
        for fault in ("partial", "truncated", "future", "bad_end"):
            with self.subTest(fault=fault):
                self.setUp()
                self.arm()
                self.step(0, 14)
                if fault == "partial":
                    self.record(1, plan=B).pop("id")
                elif fault == "truncated":
                    for n in range(20):
                        self.record(20 + n, plan=B, index=n)
                elif fault == "future":
                    self.record(1500)
                else:
                    self.record(60)["updatedAt"] = stamp(0)
                self.step(14, 19)
                self.assertEqual(self.monitor.plans[A].state, "uncertain")

    def test_silence_during_gap_even_when_back_online(self):
        self.arm()
        self.assertEqual(self.tick(900), [])
        self.assertEqual(self.monitor.plans[A].state, "uncertain")
        self.step(16, 19)
        self.record(75)
        self.step(19, 22)
        self.assertEqual(self.monitor.plans[A].state, "observed")

    def test_short_loss_across_due_does_not_become_missed_start(self):
        self.arm()
        self.assertEqual(self.tick(0, error="cannot_connect"), [])
        self.restart()
        self.step(1, 20)
        self.assertEqual(self.monitor.plans[A].state, "uncertain")

    def test_maintenance_is_fail_closed_and_silent(self):
        for maintenance in (True, None):
            with self.subTest(maintenance=maintenance):
                self.setUp()
                self.arm()
                for sec in (0, 60, 120, 180):
                    self.assertEqual(
                        self.tick(sec, maintenance=maintenance, error="cannot_connect"), []
                    )
                self.assertEqual(self.monitor.plans[A].state, "paused")
                self.assertEqual(
                    self.monitor.health, "maintenance" if maintenance else "maintenance_unknown"
                )
                self.step(4, 18)
                self.assertEqual(self.monitor.plans[A].due, at(86400))

    def test_every_slot_rearms_without_using_tomorrows_success_as_recovery(self):
        self.arm()
        self.doc["plans"][0]["nextRunAt"] = stamp(1200)
        self.step(0, 15)
        self.assertEqual(self.tick(900), ["schedule.unobserved"])
        self.step(16, 20)
        self.doc["plans"][0]["nextRunAt"] = stamp(2400)
        self.record(1201)
        self.step(21, 26)
        self.assertEqual(self.monitor.plans[A].due, at(1200))
        self.assertEqual(self.monitor.plans[A].state, "observed")
        self.step(26, 40)
        self.doc["plans"][0]["nextRunAt"] = stamp(3600)
        self.step(40, 55)
        self.assertEqual(self.tick(3300), ["schedule.unobserved"])
        self.assertEqual(self.events[0]["scheduled_at"], stamp(2400))

    def test_outage_threshold_host_hint_single_event_and_recovery_across_restart(self):
        for host, reason in (
            (True, "service_error"),
            (False, "host_unreachable"),
            (None, "source_error"),
        ):
            with self.subTest(host=host):
                self.setUp()
                self.arm()
                for sec in (0, 60):
                    self.assertEqual(self.tick(sec, error="cannot_connect", host=host), [])
                    self.assertEqual(self.monitor.health, "checking")
                self.assertEqual(
                    self.tick(120, error="cannot_connect", host=host), ["source.unavailable"]
                )
                self.assertEqual(self.events[0]["reason"], reason)
                self.assertEqual(self.monitor.health, reason)
                self.restart()
                self.assertEqual(self.tick(180, error="cannot_connect", host=True), [])
                self.assertEqual(self.tick(240), ["source.recovered"])
                self.assertEqual(self.events[0]["reason"], reason)
                self.assertEqual(self.monitor.health, "healthy")
                self.step(5, 19)

    def test_auth_uses_immediate_reauth_and_no_secrets(self):
        self.arm()
        self.assertEqual(self.tick(0, error="invalid_auth"), ["source.auth_required"])
        self.assertEqual(self.monitor.health, "auth_required")
        self.assertEqual(self.tick(60, error="control_granted"), [])
        self.restart()
        self.assertEqual(self.tick(120), ["source.recovered"])
        self.assertNotIn(A, str(self.events))
        self.assertNotIn("account", str(self.monitor.checkpoint()))

    def test_expired_snapshot_is_stale_even_if_time_also_regresses(self):
        self.monitor = Monitor("remote", failure_threshold=1)
        self.assertEqual(self.tick(0), [])
        self.assertEqual(self.tick(60, age=540), ["source.unavailable"])
        self.assertEqual(self.monitor.health, "stale")
        self.assertEqual(self.tick(120), ["source.recovered"])

    def test_stale_clock_and_error_classification(self):
        for mode, opts, reason in (
            ("remote", {"age": 301}, "stale"),
            ("remote", {"age": -61}, "clock_skew"),
            ("file", {"error": "invalid_file"}, "file_error"),
            ("remote", {"error": "invalid_response", "host": False}, "service_error"),
            ("remote", {"error": "invalid_tls", "host": False}, "service_error"),
        ):
            with self.subTest(reason=reason):
                self.monitor = Monitor(mode, failure_threshold=1)
                self.assertEqual(self.tick(0, **opts), ["source.unavailable"])
                self.assertEqual(self.monitor.health, reason)
                self.assertEqual(self.tick(1), ["source.recovered"])
                self.assertEqual(self.monitor.failures, 0)
        self.assertEqual(self.tick(2, age=3), ["source.unavailable"])
        self.assertEqual(self.monitor.health, "clock_skew")

    def test_bad_checkpoint_cannot_invent_alarms(self):
        self.arm()
        raw = self.monitor.checkpoint()
        for invalid in (
            [],
            None,
            {"incident": "some address"},
            {**raw, "plans": {A: {"due": "broken"}}},
        ):
            self.monitor = Monitor("remote")
            self.monitor.restore(invalid)
            self.step(0, 22)


if __name__ == "__main__":
    unittest.main()
