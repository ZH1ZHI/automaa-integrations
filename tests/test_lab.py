"""The visual lab changes fabricated status only."""

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "lab/automaa_lab"), str(ROOT / "custom_components/automaa")]
from automaa_status import ecosystem, project  # noqa: E402
from scenes import SCENES, client_samples, scenario  # noqa: E402


class SceneTest(unittest.TestCase):
    def test_same_five_scenarios_drive_all_clients_without_account_data(self):
        now = datetime(2026, 12, 26, 9, 30, tzinfo=timezone.utc)
        for name in SCENES:
            samples = client_samples(name, now, ecosystem)
            self.assertEqual(set(samples), set(ecosystem.SOURCES))
            for source, value in samples.items():
                self.assertEqual(ecosystem.Observation.decode(value.encode(), source), value)
                self.assertEqual(value.generated, now)
                self.assertNotIn(b"private", value.encode())
            self.assertNotIn(samples["maa-wpf"].outcome, ("failed", "completed"))
            for kind in ("mxu", "maa-cli", "maa-core"):
                if name == "作战失败":
                    self.assertEqual(samples[kind].outcome, "failed")
                if name == "已完成":
                    self.assertEqual(samples[kind].outcome, "completed")
            if name == "运行中":
                self.assertEqual(samples["mxu"].position, 2)
                self.assertEqual(samples["mxu"].total, 3)
        with self.assertRaises(ValueError):
            client_samples("private", now, ecosystem)

    def test_scenario_transitions(self):
        fixture = json.loads((ROOT / "custom_components/automaa/demo.json").read_text())
        t = datetime(2026, 12, 25, 9, 30, tzinfo=timezone.utc)
        s = None
        for choice, expected in [
            ("运行中", ("running", 40, 0, 0, False)),
            ("等待核对", ("idle", None, 0, 1, True)),
            ("续跑中", ("running", 80, 0, 1, True)),
            ("已完成", ("idle", None, 0, 0, False)),
            ("作战失败", ("idle", None, 1, 0, False)),
        ]:
            data = scenario(fixture, choice, t)
            s = project(data, previous=s)
            p = list(s.plans.values())[0]
            self.assertEqual((s.state, s.progress, p.failed, p.unconfirmed, p.pending), expected)
            self.assertEqual(s.generated, t)
            self.assertEqual(s.next_run.hour, 11)
            self.assertEqual(p.reading.estimated, 130)
        self.assertEqual(fixture["active"]["progress"], 0.4)
