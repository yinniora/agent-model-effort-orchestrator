"""Replays with synthetic receipts, never live calls."""
import io
import json
import runpy
import sqlite3
import sys
from datetime import datetime, timezone
import tempfile
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from test_pipeline import CLI, state, add, plan


class ExecutionGuards(unittest.TestCase):
    def test_upstream_is_required_and_bound(self):
        s = state("dependent,separable,benefit")
        self.assertEqual(plan(s)["action"], "upstream")
        upstream = add(s, "upstream", "filter", "running")
        self.assertEqual(plan(s)["action"], "resume")
        add(s, "dispatch", "editor")
        self.assertEqual(plan(s)["action"], "hold")
        s["events"].pop()
        upstream["status"] = "pass"
        self.assertEqual(plan(s)["action"], "dispatch")
        worker = add(s, "dispatch", "editor")
        self.assertEqual(plan(s)["action"], "hold")
        worker["input_ref"] = upstream["ref"]
        self.assertEqual(plan(s)["action"], "verify")
        upstream["ref"] = "changed-selection"
        self.assertEqual(plan(s)["action"], "hold")
        s["version"] = "r2"
        self.assertEqual(plan(s)["action"], "upstream")

    def test_non_native_cannot_take_seat(self):
        for facts, stage in [("workers=1", "dispatch"), ("review","crosscheck"),
                             ("design","crosscheck"), ("product,data","independent_design")]:
            for origin in ("imported", "cache", "fallback", "replacement"):
                s = state(facts)
                event = add(s, stage, "external", model="failed-model")
                event["origin"] = origin
                self.assertEqual(plan(s)["action"], "hold")
                event.pop("model")
                self.assertEqual(plan(s)["action"], "hold")
        s = state("script")
        add(s,"script")["origin"] = "imported"
        self.assertEqual(plan(s)["action"], "deliver")

    def test_bad_probe_and_unknown_upstream_do_not_dispatch(self):
        s = state("dependent,probe-required,workers=2")
        item = add(s,"upstream","filter","unknown")
        self.assertEqual(plan(s)["action"],"reconcile")
        item["status"] = "pass"
        self.assertEqual(plan(s)["action"],"probe")
        self.assertFalse(plan(s).get("delegate"))
        item["status"] = "block"
        self.assertEqual(plan(s)["action"],"repair")

    def setUp(self):
        self.entry = runpy.run_path(str(CLI))["main"]
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"flow.json"
        self.log = self.path.with_name("outcomes")
        self.model = dict(name="Small", slug="m", t3_launchable=True, tier="workhorse",
                          is_meta_router=False, is_legacy=False, quota={"selectionWeight":1},
                          t3_reasoning={"options":["low","medium"],"id":"effort"},
                          receipts_by_host={"t3":{}})
        self.data = dict(host_mode="t3",providers=[dict(instanceId="p",models=[self.model])])

    def cli(self, args, ok=True):
        with patch.dict(self.entry.__globals__, collect_brief=lambda **kw:self.data, OUTCOMES=self.log), \
                patch.object(sys,"argv",[str(CLI),"--host","t3"]+args), \
                redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            if ok:
                self.assertEqual(self.entry(),0)
                return out.getvalue()
            with self.assertRaises(SystemExit) as fail:
                self.entry()
            self.assertEqual(fail.exception.code,2)
            return err.getvalue()

    def test_auth_failure_requires_exact_sample(self):
        s = state("separable,benefit")
        self.path.write_text(json.dumps(s))
        args = ["--flow","@"+str(self.path),"--candidate","p","m","low"]
        self.assertEqual(json.loads(self.cli(args))["model"],"m")
        rec = self.model["receipts_by_host"]["t3"]
        rec["auth_failure"] = "error-1"
        self.assertIn("sample-only",self.cli(args,False))
        sample = json.loads(self.cli(args+["--sample-only"]))
        self.assertEqual(sample["limit"],1)
        proof = dict(sample["binding"],ref="receipt-1",status="pass",origin="native")
        s["probes"] = [proof]
        self.path.write_text(json.dumps(s))
        self.assertEqual(json.loads(self.cli(args))["model"],"m")
        self.cli(args[:-1]+["medium"],False)
        rec["auth_failure"] = "error-2"
        self.cli(args,False)
        rec["auth_failure"] = "error-1"
        for key, bad in (("origin","imported"),("status","failed"),("ref","")):
            with patch.dict(proof,{key:bad}):
                self.path.write_text(json.dumps(s))
                self.cli(args,False)

    def test_auth_failure_survives_other_completions_and_failures(self):
        db = self.path.with_name("state.sqlite")
        now = datetime.now(timezone.utc)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.executescript("""
              CREATE TABLE orchestration_v2_projection_subagents
                (provider_instance_id,status,started_at,child_thread_id,payload_json);
              CREATE TABLE orchestration_v2_projection_threads(thread_id,payload_json);
              CREATE TABLE orchestration_v2_projection_turn_items(thread_id,payload_json,updated_at,type);
            """)
            for index, (model,status) in enumerate([("m","completed"),("m","failed"),("m","running"),
                                                     ("other","failed"),("other","completed"),
                                                     ("third","failed"),("third","failed"),
                                                     ("healthy","completed")]):
                ts = now.replace(microsecond=index).isoformat()
                conn.execute("INSERT INTO orchestration_v2_projection_subagents VALUES(?,?,?,?,?)",
                             ("p",status,ts,index+1,json.dumps({"model":model})))
                if status == "failed":
                    error = {"failure":{"message":"504" if index == 6 else "The provider needs you to sign in."}}
                    conn.execute("INSERT INTO orchestration_v2_projection_turn_items VALUES(?,?,?,?)",
                                 (index+1,json.dumps(error),ts,"error"))
        with patch.dict(self.entry.__globals__, T3_SQLITE=db):
            rows = self.entry.__globals__["load_t3_receipts"](7, now)
        self.assertIn("auth_failure", rows[("p","m")])
        self.assertIn("auth_failure", rows[("p","other")])
        self.assertIn("auth_failure", rows[("p","third")])
        self.assertNotIn("auth_failure", rows[("p","healthy")])

    def test_frozen_design_cannot_outlive_dependent_input(self):
        s = state("product,ui,dependent")
        s["spec"] = "fixed"
        for rev in ("r1","r2"):
            s["version"] = rev
            self.assertEqual(plan(s)["action"],"upstream")
            dep = add(s,"upstream","filter")
            self.assertEqual(plan(s)["action"],"independent_design")
            add(s,"independent_design","designer-"+rev)["input_ref"] = dep["ref"]
            add(s,"settle_design","owner")["input_ref"] = dep["ref"]
            self.assertEqual(plan(s)["action"],"implement")

    def test_guarded_design_and_new_guard_are_not_retroactive(self):
        s = state("product,ui,probe-required")
        s["spec"] = "fixed"
        s["probes"] = [dict(scope=plan(s)["scope"], stage="independent_design", model="m",
                            challenge="sample",ref="probe-1",origin="native",status="pass")]
        add(s,"independent_design","planner",model="m")["probe_ref"] = "probe-1"
        add(s,"settle_design")
        s["version"] = "r2"
        self.assertEqual(plan(s)["action"], "implement")
        s = state("gap,review")
        add(s,"dispatch","worker")
        add(s,"verify")
        s["facts"].append("probe-required")
        self.assertEqual(plan(s)["action"], "probe")
        self.assertEqual(plan(s)["stage"], "crosscheck")

    def test_optional_dispatch_can_be_replaced_but_requested_slot_cannot(self):
        for signals, expected in [("separable,benefit","direct"), ("workers=1","hold")]:
            s = state(signals)
            add(s,"dispatch","worker","block")
            s["version"] = "r2"
            s["facts"].append("unavailable")
            self.assertEqual(plan(s)["action"], expected)
            if expected == "direct":
                add(s,"direct","owner")["origin"] = "replacement"
                self.assertEqual(plan(s)["action"], "deliver")

    def test_orca_receipt_names_resolve_both_sides(self):
        self.path.write_text("verified content")
        self.data["host_mode"] = "orca"
        self.data["providers"][0]["instanceId"] = "acpRegistry_qoder_cli"
        self.model.update(orca_launchable=True,orca_reasoning=self.model["t3_reasoning"])
        args = ["--host","orca","--check-method","test","--record-outcome","qoder","m","low","code","pass",str(self.path)]
        run = dict(host="orca",provider="qoder",model="Small",effort="low",ref="run-1",origin="native",status="completed")
        self.cli(args+["--run-receipt",json.dumps(run)])
        self.assertEqual(json.loads(self.log.read_text())["provider"],"acpRegistry_qoder_cli")
        self.cli(args+["--run-receipt",json.dumps(dict(run,provider="claude"))],False)

    def test_unaffected_role_and_ordered_downstream_can_finish(self):
        s = state("dependent,separable,benefit,review")
        prior = add(s,"upstream","filter")
        for step, actor in (("dispatch","writer"),("verify","owner"),
                            ("crosscheck","independent"),("resolve","owner")):
            self.assertEqual(plan(s)["action"],step)
            add(s,step,actor)["input_ref"] = prior["ref"]
        self.assertEqual(plan(s)["action"],"deliver")
        s["events"][-2]["actor"] = "filter"
        self.assertEqual(plan(s)["action"],"hold")

    def test_two_models_cannot_share_one_probe(self):
        s = state("probe-required,workers=2")
        s["probes"] = [dict(scope=plan(s)["scope"], stage="dispatch", model="m", challenge="abc",
                            ref="sample-A", status="pass", origin="native")]
        add(s, "dispatch", "a", model="m")["probe_ref"] = "sample-A"
        self.assertEqual(plan(s)["action"], "probe")
        add(s, "dispatch", "b", model="n")["probe_ref"] = "sample-A"
        self.assertEqual(plan(s)["action"], "hold")
        s["probes"].append(dict(s["probes"][0], model="n", ref="sample-B", challenge="xyz"))
        s["events"][-1]["probe_ref"] = "sample-B"
        self.assertEqual(plan(s)["action"], "verify")
        s["version"] = "r2"
        self.assertEqual(plan(s)["action"], "probe")

    def test_verified_quality_needs_the_real_producer(self):
        self.path.write_text("independent check")
        args = ["--check-method","test","--record-outcome","p","m","low","code","pass",str(self.path)]
        self.cli(args,False)
        run = dict(host="t3",provider="p",model="m",effort="low",ref="run-1",origin="native",status="completed")
        for key, bad in (("origin","cache"),("origin","imported"),("model","substitute"),
                         ("effort","high"),("status","failed"),("ref"," ")):
            self.cli(args+["--run-receipt",json.dumps(dict(run,**{key:bad}))],False)
        self.assertFalse(self.log.exists())
        self.cli(args+["--run-receipt",json.dumps(run)])
        self.assertEqual(json.loads(self.log.read_text())["run_ref"], "run-1")
