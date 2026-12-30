"""Read-only observations should never turn network, CLI or process state into game success."""

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components/automaa"))
sys.path.insert(0, str(ROOT))
from automaa_status import InvalidStatus  # noqa: E402
from automaa_status.ecosystem import Observation, TaskObserver, from_mxu, read_observation  # noqa: E402

NOW = datetime(2026, 12, 26, 3, 1, 1, tzinfo=timezone.utc)


def mxu_example(running=True):
    return {
        "connected": True,
        "resource_loaded": True,
        "tasker_inited": True,
        "is_running": running,
        "task_run_state": {
            "statuses": {
                "private-one": "succeeded",
                "private-two": "running" if running else "failed",
            },
            "mappings": {"123": "private-one", "456": "private-two"},
            "pending_task_ids": [123, 456],
            "current_task_index": 1,
            "overall_status": "Running" if running else "Failed",
        },
    }


class Projection(unittest.TestCase):
    def test_unmapped_mxu_task_is_never_reported_as_zero_failures(self):
        item = mxu_example()
        item["task_run_state"]["mappings"] = {"123": "private-one"}
        item["task_run_state"]["statuses"] = {"private-one": "succeeded"}
        value = from_mxu({"instances": {"one": item}}, NOW)
        self.assertEqual(value.total, 2)
        self.assertIsNone(value.position)
        self.assertIsNone(value.completed)
        self.assertIsNone(value.failed)
        self.assertEqual(Observation.decode(value.encode(), "mxu"), value)
        item["task_run_state"]["pending_task_ids"] = [123, 123]
        with self.assertRaises(InvalidStatus):
            from_mxu({"instances": {"one": item}}, NOW)

    def test_inconsistent_success_never_clears_an_error(self):
        item = mxu_example()
        item["is_running"] = False
        item["task_run_state"]["overall_status"] = "Succeeded"
        self.assertIsNone(from_mxu({"instances": {"one": item}}, NOW).outcome)
        with self.assertRaises(InvalidStatus):
            Observation("mxu", NOW, "no_instance", "failed", 0, 0, 0, 0, 0, 0)
        with self.assertRaises(InvalidStatus):
            Observation("maa-core", NOW, "idle", "completed", completed=0, failed=0)

    def test_mxu_counts_only_whitelisted_state_fields(self):
        doc = {
            "instances": {"private-id": mxu_example()},
            "cached_adb_devices": [{"address": "private-address"}],
        }
        value = from_mxu(doc, NOW)
        self.assertEqual(
            (value.kind, value.state, value.instances, value.running, value.connected),
            ("mxu", "running", 1, 1, 1),
        )
        self.assertEqual((value.completed, value.total, value.failed, value.position), (1, 2, 0, 2))
        self.assertIsNone(value.outcome)
        self.assertNotIn(b"private", value.encode())
        self.assertEqual(Observation.decode(value.encode(), "mxu"), value)

    def test_mxu_multiple_tabs_preserve_partial_failure_and_running_state(self):
        failed = mxu_example(False)
        failed["connected"] = False
        obs = from_mxu({"instances": {"A": mxu_example(), "B": failed}}, NOW)
        self.assertEqual((obs.instances, obs.running, obs.connected), (2, 1, 1))
        self.assertEqual((obs.state, obs.completed, obs.total, obs.failed), ("running", 2, 4, 1))
        self.assertEqual(obs.outcome, "failed")
        self.assertIsNone(obs.position)
        self.assertEqual(from_mxu({"instances": {}}, NOW).state, "no_instance")

    def test_invalid_mxu_data_is_never_an_idle_snapshot(self):
        item = mxu_example()
        for value in (
            {},
            {"instances": []},
            {"instances": {"a": {}}},
            {"instances": {"a": dict(item, is_running="false")}},
            {"instances": {"a": dict(item, task_run_state={"statuses": {"a": "unexpected"}})}},
        ):
            with self.subTest(value=value), self.assertRaises(InvalidStatus):
                from_mxu(value, NOW)

    def test_file_checks_kind_freshness_limits_and_no_symlinks(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        path = home / "mxu.json"
        value = from_mxu({"instances": {"a": mxu_example()}}, NOW)
        path.write_bytes(value.encode())
        self.assertEqual(read_observation(path, "mxu"), value)
        for when, reason in ((300, None), (301, "stale"), (-61, "future")):
            self.assertEqual(value.problem(NOW + timedelta(seconds=when), 300), reason)
        self.assertEqual(value.problem(NOW, 300, NOW + timedelta(seconds=1)), "rollback")
        with self.assertRaises(InvalidStatus):
            read_observation(path, "maa-cli")
        link = home / "link"
        link.symlink_to(path)
        with self.assertRaises(InvalidStatus):
            read_observation(link, "mxu")
        obj = json.loads(value.encode())
        for change in (
            {"completed": True},
            {"running": 2},
            {"kind": "other"},
            {"raw": "body"},
            {"generated": "2026-12-26"},
            {"state": "fake"},
            {"outcome": "success"},
            {"total": 0},
        ):
            with self.assertRaises(InvalidStatus):
                Observation.decode(json.dumps({**obj, **change}).encode(), "mxu")
        path.write_bytes(b" " * 65537)
        with self.assertRaises(InvalidStatus):
            read_observation(path, "mxu")


class Tasks(unittest.TestCase):
    def test_upstream_cli_check_rejects_unknown_tasks_and_incomplete_mappings(self):
        from maa_cli_compat import verify

        sample = (
            "pub enum TaskType { Fight, StrongholdProtocol, }\n"
            "impl_enum_utils!(TaskType, 2, Self::Fight);\n"
            'Self::Fight => "Fight",\nSelf::StrongholdProtocol => "StrongholdProtocol",'
        )
        self.assertEqual(verify(sample), 2)
        with self.assertRaisesRegex(ValueError, "FutureTask"):
            verify(sample.replace("StrongholdProtocol", "FutureTask"))
        for broken in (
            "",
            sample.split("Self::StrongholdProtocol =>")[0],
            sample.replace("2,", "3,"),
            sample.replace("Self::StrongholdProtocol", "Self::Fight"),
        ):
            with self.subTest(source=broken), self.assertRaises(ValueError):
                verify(broken)

    def test_cli_079_error_cannot_be_hidden_by_an_earlier_success(self):
        observer = TaskObserver("maa-cli")
        for text in (
            "Fight Start",
            "Fight Completed",
            "StrongholdProtocol Start",
            "StrongholdProtocol Error",
        ):
            observer.log(text, NOW)
        result = observer.log("AllTasksCompleted", NOW)
        self.assertEqual((result.state, result.outcome), ("idle", "failed"))
        self.assertEqual((result.completed, result.failed), (1, 1))
        self.assertNotIn(b"StrongholdProtocol", result.encode())
        fresh = observer.log("StrongholdProtocol Start", NOW)
        self.assertEqual((fresh.state, fresh.completed, fresh.failed), ("running", 0, 0))

    def test_cli_079_task_chains_match_maacore_callbacks(self):
        # Public TaskType names through maa-cli 0.7.9. No task name enters an observation.
        names = (
            "StartUp CloseDown Fight Recruit Infrast Mall Award Roguelike Copilot SSSCopilot "
            "ParadoxCopilot Depot OperBox Reclamation Custom SingleStep VideoRecognition "
            "SwitchTheme OperProgress StrongholdProtocol"
        ).split()
        stamp = NOW.astimezone().strftime("%Y-%m-%d %H:%M:%S")
        for name in names:
            for level, action, msg in (
                ("INFO ", "Completed", 10002),
                ("ERROR", "Error", 10000),
                ("WARN ", "Stopped", 10004),
            ):
                for prefixed in (False, True):
                    cli = TaskObserver("maa-cli")
                    core = TaskObserver("maa-core")
                    with self.subTest(name=name, action=action, prefixed=prefixed):
                        for label, line, code in (
                            ("INFO ", f"{name} Start", 10001),
                            (level, f"{name} {action}", msg),
                            ("INFO ", "AllTasksCompleted", 3),
                        ):
                            raw = f"[{stamp} {label}] {line}\r\n" if prefixed else line
                            value = cli.log(raw, NOW)
                            self.assertIsNotNone(value)
                            observed = json.loads(value.encode())
                            expected = json.loads(core.callback(code, NOW).encode())
                            self.assertEqual(observed, dict(expected, kind="maa-cli"))

    def test_cli_similar_and_unrelated_names_remain_ignored(self):
        cli = TaskObserver("maa-cli")
        for line in (
            "StrongholdProtocolX Start",
            "Private-StrongholdProtocol Error",
            "StrongholdProtocol Completed extra",
            "strongholdprotocol Stopped",
            "Network Error",
            "StrongholdProtocol Unstarted",
        ):
            self.assertIsNone(cli.log(line, NOW))

    def test_regressing_log_cannot_poison_next_observation(self):
        stream = TaskObserver("maa-cli")
        self.assertEqual(stream.log("Fight Start", NOW).state, "running")
        for seconds in (-180, 3600):
            stamp = (NOW + timedelta(seconds=seconds)).astimezone().strftime("%Y-%m-%d %H:%M:%S")
            self.assertIsNone(stream.log(f"[{stamp} ERROR] Fight Error", NOW))
        stream.log("Fight Completed", NOW)
        self.assertEqual(stream.log("AllTasksCompleted", NOW).outcome, "completed")

    def test_termination_and_dry_run_are_not_success(self):
        obs = TaskObserver("maa-cli")
        for line in (
            "Network Error",
            "Summary",
            "[Synthetic] Unstarted",
            "AllTasksCompleted\nFight Start",
        ):
            self.assertIsNone(obs.log(line, NOW))
        for line in ("Fight Start", "Fight Completed", "Infrast Start"):
            obs.log(line, NOW)
        self.assertNotEqual(obs.log("AllTasksCompleted", NOW).outcome, "completed")

    def test_core_error_survives_all_tasks_completed(self):
        observer = TaskObserver("maa-core")
        self.assertIsNone(observer.callback(20000, NOW))
        self.assertEqual(observer.callback(10001, NOW).state, "running")
        observer.callback(10000, NOW)
        done = observer.callback(3, NOW)
        self.assertEqual((done.state, done.outcome, done.failed), ("idle", "failed", 1))
        self.assertEqual(observer.callback(10001, NOW).failed, 0)
        observer.callback(10002, NOW)
        self.assertEqual(observer.callback(3, NOW).outcome, "completed")
        self.assertIsNone(TaskObserver("maa-core").callback(3, NOW).outcome)

    def test_cli_reads_prefixed_and_plain_lines_without_exposing_them(self):
        observer = TaskObserver("maa-cli")
        before = NOW - timedelta(minutes=30)
        stamp = before.astimezone().strftime("%Y-%m-%d %H:%M:%S")
        self.assertIsNone(observer.log("User string Fight Error", NOW))
        self.assertIsNone(observer.log("Summary", NOW))
        self.assertEqual(observer.log(f"[{stamp} INFO ] Fight Start", NOW).generated, before)
        observer.log("Fight Completed", NOW)
        observer.log("Infrast Start", NOW)
        observer.log("Infrast Error", NOW)
        value = observer.log("AllTasksCompleted", NOW)
        self.assertEqual((value.completed, value.failed, value.outcome), (1, 1, "failed"))
        self.assertNotIn(b"Infrast", value.encode())
        self.assertEqual(observer.log("Fight Start", NOW).completed, 0)
        self.assertEqual(observer.log("Fight Stopped", NOW).outcome, "stopped")
        self.assertIsNone(observer.log("[2001-32-99 32:56:44 INFO ] Fight Start", NOW))


class MXUClient(unittest.TestCase):
    def test_fixed_url_and_no_redirects(self):
        from unittest.mock import patch

        from automaa_status.mxu import read_mxu

        with patch("automaa_status.mxu.HTTPConnection") as connection:
            response = connection.return_value.getresponse.return_value
            for port in (True, 0, -1, 65536, "8080", "10.0.0.1", "../"):
                with self.assertRaises(InvalidStatus):
                    read_mxu(port)
            connection.assert_not_called()
            response.status = 302
            with self.assertRaises(InvalidStatus):
                read_mxu(9999)
            self.assertEqual(connection.call_count, 1)
            self.assertEqual(connection.call_args.args, ("127.0.0.1", 9999))
            self.assertEqual(
                connection.return_value.request.call_args.args, ("GET", "/api/maa/state")
            )
            response.status = 200
            response.read.return_value = b'{"instances":{}}'
            self.assertEqual(read_mxu(9999).state, "no_instance")
            for raw in (b'{"instances":{}}' + b" " * 2**21, b"{}", b"{}{}", b"not json"):
                response.read.return_value = raw
                with self.assertRaises(InvalidStatus):
                    read_mxu(9999)


class IntegrationEvents(unittest.TestCase):
    def test_first_wpf_notice_after_an_empty_directory_is_delivered_once(self):
        from automaa_watch.events import Monitor

        monitor = Monitor()
        self.assertEqual(monitor.integration("maa-wpf", None, NOW), [])
        now = NOW + timedelta(seconds=30)
        notice = Observation("maa-wpf", now, "unknown", "notice", notice_at=now)
        self.assertEqual(
            [e.kind for e in monitor.integration("maa-wpf", notice, now)], ["integration.notice"]
        )
        self.assertFalse(monitor.integration("maa-wpf", notice, now))
        self.assertFalse(Monitor().integration("maa-wpf", notice, now))
        stale = Monitor()
        self.assertFalse(stale.integration("maa-wpf", None, now))
        self.assertFalse(stale.integration("maa-wpf", notice, now + timedelta(seconds=10)))

    def test_polling_does_not_overwrite_notice_or_claim_success(self):
        from automaa_watch.events import Monitor
        from automaa_watch.wpf import Ingress

        poll = {"user": "private-user", "device": "private-device"}
        key = "test-long-secret-token-1234"
        receiver = Ingress(poll["user"], poll["device"], key)
        monitor = Monitor()

        def receive(route, data, seconds, token=None):
            return receiver.receive("/maa/" + route, data, token, NOW + timedelta(seconds=seconds))

        def observe(obs):
            return [e.kind for e in monitor.integration("maa-wpf", obs, obs.generated)]

        first = receive("getTask", poll, 0)
        self.assertEqual(first.state, "polling")
        self.assertFalse(observe(first))
        receive("webhook", {"event": "notice"}, 1, "Bearer " + key)
        second = receive("getTask", poll, 2)
        self.assertEqual(observe(second), ["integration.notice"])
        self.assertFalse(observe(receive("getTask", poll, 3)))
        self.assertEqual(Observation.decode(second.encode(), "maa-wpf"), second)
        for status in ("SUCCESS", "FAILED"):
            obs = receive(
                "reportStatus",
                dict(poll, task="private-id", status=status, payload="private-data"),
                4,
            )
            self.assertEqual(obs.state, "unknown")
            self.assertNotIn(obs.outcome, ("failed", "completed"))
            self.assertFalse(observe(obs))
            self.assertNotIn(b"private", obs.encode())
        for path, data in [
            ("getTask", {}),
            ("getTask", dict(poll, device="other")),
            ("webhook", {"event": "notice"}),
            ("reportStatus", poll),
            ("start", poll),
        ]:
            with self.assertRaises(ValueError):
                receive(path, data, 10)

    def test_stale_and_rollback_cannot_erase_failure(self):
        from automaa_watch.events import Monitor, Policy

        monitor = Monitor(Policy(2, 300))

        def change(status, seconds, age=0):
            now = NOW + timedelta(seconds=seconds)
            count = 1 if status == "failed" else 0
            value = Observation(
                "maa-cli", now - timedelta(seconds=age), "idle", status, completed=1, failed=count
            )
            return [e.kind for e in monitor.integration("maa-cli", value, now)]

        self.assertFalse(change("completed", 0))
        self.assertEqual(change("failed", 1), ["integration.failed"])
        self.assertFalse(change("completed", 2, 4))
        self.assertEqual(change("completed", 3, 301), ["integration.unavailable"])
        self.assertEqual(change(None, 4), ["integration.restored"])
        self.assertEqual(change("completed", 5), ["integration.recovered"])
