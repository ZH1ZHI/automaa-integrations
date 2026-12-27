"""Fresh read-only report lookup and bounded projection, with no real device."""

import json
import sys
import unittest
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components/automaa"
sys.path.insert(0, str(COMPONENT))
from automaa_status import project  # noqa: E402
from automaa_status.remote import Client, RemoteError, Response  # noqa: E402
from automaa_status.report import ReportError, project_report, select_run  # noqa: E402

HOST = "https://example.invalid:62480"
TOKEN = "A" * 43 + "="
FIXTURE = json.loads((COMPONENT / "demo.json").read_bytes())
ROW = dict(
    number=1,
    server="简中服 · 官服",
    total=2,
    resolved=2,
    tasks=["理智作战"],
    battles=["1-7 × 2（理智不足）"],
    drops=[dict(name="固源岩", quantity=2)],
    alerts=[],
    sanity=dict(current=18, maximum=135, fullAt="2026-05-29T06:13:00Z"),
)
DETAIL = dict(
    carried=1,
    commonTasks=["基建"],
    accounts=[ROW, dict(ROW, number=3, alerts=["连接异常，请检查网络和 MaaTools"])],
)


def encode(doc):
    return Response(200, json.dumps(doc).encode())


class Projection(unittest.TestCase):
    def test_fields_and_pending_first_without_mutating_input(self):
        parsed = project_report(DETAIL)
        self.assertEqual(parsed.carried, 1)
        self.assertEqual(parsed.common_tasks, ("基建",))
        self.assertEqual([r.number for r in parsed.accounts], [3, 1])
        self.assertEqual(DETAIL["accounts"][0]["number"], 1)
        row = parsed.accounts[0]
        self.assertEqual(row.sanity.current, 18)
        self.assertEqual(row.sanity.full_at.hour, 6)
        self.assertEqual(row.battles, ("1-7 × 2（理智不足）",))
        self.assertEqual(row.drops[0].name, "固源岩")
        self.assertEqual(row.drops[0].quantity, 2)
        self.assertEqual(row.alerts, ("连接异常，请检查网络和 MaaTools",))
        self.assertTrue(row.attention)
        self.assertFalse(parsed.accounts[1].attention)

    def test_foreign_text_cannot_become_content(self):
        for bad in (
            "[CQ:at,qq=all]",
            "https://secret.invalid",
            "private secret",
            "QQ123456789",
            "a\nb",
            "\u202e",
            "data:abcd",
            "123456789",
            "日志：private secret",
            "账号：测试小号",
            "疑似账号",
            "138-1234-5678 × 1",
            "GROUP-SECRET × 3",
        ):
            with self.subTest(value=bad):
                row = dict(
                    ROW,
                    server=bad,
                    tasks=[bad],
                    alerts=[bad],
                    battles=[bad],
                    drops=[dict(name=bad, quantity=5)],
                    raw=bad,
                )
                parsed = project_report(dict(DETAIL, accounts=[row], commonTasks=[bad]))
                self.assertNotIn(bad, str(asdict(parsed)))
                self.assertTrue(parsed.accounts[0].attention)
                self.assertFalse(parsed.accounts[0].drops)

    def test_known_materials_and_stage_codes_survive_filtering(self):
        row = dict(
            ROW,
            battles=["CE-6 × 4", "S3-1 × 1", "OF-EX-6 · 作战中断", "PR-A-2 × 2", "12-20 × 1"],
            drops=[
                dict(name="轻锰矿", quantity=1),
                dict(name="LMD", quantity=300),
                dict(name="未经确认的活动名", quantity=5),
            ],
        )
        result = project_report(dict(DETAIL, accounts=[row])).accounts[0]
        self.assertEqual(result.battles, tuple(row["battles"]))
        self.assertEqual([d.name for d in result.drops], ["轻锰矿", "LMD"])
        self.assertTrue(result.hidden_drops)

    def test_regular_presets_and_obsidian_festival_stage_codes(self):
        stages = ["1-7", "CE-6", "LS-6", "AP-5", "CA-5", "SK-5", "OF-1"]
        stages.extend(f"OF-F{i}" for i in range(1, 5))
        battles = [f"{stage} × 2" for stage in stages]
        row = dict(ROW, battles=battles)
        result = project_report(dict(DETAIL, accounts=[row]))
        self.assertEqual(result.accounts[0].battles, tuple(battles))

    def test_common_material_labels_across_servers(self):
        for name in ("龙门币", "龍門幣", "Orirock Cube", "初級源岩", "원암 큐브", "RMA70-12"):
            with self.subTest(name=name):
                row = dict(ROW, drops=[dict(name=name, quantity=1)])
                account = project_report(dict(DETAIL, accounts=[row])).accounts[0]
                self.assertEqual(account.drops[0].name, name)
                self.assertFalse(account.hidden_drops)

    def test_malformed_report_or_counts_do_not_turn_into_good_results(self):
        for doc in (
            None,
            {},
            dict(DETAIL, accounts=[ROW, ROW]),
            dict(DETAIL, carried=True),
            dict(DETAIL, accounts=[], carried=0),
            dict(DETAIL, accounts={}),
            dict(DETAIL, commonTasks="基建"),
            dict(DETAIL, accounts=[None]),
        ):
            with self.subTest(doc=type(doc)), self.assertRaises(ReportError):
                project_report(doc)
        for patch in (
            dict(number=True),
            dict(total=0, resolved=2),
            dict(resolved=3),
            dict(number=0),
            dict(resolved=-1),
            dict(drops=ROW["drops"] * 4),
            dict(sanity=dict(ROW["sanity"], fullAt="not-a-date")),
            dict(sanity=dict(ROW["sanity"], maximum=0)),
            dict(drops=[dict(quantity=True, name="固源岩")]),
            dict(tasks=[False]),
        ):
            with self.subTest(patch=patch), self.assertRaises(ReportError):
                project_report(dict(DETAIL, accounts=[dict(ROW, **patch)]))
        carried = project_report(dict(DETAIL, accounts=[], commonTasks=[]))
        self.assertEqual(carried.accounts, ())
        self.assertEqual(carried.carried, 1)

    def test_select_by_latest_end_or_current_plan_without_implicit_fallback(self):
        doc = deepcopy(FIXTURE)
        doc["history"].reverse()
        status = project(doc)
        expected = FIXTURE["history"][0]["id"].lower()
        self.assertEqual(select_run(status).id, expected)
        self.assertEqual(select_run(status, 2).id, expected)
        self.assertEqual(select_run(status, 1).id, FIXTURE["history"][1]["id"].lower())
        for number in (3, 0, -1, True, "1"):
            with self.assertRaises(ReportError):
                select_run(status, number)
        for change in (
            dict(id=expected),
            dict(updatedAt="2099-01-01T00:00:00Z"),
            dict(id=doc["active"]["id"]),
        ):
            bad = deepcopy(doc)
            bad["history"][0].update(change)
            with self.assertRaises(ReportError):
                select_run(project(bad))
        del doc["history"][1]["id"]
        with self.assertRaises(ReportError):
            select_run(project(doc))


