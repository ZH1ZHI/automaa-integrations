"""Exercise the same public v1 snapshots through HA and Watch, with real checkpoints."""

import hashlib
import json
import sys
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "automaa"
sys.path[:0] = [str(COMPONENT), str(ROOT), str(ROOT / "tests")]
from automaa_status import project  # noqa: E402
from monitor import Monitor as HAMonitor  # noqa: E402
from upstream_compat import CASES, replay, verify  # noqa: E402

from automaa_watch.events import Policy  # noqa: E402
from automaa_watch.outbox import StoreError, checkpoint, encode  # noqa: E402

SAMPLE = json.loads((COMPONENT / "demo.json").read_bytes())
START = datetime(2026, 12, 26, 23, 58, tzinfo=timezone.utc)
A, B = (p["id"].lower() for p in SAMPLE["plans"])


def at(seconds):
    return START + timedelta(seconds=seconds)


def stamp(seconds):
    return at(seconds).isoformat()


class UpstreamV1(unittest.TestCase):
    def test_live_probe_rejects_silent_success_and_incomplete_output(self):
        for samples in ({}, {"manual": []}, dict.fromkeys(CASES, [])):
            with self.subTest(samples=samples), self.assertRaisesRegex(ValueError, "incomplete"):
                verify(samples)

    def test_probe_detects_duplicate_frames_and_private_data(self):
        before, idle, after = self.fixture()
        frames = [before] + [idle] * 16 + [after]
        samples = dict.fromkeys(sorted(CASES), frames)
        with self.assertRaisesRegex(ValueError, "poll times"):
            verify(samples)
        frames[2] = dict(idle, extra="probe-private-account")
        with self.assertRaisesRegex(ValueError, "private"):
            verify(samples)

    def fixture(self):
        return json.loads((ROOT / "tests/fixtures/automaa-v1-beta8.json").read_bytes())

    def test_beta8_runner_and_read_only_envelope_match_without_trigger_or_step_counts(self):
        # Real RemoteStatus output from synthetic data. Only the intervening
        # idle poll times are interpolated to keep the monitor continuously online.
        before, idle, after = self.fixture()
        timeline = [
            before,
            *(dict(idle, generatedAt=f"2026-05-29T00:{minute:02}:00Z") for minute in range(15)),
            idle,
            after,
        ]
        for mode in ("file", "remote"):
            with self.subTest(mode=mode):
                events, pending = replay(timeline, mode)
                expected = ["schedule.unobserved", "schedule.observed"]
                self.assertEqual([e["type"] for e in events], expected)
                self.assertEqual([e["type"] for e in pending], expected)
                self.assertEqual(events[-1]["observed_at"], "2026-05-29T00:16:00+00:00")
                self.assertEqual(pending[-1]["time"], "2026-05-29T00:16:10+00:00")
                self.assertEqual(
                    pending[-1]["data"],
                    {
                        "plan": 1,
                        "scheduled_at": "2026-05-29T00:00:00+00:00",
                        "started_at": "2026-05-29T00:16:00+00:00",
                    },
                )


