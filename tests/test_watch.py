"""Build and execute the actual zipapp without site-packages, network or accounts."""

import json
import os
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_watch import build  # noqa: E402

ISOLATE = """
import runpy,sys
def offline(event, args):
    if event=="subprocess.Popen":
        import os
        if args[0]!=os.environ.get("TEST_RUNNER"):
            raise AssertionError("Unexpected subcommand")
    if event in {"socket.connect","socket.getaddrinfo","socket.bind"}:
        raise AssertionError("Unexpected I/O")
sys.addaudithook(offline)
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class WatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.app = build(Path(directory.name) / "app.pyz")

    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name)
        self.status = self.home / "fixture.json"
        self.raw = json.loads((ROOT / "custom_components/automaa/demo.json").read_bytes())
        self.raw["generatedAt"] = datetime.now(timezone.utc).isoformat()
        self.raw["plans"][1]["name"] = "never-echo"
        self.status.write_text(json.dumps(self.raw))

    def invoke(self, *args, code=0, stdin="", env=None):
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", ISOLATE, self.app, *args],
            input=stdin,
            cwd=self.home,
            env={"HOME": str(self.home), "PATH": os.defpath, **(env or {})},
            text=True,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, code, result.stderr[:400])
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("never-echo", result.stderr + result.stdout)
        return result

    def test_callbacks_to_snapshots_to_alerts_preserve_privacy(self):
        d = self.home / "sources"
        collect = ("collect", "maa-core", "--directory", d)
        path = d / "maa-core.json"
        watch = ("watch", "--observation", path, "--once", "--state-dir", self.home / "state")
        self.invoke(*collect, stdin='{"msg": 10001,"details":{"account":"never-echo"}}\n')
        self.assertEqual(json.loads(path.read_bytes())["state"], "running")
        self.assertNotIn("never-echo", path.read_text())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.invoke(*watch).stdout)
        self.invoke(*collect, stdin='{"msg": 10000}\n{"msg":3}\n')
        failure = json.loads(self.invoke(*watch).stdout)
        self.assertEqual(failure["type"], "integration.failed")
        self.assertEqual(failure["data"], {"source": "maa-core"})
        self.assertFalse(self.invoke(*watch).stdout)
        self.invoke(*collect, stdin='{"msg":10001}\n')
        self.assertFalse(self.invoke(*watch).stdout)
        self.invoke(*collect, stdin='{"msg":10001}\n{"msg":10002}\n{"msg":3}\n')
        self.assertEqual(json.loads(self.invoke(*watch).stdout)["type"], "integration.recovered")
        self.invoke(*watch, "--sanity-lead-minutes", "5", code=2)
        self.invoke("watch", "--observation", self.home / "other.json", "--once", code=2)
        self.invoke(
            "watch",
            "--observation",
            d / "mxu.json",
            "--once",
            "--state-dir",
            self.home / "state",
            code=2,
        )

    def test_cli_mixed_task_failure_alert_and_recovery(self):
        directory = self.home / "sources"
        path = directory / "maa-cli.json"
        collect = ("collect", "maa-cli", "--directory", directory)
        watch = ("watch", "--observation", path, "--once", "--state-dir", self.home / "state")
        self.invoke(*collect, stdin="Fight Start\n")
        self.assertFalse(self.invoke(*watch).stdout)
        self.invoke(
            *collect,
            stdin=(
                "Fight Start\nFight Completed\nnever-echo\nStrongholdProtocol Start\n"
                "StrongholdProtocol Error\nAllTasksCompleted\n"
            ),
        )
        value = json.loads(path.read_bytes())
        self.assertEqual((value["outcome"], value["completed"], value["failed"]), ("failed", 1, 1))
        failed = self.invoke(*watch).stdout
        self.assertEqual(json.loads(failed)["type"], "integration.failed")
        self.assertEqual(json.loads(failed)["data"], {"source": "maa-cli"})
        for marker in ("StrongholdProtocol", "never-echo"):
            self.assertNotIn(marker, path.read_text() + failed)
        self.assertFalse(self.invoke(*watch).stdout)
        self.invoke(*collect, stdin="StrongholdProtocol Start\n")
        self.assertFalse(self.invoke(*watch).stdout)
        self.invoke(
            *collect,
            stdin="StrongholdProtocol Start\nStrongholdProtocol Completed\nAllTasksCompleted\n",
        )
        self.assertEqual(json.loads(self.invoke(*watch).stdout)["type"], "integration.recovered")

    def test_cli_collector_ignores_non_events_and_untrusted_input(self):
        d = self.home / "sources"
        collect = ("collect", "maa-cli", "--directory", d)
        path = d / "maa-cli.json"
        self.invoke(*collect, stdin="[Synthetic] Unstarted\nnever-echo\n", code=1)
        self.assertFalse(path.exists())
        self.invoke(*collect, stdin="Fight Start\nFight Completed\nAllTasksCompleted\n")
        value = json.loads(path.read_bytes())
        self.assertEqual((value["kind"], value["outcome"]), ("maa-cli", "completed"))
        before = path.read_bytes()
        self.invoke(*collect, stdin="X" * 65537 + "Fight Error\n", code=1)
        self.assertEqual(path.read_bytes(), before)
        self.invoke(
            "collect", "maa-core", "--directory", d, stdin='{"msg":true}\n{"msg":5}\n', code=1
        )
        self.invoke("collect", "mxu", "--port", "0", "--once", "--directory", d, code=2)
        self.invoke("collect", "mxu", "--events", "--once", "--directory", d, code=2)
        self.invoke("collect", "maa-wpf", "--directory", d, code=2)
        link = self.home / "link"
        link.symlink_to(d)
        self.invoke("collect", "maa-core", "--directory", link, stdin='{"msg":10001}\n', code=2)

    def test_standalone_demo_and_json_have_no_network_or_side_effects(self):
        with ZipFile(self.app) as archive:
            self.assertEqual(
                set(archive.namelist()),
                {
                    "__main__.py",
                    "automaa_status/__init__.py",
                    "automaa_status/remote.py",
                    "automaa_status/report.py",
                    "automaa_status/drop_names.py",
                    "automaa_status/ecosystem.py",
                    "automaa_status/mxu.py",
                    "automaa_watch/collect.py",
                    "automaa_watch/wpf.py",
                    "automaa_watch/__init__.py",
                    "automaa_watch/events.py",
                    "automaa_watch/outbox.py",
                    "automaa_watch/transport.py",
                    "automaa_watch/demo.py",
                    "automaa_watch/cli.py",
                    "automaa_watch/demo.json",
                    "automaa_watch/messages.py",
                    "automaa_watch/runner.py",
                },
            )
        before = list(self.home.iterdir())
        demo = self.invoke("demo", env={"AUTOMAA_WEBHOOK_URL": "https://never-echo.invalid"})
        self.assertIn("方案 2", demo.stdout)
        self.assertIn("核对", demo.stdout)
        self.assertIn("恢复", demo.stdout)
        raw = self.invoke("demo", "--json")
        events = [json.loads(line) for line in raw.stdout.splitlines()]
        self.assertEqual(
            [e["type"] for e in events],
            [
                "plan.review_required",
                "plan.review_cleared",
                "run.failed",
                "source.unavailable",
                "source.recovered",
                "schedule.unobserved",
                "schedule.observed",
                "sanity.near_full",
            ],
        )
        self.assertEqual(list(self.home.iterdir()), before)

    def test_same_plan_start_can_be_included_without_changing_default_webhooks(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)

        def stamp(delta):
            return (now + timedelta(seconds=delta)).isoformat()

        plan = self.raw["plans"][0]
        self.raw.update(plans=[plan], history=[], busy=False)
        run = self.raw.pop("active")
        run.update(
            startedAt=stamp(-23),
            updatedAt=stamp(-12),
            trigger="never-echo",
            name="never-echo",
        )
        for mode in ("", "--include-started-at", "--text"):
            with self.subTest(mode=mode):
                args = [
                    "watch",
                    "--once",
                    "--file",
                    self.status,
                    "--state-dir",
                    self.home / (mode or "legacy"),
                    "--schedule-grace-minutes",
                    "1",
                ]
                if mode:
                    args.append(mode)
                self.raw.pop("active", None)
                self.raw.update(generatedAt=stamp(-180), busy=False)
                plan["nextRunAt"] = stamp(-120)
                self.status.write_text(json.dumps(self.raw))
                self.assertEqual(self.invoke(*args).stdout, "")
                plan["nextRunAt"] = stamp(3600)
                self.raw["generatedAt"] = stamp(-50)
                self.status.write_text(json.dumps({"status": self.raw}))
                miss = self.invoke(*args).stdout
                legacy = {"plan": 1, "scheduled_at": stamp(-120)}
                if mode != "--text":
                    self.assertEqual(json.loads(miss)["data"], legacy)
                self.raw.update(active=run, busy=True, generatedAt=stamp(-5))
                self.status.write_text(json.dumps({"status": self.raw}))
                result = self.invoke(*args).stdout
                if mode == "--text":
                    self.assertIn("触发方式未知", result)
                    self.assertIn(f"启动 {now - timedelta(seconds=23):%Y-%m-%d %H:%M:%S}", result)
                else:
                    event = json.loads(result)
                    self.assertEqual(event["type"], "schedule.observed")
                    detail = {"started_at": stamp(-23)} if mode else {}
                    self.assertEqual(event["data"], {**legacy, **detail})
                self.assertEqual(self.invoke(*args).stdout, "")

    def test_explicit_runner_can_only_read_status_and_receives_no_webhook_environment(self):
        runner = self.home / "fake runner"
        folder = self.home / "isolated ; data"
        folder.mkdir()
        runner.write_text(f"""#!{sys.executable} -I
