"""Frozen routing decisions plus adversarial transition and CLI tests. No dispatch."""
import hashlib
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import runpy

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/agent-model-brief"
sys.path.insert(0, str(ROOT / "bin"))
from agent_pipeline import plan, parse_flow


def state(signals):
    return dict(parse_flow(signals), task="task-a", authors=["owner"], version="r1", events=[])


def add(s, stage, actor="owner", status="pass", model=None):
    decision = plan(s)
    event = dict(stage=stage, actor=actor, ref=f"evidence-{len(s['events'])}",
                 version=s["version"], scope=decision["receipt_scope"], status=status)
    if model:
        event["model"] = model
    s["events"].append(event)
    return event


class FlowTest(unittest.TestCase):
    def test_actor_history_survives_scope_changes(self):
        for change in ("external", "conflict", "workers=2"):
            with self.subTest(change=change):
                s = state("workers=1,review")
                add(s, "dispatch", "bob", model="x")
                add(s, "verify", "bob")
                s["version"] = "r2"
                if change == "workers=2":
                    s["facts"].remove("workers=1")
                s["facts"].append(change)
                add(s, "dispatch", "carol", model="y")
                if change == "workers=2":
                    add(s, "dispatch", "dan", model="z")
                add(s, "verify", "carol")
                add(s, "crosscheck", "bob")
                self.assertEqual(plan(s)["action"], "hold")
                s["events"][-1]["actor"] = "fresh"
                self.assertEqual(plan(s)["action"], "resolve")

    def test_external_adds_preflight_without_reissuing_review(self):
        s = state("conflict")
        add(s, "crosscheck", "peer")
        s["facts"].extend(["external", "solo"])
        self.assertEqual(plan(s)["action"], "resolve")
        add(s, "resolve")
        self.assertEqual(plan(s)["action"], "preflight")
        s["facts"].append("uncertain")
        self.assertEqual(plan(s)["action"], "reconcile")

    def test_same_artifact_changed_review_contract_requires_reconciliation(self):
        s = state("conflict")
        add(s, "crosscheck", "peer")
        s["facts"].append("reviews=2")
        self.assertEqual(plan(s)["action"], "reconcile")
        self.assertFalse(plan(s).get("delegate"))

    def test_archived_actors_and_removed_stages(self):
        s = state("gap,review")
        add(s, "dispatch", "old-worker")
        add(s, "verify", "owner")
        s["facts"] = ["review"]
        self.assertEqual(plan(s)["action"], "reconcile")
        s["version"] = "r2"
        add(s, "crosscheck", "old-worker")
        self.assertEqual(plan(s)["action"], "hold")
        s["prior_actors"] = ["old-worker"]
        s["events"] = s["events"][2:]
        self.assertEqual(plan(s)["action"], "hold")
        s["events"][0]["actor"] = "new-reviewer"
        self.assertEqual(plan(s)["action"], "resolve")
        s["prior_actors"] = "old-worker"
        with self.assertRaises(ValueError):
            plan(s)

    def test_frozen_cases(self):
        f = Path(__file__).with_name("pipeline_cases.json")
        self.assertEqual(hashlib.sha256(f.read_bytes()).hexdigest(),
                         "460e75ee91e5b435efd555d3c0b23a507e666f1c43e580e0df6809f9b4c977fb")
        for name, _, facts, expected in json.loads(f.read_text()):
            with self.subTest(case=name):
                self.assertEqual(plan(parse_flow(facts))["action"], expected)

    def test_project(self):
        s = state("product,ui,delivery,external")
        s["spec"] = "req1"
        for step, who in [("independent_design","designer"),("settle_design","owner"),
                          ("implement","builder"),("verify","owner")]:
            self.assertEqual(plan(s)["action"],step)
            add(s,step,who)
        for who in ["owner","designer","builder"]:
            add(s,"acceptance",who)
            self.assertEqual(plan(s)["action"],"hold")
            s["events"].pop()
        add(s,"acceptance","reviewer")
        self.assertEqual(plan(s)["action"],"resolve")
        add(s,"resolve")
        self.assertEqual(plan(s)["action"],"preflight")
        add(s,"preflight")
        self.assertEqual(plan(s)["action"],"handoff")
        s["version"]="r2"
        self.assertEqual(plan(s)["action"],"implement")
        s["spec"]="req2"
        self.assertEqual(plan(s)["action"],"independent_design")

    def test_isolation_and_partial_completion(self):
        s = state("workers=3,reviews=2,pressure")
        add(s,"dispatch","a",model="first")
        running=add(s,"dispatch","b","running","second")
        self.assertEqual(plan(s)["remaining"],1)
        add(s,"dispatch","c",model="third")
        self.assertEqual(plan(s)["action"],"resume")
        running["status"]="pass"
        self.assertEqual(plan(s)["action"],"verify")
        add(s,"verify")
        add(s,"crosscheck","reviewer",model="m")
        self.assertEqual(plan(s)["remaining"],1)
        other=add(s,"crosscheck","other",model="m")
        self.assertEqual(plan(s)["action"],"hold")
        other["model"]="n"
        self.assertEqual(plan(s)["action"],"resolve")
        add(s,"resolve")
        self.assertEqual(plan(s)["action"],"deliver")

    def test_stale_receipts_and_no_retries(self):
        s=state("training-change,external")
        first=add(s,"crosscheck","a","unknown")
        s["version"]="r2"
        self.assertEqual(plan(s)["action"],"reconcile")
        first["status"]="pass"
        self.assertEqual(plan(s)["action"],"crosscheck")
        first["status"]="block"
        add(s,"crosscheck","b","block")
        self.assertEqual(plan(s)["action"],"arbitrate")
        s["version"]="r3"
        self.assertEqual(plan(s)["action"],"arbitrate")
        s=state("conflict")
        add(s,"crosscheck","a","block")
        add(s,"crosscheck","b","pass")
        self.assertEqual(plan(s)["action"],"repair")

    def test_fail_closed(self):
        for value in ("","unknown","workers=0","workers=2,workers=4","design,algorithm","progress,review"):
            with self.assertRaises(ValueError):
                plan(parse_flow(value))
        s=state("conflict")
        add(s,"resolve")
        self.assertEqual(plan(s)["action"],"hold")
        s["events"][0].pop("ref")
        with self.assertRaises(ValueError):
            plan(s)
        with self.assertRaises(ValueError):
            plan({"facts":["quick"], "typo":1})

    def test_policy_governance(self):
        self.assertEqual(plan(parse_flow("policy-change"))["action"], "observe")
        for basis in ("explicit", "counterexample", "recurring"):
            s = state(f"policy-change,{basis}")
            for stage, actor in [("independent_design", "alt"), ("settle_design", "owner"),
                                 ("implement", "owner"), ("verify", "tests"),
                                 ("acceptance", "independent"), ("resolve", "owner")]:
                self.assertEqual(plan(s)["action"], stage)
                add(s, stage, actor)
            self.assertEqual(plan(s)["action"], "deliver")
            s["events"][3]["status"] = "block"
            self.assertEqual(plan(s)["action"], "repair")

    def test_resume_before_availability_and_recheck_in_fresh_context(self):
        s = state("conflict")
        old = add(s, "crosscheck", "a", "running")
        s["facts"].append("unavailable")
        self.assertEqual(plan(s)["action"], "resume")
        old["status"] = "pass"
        self.assertEqual(plan(s)["action"], "resolve")
        old["status"] = "block"
        s["version"] = "r2"
        self.assertEqual(plan(s)["action"], "hold")
        s["facts"].remove("unavailable")
        add(s, "crosscheck", "a")
        self.assertEqual(plan(s)["action"], "hold")
        s["events"][-1]["actor"] = "b"
        self.assertEqual(plan(s)["action"], "resolve")

    def test_project_role_and_capability_are_distinct(self):
        plain = plan(parse_flow("product,data"))
        core = plan(parse_flow("product,data,design"))
        self.assertEqual(plain["action"], core["action"])
        self.assertIsNone(plain["core"])
        self.assertEqual(core["core"], "design")

    def test_receipt_identity(self):
        s = state("workers=2,reviews=2")
        a = add(s, "dispatch", "a", model="x")
        b = add(s, "dispatch", "b", model="y")
        with patch.dict(a, actor="owner"):
            self.assertEqual(plan(s)["action"], "hold")
        for field, bad in [("ref", a["ref"]), ("actor", "a "), ("model", ""), ("extra", "x")]:
            with self.subTest(field=field), patch.dict(b, {field: bad}), self.assertRaises(ValueError):
                plan(s)
        add(s, "verify")
        add(s, "crosscheck", "a", model="z")
        self.assertEqual(plan(s)["action"], "hold")

    def test_no_implicit_escalation(self):
        for signals in ("quick", "script", "pressure", "separable", "progress", "external,script"):
            self.assertFalse(plan(parse_flow(signals)).get("delegate"))
        for signals in ("gap,solo", "causal,unavailable", "workers=3,solo", "ui,data,unavailable"):
            self.assertEqual(plan(parse_flow(signals))["action"], "hold")
        self.assertEqual(plan(parse_flow("script,conflict"))["stages"], ["script","crosscheck","resolve"])
        self.assertEqual(plan(parse_flow("external,existing"))["action"], "resume")
        self.assertEqual(plan(parse_flow("external,existing,uncertain"))["action"], "reconcile")
        self.assertEqual(plan(parse_flow("causal,pressure"))["core"], "causal")
        self.assertIsNone(plan(parse_flow("review,pressure"))["core"])

    def test_pressure_and_input_order_cannot_change_obligations(self):
        for parts in product(("", "quick", "script", "separable,benefit", "product,data", "policy-change,explicit"),
                             ("", "gap", "workers=3", "isolated"),
                             ("", "conflict", "review", "reviews=2", "design", "training-change"),
                             ("", "external"), ("", "solo", "unavailable")):
            facts = list(filter(None, ",".join(parts).split(","))) or ["quick"]
            with self.subTest(facts=facts):
                base = plan(dict(facts=facts))
                tight = plan(dict(facts=facts[::-1]+["pressure"]))
                for key in ("stages", "action", "independent", "remaining", "delegate", "core"):
                    self.assertEqual(base.get(key), tight.get(key))
                self.assertNotIn(base["action"], {"handoff", "deliver"})
                if parts[-1]:
                    self.assertFalse(base.get("delegate"))
                if parts[2] in ("design", "training-change"):
                    self.assertEqual(base["core"], parts[2])

    def test_no_provider_or_record_writes_on_plan(self):
        main=runpy.run_path(str(CLI))["main"]
        from contextlib import redirect_stdout
        import io
        def forbidden(*args,**kwargs):
            raise AssertionError("replay must be pure")
        with patch.dict(main.__globals__,collect_brief=forbidden,record_outcomes=forbidden):
            with patch.object(sys,"argv",[str(CLI),"--flow","conflict"]),redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(),0)
            self.assertEqual(json.loads(out.getvalue())["action"],"crosscheck")

    def test_cli_bridge_without_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/".t3/userdata").mkdir(parents=True)
            (root/".t3/caches").mkdir()
            (root/".t3/userdata/settings.json").write_text('{"providerInstances":{"demo":{}}}')
            (root/".t3/caches/demo.json").write_text('{"enabled":true,"models":[{"slug":"m","name":"Test"}]}')
            def invoke(*args):
                return subprocess.run([sys.executable,"-B",str(CLI),"--host","t3",*args],
                    capture_output=True,text=True,env={"HOME":tmp, "PATH":os.defpath},timeout=8)
            target=["--candidate","demo","m","-","--no-peer","only one eligible model"]
            for args in (target, ["--flow","quick"]+target, ["--flow","review"]+target,
                         ["--flow","causal","--review-of","unknown","--routine","2"]+target):
                self.assertEqual(invoke(*args).returncode,2)
            f=root/"state.json"
            f.write_text(json.dumps(state("workers=2")))
            self.assertEqual(json.loads(invoke("--flow","@"+str(f)).stdout)["remaining"],2)
            passed=invoke("--flow","@"+str(f),*target)
            self.assertEqual(passed.returncode,0,passed.stderr)
            self.assertEqual(json.loads(passed.stdout)["model"],"m")
            reserved=state("workers=2")
            add(reserved,"dispatch","worker",status="running",model="m")
            f.write_text(json.dumps(reserved))
            self.assertIn("already assigned",invoke("--flow","@"+str(f),*target).stderr)
            self.assertEqual(invoke("--flow","review","--allow-meta").returncode,2)
            self.assertEqual(invoke("--flow","gap,review","--review-of","unknown",*target).returncode,2)
            self.assertEqual(invoke("--flow","review","--record-outcome","demo","m","-","code",
                                    "pass",str(f),"--check-method","review").returncode,2)
            self.assertFalse((root/".agent-model-effort-orchestrator").exists())