class ScheduleAlignment(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "queue"
        self.data = deepcopy(SAMPLE)
        self.data.pop("active")
        self.data.update(busy=False, history=[])
        for plan in self.data["plans"]:
            plan["needsReview"] = False
            plan.pop("nextRunAt", None)
        self.plan = self.data["plans"][0]
        self.plan["nextRunAt"] = stamp(60)
        self.policy = Policy(schedule_grace=120)
        self.ha = HAMonitor("remote", grace_minutes=2)
        self.messages = []
        self.tick(0)
        self.plan["nextRunAt"] = stamp(360)

    def run_at(self, start, *, key=A, index=1, update=None, active=False):
        row = dict(SAMPLE["active"] if active else SAMPLE["history"][1])
        row.update(
            id=f"{index:08x}-f06d-4832-8220-4c4fa10ba411",
            planID=key,
            startedAt=stamp(start),
            updatedAt=stamp(start + 1 if update is None else update),
        )
        if active:
            self.data.update(active=row, busy=True)
        else:
            self.data["history"].append(row)
        return row

    def tick(self, seconds, expected=(), *, lead=0, missing=False):
        """Compare the public alert type, plan and scheduled instant after a restart."""
        self.data["generatedAt"] = stamp(seconds + lead)
        snapshot = None if missing else project(self.data)
        current = at(seconds)
        ha_events = self.ha.observe(snapshot, current)
        expected = [("schedule." + kind, number, stamp(due)) for kind, number, due in expected]
        actual = [
            (e["type"], e["plan"], e["scheduled_at"])
            for e in ha_events
            if e["type"].startswith("schedule.")
        ]
        self.assertEqual(actual, expected, ("HA", seconds))
        saved = json.loads(json.dumps(self.ha.checkpoint()))
        self.ha = HAMonitor("remote", grace_minutes=2)
        self.ha.restore(saved)
        # Keep the entire Watch outbox between polls, including unacknowledged events.
        with checkpoint(self.root, "synthetic-source", "synthetic-queue") as queue:
            self.assertEqual(queue.pending, self.messages)
            queue.capture(snapshot, current, self.policy)
            fresh = queue.pending[len(self.messages) :]
            self.messages = deepcopy(queue.pending)
        events = [
            (e["type"], e["data"]["plan"], e["data"]["scheduled_at"])
            for e in fresh
            if e["type"].startswith("schedule.")
        ]
        self.assertEqual(events, expected, ("Watch", seconds))

    def test_conflicting_run_id_cannot_resolve_an_alert_on_either_platform(self):
        self.tick(180, [("unobserved", 1, 60)])
        # A partially replaced snapshot places the same run on two different plans.
        self.run_at(185, key=B)
        self.run_at(190, active=True)
        self.tick(200)
        self.data["history"].clear()
        self.tick(220, [("observed", 1, 60)])
        self.assertEqual(self.ha.plans[A].observed_at, at(190))

    def test_inconsistent_start_times_are_neither_a_start_nor_proof_of_a_miss(self):
        self.run_at(30)
        self.run_at(75)
        self.tick(180)
        self.assertEqual(self.ha.plans[A].state, "uncertain")
        self.data["history"].clear()
        self.tick(220)

    def test_earliest_consistent_start_matches_without_inventing_a_trigger(self):
        self.tick(180, [("unobserved", 1, 60)])
        self.policy = Policy(schedule_grace=120, include_started_at=True)
        self.run_at(205, index=1)
        self.run_at(193, index=2).update(trigger="untrusted", note="private note")
        self.run_at(190, index=3, key=B)
        self.run_at(230, index=4, active=True)
        self.tick(240, [("observed", 1, 60)])
        self.assertEqual(self.ha.plans[A].observed_at, at(193))
        self.assertEqual(
            self.messages[-1]["data"],
            {"plan": 1, "scheduled_at": stamp(60), "started_at": stamp(193)},
        )
        self.policy = Policy(schedule_grace=120)
        self.tick(250)
        with checkpoint(self.root, "synthetic-source", "synthetic-queue") as queue:
            self.assertEqual(queue.flush(at(250), lambda _: 503), 503)
        self.tick(270)
        with checkpoint(self.root, "synthetic-source", "synthetic-queue") as queue:
            sent = []
            queue.flush(at(280), lambda event: sent.append(event) or 204)
        self.assertEqual(sent, self.messages)

    def test_consecutive_misses_rearm_and_only_latest_recovers(self):
        self.tick(180, [("unobserved", 1, 60)])
        self.tick(300)
        self.plan["nextRunAt"] = stamp(660)
        self.tick(360)
        self.tick(480, [("unobserved", 1, 360)])
        self.run_at(485)
        self.tick(500, [("observed", 1, 360)])
        self.tick(600)

    def test_each_new_occurrence_bounds_late_recovery(self):
        self.tick(180, [("unobserved", 1, 60)])
        self.plan["nextRunAt"] = stamp(660)
        self.run_at(360)
        self.tick(362)
        self.tick(480)

    def test_genuine_late_start_survives_short_read_failure_and_renumbering(self):
        self.tick(180, [("unobserved", 1, 60)])
        self.tick(220, missing=True)
        self.tick(240)
        self.plan["number"], self.data["plans"][1]["number"] = 2, 1
        self.run_at(255, active=True)
        self.tick(260, [("observed", 2, 60)])
        self.tick(280)

    def test_rescheduled_next_slot_cannot_be_rearmed_at_old_time(self):
        self.tick(180, [("unobserved", 1, 60)])
        self.plan["nextRunAt"] = stamp(600)
        self.tick(270)
        self.tick(480)
        self.plan["nextRunAt"] = stamp(900)
        self.tick(600)
        self.tick(720, [("unobserved", 1, 600)])

    def test_busy_across_slots_does_not_report_the_previous_slot(self):
        self.data["busy"] = True
        self.tick(180)
        self.plan["nextRunAt"] = stamp(660)
        self.tick(361)
        self.data["busy"] = False
        self.tick(370)
        self.tick(480, [("unobserved", 1, 360)])

    def test_truncated_history_includes_exact_boundary(self):
        for i in range(20):
            self.run_at(60 + i, key=B, index=i + 1)
        self.data["history"].reverse()
        self.tick(180)
        self.data["history"].clear()
        self.tick(230)

    def test_bad_times_do_not_clear_an_alert(self):
        self.tick(180, [("unobserved", 1, 60)])
        row = self.run_at(183, update=180)
        self.tick(200)
        row["updatedAt"] = stamp(218)
        self.tick(210)
        self.tick(225, [("observed", 1, 60)])

    def test_invalid_window_does_not_assert_a_missed_start(self):
        self.run_at(185, key=B)
        self.tick(180)
        self.tick(200)

    def test_source_clock_cannot_shorten_grace(self):
        self.tick(170, lead=10)
        self.tick(180, [("unobserved", 1, 60)], lead=10)

    def test_clock_crosses_due_before_local_time_across_restarts(self):
        self.tick(55, lead=10)
        self.assertEqual(self.ha.plans[A].due, at(60))
        self.assertEqual(self.ha.plans[A].following, at(360))
        self.tick(115, lead=10)
        self.tick(175, lead=10)
        self.tick(235, [("unobserved", 1, 60)], lead=10)
        self.tick(295, lead=10)
        self.plan["nextRunAt"] = stamp(660)
        self.tick(355, lead=10)
        self.tick(415, lead=10)
        self.tick(480, [("unobserved", 1, 360)], lead=10)

    def test_clock_crossing_after_a_completed_slot(self):
        self.run_at(60)
        self.tick(80)
        self.tick(255)
        self.plan["nextRunAt"] = stamp(660)
        self.tick(355, lead=10)
        self.tick(480, [("unobserved", 1, 360)])

    def test_source_before_due_can_revise_or_cancel_schedule(self):
        self.tick(30, lead=10)
        self.assertEqual(self.ha.plans[A].due, at(360))
        self.plan.pop("nextRunAt")
        self.tick(120, lead=10)
        self.tick(360, lead=10)
        self.tick(480, lead=10)
        self.assertEqual(self.ha.plans[A].state, "unscheduled")

    def test_clock_crossing_does_not_drop_a_start_visible_to_the_source(self):
        self.run_at(62)
        self.tick(55, lead=10)
        self.tick(115, lead=10)
        self.assertEqual(self.ha.plans[A].observed_at, at(62))
        self.tick(210, lead=10)

    def test_no_false_recovery_on_future_start(self):
        self.tick(180, [("unobserved", 1, 60)])
        self.run_at(230)
        self.tick(210, lead=25)
        self.tick(240, [("observed", 1, 60)])

    def test_optional_slot_keeps_v1_plan_fields_and_existing_pending(self):
        self.tick(180, [("unobserved", 1, 60)])
        state = json.loads((self.root / "state.json").read_bytes())
        self.assertEqual(state["version"], 1)
        self.assertEqual(state["following"], {A: at(360).timestamp()})
        self.assertEqual(
            set(state["state"]["plans"][A]),
            {
                "due",
                "overdue",
                "last_result",
                "review",
                "near_full",
                "unconfirmed",
            },
        )
        self.assertEqual(state["pending"], self.messages)
        self.plan.pop("nextRunAt")
        self.tick(240)
        self.assertNotIn("following", json.loads((self.root / "state.json").read_bytes()))
        self.plan["nextRunAt"] = stamp(660)
        self.run_at(365)
        self.tick(380)

    def test_obsolete_next_time_is_cleared_when_monitoring_stops(self):
        self.tick(180, [("unobserved", 1, 60)])
        self.data["generatedAt"] = stamp(230)
        with checkpoint(self.root, "synthetic-source", "synthetic-queue") as queue:
            queue.capture(project(self.data), at(230), Policy())
        self.assertNotIn("following", json.loads((self.root / "state.json").read_bytes()))
        self.plan["nextRunAt"] = stamp(720)
        self.data["generatedAt"] = stamp(490)
        with checkpoint(self.root, "synthetic-source", "synthetic-queue") as queue:
            queue.capture(project(self.data), at(490), self.policy)
            self.assertEqual(queue.pending, self.messages)
            self.assertEqual(queue.state.plans[A].due, at(720).timestamp())

    def test_inconsistent_extension_rejected_without_changing_original(self):
        self.tick(180, [("unobserved", 1, 60)])
        path = self.root / "state.json"
        raw = json.loads(path.read_bytes())
        raw.pop("checksum")
        for value in (
            {A: at(60).timestamp()},
            {A: False},
            {A: "soon"},
            {B: at(350).timestamp()},
            {A: 10**16},
            [],
        ):
            with self.subTest(value=value):
                data = dict(raw, following=value)
                data["checksum"] = hashlib.sha256(encode(data)).hexdigest()
                before = encode(data)
                path.write_bytes(before)
                with (
                    self.assertRaises(StoreError),
                    checkpoint(self.root, "synthetic-source", "synthetic-queue"),
                ):
                    self.fail("invalid slot accepted")
                self.assertEqual(path.read_bytes(), before)

    def test_legacy_slot_without_extension_can_still_be_resolved(self):
        self.tick(180, [("unobserved", 1, 60)])
        path = self.root / "state.json"
        raw = json.loads(path.read_bytes())
        raw.pop("following")
        raw.pop("checksum")
        raw["checksum"] = hashlib.sha256(encode(raw)).hexdigest()
        path.write_bytes(encode(raw))
        self.run_at(191)
        self.tick(195, [("observed", 1, 60)])

    def test_new_slot_preserves_outbox_order_and_existing_retry_time(self):
        self.tick(180, [("unobserved", 1, 60)])
        with checkpoint(self.root, "synthetic-source", "synthetic-queue") as queue:
            self.assertEqual(queue.flush(at(180), lambda _: 503), 503)
        self.plan["nextRunAt"] = stamp(660)
        self.tick(400)
        self.tick(480, [("unobserved", 1, 360)])
        attempted = []

        def send(event):
            attempted.append(event)
            return 204

        with checkpoint(self.root, "synthetic-source", "synthetic-queue") as queue:
            self.assertEqual(queue.retry_at, at(210).timestamp())
            self.assertIsNone(queue.flush(at(480), send))
            self.assertEqual(attempted, self.messages)
            self.assertNotEqual(attempted[0]["id"], attempted[1]["id"])
            self.assertEqual(queue.retry_at, 0)
