"""Offline counterexamples for execution outcomes and explicit launch choices."""

import json
from unittest import TestCase
from unittest.mock import patch

import test_handoff
from test_pipeline import plan


class DispatchTest(TestCase):
    setUp = test_handoff.HandoffTest.setUp
    flow = test_handoff.HandoffTest.flow
    cli = test_handoff.HandoffTest.cli
    init = test_handoff.HandoffTest.init
    record = test_handoff.HandoffTest.record

    def test_routine_high_is_not_a_default_for_a_review_or_a_large_batch(self):
        self.init("review")
        args = ["--host", "t3", "--flow", "@" + str(self.state), "--review-of", "unknown",
                "--focus", "data", "--no-peer", "explicit fixture", "--candidate", "codex", "m"]
        option = {"id": "reasoningEffort", "options": ["low", "medium", "high"]}
        m = dict(name="M", slug="m", tier="workhorse", is_legacy=False, is_meta_router=False,
                 t3_launchable=True, t3_reasoning=option, quota={"selectionWeight": 1})
        data = {"providers": [{"instanceId": "codex", "models": [m]}]}
        with patch.dict(self.entry.__globals__, collect_brief=lambda **kw: data):
            for effort in ("low", "medium"):
                self.assertEqual(self.cli(*args, effort, "--native")["reasoning_effort"], effort)
            for levels in (["low", "medium", "high"], ["low", "high"], ["high"]):
                option["options"] = levels
                bad = [*args, "high", "--effort-reason", "需要审核多份文档 | 核对原文"]
                self.assertIn("--high-risk", self.cli(*bad, fail=True))
                for bad_reason in ("risk | check", "medium risk | check", "无中档 | 对照来源", "有冲突", "复查 | 复查"):
                    self.cli(*args, "high", "--high-risk", "conflict", "--effort-reason", bad_reason, fail=True)
                valid = [*args, "high", "--high-risk", "conflict", "--effort-reason",
                         "medium 可能漏判新旧报告对同一实验的分母冲突 | 从原始清单独立重算两种分母"]
                self.assertEqual(self.cli(*valid, "--native")["reasoning_effort"], "high")
                self.cli(*args, "high", "--high-risk", "explicit", "--effort-reason", "用户指定本轮 high")
                self.cli(*args, "high", "--high-risk", "explicit", "--effort-reason", "user explicitly requested high")
                self.cli(*args, "high", "--high-risk", "explicit", "--effort-reason", "用户未指定 high", fail=True)
                self.cli("--host", "t3", "--flow", "gap", "--candidate", "codex", "m", "high",
                         "--no-peer", "explicit fixture", "--allow-meta", fail=True)
                if "low" in levels:
                    self.cli(*args, "low", "--high-risk", "conflict", fail=True)

    def test_recheck_never_inherits_high_basis_or_forces_high(self):
        self.init("review")
        choice = self.state.with_name("choice.json")
        base = ["--host", "t3", "--flow", "@" + str(self.state), "--review-of", "unknown"]
        option = {"id": "effort", "options": ["medium", "high"]}
        models = [dict(name=s, slug=s, family=s, tier="workhorse", t3_launchable=True, is_legacy=False,
                       is_meta_router=False, t3_reasoning=option, quota={"selectionWeight": weight})
                  for s, weight in (("m", 1), ("peer", 0.9))]
        provider = dict(instanceId="p", auth_confirmed=True, quotaStale=False, models=models)
        data = dict(providers=[provider], t3_receipts_readable=True)
        reason = ["--effort-reason", "medium may mix two definitions | recompute each numerator"]
        with patch.dict(self.entry.__globals__, collect_brief=lambda **kw: data):
            self.cli(*base, "--candidate", "p", "m", "high", "--against", "p", "peer", "medium",
                     "--model-reason", "specialty fit", "--focus", "data", "--high-risk", "conflict",
                     *reason, "--save-choice", choice)
            self.record("reviewer", "prior", "block")
            self.flow("revise", "--version", "r2")
            reuse = [*base, "--reuse-choice", choice, "--effort"]
            self.assertIn("--high-risk", self.cli(*reuse, "high", *reason, fail=True))
            lower = self.cli(*reuse, "medium", "--effort-reason", "only the numerator changed")
            self.assertEqual(lower["options"], {"effort": "medium"})
            self.assertIn("--high-risk", self.cli(
                "--host", "t3", "--flow", "gap", "--focus", "data", "--equivalent",
                "--candidate", "p", "m", "high", "--candidate", "p", "peer", "high", *reason, fail=True))

    def test_quota_failure_preserves_parallel_lane_and_does_not_arbitrate(self):
        self.init("route,isolated")

        def line(actor, lane, status, *args, fail=False):
            return self.flow(
                "record",
                "investigate",
                status,
                "--version",
                "r1",
                "--actor",
                actor,
                "--model",
                actor,
                "--effort",
                "high",
                "--ref",
                "run-" + actor,
                "--lane",
                lane,
                *args,
                fail=fail,
            )

        line("a", "evidence", "running")
        line("b", "alternative", "running")
        line("b", "alternative", "failed", fail=True)
        line("b", "alternative", "block", "--failure", "quota", fail=True)
        out = line("b", "alternative", "failed", "--failure", "quota")
        self.assertEqual(out["remaining_lanes"], ["alternative"])
        self.assertEqual(out["remaining"], 1)
        line("b", "alternative", "pass", "--source-ref", "draft", fail=True)
        line("c", "alternative", "pass", "--source-ref", "alt")
        self.assertEqual(line("a", "evidence", "pass", "--source-ref", "actual")["action"], "compare")
        self.flow("record", "compare", "pass", "--actor", "owner", "--version", "r1", "--ref", "cmp")
        self.assertEqual(self.record("reviewer", "review-1", "block")["action"], "repair")
        s = json.loads(self.state.read_text())
        self.assertEqual(s["events"][1]["failure"], "quota")
        self.assertEqual(plan(s)["action"], "repair")

    def test_missing_evidence_neither_approves_nor_rejects(self):
        self.init("review,external")
        out = self.record("a", "one", "insufficient")
        self.assertEqual(out["action"], "reconcile")
        self.flow("revise", "--version", "r2", fail=True)
        self.record("b", "two", "pass", fail=True)
        self.assertEqual(self.record("a", "one", "pass")["action"], "resolve")

    def test_repeated_service_failures_leave_one_open_review(self):
        self.init("design")
        for actor in ("a", "b"):
            out = self.record(actor, actor, "failed", "r1", "--failure", "network")
            self.assertEqual((out["action"], out["remaining"]), ("crosscheck", 1))
        self.assertEqual(self.record("c", "three", "pass")["action"], "resolve")

    def test_qualified_and_plain_model_cannot_take_two_slots(self):
        self.init("reviews=2")
        for i, name in enumerate(("codex/example-large", "example-large")):
            self.flow(
                "record",
                "crosscheck",
                "pass",
                "--actor",
                str(i),
                "--model",
                name,
                "--effort",
                "high",
                "--version",
                "r1",
                "--ref",
                str(i),
                fail=bool(i),
            )

    def test_qualified_matches_are_provider_aware(self):
        from agent_pipeline import matches_choice

        choice = ["acpRegistry_qoder_cli", "vendor/m", "high"]
        for name in ("qoder/vendor/m", "acpRegistry_qoder_cli/vendor/m", "vendor/m"):
            self.assertTrue(matches_choice(name, "High", choice))
        self.assertFalse(matches_choice("codex/vendor/m", "High", choice))
        self.assertFalse(matches_choice("qoder/vendor/m", "low", choice))

    def test_explicit_timezone_only(self):
        args = [
            "--job",
            "j",
            "--phase",
            "train",
            "--ref",
            "r",
            "--status",
            "running",
            "--at",
            "2024-12-22T01:00:00Z",
        ]
        self.flow("observe", *args, "--due", "2024-12-22T01:30:00", fail=True)
        self.flow("observe", *args, "--due", "2024-12-22T01:30:00+00:00")
        result = self.flow("inspect", "--at", "2024-12-22T01:31:00Z")
        self.assertEqual(result["action"], "reconcile")

    def test_native_projection_and_receipt_check(self):
        self.init("review")
        m = {
            "name": "A",
            "slug": "m",
            "tier": "workhorse",
            "family": "openai-gpt",
            "t3_launchable": True,
            "is_legacy": False,
            "is_meta_router": False,
            "t3_reasoning": {"id": "reasoningEffort", "options": ["medium", "high"]},
            "quota": {"selectionWeight": 1},
        }
        provider = {"instanceId": "codex", "models": [m]}
        args = [
            "--host",
            "t3",
            "--flow",
            "@" + str(self.state),
            "--review-of",
            "unknown",
            "--candidate",
            "codex",
            "m",
            "medium",
            "--routine",
            "2",
            "--focus",
            "code,data",
            "--no-peer",
            "explicit test",
        ]
        with patch.dict(self.entry.__globals__, collect_brief=lambda **kw: {"providers": [provider]}):
            target = self.cli(*args, "--native")
            self.assertEqual(target, {"model": "m", "reasoning_effort": "medium", "fork_turns": "none"})
            with patch.dict(provider, instanceId="other"):
                other = args.copy()
                other[7] = "other"
                self.cli(*other, "--native", fail=True)
        for bad in [{"model": "m"}, dict(target, reasoning_effort="high"), dict(target, model="other")]:
            self.flow(
                "record",
                "crosscheck",
                "pass",
                "--actor",
                "a",
                "--ref",
                "test",
                "--model",
                "m",
                "--effort",
                "medium",
                "--version",
                "r1",
                "--launch",
                json.dumps(bad),
                fail=True,
            )
        result = self.flow(
            "record",
            "crosscheck",
            "pass",
            "--actor",
            "a",
            "--ref",
            "test",
            "--model",
            "codex/m",
            "--effort",
            "medium",
            "--version",
            "r1",
            "--launch",
            json.dumps(target),
        )
        self.assertEqual(result["action"], "resolve")

    def test_reuse_checks_old_identity_but_requires_new_effort(self):
        self.init("design")

        def model(slug):
            return {
                "name": slug,
                "slug": slug,
                "tier": "frontier",
                "family": slug,
                "t3_launchable": True,
                "t3_reasoning": {"id": "reasoningEffort", "options": ["medium", "high", "xhigh"]},
                "quota": {"selectionWeight": 1},
                "benchmark_freshness": "FRESH(1d)",
            }

        provider = {
            "instanceId": "codex",
            "models": [model("m"), model("peer")],
            "auth_confirmed": True,
            "quotaStale": False,
        }
        data = {"providers": [provider], "t3_receipts_readable": True}
        choice = self.state.with_name("choice.json")
        args = ["--host", "t3", "--flow", "@" + str(self.state), "--review-of", "unknown"]
        with patch.dict(self.entry.__globals__, collect_brief=lambda **kw: data):
            self.cli(
                *args,
                "--candidate",
                "codex",
                "m",
                "xhigh",
                "--against",
                "codex",
                "peer",
                "high",
                "--model-reason",
                "specialty match",
                "--effort-reason",
                "conflicting data and constraints",
                "--save-choice",
                choice,
            )
            self.flow(
                "record",
                "crosscheck",
                "block",
                "--actor",
                "peer",
                "--ref",
                "a",
                "--model",
                "codex/m",
                "--effort",
                "xhigh",
                "--version",
                "r1",
            )
            self.flow("revise", "--version", "r2")
            reuse = [*args, "--reuse-choice", choice]
            self.cli(*reuse, fail=True)
            self.cli(*reuse, "--effort", "xhigh", fail=True)
            current = [
                *reuse,
                "--effort",
                "medium",
                "--effort-reason",
                "one bounded field and deterministic test",
            ]
            self.assertEqual(self.cli(*current)["options"], {"reasoningEffort": "medium"})
            s = json.loads(self.state.read_text())
            for bad in ("antigravity/m", "vendor/m"):
                s["events"][0]["model"] = bad
                self.state.write_text(json.dumps(s))
                self.cli(*current, fail=True)
