"""Offline item registry and dispatch invariants."""

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import test_handoff
import agent_items as items


def entry(slug, options, score=None, tier="workhorse", weight=1):
    opt = dict(id="effort", options=options) if options else None
    model = dict(
        name=slug,
        slug=slug,
        tier=tier,
        family=slug,
        t3_launchable=True,
        t3_reasoning=opt,
        reasoning=opt,
        is_legacy=False,
        is_meta_router=False,
        quota=dict(
            pool="shared", selectionWeight=weight, pressure="normal", state="OK"
        ),
        specialty_outcomes={},
        receipts_by_host={},
        leaderboards={},
    )
    if score is not None:
        model["leaderboards"]["AA"] = {
            "FrontierCode2": {options[0]: dict(score=score, rank=1, total=5)}
        }
    return model


class ItemsTest(unittest.TestCase):
    cli = test_handoff.HandoffTest.cli
    flow = test_handoff.HandoffTest.flow
    init = test_handoff.HandoffTest.init

    def setUp(self):
        test_handoff.HandoffTest.setUp(self)
        self.a = entry("a", ["low", "high"], 0.8)
        self.b = entry("b", ["medium"], 0.6)
        self.models = [self.a, self.b, entry("vendor/fixed", []), entry("c", ["none"])]
        self.data = dict(
            host_mode="t3",
            generated_at="2024-12-25T12:00:00+00:00",
            receipt_window_days=7,
            providers=[dict(instanceId="codex", models=self.models)],
        )
        self.mock = patch.dict(
            self.entry.__globals__, collect_brief=lambda **kw: self.data
        )
        self.mock.start()
        self.addCleanup(self.mock.stop)

    def test_joint_identity_and_shared_pool(self):
        d = self.cli("--host", "t3", "--items", "--focus", "code", "--json")
        self.assertEqual(len(d["capability"]), 5)
        self.assertEqual(set(d["capability"]), set(d["cost"]))
        self.assertEqual(len(d["pools"]), 1)
        self.assertEqual(
            {row["effort"] for row in d["capability"].values()},
            {"low", "high", "none", "-", "medium"},
        )
        self.assertIn("t3/codex/vendor%2Ffixed/-", d["capability"])
        self.assertEqual(d["shortlist"], ["t3/codex/a/low"])
        self.assertIsNone(d["cost"]["t3/codex/a/high"]["aa_usd"])

    def test_provider_prefix_can_be_part_of_exact_slug(self):
        self.models.append(entry("codex/a", ["low"]))
        self.a["name"] = "codex/a"
        args = [
            "--host",
            "t3",
            "--flow",
            "gap",
            "--focus",
            "code",
            "--item",
            "t3/codex/codex%2Fa/low",
            "--peer",
            "t3/codex/a/low",
            "--model-reason",
            "核对入口身份 | 独立核验完整型号",
        ]
        self.assertEqual(self.cli(*args)["model"], "codex/a")
        self.models.pop()
        self.cli(*args, fail=True)

    def test_scope_and_safety(self):
        self.a["is_meta_router"] = True
        self.b["is_legacy"] = True
        self.models[2]["leaderboards"] = {
            "AA": {"FrontierCode2": {"high": {"score": 1}}}
        }
        table = items.registry(self.data, ["code"])
        self.assertEqual(len(table["cost"]), 2)
        self.assertFalse(table["shortlist"])
        self.assertTrue(
            all(v["quality"] == "unknown" for v in table["capability"].values())
        )
        self.assertFalse(items.registry(self.data, ["code"], core=True)["capability"])
        self.models.append(dict(self.models[-1]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            items.registry(self.data, ["code"])

    def test_mixed_metrics_missing_and_cross_host_history(self):
        self.a["leaderboards"]["AA"]["HLE-D"] = {"low": {"score": 0.5}}
        self.b["leaderboards"]["AA"]["HLE-D"] = {"medium": {"score": 0.8}}
        table = items.registry(self.data, ["code", "reasoning"])
        self.assertEqual(len(table["shortlist"]), 2)
        with self.assertRaises(ValueError):
            items.choose(table, table["shortlist"], False)
        with self.assertRaises(ValueError):
            items.choose(table, table["shortlist"], True)
        self.b["specialty_outcomes"] = {"code": {"medium": {"pass": 1, "miss": 1}}}
        table = items.registry(self.data, ["code"])
        self.assertEqual(table["capability"]["t3/codex/b/medium"]["quality"], "miss")
        self.a["orca_launchable"] = True
        self.a["orca_reasoning"] = {"id": "effort", "options": ["high"]}
        other = items.registry(dict(self.data, host_mode="orca"), ["code"])
        self.assertEqual(list(other["cost"]), ["orca/codex/a/high"])
        self.assertEqual(other["capability"]["orca/codex/a/high"]["quality"], "unknown")

    def test_cost_observations_never_mark_quality(self):
        now = datetime.now(timezone.utc)
        history = {}
        for seconds in range(1, 11):
            items.sample(
                history,
                "effort",
                "low",
                "completed",
                now,
                now + timedelta(seconds=seconds),
            )
        items.sample(history, "effort", "low", "failed", now, None)
        items.sample(history, "effort", None, "completed", now, now)
        self.a["receipts_by_host"] = {"t3": history}
        rows = items.registry(self.data, ["gui"])
        obs = rows["cost"]["t3/codex/a/low"]["observed"]
        self.assertEqual(
            (obs["attempts"], obs["failed"], obs["mean_seconds"], obs["p90_seconds"]),
            (11, 1, 5.5, 9),
        )
        self.assertEqual(rows["cost"]["t3/codex/a/high"]["observed"]["attempts"], 0)
        self.assertEqual(rows["capability"]["t3/codex/a/low"]["quality"], "unknown")

    def test_ambiguous_alias_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.entry.__globals__["build_benchmark_index"](
                {
                    "models": {
                        "one": {"aliases": ["ALIAS"]},
                        "two": {"aliases": ["alias"]},
                    }
                }
            )

    def test_fixed_native_and_recheck_item_evidence(self):
        fixed = [
            "--host",
            "t3",
            "--flow",
            "gap",
            "--focus",
            "code",
            "--item",
            "t3/codex/vendor%2Ffixed/-",
            "--no-peer",
            "唯一可用固定档 | 已验收同类任务",
        ]
        self.assertEqual(self.cli(*fixed)["options"], {})
        self.cli(*fixed, "--native", fail=True)
        self.init("review")
        base = [
            "--host",
            "t3",
            "--flow",
            "@" + str(self.state),
            "--review-of",
            "unknown",
        ]
        path = self.state.with_name("choice")
        self.data["t3_receipts_readable"] = True
        self.data["providers"][0].update(auth_confirmed=True, quotaStale=False)
        self.cli(
            *base,
            "--item",
            "t3/codex/a/high",
            "--peer",
            "t3/codex/b/medium",
            "--focus",
            "code",
            "--model-reason",
            "验证原始边界 | 需要识别嵌套差异",
            "--save-choice",
            path,
        )
        self.flow(
            "record",
            "crosscheck",
            "block",
            "--actor",
            "rev",
            "--ref",
            "v1",
            "--model",
            "a",
            "--effort",
            "high",
            "--version",
            "r1",
        )
        self.flow("revise", "--version", "r2")
        reuse = [*base, "--reuse-choice", path, "--effort", "low", "--effort-reason"]
        self.cli(*reuse, "same", fail=True)
        self.assertEqual(
            self.cli(*reuse, "只变一个别名 | 已用逐条检查覆盖")["options"],
            {"effort": "low"},
        )

    def test_saved_prefixed_item_ids(self):
        self.check_saved_slugs(
            "--item", "t3/codex/codex%2Fa/low", "--peer", "t3/codex/codex%2Fb/medium"
        )

    def test_saved_prefixed_legacy_slugs(self):
        self.check_saved_slugs(
            "--candidate",
            "codex",
            "Shown-A",
            "low",
            "--against",
            "codex",
            "Shown-B",
            "medium",
        )

    def check_saved_slugs(self, *selection):
        self.init("review")
        self.a["slug"], self.b["slug"] = "codex/a", "codex/b"
        self.a["name"], self.b["name"] = "Shown-A", "Shown-B"
        self.data["t3_receipts_readable"] = True
        self.data["providers"][0].update(auth_confirmed=True, quotaStale=False)
        base = [
            "--host",
            "t3",
            "--flow",
            "@" + str(self.state),
            "--review-of",
            "unknown",
        ]
        path = self.state.with_name("prefix-choice")
        first = self.cli(
            *base,
            *selection,
            "--focus",
            "code",
            "--model-reason",
            "精确模型匹配 | 检验含斜线的两条记录",
            "--save-choice",
            path,
        )
        self.assertEqual(first["model"], "codex/a")
        self.flow(
            "record",
            "crosscheck",
            "block",
            "--actor",
            "rev",
            "--ref",
            "prior",
            "--model",
            "codex/codex/a",
            "--effort",
            "low",
            "--version",
            "r1",
        )
        self.flow("revise", "--version", "r2")
        second = self.cli(
            *base,
            "--reuse-choice",
            path,
            "--effort",
            "low",
            "--effort-reason",
            "完整型号复核 | 两条斜线型号均通过核对",
        )
        self.assertEqual(first, second)

    def test_t3_item_and_peer(self):
        args = [
            "--host",
            "t3",
            "--flow",
            "gap",
            "--focus",
            "code",
            "--item",
            "t3/codex/a/low",
            "--peer",
            "t3/codex/b/medium",
            "--model-reason",
            "保留别名及字段顺序 | 同口径解析验收仅 a 完整",
        ]
        self.assertEqual(self.cli(*args)["options"], {"effort": "low"})
        self.assertEqual(self.cli(*args, "--native")["reasoning_effort"], "low")
        for bad in [
            "orca/codex/a/low",
            "t3/codex/a/medium",
            "t3/codex/a/-",
            "t3/codex/A/low",
        ]:
            wrong = args.copy()
            wrong[7] = bad
            self.cli(*wrong, fail=True)
        self.cli(*args, "--candidate", "codex", "a", "low", fail=True)
        self.a["quota"]["selectionWeight"] = 0
        self.cli(*args, fail=True)

    def test_task_gate_preserved(self):
        self.init("design")
        args = [
            "--host",
            "t3",
            "--flow",
            "@" + str(self.state),
            "--focus",
            "code",
            "--item",
            "t3/codex/a/low",
            "--no-peer",
            "唯一可用专家 | 已通过同口径验证",
        ]
        self.cli(*args, fail=True)
        self.cli(*args, "--review-of", "unknown", fail=True)
        self.a["tier"] = "frontier"
        self.assertEqual(self.cli(*args, "--review-of", "unknown")["model"], "a")
        self.a["receipts_by_host"] = {"t3": {"auth_failure": "fault"}}
        self.cli(*args, "--review-of", "unknown", fail=True)

    def test_equivalence_is_not_just_a_label(self):
        args = [
            "--host",
            "t3",
            "--flow",
            "gap",
            "--focus",
            "code",
            "--item",
            "t3/codex/a/low",
            "--item",
            "t3/codex/b/medium",
            "--equivalent",
            "--model-reason",
            "保留别名及字段顺序 | 两组通过同一批回归样例",
        ]
        self.cli(*args, fail=True)
        better = [v for v in args if v != "--equivalent"]
        self.assertEqual(self.cli(*better)["model"], "a")
        self.a["leaderboards"]["AA"]["FrontierCode2"]["low"]["score"] = 0.5
        self.assertEqual(self.cli(*better)["model"], "b")
        self.a["leaderboards"]["AA"]["FrontierCode2"]["low"]["score"] = 0.8
        self.b["leaderboards"]["AA"]["FrontierCode2"]["medium"]["score"] = 0.8
        for m, e, usd in ((self.a, "low", 3), (self.b, "medium", 2)):
            m["leaderboards"]["AA"]["Index"] = {
                e: dict(score=30, cost_usd=usd, seconds=10)
            }
        self.assertEqual(self.cli(*args)["model"], "b")
        self.b["specialty_outcomes"] = {"code": {"medium": {"miss": 1, "pass": 0}}}
        self.cli(*args, fail=True)
        self.b["specialty_outcomes"] = {}
        self.b["leaderboards"]["AA"]["Index"]["medium"]["cost_usd"] = None
        self.cli(*args, fail=True)
