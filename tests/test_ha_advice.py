"""Private, opt-in HA advice from existing v1 observations. No external services."""

import json
import sys
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "automaa"
sys.path.insert(0, str(COMPONENT))
from advice import ALL, Advice  # noqa: E402
from automaa_status import project  # noqa: E402
from monitor import Check  # noqa: E402

START = datetime(2026, 4, 18, tzinfo=timezone.utc)
FIXTURE = json.loads((COMPONENT / "demo.json").read_bytes())
A, B = (row["id"].lower() for row in FIXTURE["plans"])


def stamp(s):
    return (START + timedelta(seconds=s)).isoformat()


class AdviceTest(unittest.TestCase):
    def setUp(self):
        self.advice = Advice("file", ALL)
        self.doc = deepcopy(FIXTURE)
        del self.doc["active"]
        self.doc.update(busy=False, history=[])
        self.a, self.b = self.doc["plans"]
        for p in (self.a, self.b):
            p.update(sanity=[], needsReview=False, nextRunAt=stamp(12000))
        self.checks = {}

    def tick(self, seconds, *, quiet=False, age=0):
        self.doc["generatedAt"] = stamp(seconds - age)
        self.events = self.advice.observe(
            project(self.doc), START + timedelta(seconds=seconds), self.checks, quiet=quiet
        )
        for token in (A, B, "private", "unnamed", "https://"):
            self.assertNotIn(token, json.dumps(self.events))
        return [event["type"] for event in self.events]

    def restart(self):
        raw = json.loads(json.dumps(self.advice.checkpoint()))
        self.advice = Advice("file", ALL)
        self.advice.restore(raw)

    def finish(self, s, plan=A, **fields):
        row = dict(
            FIXTURE["history"][1],
            planID=plan,
            startedAt=stamp(s - 10),
            updatedAt=stamp(s),
            id=f"{len(self.doc['history']):08x}-e994-438d-8838-58e26ed13e25",
            note="private",
        )
        row.update(fields)
        self.doc["history"].insert(0, row)
        return row

    def active(self, **changes):
        row = dict(FIXTURE["active"], planID=A, startedAt=stamp(5), updatedAt=stamp(6))
        row.update(changes)
        self.doc.update(active=row, busy=True)
        return row

    def reading(self, number, observed, *, peak=100, at=0, eta=800, estimated=96):
        row = dict(
            accountNumber=number,
            current=observed,
            estimatedCurrent=estimated,
            maximum=peak,
            observedAt=stamp(at),
            fullAt=stamp(eta),
        )
        self.a["sanity"].append(row)
        return row

    def view(self, key, plan=A):
        return self.advice.get(key, plan)

    def test_silent_initial_snapshot_and_no_success_noise(self):
        self.finish(0, outcome="failed")
        self.assertEqual(self.tick(0), [])
        self.assertEqual(self.view("attention").state, "failed")
        self.restart()
        self.assertEqual(self.tick(60), [])
        self.finish(100)
        self.assertEqual(self.tick(120), [])
        self.assertEqual(self.view("attention").state, "clear")

    def test_confirmed_steps_require_positive_clearance_and_deduplicate_across_runs(self):
        self.tick(0)
        self.finish(15, outcome="partial", unconfirmedSteps=1)
        self.assertEqual(self.tick(60), ["attention.required"])
        self.assertEqual(
            self.events[0],
            dict(source="file", type="attention.required", plan=1, reasons=["unconfirmed"]),
        )
        self.finish(100, outcome="partial", unconfirmedSteps=1)
        self.assertEqual(self.tick(120), [])
        self.restart()
        self.doc["history"].clear()
        self.assertEqual(self.tick(180), [])
        self.assertEqual(self.view("attention").state, "unconfirmed")
        self.finish(205)
        self.assertEqual(self.tick(240), [])
        self.assertEqual(self.view("attention").state, "clear")

    def test_quiet_digest_drops_resolved_merges_survivors_and_survives_restart(self):
        self.tick(0)
        self.finish(25, outcome="partial")
        self.b["needsReview"] = True
        self.assertEqual(self.tick(60, quiet=True), [])
        self.assertTrue(self.view("attention").attributes["queued"])
        self.finish(80)
        self.assertEqual(self.tick(120, quiet=True), [])
        self.restart()
        self.assertEqual(self.tick(180, quiet=None), [])
        self.assertEqual(self.view("attention", B).attributes["quiet"], "undetermined")
        self.assertEqual(self.tick(240), ["attention.digest"])
        self.assertEqual(
            self.events[0],
            dict(
                source="file",
                type="attention.digest",
                total=1,
                items=[{"plan": 2, "reasons": ["review"]}],
            ),
        )
        self.assertEqual(self.tick(300), [])
        self.assertEqual(self.tick(360, quiet=True), [])
        self.assertEqual(self.tick(420), [])

    def test_resolved_class_issue_does_not_resend_unrelated_previous_alert(self):
        self.tick(0)
        self.a["needsReview"] = True
        self.assertEqual(self.tick(60), ["attention.required"])
        self.finish(90, outcome="partial", unconfirmedSteps=1)
        self.assertEqual(self.tick(120, quiet=True), [])
        self.restart()
        self.finish(130)
        self.assertEqual(self.tick(180), [])
        self.assertEqual(self.view("attention").state, "review")
        self.assertFalse(self.view("attention").attributes["queued"])

    def test_quiet_stale_to_failure_replaces_reason_instead_of_disappearing(self):
        self.tick(0)
        active = self.active(stale=True)
        self.tick(60, quiet=True)
        self.tick(120, quiet=True)
        self.assertTrue(self.view("attention").attributes["queued"])
        self.doc.pop("active")
        self.doc["busy"] = False
        self.finish(141, id=active["id"], outcome="failed", failedSteps=1)
        self.assertEqual(self.tick(180), ["attention.digest"])
        self.assertEqual(self.events[0]["items"], [dict(plan=1, reasons=["failed"])])

    def test_two_stale_samples_across_a_long_gap_need_another_read(self):
        self.tick(0)
        self.active(stale=True)
        self.assertEqual(self.tick(60), [])
        self.assertEqual(self.tick(800), [])
        self.assertEqual(self.tick(860), ["attention.required"])
        for s in range(920, 1660, 60):
            self.assertEqual(self.tick(s), [])
            self.assertEqual(self.view("attention").state, "stale")

    def test_invalid_run_timestamps_do_not_create_failure_alerts(self):
        self.tick(0)
        row = self.finish(600, outcome="failed", failedSteps=2)
        self.assertEqual(self.tick(60), [])
        self.assertEqual(self.view("attention").state, "undetermined")
        row["startedAt"] = stamp(100)
        row["updatedAt"] = stamp(110)
        self.assertEqual(self.tick(120), ["attention.required"])

    def test_multiple_plans_count_is_complete_even_when_digest_is_capped(self):
        plans = self.doc["plans"]
        for n in range(3, 16):
            plans.append(dict(self.a, id=f"{n:08x}-2c8a-48ee-8a59-f54bdcf05be7", number=n))
        self.tick(0)
        for plan in plans:
            plan["needsReview"] = True
        self.assertEqual(self.tick(60, quiet=True), [])
        self.restart()
        self.assertEqual(self.tick(120), ["attention.digest"])
        self.assertEqual(self.events[0]["total"], 15)
        self.assertEqual([x["plan"] for x in self.events[0]["items"]], list(range(1, 9)))
        self.assertEqual(self.tick(180), [])

    def test_all_clear_before_end_no_digest(self):
        self.tick(0)
        self.finish(25, outcome="failed", failedSteps=1)
        self.assertEqual(self.tick(60, quiet=True), [])
        self.finish(90)
        self.assertEqual(self.tick(120), [])
        self.assertEqual(self.view("attention").state, "clear")

    def test_quiet_merges_by_stable_plan_and_resolves_at_current_numbers(self):
        self.tick(0)
        self.finish(15, unconfirmedSteps=1, outcome="partial")
        self.b["needsReview"] = True
        self.assertEqual(self.tick(60, quiet=True), [])
        self.a["number"], self.b["number"] = 2, 1
        self.doc["plans"].reverse()
        self.assertEqual(self.tick(120), ["attention.digest"])
        self.assertEqual(
            self.events[0]["items"],
            [dict(plan=1, reasons=["review"]), dict(plan=2, reasons=["unconfirmed"])],
        )
        self.assertNotIn("account", json.dumps(self.advice.checkpoint()))

    def test_stale_needs_two_distinct_observations_then_one_event_for_that_run(self):
        self.tick(0)
        active = self.active(stale=True)
        self.assertEqual(self.tick(60), [])
        self.assertEqual(self.tick(90, age=30), [])
        self.assertEqual(self.tick(120), ["attention.required"])
        self.assertEqual(self.view("attention").state, "stale")
        self.assertEqual(self.tick(180), [])
        self.restart()
        self.doc.pop("active")
        self.doc["busy"] = False
        self.finish(220, id=active["id"], outcome="failed", failedSteps=1)
        self.assertEqual(self.tick(240), [])
        self.assertEqual(self.view("attention").state, "failed")
        self.finish(260, outcome="failed", failedSteps=1)
        self.assertEqual(self.tick(300), ["attention.required"])

    def test_unknown_duplicate_ids_at_same_time_do_not_drop_prior_warning(self):
        self.tick(0)
        self.finish(45)
        self.finish(45, unconfirmedSteps=1, outcome="partial")
        self.assertEqual(self.tick(60), ["attention.required"])
        self.doc["history"].reverse()
        self.assertEqual(self.tick(120), [])
        self.assertEqual(self.view("attention").state, "unconfirmed")
        self.finish(45)
        self.assertEqual(self.tick(180), [])
        self.assertEqual(self.view("attention").state, "clear")
        self.restart()
        self.doc["history"].reverse()
        self.assertEqual(self.tick(240), [])
        self.assertEqual(self.view("attention").state, "clear")

    def test_removed_plan_has_no_queued_orphan_and_maintenance_disarms(self):
        self.tick(0)
        self.b["needsReview"] = True
        self.assertEqual(self.tick(60, quiet=True), [])
        self.doc["plans"].pop()
        self.assertEqual(self.tick(120), [])
        self.assertNotIn(B, str(self.advice.checkpoint()))
        self.a["needsReview"] = True
        self.assertEqual(self.tick(180, quiet=True), [])
        self.advice.pause(maintenance=True)
        self.assertEqual(self.tick(240), [])

    def test_loss_does_not_publish_or_erase_pending_class_summary(self):
        self.tick(0)
        self.a["needsReview"] = True
        self.assertEqual(self.tick(60, quiet=True), [])
        self.advice.pause(maintenance=False)
        self.restart()
        self.assertEqual(self.tick(180), ["attention.digest"])

    def test_energy_uses_recent_actual_peak_not_eta_account(self):
        self.tick(0)
        self.reading(2, 100, peak=135, eta=300, estimated=135)
        self.reading(1, 122, peak=135, at=40, eta=800, estimated=125)
        self.assertEqual(self.tick(60), ["sanity.high"])
        energy = self.view("sanity_notice")
        self.assertEqual(energy.state, "high")
        self.assertEqual(energy.attributes["account_number"], 1)
        self.assertEqual(energy.attributes["observed"], 122)
        self.assertEqual(energy.attributes["recent"], 2)
        self.assertEqual(
            self.events[0], dict(type="sanity.high", source="file", plan=1, recent=2, accounts=2)
        )
        self.restart()
        self.assertEqual(self.tick(120), [])

    def test_energy_boundaries_expired_missing_future_and_no_known_schedule(self):
        self.tick(0)
        row = self.reading(1, 90, at=-3550)
        self.assertEqual(self.tick(60), [])
        self.assertEqual(self.view("sanity_notice").state, "undetermined")
        row["observedAt"] = stamp(122)
        self.assertEqual(self.tick(120), [])
        self.assertEqual(self.view("sanity_notice").state, "undetermined")
        row["observedAt"] = stamp(0)
        self.a["nextRunAt"] = stamp(7200 + 180 - 1)
        self.assertEqual(self.tick(180), [])
        self.assertEqual(self.view("sanity_notice").state, "scheduled")
        self.a["nextRunAt"] = stamp(7200 + 240)
        self.assertEqual(self.tick(240), ["sanity.high"])
        self.a["sanity"] = []
        self.assertEqual(self.tick(300), [])
        self.a["sanity"] = [row]
        self.assertEqual(self.tick(360), [])
        del self.a["nextRunAt"]
        self.assertEqual(self.tick(420), [])
        self.assertEqual(self.view("sanity_notice").state, "no_schedule")

    def test_partial_coverage_and_active_plan(self):
        self.tick(0)
        row = self.reading(1, 89, estimated=99)
        self.assertEqual(self.tick(60), [])
        self.assertEqual(self.view("sanity_notice").state, "partial")
        row["current"] = 95
        self.active()
        self.assertEqual(self.tick(120), [])
        self.assertEqual(self.view("sanity_notice").state, "active")

    def test_busy_without_a_matching_plan_does_not_trigger_a_high_sanity_alert(self):
        self.tick(0)
        self.reading(1, 96)
        self.doc["busy"] = True
        self.assertEqual(self.tick(20), [])
        peak = self.view("sanity_notice")
        self.assertEqual(peak.state, "busy_unknown")
        self.assertEqual(peak.attributes["observed"], 96)
        self.active(planID="00000000-0000-4200-8000-000000000099")
        self.assertEqual(self.tick(40), [])
        self.assertEqual(self.view("sanity_notice").state, "busy_unknown")
        self.doc.update(active=None, busy=False)
        self.assertEqual(self.tick(60), ["sanity.high"])
        self.doc.update(busy=True)
        self.assertEqual(self.tick(70), [])
        self.restart()
        self.doc.update(busy=False)
        self.assertEqual(self.tick(80), [])

    def test_no_energy_event_when_suppressed_peak_drops_before_end(self):
        self.tick(0)
        row = self.reading(1, 95)
        self.assertEqual(self.tick(60, quiet=True), [])
        self.a["needsReview"] = True
        self.assertEqual(self.tick(120, quiet=True), [])
        row["current"] = 20
        self.assertEqual(self.tick(180), ["attention.digest"])
        self.assertEqual(self.events[0]["items"], [dict(plan=1, reasons=["review"])])

    def test_quiet_peak_and_review_are_one_redacted_digest(self):
        self.tick(0)
        self.a["needsReview"] = True
        self.reading(1, 95)
        self.assertEqual(self.tick(60, quiet=True), [])
        self.restart()
        self.assertEqual(self.tick(120), ["attention.digest"])
        self.assertEqual(self.events[0]["items"], [dict(plan=1, reasons=["review", "sanity_high"])])

    def test_login_does_not_show_idle_when_a_schedule_passed_since_export(self):
        self.a["nextRunAt"] = stamp(10)
        self.tick(70, age=65)
        self.assertEqual(self.view("login_hint", None).state, "pending")
        self.assertIsNone(self.view("login_hint", None).attributes["active_plan"])
        self.a["nextRunAt"] = stamp(7200)
        self.tick(75)
        self.assertEqual(self.view("login_hint", None).state, "idle")

    def test_login_imminent_waiting_busy_and_valid_position_only(self):
        self.a["nextRunAt"] = stamp(601)
        self.tick(0)
        self.assertEqual(self.view("login_hint", None).state, "idle")
        self.tick(1)
        hint = self.view("login_hint", None)
        self.assertEqual(hint.state, "soon")
        self.assertEqual(hint.attributes["next_plan"], 1)
        self.checks[A] = Check("grace", START)
        self.a["nextRunAt"] = stamp(12000)
        self.tick(10)
        self.assertEqual(self.view("login_hint", None).state, "pending")
        self.doc["busy"] = True
        self.tick(60)
        self.assertEqual(self.view("login_hint", None).state, "busy")
        row = self.active()
        self.tick(120)
        hint = self.view("login_hint", None)
        self.assertEqual(hint.state, "running")
        self.assertEqual(hint.attributes["active_plan"], 1)
        self.assertEqual(hint.attributes["active_account"], 2)
        row["accountCount"] = 7
        self.tick(180)
        self.assertIsNone(self.view("login_hint", None).attributes["active_account"])

    def test_each_subscription_is_independent_and_bad_cache_fails_closed(self):
        for option in ALL:
            with self.subTest(option=option):
                self.advice = Advice("remote", [option])
                self.advice.restore({"plans": {A: {"queued": "unsafe"}}})
                self.tick(0)
                self.assertIsNotNone(self.view(option, None if option == "login_hint" else A))
                for missing in set(ALL) - {option}:
                    self.assertIsNone(self.view(missing, None if missing == "login_hint" else A))


if __name__ == "__main__":
    unittest.main()
