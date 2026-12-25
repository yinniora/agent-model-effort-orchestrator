"""Adversarial offline checks. Model IDs and scores are synthetic."""

import unittest

import test_items


class WholePoolTest(unittest.TestCase):
    cli = test_items.ItemsTest.cli
    flow = test_items.ItemsTest.flow
    init = test_items.ItemsTest.init

    def setUp(self):
        test_items.ItemsTest.setUp(self)
        self.models.clear()
        self.a = self.add("a", "high", 0.81, 5)
        self.b = self.add("b", "low", 0.80, 0.5)
        self.c = self.add("c", "medium", 0.20, 0.05)
        self.view = ["--host", "t3", "--items", "--json", "--focus", "code"]
        self.launch = ["--host", "t3", "--flow", "gap", "--focus", "code"]
        self.reason = [
            "--model-reason",
            "exact field handling | same fixed acceptance suite",
        ]

    def add(self, name, effort, score, price):
        m = test_items.entry(name, [effort], score)
        if price is not None:
            m["leaderboards"].setdefault("AA", {})["Index"] = {
                effort: dict(score=30, cost_usd=price, seconds=10)
            }
        self.models.append(m)
        return "t3/codex/" + name + "/" + effort

    def test_weak_cheapest_does_not_win_or_hide_the_middle(self):
        self.add("unscored", "low", None, 0.01)
        self.assertEqual(set(self.cli(*self.view)["shortlist"]), {self.a, self.b, self.c})
        self.cli(*self.launch, "--auto", *self.reason, fail=True)

    def test_core_and_review_are_never_auto(self):
        self.init("design")
        for m in self.models:
            m["tier"] = "frontier"
        for facts in (
            "@" + str(self.state),
            "review",
            "quick",
            "solo,gap",
            "progress",
            "uncertain",
        ):
            args = [
                "--host",
                "t3",
                "--flow",
                facts,
                "--focus",
                "code",
                "--auto",
                *self.reason,
            ]
            self.cli(*args, fail=True)
            self.cli(*args, "--review-of", "unknown", fail=True)

    def test_floor_selects_full_pool_without_implicit_tradeoff(self):
        weak = self.add("unknown", "low", None, 0.01)
        for bound, expected in ((0.80, "b"), (0.81, "a")):
            args = [
                *self.launch,
                "--auto",
                "--sufficient",
                f"AA/5.1.1/FrontierCode2={bound}",
                *self.reason,
            ]
            self.assertEqual(self.cli(*args)["model"], expected)
            self.models.reverse()
            self.assertEqual(self.cli(*args)["model"], expected)
            self.cli(*args, "--provider", "codex", fail=True)
            self.cli(*args, "--item", weak, fail=True)

    def test_invalid_or_missing_floors(self):
        args = [*self.launch, "--auto", *self.reason]
        for v in (
            "unknown=1",
            "AA/5.1.1/FrontierCode2=nan",
            "AA/5.1.1/FrontierCode2=0.99",
            "AA/5.1.1/FrontierCode2=-1",
            "AA/5.1.1/HLE-D=0.4",
        ):
            self.cli(*args, "--sufficient", v, fail=True)
        self.cli(
            *args,
            "--focus",
            "data",
            "--sufficient",
            "AA/5.1.1/FrontierCode2=0.8",
            fail=True,
        )

    def test_parent_default_never_changes_score(self):
        args = [*self.view, "--sufficient", "AA/5.1.1/FrontierCode2=0.8"]
        before = self.cli(*args)
        for m in self.models:
            m["t3_reasoning"]["default"] = "max"
        self.data["parent"] = {"reasoningEffort": "max"}
        self.assertEqual(before, self.cli(*args))

    def test_hidden_peer_single_no_peer_legacy_and_subset(self):
        expensive = self.add("d", "xhigh", 0.70, 8)
        for args in (
            ["--item", self.a, "--peer", expensive, *self.reason],
            ["--item", self.a, "--no-peer", "Requested model | Main tool needed"],
            [
                "--candidate",
                "codex",
                "a",
                "high",
                "--against",
                "codex",
                "d",
                "xhigh",
                "--high-risk",
                "coupled",
                "--effort-reason",
                "low may miss recursion | replay parse failures",
                *self.reason,
            ],
        ):
            self.assertIn(self.b, self.cli(*self.launch, *args, fail=True))
            self.cli(
                *self.launch,
                *args,
                "--tradeoff",
                self.c,
                "Unrelated alternative",
                fail=True,
            )
            self.cli(*self.launch, *args, "--tradeoff", self.b, "ok", fail=True)
            target = self.cli(
                *self.launch,
                *args,
                "--tradeoff",
                self.b,
                "Only a handles the nested cycle",
            )
            self.assertEqual(target["model"], "a")
        self.assertEqual(
            self.cli(*self.launch, "--item", self.a, "--peer", self.b, *self.reason)["model"],
            "a",
        )
        self.cli(*self.launch, "--item", self.a, "--item", expensive, *self.reason, fail=True)

    def test_full_pool_has_no_provider_or_default_preselection(self):
        best = self.add("z", "xhigh", 0.83, 0.02)
        self.assertEqual(self.cli(*self.launch, "--auto", *self.reason)["model"], "z")
        self.assertEqual(
            self.cli(*self.launch, "--auto", *self.reason, "--native")["reasoning_effort"],
            "xhigh",
        )
        self.assertEqual(self.cli(*self.view)["recommendation"]["item"], best)
        self.cli(*self.launch, "--item", self.a, "--item", self.b, *self.reason, fail=True)
        self.cli(
            *self.launch,
            "--auto",
            *self.reason,
            "--candidate",
            "codex",
            "a",
            "high",
            fail=True,
        )
        self.cli(*self.launch, "--auto", *self.reason, "--provider", "codex", fail=True)
        self.cli(*self.view, "--provider", "codex", "--recommend", fail=True)
        self.assertIsNone(self.cli(*self.view, "--provider", "codex")["recommendation"]["item"])

    def test_advisory_code_and_cost_gain(self):
        compact = self.cli(*self.view, "--recommend")
        self.assertIsNone(compact["recommendation"]["item"])
        self.assertEqual(compact["total"], 3)
        [edge] = compact["tradeoffs"][self.a]
        self.assertEqual(edge["item"], self.b)
        self.assertEqual(edge["extra_usd"], 4.5)
        self.assertAlmostEqual(edge["gain"]["AA/5.1.1/FrontierCode2"], 0.01)
        for m in self.models:
            m["tier"] = "frontier"
        self.assertIsNone(self.cli(*self.view, "--core")["recommendation"]["item"])
        self.cli(
            *self.view,
            "--core",
            "--sufficient",
            "AA/5.1.1/FrontierCode2=0.8",
            fail=True,
        )

    def test_different_versions_unknown_cost_and_incomparable_tasks(self):
        auto = [*self.launch, "--auto", *self.reason]
        self.cli(*auto, "--sufficient", "AA/0.1/FrontierCode2=0.8", fail=True)
        self.cli(
            *auto,
            "--sufficient",
            "AA/5.1.1/FrontierCode2=0.7",
            "--sufficient",
            "AA/5.1.1/FrontierCode2=0.8",
            fail=True,
        )
        self.add("unpriced", "low", 0.9, None)
        self.cli(*auto, fail=True)
        self.cli(*auto, "--sufficient", "AA/5.1.1/FrontierCode2=0.8", fail=True)
        self.models[0]["leaderboards"]["AA"]["HLE-D"] = {"high": {"score": 0.75}}
        self.models[1]["leaderboards"]["AA"]["HLE-D"] = {"low": {"score": 0.85}}
        self.cli(*auto, "--focus", "reasoning", fail=True)
        self.assertEqual(
            self.cli(
                *auto,
                "--focus",
                "reasoning",
                "--sufficient",
                "AA/5.1.1/FrontierCode2=0.8",
                "--sufficient",
                "AA/5.1.1/HLE-D=0.8",
            )["model"],
            "b",
        )

    def test_exclude_unavailable_probe_miss_and_reserved(self):
        for name in ["miss", "blocked", "probe", "reserved"]:
            self.add(name, "medium", 0.92, 0.01)
        self.models[3]["specialty_outcomes"] = {"code": {"medium": {"miss": 1}}}
        self.models[4]["quota"] = dict(pool="blocked", selectionWeight=0, pressure="blocked")
        self.models[5]["receipts_by_host"] = {"t3": {"auth_failure": "stale login"}}
        floor = ["--sufficient", "AA/5.1.1/FrontierCode2=0.8"]
        view = self.cli(*self.view, *floor)
        self.assertEqual(
            set(view["excluded"].values()),
            {"miss", "exhausted", "probe", "below: AA/5.1.1/FrontierCode2"},
        )
        self.init("workers=2")
        self.flow(
            "record",
            "dispatch",
            "running",
            "--actor",
            "other",
            "--ref",
            "prior",
            "--model",
            "reserved",
            "--effort",
            "medium",
            "--version",
            "r1",
        )
        target = self.cli(
            "--host",
            "t3",
            "--flow",
            "@" + str(self.state),
            "--focus",
            "code",
            "--auto",
            *self.reason,
            *floor,
        )
        self.assertEqual(target["model"], "b")
        self.cli(
            "--host",
            "t3",
            "--flow",
            "probe-required,gap",
            "--focus",
            "code",
            "--auto",
            *self.reason,
            *floor,
            fail=True,
        )

    def test_local_pass_needs_matched_contract(self):
        for m in self.models:
            e = m["reasoning"]["options"][0]
            m["specialty_outcomes"] = {
                "code": {e: {"pass": 1, "proofs": ["a" * 64 if e != "medium" else "b" * 64]}}
            }
        self.cli(*self.launch, "--auto", *self.reason, fail=True)
        self.cli(
            *self.launch,
            "--item",
            self.a,
            "--item",
            self.b,
            "--equivalent",
            *self.reason,
            fail=True,
        )
        result = self.cli(
            *self.launch,
            "--auto",
            *self.reason,
            "--sufficient",
            "local/code=" + "a" * 64,
        )
        self.assertEqual(result["model"], "b")
        self.models[1]["specialty_outcomes"]["code"]["low"]["miss"] = 1
        result = self.cli(
            *self.launch,
            "--auto",
            *self.reason,
            "--sufficient",
            "local/code=" + "a" * 64,
        )
        self.assertEqual(result["model"], "a")

    def test_renewed_review_cannot_reuse_a_tradeoff(self):
        self.init("review")
        choice = self.state.with_name("choice.json")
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
        self.cli(
            *base,
            "--focus",
            "code",
            "--item",
            self.a,
            "--peer",
            self.c,
            *self.reason,
            "--tradeoff",
            self.b,
            "This request requires a unique parser",
            "--save-choice",
            choice,
        )
        self.flow(
            "record",
            "crosscheck",
            "block",
            "--actor",
            "rev",
            "--ref",
            "prior",
            "--model",
            "a",
            "--effort",
            "high",
            "--version",
            "r1",
        )
        self.flow("revise", "--version", "r2")
        cmd = [
            *base,
            "--reuse-choice",
            choice,
            "--effort",
            "high",
            "--effort-reason",
            self.reason[1],
        ]
        self.assertIn(self.b, self.cli(*cmd, fail=True))
        self.assertEqual(
            self.cli(*cmd, "--tradeoff", self.b, "Revised parser still needs recursion")["model"],
            "a",
        )

    def test_no_vacuous_promotion_or_unknown_price_tiebreak(self):
        self.models[0]["specialty_outcomes"] = {"code": {"high": {"pass": 1}}}
        self.models[1]["leaderboards"] = {}
        self.models[2]["leaderboards"] = {}
        self.cli(*self.launch, "--auto", *self.reason, fail=True)
        self.models[0]["specialty_outcomes"] = {}
        self.models[0]["leaderboards"]["AA"].pop("Index")
        self.cli(*self.launch, "--auto", *self.reason, fail=True)

    def test_same_pool_fixed_versus_none_and_task_proof(self):
        fixed = test_items.entry("fixed", [])
        fixed["specialty_outcomes"] = {"code": {"-": {"pass": 1, "proofs": ["e" * 64]}}}
        self.models.append(fixed)
        view = self.cli(*self.view, "--sufficient", "local/code=" + "e" * 64)
        self.assertEqual(view["eligible"], ["t3/codex/fixed/-"])
        self.assertIsNone(view["recommendation"]["item"])
        self.assertEqual(
            self.cli(
                *self.launch,
                "--item",
                "t3/codex/fixed/-",
                "--peer",
                self.a,
                *self.reason,
            )["options"],
            {},
        )

    def test_gates_for_legacy_and_multi(self):
        # The available but more expensive peer cannot substitute for the missing cheaper one.
        self.add("other", "medium", 0.30, 10)
        self.cli(
            "--host",
            "t3",
            "--flow",
            "gap",
            "--candidate",
            "codex",
            "b",
            "low",
            "--against",
            "codex",
            "other",
            "medium",
            *self.reason,
            fail=True,
        )
        self.cli(*self.launch, "--item", self.a, "--item", self.c, *self.reason, fail=True)
        self.cli(*self.launch, "--auto", *self.reason, "--review-of", "unknown", fail=True)
        self.cli(
            *self.launch,
            "--auto",
            *self.reason,
            "--no-peer",
            "only one compatible tool",
            fail=True,
        )
        self.cli(*self.launch, "--auto", *self.reason, "--sample-only", fail=True)
        self.cli(
            *self.launch,
            "--auto",
            *self.reason,
            "--native",
            "--provider",
            "codex",
            fail=True,
        )

    def test_qualification_still_respects_conserve_and_auth(self):
        for m in self.models:
            m["quota"]["pressure"] = "conserve"
        floor = ["--sufficient", "AA/5.1.1/FrontierCode2=0.8"]
        self.cli(*self.launch, "--auto", *self.reason, *floor, fail=True)
        self.models[0]["quota"] = dict(pool="other", selectionWeight=0.7, pressure="normal")
        self.assertEqual(self.cli(*self.launch, "--auto", *self.reason, *floor)["model"], "a")
        self.data["providers"][0]["auth_status"] = "unauthenticated"
        self.cli(*self.launch, "--auto", *self.reason, *floor, fail=True)

    def test_focus_proof_digest_is_checked_when_requested(self):
        import hashlib
        import os
        from unittest.mock import patch

        path = self.state.with_name("artifact.txt")
        path.write_text("pass")
        proof = hashlib.sha256(path.read_bytes()).hexdigest()
        api = self.entry.__globals__
        receipt = dict(
            host="t3",
            provider="codex",
            model="a",
            effort="high",
            origin="native",
            status="completed",
            ref="run",
        )
        with patch.dict(api, OUTCOMES=self.state.with_name("outcomes.jsonl")):
            api["record_outcomes"](
                self.data,
                [["codex", "a", "high", "code", "pass", str(path)]],
                "test",
                [receipt],
            )

            def get():
                return api["load_outcomes"]("t3", proofs={proof})[("codex", "a")]["code"]["high"]

            self.assertIn(proof, get()["proofs"])
            stamp = path.stat()
            path.write_text("edit")
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            self.assertNotIn("proofs", get())

    def test_recommendation_is_advisory_for_review(self):
        self.add("specialist", "medium", 0.85, 0.02)
        record = self.cli(*self.view, "--recommend", "--review-of", "unknown")
        self.assertEqual(record["recommendation"], {"item": None, "reason": "advisory only"})
        self.cli(
            *self.view,
            "--recommend",
            "--review-of",
            "unknown",
            "--sufficient",
            "AA/5.1.1/FrontierCode2=0.8",
            fail=True,
        )

    def test_explicit_override_and_pressure_are_separate(self):
        self.models[0]["quota"] = dict(pool="codex", selectionWeight=0.5, pressure="conserve")
        self.models[1]["quota"] = dict(pool="codex", selectionWeight=0.5, pressure="conserve")
        self.models.pop()
        peer = test_items.entry("outside", ["high"], 0.77)
        peer["quota"]["pool"] = "outside"
        peer["leaderboards"]["AA"]["Index"] = {"high": {"cost_usd": 6, "seconds": 9}}
        self.data["providers"].append(dict(instanceId="outside", models=[peer]))
        args = [*self.launch, "--item", self.a, *self.reason]
        self.cli(*args, "--peer", self.b, fail=True)
        self.cli(*args, "--peer", "t3/outside/outside/high", fail=True)
        self.assertEqual(
            self.cli(
                *args,
                "--peer",
                "t3/outside/outside/high",
                "--tradeoff",
                self.b,
                "Nested types need additional verification",
            )["model"],
            "a",
        )

    def test_no_grade_for_unsupported_fixed_effort_or_wrong_source(self):
        self.models.clear()
        model = test_items.entry("locked", [])
        model["leaderboards"] = {"AA": {"FrontierCode2": {"?": {"score": 1}, "high": {"score": 1}}}}
        self.models.append(model)
        self.cli(
            *self.launch, "--auto", "--sufficient", "AA/5.1.1/FrontierCode2=0.8", *self.reason, fail=True
        )
        self.assertEqual(self.cli(*self.view, "--recommend")["eligible_count"], 0)

    def pair(self, *, same=True, mixed_pressure=False):
        self.models.clear()
        left = self.add("one", "medium", 0.80 if same else 0.2, 1)
        right = self.add("two", "medium", 0.80, 2)
        self.models[0]["quota"].update(
            pool="first",
            pressure="conserve" if mixed_pressure else "normal",
            selectionWeight=0.5 if mixed_pressure else 0.99,
        )
        self.models[1]["quota"].update(pool="second", pressure="normal", selectionWeight=0.95)
        return [
            ["--item", left, "--item", right, "--equivalent"],
            [
                "--candidate",
                "codex",
                "one",
                "medium",
                "--candidate",
                "codex",
                "two",
                "medium",
                "--equivalent",
            ],
        ]

    def test_equal_quality_respects_pressure_for_both_entry_points(self):
        for mode in self.pair(mixed_pressure=True):
            with self.subTest(mode=mode[0]):
                self.assertEqual(self.cli(*self.launch, *mode, *self.reason)["model"], "two")
        for mode in self.pair():
            self.models[0]["quota"]["selectionWeight"] = 0.95
            self.assertEqual(self.cli(*self.launch, *mode, *self.reason)["model"], "one")

    def test_legacy_weak_or_unrelated_pass_cannot_claim_equivalence(self):
        for mode in self.pair(same=False):
            with self.subTest(mode=mode[0]):
                self.cli(*self.launch, *mode, *self.reason, fail=True)
        for mode in self.pair():
            for m in self.models:
                m["leaderboards"] = {}
                m["specialty_outcomes"] = {"code": {"medium": {"pass": 1}}}
            with self.subTest(pass_only=mode[0]):
                self.cli(*self.launch, *mode, *self.reason, fail=True)

    def test_omitted_stronger_item_even_if_expensive_or_unpriced(self):
        for price in (5, None):
            for mode in self.pair():
                if len(self.models) == 2:
                    self.add("strong", "high", 0.9, price)
                with self.subTest(price=price, mode=mode[0]):
                    self.cli(*self.launch, *mode, *self.reason, fail=True)
            modes = self.pair(same=False)
            self.add("strong", "high", 0.9, price)
            with self.subTest(price=price, mode="strict"):
                self.cli(*self.launch, *modes[0][:-1], *self.reason, fail=True)

    def test_peer_extra_metric_does_not_hide_better_comparison(self):
        self.models[1]["leaderboards"]["AA"]["Index"]["low"]["score"] = 50
        for model, effort, score in zip(self.models, ("high", "low", "medium"), (0.84, 0.80, 0.2)):
            model["leaderboards"]["AA"]["HLE-D"] = {effort: dict(score=score)}
            if effort != "low":
                model["leaderboards"]["AA"].pop("Index")
                model["leaderboards"]["AA"]["Index"] = {
                    effort: dict(cost_usd=5 if effort == "high" else 0.05)
                }
        # The cheaper strong peer also reports a second metric for the same focus.
        args = ["--host", "t3", "--flow", "gap", "--focus", "reasoning", "--item", self.a, *self.reason]
        self.cli(*args, "--peer", self.c, fail=True)
        self.cli(*args, "--peer", self.c, "--tradeoff", self.c, "weak case", fail=True)
        self.assertEqual(self.cli(*args, "--peer", self.b)["model"], "a")

    def test_superset_and_tied_comparator_are_projected_on_primary_metrics(self):
        # One peer is more expensive than a tied peer. Its additional results are irrelevant.
        tied = self.add("tied", "medium", 0.80, 1)
        self.cli(*self.launch, "--item", self.a, "--peer", tied, *self.reason, fail=True)
        self.assertEqual(
            self.cli(*self.launch, "--item", self.a, "--peer", self.b, *self.reason)["model"], "a"
        )

    def test_missing_legacy_focus_does_not_merge_unrelated_metrics(self):
        self.models[1]["leaderboards"]["AA"].pop("Index")
        self.models[1]["leaderboards"]["AA"]["Index"] = {"low": dict(cost_usd=0.5, seconds=10)}
        self.cli(
            "--host",
            "t3",
            "--flow",
            "gap",
            "--candidate",
            "codex",
            "a",
            "high",
            "--against",
            "codex",
            "c",
            "medium",
            "--high-risk",
            "explicit",
            "--effort-reason",
            "user requested high",
            *self.reason,
            fail=True,
        )
        self.models[2]["leaderboards"]["AA"]["FrontierCode2"]["medium"]["score"] = 0.9
        self.models[2]["leaderboards"]["AA"]["Index"]["medium"]["cost_usd"] = 9
        args = [
            "--host",
            "t3",
            "--flow",
            "gap",
            "--candidate",
            "codex",
            "c",
            "medium",
            "--against",
            "codex",
            "b",
            "low",
            *self.reason,
        ]
        self.assertIn("--focus", self.cli(*args, fail=True))

    def test_legacy_pair_cannot_hide_a_better_unpriced_outsider(self):
        modes = self.pair()
        self.add("stronger", "high", 0.99, None)
        self.cli(*self.launch, *modes[1], *self.reason, fail=True)
        self.models[0]["leaderboards"]["AA"]["FrontierCode2"]["medium"]["score"] = 0.65
        self.models[0]["leaderboards"]["AA"]["Index"]["medium"]["cost_usd"] = 4
        self.cli(*self.launch, *modes[0][:-1], *self.reason, fail=True)