import json,os,sys
from pathlib import Path
assert not any(key.startswith("AUTOMAA_") for key in os.environ)
assert sys.argv[1:] in [["--status"],["--status","--data-directory",{str(folder)!r}]]
print(Path({str(self.status)!r}).read_text())
""")
        runner.chmod(0o700)
        args = ["watch", "--once", "--runner", runner]
        env = {
            "TEST_RUNNER": str(runner),
            "AUTOMAA_WEBHOOK_URL": "https://never-echo.invalid",
            "AUTOMAA_WEBHOOK_SECRET": "never-echo",
        }
        for extra in ([], ["--data-directory", folder]):
            reply = self.invoke(*args, *extra, env=env)
            self.assertEqual(json.loads(reply.stdout)["type"], "plan.review_required")
        self.invoke(*args, "--data-directory", "relative", env=env, code=2)
        self.invoke("watch", "--once", "--file", self.status, "--data-directory", folder, code=2)
        self.invoke("watch", "--once", "--runner", "relative", code=2)
        self.invoke(*args, "--start", code=2)
        for script in (
            "print('never-echo')",
            "print('x'*2000001)",
            "import sys; print('never-echo',file=sys.stderr); sys.exit(1)",
        ):
            runner.write_text(f"#!{sys.executable} -I\n" + script + "\n")
            failed = self.invoke(*args, "--failure-threshold", "1", env=env, code=1)
            self.assertEqual(json.loads(failed.stdout)["type"], "source.unavailable")

    def test_local_poll_never_posts_without_explicit_send_and_state(self):
        args = ["watch", "--once", "--file", self.status, "--state-dir", "state"]
        env = {"AUTOMAA_WEBHOOK_URL": "https://never-echo.invalid"}
        result = self.invoke(*args, env=env)
        self.assertEqual(json.loads(result.stdout)["type"], "plan.review_required")
        self.assertEqual(self.invoke(*args, env=env).stdout, "")
        self.assertIn("mismatch", self.invoke(*args, "--send", env=env, code=2).stderr)
        self.assertIn("--state-dir", self.invoke(*args[:4], "--send", env=env, code=2).stderr)
        self.assertIn("AUTOMAA_WEBHOOK_URL", self.invoke(*args, "--send", code=2).stderr)
        self.invoke(*args, "--send", env={"AUTOMAA_WEBHOOK_URL": "http://never-echo.local"}, code=2)

    def test_human_readable_watch_uses_observed_counts_and_never_sends(self):
        self.raw["history"][0]["unconfirmedSteps"] = 7
        self.status.write_text(json.dumps(self.raw))
        args = ["watch", "--once", "--file", self.status, "--text"]
        preview = self.invoke(*args, env={"AUTOMAA_WEBHOOK_URL": "https://never-echo.invalid"})
        self.assertIn("方案 2", preview.stdout)
        self.assertIn("7 步", preview.stdout)
        self.assertIn("核对", preview.stdout)
        self.invoke(*args, "--send", "--state-dir", "state", code=2)
        self.status.write_text("bad")
        failed = self.invoke(*args, "--failure-threshold", "1", code=1)
        self.assertIn("状态", failed.stdout)

    def test_changing_signing_mode_requires_other_state_directory(self):
        self.raw["history"] = []
        self.raw["plans"][1]["needsReview"] = False
        self.status.write_text(json.dumps(self.raw))
        args = ["watch", "--once", "--file", self.status, "--send", "--state-dir", "queue"]
        env = {"AUTOMAA_WEBHOOK_URL": "https://never-echo.invalid"}
        self.invoke(*args, env=dict(env, AUTOMAA_WEBHOOK_SECRET="never-echo"))
        self.invoke(*args, env=dict(env, AUTOMAA_WEBHOOK_SECRET="rotated"))
        self.assertIn("mismatch", self.invoke(*args, env=env, code=2).stderr)

    def test_invalid_file_and_recovery_across_processes(self):
        self.status.write_text("never-echo")
        args = [
            "watch",
            "--once",
            "--file",
            self.status,
            "--state-dir",
            "state",
            "--failure-threshold",
            "2",
        ]
        self.assertEqual(self.invoke(*args, code=1).stdout, "")
        self.assertEqual(
            json.loads(self.invoke(*args, code=1).stdout)["type"], "source.unavailable"
        )
        self.assertEqual(self.invoke(*args, code=1).stdout, "")
        self.status.write_text(json.dumps({"status": self.raw}))
        recovered = self.invoke(*args)
        self.assertEqual(
            [json.loads(s)["type"] for s in recovered.stdout.splitlines()],
            ["source.recovered", "plan.review_required"],
        )

    def test_old_export_returns_nonzero_and_does_not_raise_old_alarms(self):
        self.raw["generatedAt"] = (datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat()
        self.status.write_text(json.dumps(self.raw))
        result = self.invoke(
            "watch", "--once", "--file", self.status, "--failure-threshold", "1", code=1
        )
        event = json.loads(result.stdout)
        self.assertEqual(event["type"], "source.unavailable")
        self.assertEqual(event["data"]["reason"], "stale")
        self.assertIn("stale", result.stderr)

    def test_reject_invalid_inputs_before_io(self):
        for args in (
            ["watch", "--once"],
            ["watch", "--file", self.status, "--session", "file"],
            ["watch", "--file", self.status, "--interval", "0"],
            ["watch", "--file", self.status, "--schedule-grace-minutes", "-1"],
            ["watch", "--once", "--file", self.status, "--include-started-at"],
            ["watch", "--file", self.status, "--sanity-lead-minutes", "abc"],
            ["watch", "--once", "--session", "missing"],
            ["demo", "--send"],
        ):
            with self.subTest(args=args):
                self.invoke(*args, code=2)
        self.invoke(
            "pair",
            "--session",
            "new/session.json",
            "--origin",
            "http://never-echo.invalid",
            "--code-stdin",
            stdin="123456789012\n",
            code=2,
        )
        self.invoke(
            "pair",
            "--session",
            "new/session.json",
            "--origin",
            "https://mac.invalid",
            "--code-stdin",
            stdin="never-echo\n",
            code=2,
        )
        self.assertFalse((self.home / "new/session.json").exists())

    def test_pairing_does_not_overwrite_existing_files_and_logout_rejects_foreign_files(self):
        args = ["pair", "--session", self.status, "--origin", "https://mac.invalid", "--code-stdin"]
        original = self.status.read_bytes()
        self.invoke(*args, stdin="123456789012\n", code=2)
        self.invoke("logout", "--session", self.status, code=2)
        self.assertEqual(self.status.read_bytes(), original)
