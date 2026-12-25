"""T3 login reuse is independent of task acceptance. No network or credentials."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest
from unittest.mock import patch


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "sample.db"
        self.api = runpy.run_path(str(Path(__file__).resolve().parents[1]/"bin"/"agent-model-brief"))
        self.now = datetime(2024, 1, 3, tzinfo=timezone.utc)
        self.target = dict(providerInstanceId="p", model="m", options={"effort":"high"})
        self.flow = dict(action="dispatch", scope="new-task", facts=["gap"])
        self.marker = "EXAMPLE_READY_F12A"
        self.prompt = ("Act as the test sub-agent for this task.\n\n一次最小连通性测试。"
                       "禁止调用任何工具、读写文件、联网或转派。仅直接回复一行纯文本 " + self.marker + "。")
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
              CREATE TABLE orchestration_v2_projection_subagents
                (provider_instance_id,status,started_at,child_thread_id,payload_json);
              CREATE TABLE orchestration_v2_projection_threads(thread_id,payload_json);
              CREATE TABLE orchestration_v2_projection_turn_items(thread_id,payload_json,updated_at,type);
            """)
        self.insert(1, 2, failure=True)

    def insert(self, start, end, *, failure=False, model="m", provider="p", effort="high", **changes):
        stamp = lambda n: f"2024-01-02T00:00:{n:02}Z"
        target = dict(instanceId=provider,model=model,options=[dict(id="effort",value=effort)])
        payload = dict(origin="app_owned",model=model,modelSelection=target,completedAt=stamp(end),
                       prompt=self.prompt,result=self.marker)
        payload.update(changes)
        tid = f"{start}/{end}"
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT INTO orchestration_v2_projection_subagents VALUES(?,?,?,?,?)",
                       (provider,"failed" if failure else "completed",stamp(start),tid,json.dumps(payload)))
            if failure:
                db.execute("INSERT INTO orchestration_v2_projection_turn_items VALUES(?,?,?,?)",
                           (tid,json.dumps({"failure":{"message":"Please sign in"}}),stamp(end),"error"))

    def check(self, *, target=None, fresh=True, sample=False, checked="2024-01-02T00:01:00Z",
              auth_status=None, status="ready"):
        load = self.api["load_t3_receipts"]
        with patch.dict(load.__globals__,T3_SQLITE=self.db):
            rec = load(7,self.now)[("p","m")]
        self.assertIn("auth_failure",rec)
        model = dict(slug="m",receipts_by_host={"t3":rec})
        data = dict(generated_at=self.now.isoformat(), providers=[dict(instanceId="p",models=[model],
                    auth_confirmed=fresh,auth_checked_at=checked,auth_status=auth_status,status=status)])
        return self.api["guard_target"](data,target or self.target,self.flow,{},sample)

    def test_ready_unknown_requires_recent_exact_echo_and_fresh_snapshot(self):
        self.insert(3,4)
        self.now = datetime(2024, 1, 2, 0, 25, tzinfo=timezone.utc)
        unknown = dict(fresh=False, auth_status="unknown")
        self.assertEqual(self.check(**unknown), self.target)
        for change in ({"auth_status": None}, {"auth_status": "unauthenticated"}, {"status": "error"},
                       {"checked": "2024-01-02T00:00:01Z"}, {"checked": "2024-01-02T00:26:00Z"},
                       {"target": dict(self.target,options={"effort":"medium"})}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(**(unknown | change))
        self.flow["facts"].append("probe-required")
        with self.assertRaises(ValueError):
            self.check(**unknown)
        self.assertNotIn("auth_test_task", self.check(**unknown, sample=True))
        self.flow["facts"].pop()
        self.now = datetime(2024, 1, 2, 1, 1, tzinfo=timezone.utc)
        with self.assertRaises(ValueError):
            self.check(**unknown)
        self.now = datetime(2024, 1, 2, 0, 25, tzinfo=timezone.utc)
        self.insert(5,6,failure=True)
        with self.assertRaises(ValueError):
            self.check(**unknown)

    def test_native_echo_survives_new_scope_and_new_stage(self):
        self.insert(3,4)
        self.assertEqual(self.check(),self.target)
        self.flow.update(scope=None,action="acceptance")
        self.assertEqual(self.check(),self.target)

    def test_login_echo_is_not_timed_work(self):
        self.insert(3,4)
        self.insert(5,7,prompt="task",effort="low")
        read=self.api["load_t3_receipts"]
        with patch.dict(read.__globals__,T3_SQLITE=self.db):
            rec=read(7,self.now)[("p","m")]
        self.assertEqual(rec["by_effort"]["effort"]["low"]["durations"],[2])
        self.assertNotIn("high",rec["by_effort"]["effort"])

    def test_new_failure_or_overlapping_probe(self):
        self.insert(3,4)
        self.insert(5,8,failure=True)
        self.insert(6,9)
        with self.assertRaises(ValueError):
            self.check()
        self.insert(10,11)
        self.assertEqual(self.check(),self.target)

    def test_wrong_route_and_invalid_echo(self):
        self.insert(3,4,provider="p2")
        self.insert(5,6,model="other")
        self.insert(7,8,effort="low")
        self.insert(9,10,result="READY")
        self.insert(11,12,prompt="ordinary task")
        self.insert(13,14,origin="imported")
        self.insert(15,16,completedAt="bad")
        with self.assertRaises(ValueError):
            self.check()

    def test_explicit_probe_and_effort_are_preserved(self):
        self.insert(3,4)
        with self.assertRaises(ValueError):
            self.check(target=dict(self.target,options={"effort":"low"}))
        with self.assertRaises(ValueError):
            self.check(fresh=False)
        with self.assertRaises(ValueError):
            self.check(checked="2024-01-02T00:00:01Z")
        self.flow["facts"].append("probe-required")
        with self.assertRaises(ValueError):
            self.check()
        self.assertEqual(self.check(sample=True)["action"],"probe")

    def test_tool_generated_probe_roundtrip(self):
        test = self.check(sample=True)
        self.insert(3,4,prompt="Act as the test sub-agent for this task.\n\n"+test["auth_test_task"],
                    result=test["expected_reply"])
        self.assertEqual(self.check(),self.target)

    def test_new_failure_with_nested_selection_and_no_thread(self):
        self.insert(3,4)
        self.insert(5,6,failure=True,modelSelection={"model":"m","instanceId":"p"})
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE orchestration_v2_projection_subagents SET provider_instance_id=NULL, "
                       "payload_json=json_remove(payload_json,'$.model') WHERE child_thread_id='5/6'")
        with self.assertRaises(ValueError):
            self.check()

    def test_inherited_settings_do_not_change_effort(self):
        target = dict(instanceId="p",model="m",options=[dict(id="mode",value="default"),
                      dict(id="serviceFlag",value=False),dict(id="effort",value="high")])
        self.insert(3,4,modelSelection=target)
        self.assertEqual(self.check(),self.target)
        with self.assertRaises(ValueError):
            self.check(target=dict(self.target,options={"effort":"low"}))

    def test_fixed_model_without_options_does_not_cover_configurable_effort(self):
        self.insert(3,4,modelSelection=dict(instanceId="p",model="m"))
        fixed = dict(self.target,options={})
        self.assertEqual(self.check(target=fixed),fixed)
        with self.assertRaises(ValueError):
            self.check()

    def test_duplicate_or_malformed_reasoning_options_fail_closed(self):
        for start, values in [(3,["low","high"]), (5,[True]), (7,["high","high"])]:
            self.insert(start,start+1,modelSelection=dict(instanceId="p",model="m",
                options=[dict(id="effort",value=v) for v in values]))
        with self.assertRaises(ValueError):
            self.check()

    def test_recovered_route_keeps_business_probe_free_of_login_instructions(self):
        self.insert(3,4)
        self.flow["facts"].append("probe-required")
        request = self.check(sample=True)
        self.assertEqual(request["target"],self.target)
        self.assertIn("binding",request)
        self.assertNotIn("auth_test_task",request)
        self.assertNotIn("expected_reply",request)
