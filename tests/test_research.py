"""Frozen counterexamples for pre-decision research. No network or real dispatch."""

import json
import unittest

import test_handoff
from test_pipeline import parse_flow, plan


class ResearchTest(unittest.TestCase):
    setUp = test_handoff.HandoffTest.setUp
    flow = test_handoff.HandoffTest.flow
    init = test_handoff.HandoffTest.init
    cli = test_handoff.HandoffTest.cli

    def record(self, stage, who, status="pass", *options, fail=False):
        return self.flow(
            "record",
            stage,
            status,
            "--actor",
            who,
            "--ref",
            stage + "-" + who,
            "--version",
            "r1",
            "--model",
            "model-" + who,
            "--effort",
            "high",
            *options,
            fail=fail,
        )

    def line(self, who, lane, status="pass", **kwargs):
        options = ["--lane", lane]
        if status == "pass":
            options.extend(["--source-ref", "raw-" + who])
        return self.record("investigate", who, status, *options, **kwargs)

    def test_boundary(self):
        for facts, action in [
            ("quick", "direct"),
            ("script", "script"),
            ("review", "crosscheck"),
            ("design", "crosscheck"),
            ("tradeoff", "crosscheck"),
            ("critical-change", "crosscheck"),
            ("engineering", "independent_design"),
            ("research,solo", "hold"),
            ("route,unavailable", "hold"),
            ("design,tradeoff", "investigate"),
            ("algorithm,tradeoff,pressure", "investigate"),
        ]:
            with self.subTest(facts=facts):
                self.assertEqual(plan(parse_flow(facts))["action"], action)
        self.assertEqual(plan(parse_flow("route"))["core"], "design")
        self.assertIsNone(plan(parse_flow("research"))["core"])

    def test_blocked_design_is_not_reused_even_with_fixed_spec(self):
        self.flow(
            "init",
            "--facts",
            "engineering",
            "--task",
            "eng",
            "--author",
            "owner",
            "--version",
            "r1",
            "--spec",
            "frozen",
        )
        self.record("independent_design", "reviewer", "block", "--verdict", "REVISE")
        self.assertEqual(self.flow("revise", "--version", "r2")["action"], "independent_design")
        for actor in ("reviewer", "fresh"):
            result = self.flow(
                "record",
                "independent_design",
                "block",
                "--version",
                "r2",
                "--actor",
                actor,
                "--ref",
                "second",
                "--model",
                "m",
                "--effort",
                "high",
                fail=actor == "reviewer",
            )
        self.assertEqual(result["action"], "arbitrate")

    def test_missing_source_cannot_be_hidden_by_a_sibling(self):
        for status in ("unknown", "block"):
            self.state = self.state.with_name(status + ".json")
            self.init("route")
            self.line("a", "evidence", "running")
            self.line("b", "alternative", status)
            before = self.state.read_bytes()
            self.record("investigate", "a", "pass", "--lane", "evidence", fail=True)
            self.assertEqual(self.state.read_bytes(), before)
            self.line("a", "evidence")
            if status == "unknown":
                self.assertEqual(self.line("b", "alternative")["action"], "compare")
            else:
                self.assertEqual(self.flow("revise", "--version", "r2")["action"], "investigate")

    def test_lead_does_not_probe_itself_or_exempt_workers(self):
        for owner_first in (False, True):
            self.state = self.state.with_name(str(owner_first) + ".json")
            result = self.init("route,workers=1,probe-required")
            self.assertEqual(result["action"], "probe")
            self.line("peer", "alternative", fail=True)
            if owner_first:
                self.assertEqual(self.line("owner", "evidence")["action"], "probe")
            data = json.loads(self.state.read_text())
            data["probes"] = [
                {
                    "challenge": "demo",
                    "ref": "sample",
                    "origin": "native",
                    "status": "pass",
                    "stage": "investigate",
                    "scope": result["scope"],
                    "model": "model-peer",
                }
            ]
            self.state.write_text(json.dumps(data))
            self.line("peer", "alternative", fail=True)
            result = self.record(
                "investigate",
                "peer",
                "pass",
                "--lane",
                "alternative",
                "--source-ref",
                "rows",
                "--probe-ref",
                "sample",
            )
            if not owner_first:
                self.assertFalse(result["delegate"])
                result = self.line("owner", "evidence")
            self.assertEqual(result["action"], "compare")
        self.state = self.state.with_name("isolated.json")
        self.init("research,isolated,probe-required")
        self.line("owner", "evidence", fail=True)

    def test_parallel_research_cannot_be_closed_by_a_draft_review(self):
        result = self.init("design,tradeoff")
        self.assertEqual(result["remaining"], 2)
        self.record("crosscheck", "outsider", fail=True)
        self.assertEqual(self.line("owner", "evidence", "running")["remaining_lanes"], ["alternative"])
        self.line("other", "evidence", fail=True)
        self.assertEqual(self.line("other", "alternative", "running")["action"], "resume")
        self.assertEqual(self.line("other", "alternative")["action"], "resume")
        self.assertEqual(self.line("owner", "evidence")["action"], "compare")
        self.record("crosscheck", "outsider", fail=True)
        self.assertEqual(self.record("compare", "owner")["action"], "crosscheck")
        self.record("crosscheck", "other", fail=True)
        self.assertEqual(self.record("crosscheck", "outsider")["action"], "resolve")
        self.assertEqual(self.record("resolve", "owner")["action"], "deliver")

    def test_unresolved_conflict_gets_a_fresh_decision(self):
        self.init("route,conflict,gap,external")
        self.line("owner", "evidence", fail=True)
        self.line("a", "evidence")
        self.line("b", "alternative")
        self.record("compare", "owner")
        self.assertEqual(self.record("crosscheck", "critic")["action"], "adjudicate")
        for actor in ("a", "b", "owner", "critic"):
            self.record("adjudicate", actor, fail=True)
        self.assertEqual(self.record("adjudicate", "judge")["action"], "resolve")
        self.assertEqual(self.record("resolve", "owner")["action"], "preflight")

    def test_explicit_slots_and_source_proof(self):
        self.init("research,workers=3")
        self.line("owner", "evidence", fail=True)
        self.record("investigate", "a", "pass", "--lane", "evidence", fail=True)
        self.line("a", "evidence")
        self.line("b", "related-work")
        self.line("c", "more-of-same", fail=True)
        self.assertEqual(self.line("c", "alternative")["action"], "compare")

    def test_single_requested_worker_leaves_owner_slot(self):
        self.init("research,workers=1")
        self.assertFalse(self.line("peer", "alternative")["delegate"])
        self.line("extra", "evidence", fail=True)
        self.assertEqual(self.line("owner", "evidence")["action"], "compare")

    def test_engineering_needs_independent_acceptance(self):
        self.init("engineering")
        self.record("independent_design", "planner")
        self.record("settle_design", "owner")
        self.record("implement", "builder")
        self.record("verify", "owner")
        for actor in ("owner", "planner", "builder"):
            self.record("acceptance", actor, fail=True)
        self.assertEqual(self.record("acceptance", "fresh")["action"], "resolve")

    def test_conditional_pass_requires_resolution(self):
        self.init("algorithm")
        self.assertEqual(
            self.record("crosscheck", "reviewer", "pass", "--verdict", "PASS_WITH_REVISIONS")["action"],
            "resolve",
        )
        self.assertEqual(self.cli("--flow", "@" + str(self.state))["action"], "resolve")

    def test_research_does_not_replace_engineering_acceptance(self):
        self.init("research,engineering,gap")
        self.line("a", "evidence")
        self.line("b", "alternative")
        for stage, actor in [
            ("compare", "owner"),
            ("crosscheck", "critic"),
            ("adjudicate", "judge"),
            ("settle_design", "owner"),
            ("dispatch", "engineer"),
            ("verify", "owner"),
        ]:
            self.record(stage, actor)
        for who in ("a", "critic", "judge", "engineer"):
            self.record("acceptance", who, fail=True)
        self.assertEqual(self.record("acceptance", "new")["action"], "resolve")

    def test_blocked_parallel_branch_cannot_erase_other_running_task(self):
        self.init("route,isolated")
        self.line("a", "alternative", "running")
        self.line("b", "evidence", "running")
        self.assertEqual(self.line("a", "alternative", "block")["action"], "repair")
        self.flow("revise", "--version", "r2", fail=True)
        self.assertEqual(self.line("b", "evidence")["action"], "repair")
        self.assertEqual(self.flow("revise", "--version", "r2")["action"], "investigate")

    def test_early_dispatch_without_checkpoint_is_rejected(self):
        err = self.cli(
            "--flow",
            "research",
            "--host",
            "t3",
            "--routine",
            "2",
            "--candidate",
            "p",
            "m",
            "medium",
            fail=True,
        )
        self.assertIn("--flow @FILE", err)

    def test_revise_requires_a_record_and_is_not_an_approval(self):
        self.init("algorithm")
        self.flow("revise", "--version", "r2", fail=True)
        self.record("crosscheck", "peer", "pass", "--verdict", "REVISE", fail=True)
        self.flow("revise", "--version", "r2", fail=True)
        self.assertEqual(
            self.record("crosscheck", "peer", "block", "--verdict", "REVISE")["action"], "repair"
        )
        self.assertEqual(self.flow("revise", "--version", "r2")["action"], "crosscheck")

    def test_numeric_discrepancy_is_not_for_a_model_to_vote_on(self):
        self.init("route,quantitative")
        self.line("a", "evidence")
        self.line("b", "alternative")
        self.record("compare", "owner", fail=True)
        sheet = self.state.with_name("rows.json")
        row = {
            "source": "raw-a",
            "field": "clip",
            "window": "1-2",
            "unit": "percent",
            "values": [10, 20],
            "mean": 15,
            "max": 20,
        }
        for bad in (
            {"max": 14},
            {"max": 18},
            {"mean": 12},
            {"source": "other"},
            {"values": []},
            {"mean": float("nan")},
            {"unit": ""},
        ):
            sheet.write_text(json.dumps([dict(row, **bad)]))
            self.record("compare", "owner", "pass", "--metrics", sheet, fail=True)
        sheet.write_text(json.dumps([row]))
        self.assertEqual(self.record("compare", "owner", "pass", "--metrics", sheet)["action"], "crosscheck")
        data = json.loads(self.state.read_text())
        self.assertTrue(data["events"][-1]["metrics_hash"].startswith("sha256:"))
        data["events"][0]["source_ref"] = "altered"
        self.assertNotEqual(plan(data)["action"], "crosscheck")
