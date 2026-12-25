"""Offline regressions for receipt writing, revalidation and delayed observation."""

import hashlib
import io
import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from test_pipeline import CLI


class HandoffTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state.json"
        self.entry = runpy.run_path(str(CLI))["main"]

    def cli(self, *args, fail=False):
        with (
            patch.object(sys, "argv", [str(CLI), *map(str, args)]),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            if fail:
                with self.assertRaises(SystemExit) as exc:
                    self.entry()
                self.assertEqual(exc.exception.code, 2)
                return err.getvalue()
            self.assertEqual(self.entry(), 0)
            return json.loads(out.getvalue())

    def flow(self, op, *args, **kw):
        return self.cli("flow", op, self.state, *args, **kw)

    def init(self, facts="training-change,external"):
        return self.flow(
            "init", "--facts", facts, "--task", "example", "--author", "owner", "--version", "r1"
        )

    def record(self, actor, ref, status, version="r1", *extra, **kw):
        return self.flow(
            "record",
            "crosscheck",
            status,
            "--actor",
            actor,
            "--ref",
            ref,
            "--version",
            version,
            "--model",
            "m",
            "--effort",
            "high",
            *extra,
            **kw,
        )

    def test_two_versions_need_arbitration_and_preserve_first_scope(self):
        first = self.init()
        self.assertEqual(self.record("a", "one", "block")["action"], "repair")
        second = self.flow("revise", "--version", "r2")
        self.assertNotEqual(first["scope"], second["scope"])
        self.record("a", "two", "pass", "r2", fail=True)
        self.record("b", "two", "pass", "r1", fail=True)
        self.assertEqual(self.record("b", "two", "block", "r2")["action"], "arbitrate")
        self.flow("revise", "--version", "r3", fail=True)
        self.assertEqual(
            [e["scope"] for e in json.loads(self.state.read_text())["events"]],
            [first["scope"], second["scope"]],
        )

    def test_no_silent_scope_repair(self):
        self.init("design")
        self.record("a", "one", "pass")
        state = json.loads(self.state.read_text())
        state["events"][0]["scope"] = "proposal"
        self.state.write_text(json.dumps(state))
        result = self.cli("--flow", "@" + str(self.state))
        self.assertEqual(result["action"], "reconcile")
        self.assertEqual(result["expected_scope"], result["scope"])
        self.assertEqual(result["receipt_ref"], "one")
        self.flow(
            "record", "resolve", "pass", "--actor", "owner", "--ref", "done", "--version", "r1", fail=True
        )
        self.assertEqual(json.loads(self.state.read_text()), state)

    def test_running_is_idempotent_and_terminal_is_immutable(self):
        self.init("design")
        for _ in range(2):
            self.assertEqual(self.record("a", "one", "running")["action"], "resume")
        self.flow("revise", "--version", "r2", fail=True)
        self.record("b", "one", "pass", fail=True)
        self.record("a", "one", "pass", "r1", "--verdict", "BLOCKED", fail=True)
        self.record("a", "one", "pass", "r1", "--verdict", "APPROVE_WITH_REVISIONS")
        self.record("a", "one", "block", fail=True)
        self.assertEqual(len(json.loads(self.state.read_text())["events"]), 1)
        self.assertEqual(
            self.flow(
                "record", "resolve", "pass", "--actor", "owner", "--ref", "disposition", "--version", "r1"
            )["action"],
            "deliver",
        )

    def test_artifact_and_author(self):
        f = self.state.with_name("bundle")
        f.write_bytes(b"bundle")
        args = ["--facts", "review", "--task", "task", "--author", "a", "--artifact", f]
        self.flow("init", *args)
        self.flow("init", *args, fail=True)
        v = json.loads(self.state.read_text())["version"]
        self.assertEqual(v, "sha256:" + hashlib.sha256(b"bundle").hexdigest())
        self.record("a", "self", "pass", v, fail=True)
        f.write_bytes(b"changed")
        self.flow(
            "record", "crosscheck", "pass", "--artifact", f, "--actor", "other", "--ref", "old", fail=True
        )

    def test_observer_no_repeated_wake_and_late_reconciliation(self):
        def observe(at, status, **kw):
            return self.flow(
                "observe",
                "--job",
                "j",
                "--phase",
                "build",
                "--status",
                status,
                "--at",
                at,
                "--due",
                at + 60,
                "--ref",
                f"log-{at}",
                **kw,
            )

        self.assertEqual(observe(100, "running")["action"], "quiet")
        self.assertEqual(observe(120, "running")["action"], "quiet")
        self.assertEqual(self.flow("inspect", "--at", 181)["action"], "reconcile")
        late = observe(240, "running")
        self.assertEqual(late["action"], "reconcile")
        self.assertEqual(observe(241, "running")["action"], "quiet")
        result = observe(245, "failed")
        self.assertEqual(result["action"], "reconcile")
        self.assertEqual(observe(246, "failed")["action"], "quiet")
        self.assertEqual(
            [e["ref"] for e in self.flow("inspect", "--at", 290)["pending"]], ["log-240", "log-245"]
        )
        self.flow("ack", "--event", result["event"])
        self.assertEqual(
            self.flow("inspect", "--at", 400)["pending"], [{k: v for k, v in late.items() if k != "action"}]
        )
        self.flow("ack", "--event", late["event"])
        self.assertEqual(self.flow("inspect", "--at", 400)["action"], "quiet")
        observe(243, "running", fail=True)
        self.flow(
            "observe",
            "--job",
            "other",
            "--phase",
            "build",
            "--status",
            "running",
            "--at",
            300,
            "--due",
            360,
            "--ref",
            "else",
            fail=True,
        )

    def test_same_second_transitions_have_distinct_acknowledgements(self):
        def report(status):
            return self.flow(
                "observe", "--job", "a", "--phase", "p", "--status", status, "--ref", status, "--due", 160
            )

        with patch("time.time", return_value=100.5):
            self.assertEqual(report("running")["action"], "quiet")
            blocked = report("blocked")
            self.flow("ack", "--event", blocked["event"])
            terminal = report("failed")
            self.assertNotEqual(blocked["event"], terminal["event"])
            self.flow("ack", "--event", blocked["event"], fail=True)
            self.assertEqual(report("failed")["action"], "quiet")
            view = self.flow("inspect")
            self.assertEqual(view["latest"]["status"], "failed")
            self.assertEqual([e["event"] for e in view["pending"]], [terminal["event"]])

    def test_nonterminal_deadline_survives_ack(self):
        for status in ("blocked", "unknown"):
            self.state = self.state.with_name(status + ".json")
            event = self.flow(
                "observe",
                "--job",
                "a",
                "--phase",
                "p",
                "--status",
                status,
                "--ref",
                "old",
                "--at",
                100,
                "--due",
                160,
            )
            self.flow("ack", "--event", event["event"], "--at", 110)
            self.assertEqual(self.flow("inspect", "--at", 500)["action"], "reconcile")

    def test_unknown_before_success_is_not_lost(self):
        args = ["--job", "a", "--phase", "p"]
        unknown = self.flow("observe", *args, "--status", "unknown", "--ref", "e1", "--at", 100)
        done = self.flow("observe", *args, "--status", "succeeded", "--ref", "e2", "--at", 200)
        self.assertEqual(done["action"], "reconcile")
        self.assertEqual(self.flow("ack", "--event", unknown["event"])["action"], "notify")

    def test_reuse_revalidates_and_does_not_reuse_approval(self):
        self.init()
        path = self.state.with_name("choice.json")

        def model(slug):
            return {
                "name": slug,
                "slug": slug,
                "tier": "frontier",
                "family": slug,
                "t3_launchable": True,
                "t3_reasoning": {"id": "effort", "options": ["high"]},
                "quota": {"selectionWeight": 1},
                "benchmark_freshness": "FRESH(1d)",
                "receipts_by_host": {"t3": {}},
            }

        m = model("m")
        provider = {
            "instanceId": "p",
            "models": [m],
            "auth_confirmed": True,
            "quotaStale": False,
        }
        other = model("peer")
        other["name"] = "Peer Display"
        peer = dict(provider, instanceId="acpRegistry_qoder_cli", models=[other])
        data = {"providers": [provider, peer], "t3_receipts_readable": True}
        base = ["--host", "t3", "--flow", "@" + str(self.state), "--review-of", "unknown"]
        fresh = [
            "--candidate",
            "p",
            "m",
            "high",
            "--against",
            "qoder",
            "Peer Display",
            "high",
            "--model-reason",
            "code review",
        ]
        reuse = [*base, "--reuse-choice", path, "--effort", "high", "--effort-reason", "new release risk"]
        with patch.dict(self.entry.__globals__, collect_brief=lambda **kw: data):
            self.cli(
                "--host",
                "t3",
                "--flow",
                "training-change,external",
                "--review-of",
                "unknown",
                *fresh,
                fail=True,
            )
            target = self.cli(*base, *fresh, "--save-choice", path)
            self.cli(*reuse, fail=True)
            self.record("a", "one", "block")
            self.cli(*reuse, fail=True)
            self.flow("revise", "--version", "r2")
            self.assertEqual(self.cli(*reuse), target)
            self.assertEqual(self.cli("--flow", "@" + str(self.state))["action"], "crosscheck")
            self.cli(*reuse, "--candidate", "p", "peer", "high", fail=True)
            for obj, override in [
                (provider, {"quotaStale": True}),
                (provider, {"auth_confirmed": False}),
                (m["quota"], {"selectionWeight": 0}),
                (m, {"t3_launchable": False}),
                (data, {"t3_receipts_readable": False}),
                (m["receipts_by_host"]["t3"], {"auth_failure": "new-fault"}),
                (peer, {"quotaStale": True}),
                (peer, {"auth_confirmed": False}),
                (other, {"benchmark_freshness": "STALE(20d)"}),
                (other["receipts_by_host"]["t3"], {"auth_failure": "peer-fault"}),
                (other["quota"], {"selectionWeight": 0}),
                (other, {"t3_launchable": False}),
            ]:
                with self.subTest(override=override), patch.dict(obj, override):
                    self.cli(*reuse, fail=True)
            contents = json.loads(path.read_text())
            self.assertEqual(contents["against"], ["acpRegistry_qoder_cli", "peer", "high"])
            with patch.dict(other, name="Renamed Peer"):
                self.assertEqual(self.cli(*reuse), target)
            path.write_text(json.dumps(contents).replace("high", "low"))
            self.cli(*reuse, fail=True)

    def test_parallel_and_conditional_review(self):
        self.init("design,reviews=2")
        self.record("a", "one", "running")
        self.flow(
            "record",
            "crosscheck",
            "running",
            "--actor",
            "b",
            "--ref",
            "two",
            "--version",
            "r1",
            "--model",
            "peer",
            "--effort",
            "high",
        )
        self.record("a", "one", "block")
        self.flow("revise", "--version", "r2", fail=True)
        self.flow(
            "record",
            "crosscheck",
            "pass",
            "--actor",
            "b",
            "--ref",
            "two",
            "--version",
            "r1",
            "--model",
            "peer",
            "--effort",
            "high",
        )
        self.assertEqual(self.flow("revise", "--version", "r2")["action"], "crosscheck")

    def test_two_native_writers_do_not_lose_a_seat(self):
        self.init("design,reviews=2")
        self.record("owner", "wrong", "block", fail=True)
        children = [
            subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    str(CLI),
                    "flow",
                    "record",
                    str(self.state),
                    "crosscheck",
                    "pass",
                    "--actor",
                    x,
                    "--ref",
                    "review-" + x,
                    "--version",
                    "r1",
                    "--model",
                    "m" + x,
                    "--effort",
                    "high",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for x in ("a", "b")
        ]
        for child in children:
            _, err = child.communicate(timeout=10)
            self.assertEqual(child.returncode, 0, err)
        self.assertEqual(self.cli("--flow", "@" + str(self.state))["action"], "resolve")
        self.assertEqual(len(json.loads(self.state.read_text())["events"]), 2)

    def test_unknown_requires_reconcile_until_ack(self):
        self.flow(
            "observe", "--job", "j", "--phase", "collect", "--status", "unknown", "--at", 50, "--ref", "log"
        )
        self.assertEqual(self.flow("inspect", "--at", 51)["action"], "reconcile")
        self.flow("ack", "--event", 50)
        self.assertEqual(self.flow("inspect", "--at", 52)["action"], "quiet")