class ReadOnlyReport(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.status = deepcopy(FIXTURE)
        self.status["history"][0]["hasReport"] = True
        self.status["history"][1]["hasReport"] = True
        self.send = AsyncMock()
        self.validate = AsyncMock()
        self.client = Client(HOST, self.send)

    def snapshot(self, control=False):
        return encode(dict(status=self.status, device=dict(canControl=control)))

    async def read(self, number=None):
        return await self.client.latest_report(TOKEN, plan_number=number, validate=self.validate)

    async def test_detail_alerts_affect_both_clients_even_without_status_warning(self):
        for change in (dict(alerts=["请检查登录状态"]), dict(resolved=1), {}):
            with self.subTest(change=change):
                detail = dict(DETAIL, accounts=[dict(ROW, **change)])
                self.send.side_effect = [self.snapshot(), encode(detail)]
                view = await self.read(1)
                self.assertEqual(view.outcome, "completed")
                self.assertEqual(view.needs_attention, bool(change))

    async def test_unidentified_live_run_and_ambiguous_plan_never_request_detail(self):
        for change, reason in (("active", "incomplete_history"), ("duplicate", "unknown_plan")):
            with self.subTest(change=change):
                self.status = deepcopy(FIXTURE)
                if change == "active":
                    self.status["history"][0]["id"] = self.status["active"]["id"]
                    del self.status["active"]["updatedAt"]
                else:
                    self.status["plans"][0]["number"] = 2
                self.send.reset_mock()
                self.send.side_effect = [self.snapshot(), encode(DETAIL)]
                with self.assertRaisesRegex(ReportError, reason):
                    await self.read()
                self.assertEqual(self.send.await_count, 1)

    async def test_monitor_detail_service_failure_keeps_selected_summary(self):
        self.send.side_effect = [self.snapshot(), RemoteError("service_error")]
        view = await self.read()
        self.assertEqual((view.number, view.outcome), (2, "partial"))
        self.assertIsNone(view.detail)
        self.assertEqual(view.problem, "cannot_connect")
        self.assertEqual(self.validate.await_count, 2)

    async def test_invalid_summary_values_are_not_rendered_or_fetched(self):
        for field in ("number", "failedSteps", "unconfirmedSteps"):
            with self.subTest(field=field):
                self.status = deepcopy(FIXTURE)
                row = self.status["plans"][1] if field == "number" else self.status["history"][0]
                row[field] = 10**40
                self.send.reset_mock()
                self.send.side_effect = [self.snapshot(), encode(DETAIL)]
                with self.assertRaisesRegex(ReportError, "incomplete_history"):
                    await self.read()
                self.assertEqual(self.send.await_count, 1)

    async def test_get_exactly_one_report_with_the_verified_status_cookie(self):
        self.send.side_effect = [self.snapshot(), encode(DETAIL)]
        view = await self.read()
        selected = self.status["history"][0]
        self.assertEqual(view.number, 2)
        self.assertEqual(view.outcome, "partial")
        self.assertEqual(view.detail.carried, 1)
        self.assertIsNone(view.problem)
        self.assertNotIn(selected["id"].lower(), str(asdict(view)))
        self.assertNotIn(TOKEN, repr(view))
        a, b = (c.args for c in self.send.await_args_list)
        self.assertEqual(a[0:2], ("GET", HOST + "/api/v1/status"))
        self.assertEqual(b[0:2], ("GET", HOST + "/api/v1/reports/" + selected["id"].lower()))
        self.assertEqual(a[2], b[2])
        self.assertIsNone(b[3])
        self.assertEqual(self.validate.await_count, 2)

    async def test_no_probe_on_missing_flag_or_failed_guard(self):
        self.status["history"][0]["hasReport"] = False
        self.send.side_effect = [self.snapshot()]
        view = await self.read()
        self.assertEqual(view.problem, "no_report")
        self.assertEqual(view.number, 2)
        self.assertEqual(self.send.await_count, 1)
        self.status["history"][0]["hasReport"] = True
        self.send.side_effect = [self.snapshot(True), self.snapshot()]
        with self.assertRaisesRegex(RemoteError, "control_granted"):
            await self.read()
        self.validate.side_effect = RemoteError("session_changed")
        with self.assertRaisesRegex(RemoteError, "session_changed"):
            await self.read()
        self.assertEqual(self.send.await_count, 3)

    async def test_no_fallback_to_older_run_on_404_invalid_data_or_disconnect(self):
        for response, reason in (
            (Response(404, b"secret"), "report_gone"),
            (encode({"secret": "private reason"}), "invalid_report"),
            (Response(503, b"secret"), "cannot_connect"),
            (Response(302, b"secret"), "invalid_report"),
        ):
            with self.subTest(reason=reason):
                self.send.side_effect = [self.snapshot(), response]
                view = await self.read()
                self.assertIsNone(view.detail)
                self.assertEqual(view.problem, reason)
                self.assertNotIn("secret", repr(view))
                self.assertEqual(view.number, 2)
        self.assertEqual(self.send.await_count, 8)

    async def test_revoked_or_replaced_while_fetching_discards_everything(self):
        for status in (401, 403):
            self.send.side_effect = [self.snapshot(), Response(status, b"secret")]
            with self.assertRaises(RemoteError):
                await self.read()
        self.send.side_effect = [self.snapshot(), encode(DETAIL)]
        self.validate.side_effect = [None, RemoteError("session_changed")]
        with self.assertRaisesRegex(RemoteError, "session_changed"):
            await self.read()
