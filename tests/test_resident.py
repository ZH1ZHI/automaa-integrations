"""Offline checks for the macOS, mock-only resident lab."""

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "lab/resident"), str(ROOT), str(ROOT / "custom_components/automaa")]

import lab_common as lab  # noqa: E402
from automaa_status import read_snapshot  # noqa: E402

from automaa_watch.events import Monitor  # noqa: E402


class LabTests(unittest.TestCase):
    def test_synthetic_history_survives_unchanged_polls(self):
        demo = json.loads((ROOT / "custom_components/automaa/demo.json").read_text())
        watch = Monitor()
        start = datetime.now(timezone.utc)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture"
            for tick, sequence, expected in [
                (0, [], []),
                (3, [1], [1]),
                (6, [1], []),
                (9, [2, 3, 4], [2, 3, 4]),
                (12, [], []),
            ]:
                now = start + timedelta(seconds=tick)
                lab.write_json(path, lab.snapshot(demo, now, "suite", sequence))
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                events = watch.observe(read_snapshot(path), now)
                self.assertEqual([e.kind for e in events], ["run.failed"] * len(expected))
                self.assertEqual([e.data["failed_steps"] for e in events], expected)
        self.assertTrue(demo["busy"])

    def test_ws_is_private_and_mock_only(self):
        frame = {
            "action": "send_private_msg",
            "params": {
                "user_id": 10001,
                "self_id": 10000,
                "message": [
                    {
                        "type": "text",
                        "data": {
                            "text": "【AutoMAA 提醒 · 北京时间 01-01 09:00】\n方案 2 · 本次运行有 31 步失败"
                        },
                    }
                ],
            },
        }
        self.assertEqual(lab.classify(frame), "run:31")
        frame["params"]["message"][0]["data"]["text"] = "【本地快照 · 北京时间 12-25 23:10】\n空闲"
        self.assertEqual(lab.classify(frame), "query")
        for text, label in (
            ("AutoMAA\n12-25 23:10\n⚪ 空闲", "query"),
            ("AutoMAA 提醒 · 方案 2\n北京时间 01-01 09:00\n🔴 31 步失败", "run:31"),
            ("AutoMAA 提醒\n北京时间 01-01 09:00\n⚪ 连续 3 次\n无法读取有效状态", "invalid"),
            ("AutoMAA 提醒\n北京时间 01-01 09:00\n🟢 已恢复读取状态", "recovered"),
        ):
            frame["params"]["message"][0]["data"]["text"] = text
            self.assertEqual(lab.classify(frame), label)
        frame["params"]["user_id"] = 20002
        self.assertEqual(lab.classify(frame), "unexpected")
        frame["action"] = "send_group_msg"
        self.assertEqual(lab.classify(frame), "unexpected")
        self.assertEqual(lab.payload("MAA 订阅")["sub_type"], "friend")

    def test_guard_rejects_non_lab_destinations(self):
        guard = lab.guard({18888})
        guard("socket.connect", (None, ("127.0.0.1", 18888)))
        for event, args in [
            ("socket.bind", (None, ("0.0.0.0", 18888))),
            ("socket.connect", (None, ("127.0.0.1", 80))),
            ("socket.connect", (None, ("192.0.2.1", 18888))),
            ("socket.getaddrinfo", ("example.org", 18888)),
            ("socket.sendto", (None, ("192.0.2.1", 53))),
            ("subprocess.Popen", ()),
            ("os.system", ()),
        ]:
            with self.assertRaises(PermissionError):
                guard(event, args)

    def test_launch_agents_are_scoped_to_this_user_and_bundle(self):
        import resident

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for role in lab.JOBS:
                job = resident.agent(root, role)
                self.assertTrue(job["KeepAlive"])
                self.assertEqual(job["WorkingDirectory"], str(root))
                argv = job["ProgramArguments"]
                self.assertIn("-I", argv)
                self.assertEqual(argv[-1], role)
                self.assertEqual("-S" in argv, role == "watch")
                self.assertNotIn("EnvironmentVariables", job)
                self.assertTrue(str(argv[0]).startswith(str(root)))
            with self.assertRaises(ValueError):
                resident.agent(root, "real")

    def test_delivery_audit_catches_repeated_missing_and_out_of_order_messages(self):
        from soak import audit

        labels = ["run:1", "run:2", "invalid", "recovered"]
        expected = [{"label": label, "at": i} for i, label in enumerate(labels)]
        frames = [dict(e, kind="ack", at=e["at"] + 0.5) for e in expected]
        result = audit(expected, frames)
        self.assertTrue(result["exact"])
        self.assertEqual(result["p95"], 0.5)
        failure = audit(expected, frames[1:] + [frames[1]])
        self.assertFalse(failure["exact"])
        self.assertEqual(failure["missing"], 1)
        self.assertEqual(failure["extra"], 1)
        self.assertFalse(audit(expected, frames[::-1])["exact"])
        self.assertTrue(audit(expected, [{"label": "run:1", "kind": "nack"}] + frames)["exact"])

    def test_timeline_has_real_recovery_windows_and_quiet_tail(self):
        from soak import DURATION, timeline

        schedule = timeline()
        self.assertEqual(DURATION, 1800)
        self.assertEqual(schedule, sorted(schedule))
        self.assertLess(schedule[-1][0], DURATION - 30)
        self.assertEqual(
            [action for _, action in schedule if "core" in action],
            ["stop_core", "start_core", "crash_core"],
        )
        self.assertGreater(len([t for t, a in schedule if a == "publish"]), 100)
        self.assertTrue(any(310 < t < 326 and a == "publish" for t, a in schedule))
        self.assertTrue(any(100 < t < 125 and a == "publish" for t, a in schedule))

    def test_health_fails_on_disconnected_mock_backlog_or_stale_sources(self):
        import resident

        healthy = {r: {"state": "running", "pid": 1234} for r in lab.JOBS}
        healthy.update(
            mock={"connected": True, "age": 3, "active": False},
            queues={"age": 17, "subscribers": 1, "watch": 0, "plugin": 0, "failures": 0},
        )
        self.assertEqual(resident.problems(healthy), [])
        for key, changes in [
            ("core", {"pid": None}),
            ("mock", {"connected": False}),
            ("mock", {"age": 40}),
            ("queues", {"watch": 1}),
            ("queues", {"plugin": 5}),
            ("queues", {"age": 120}),
            ("queues", {"subscribers": 0}),
            ("queues", {"failures": 1}),
        ]:
            with self.subTest(key=key, changes=changes):
                self.assertTrue(resident.problems({**healthy, key: {**healthy[key], **changes}}))
        self.assertTrue(resident.problems({**healthy, "queues": "not ready"}))

    def test_control_refuses_an_existing_foreign_launch_agent(self):
        import resident

        with TemporaryDirectory() as tmp, patch.object(resident, "AGENTS", Path(tmp)):
            path = resident.plist("core")
            path.write_bytes(b"unrelated content")
            with patch.object(resident, "ctl") as ctl, self.assertRaises(SystemExit):
                resident.stop("core", disable=True)
            ctl.assert_not_called()
            self.assertEqual(path.read_bytes(), b"unrelated content")

    def test_start_requires_all_local_artifacts(self):
        import resident

        with TemporaryDirectory() as tmp, patch.object(resident, "ROOT", Path(tmp)):
            root = Path(tmp)
            (root / "lab.json").write_text("{}")
            self.assertFalse(resident.installed())
            for name in (
                resident.PY,
                "worker.py",
                "lab_common.py",
                "automaa-watch.pyz",
                "ws.token",
                lab.DATA / "watch.secret",
                lab.DATA / "watch.key",
                lab.DATA / "watch.crt",
                Path("astrbot/data/plugins") / lab.PLUGIN / "main.py",
            ):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).touch()
            self.assertTrue(resident.installed())
            (root / lab.DATA / "watch.key").unlink()
            self.assertFalse(resident.installed())

    def test_new_pid_can_temporarily_deny_metrics(self):
        import soak

        class AccessDenied(Exception):
            pass

        sdk = MagicMock(AccessDenied=AccessDenied, NoSuchProcess=ProcessLookupError)
        proc = sdk.Process.return_value
        cpu = MagicMock(user=1.5, system=0.5)
        proc.cpu_times.side_effect = [AccessDenied(), cpu, cpu, cpu]
        proc.memory_info.return_value.rss = 1048576
        proc.num_fds.return_value = 4
        with (
            patch.dict(sys.modules, {"psutil": sdk}),
            patch.object(soak.time, "sleep"),
            patch.object(soak.service, "info", return_value={"pid": 100}),
        ):
            result = soak.metrics()
            self.assertEqual(set(result), set(lab.JOBS))
            self.assertEqual(result["core"]["cpu_s"], 2)
            proc.cpu_times.side_effect = AccessDenied()
            self.assertEqual(soak.metrics(), {})

    def test_fault_controls_expire_even_after_interruption(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "control"
            self.assertEqual(lab.control(target, 1), {})
            lab.write_json(target, {"until": 10, "disconnect": True})
            self.assertTrue(lab.control(target, 2)["disconnect"])
            self.assertEqual(lab.control(target, 11), {})
            lab.write_json(target, {"until": 1e12})
            self.assertEqual(lab.control(target, 12), {})
            target.write_text("{")
            self.assertEqual(lab.control(target, 13), {})
