import runpy
import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path


brief = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin" / "agent-model-brief"))
now = datetime(2024, 12, 11, tzinfo=timezone.utc)


def window(pool, used, reset="2024-12-12T00:00:00Z"):
    return {"id": pool, "usedPercent": used, "resetsAt": reset}


def quota(provider, model, windows, fresh=True):
    parsed = brief["evaluate_windows"]({"windows": windows}, now)
    return brief["model_quota_status"](provider, model, parsed, fresh)


def model(name, slug, option, weight, **extra):
    base = {"name": name, "slug": slug, "t3_launchable": True, "t3_reasoning": option,
            "quota": {"selectionWeight": weight}, "is_meta_router": False, "is_legacy": False}
    base.update(extra)
    return base


def record_verified(data, batch, method):
    run = dict(host="t3", provider="p", model="one", effort="medium",
               origin="native", status="completed", ref="test-run")
    return brief["record_outcomes"](data, batch, method, [run] * len(batch))


class ModelRoutingTest(unittest.TestCase):
    def test_qoder_auto_is_a_route(self):
        detect = brief["detect_meta_router"]
        for name in ("Auto","自动"):
            self.assertTrue(detect("acpRegistry_qoder_cli","mode-new",name,None))
        self.assertFalse(detect("acpRegistry_qoder_cli","mode-new","AutoCoder",None))
        self.assertFalse(detect("codex","test","Auto",None))

    def test_quality_before_effort_label_and_quota(self):
        def entry(name, levels, weight):
            return model(name, name, {"id": "effort", "options": levels}, weight,
                         tier="frontier", family=name)
        strong = entry("strong", ["low", "high"], 0.65)
        other = entry("other", ["low", "medium", "high"], 1)
        catalog = {"providers": [{"instanceId": "p", "models": [strong, other]}]}
        select = brief["select_t3_target"]
        opts = dict(routine=2, focuses=["code"], model_reason="same parser test: strong preserves all aliases")
        target = select(catalog, [["p","strong","low"]], against=["p","other","medium"], **opts)
        self.assertEqual(target["options"], {"effort":"low"})
        for alt in ("low", "high"):
            target = select(catalog, [["p","strong","high"]], against=["p","other",alt],
                            high_risk="capability", effort_reason="低档漏掉嵌套别名 | 逐个回放冲突样例", **opts)
            self.assertEqual(target["model"], "strong")
            self.assertEqual(target["options"], {"effort":"high"})
        strong["quota"]["selectionWeight"] = 0
        with self.assertRaisesRegex(ValueError, "quota-exhausted"):
            select(catalog, [["p","strong","low"]], against=["p","other","medium"], **opts)

    def test_same_label_cannot_establish_equivalent_quality(self):
        entries = [model(n, n, {"id":"effort", "options":["medium","high"]}, w, tier="workhorse")
                   for n,w in [("a",0.63), ("b",1.0)]]
        catalog = {"providers":[{"instanceId":"p", "models":entries}]}
        peers = [["p", n, "medium"] for n in ("a", "b")]
        opts = dict(routine=2, focuses=["code"], equivalent=True)
        select = brief["select_t3_target"]
        for reason in (None, "same medium", "same price"):
            with self.assertRaises(ValueError):
                select(catalog, peers, model_reason=reason, **opts)
        proof = "保留别名与注释 | 两组均通过相同解析样本"
        entries[1]["specialty_outcomes"] = {"code":{"medium":{"pass":0,"miss":1}}}
        with self.assertRaises(ValueError):
            select(catalog, peers, model_reason=proof, **opts)
        entries[0]["quota"]["selectionWeight"] = 0
        with self.assertRaisesRegex(ValueError, "miss"):
            select(catalog, peers, model_reason=proof, **opts)
        entries[0]["quota"]["selectionWeight"] = 0.63
        with self.assertRaisesRegex(ValueError, "recorded code miss"):
            select(catalog, peers[1:], routine=2, focuses=["code"])
        entries[1]["specialty_outcomes"] = {"code":{"medium":{"coverage":["9/10"]}}}
        with self.assertRaisesRegex(ValueError, "miss"):
            select(catalog, peers, model_reason=proof, **opts)
        entries[1]["specialty_outcomes"] = {"code":{"high":{"pass":0,"miss":1}}}
        self.assertEqual(select(catalog, peers, model_reason=proof, **opts)["model"], "b")

    def test_specialist_can_escalate_past_high_with_specific_evidence(self):
        opt = {"id":"effort", "options":["low","medium","xhigh","max"]}
        expert = model("Parser","parser",opt,0.6,tier="workhorse")
        peer = model("Peer","peer",opt,1,tier="workhorse")
        data = {"providers":[{"instanceId":"p","models":[expert,peer]}]}
        select = brief["select_t3_target"]
        opts = dict(routine=2, focuses=["code"], against=["p","peer","low"],
                    model_reason="同一批嵌套结构仅该解析器保留所有分支")
        for level in ("xhigh", "max"):
            choice = [["p","parser",level]]
            with self.assertRaises(ValueError):
                select(data, choice, **opts, effort_reason="long input")
            target = select(data, choice, **opts, high_risk="prior-miss",
                            effort_reason="medium 实测漏掉递归别名导致错误覆盖 | 重放失败用例并检查覆盖集合")
            self.assertEqual(target["options"], {"effort":level})
            with self.assertRaises(ValueError):
                select(data, choice, routine=1, high_risk="prior-miss", effort_reason="test")


    def test_context_estimates_are_not_receipts(self):
        item = {"slug": "new", "context_window": 200000, "max_context_window": 800000,
                "effective_context_window_percent": 95}
        def estimate(**config):
            return brief["codex_windows"]({"models": [item]}, config)["new"]

        self.assertEqual(estimate()["estimated_usable"], 190000)
        ctx = estimate(model_context_window=800000)
        self.assertEqual((ctx["estimated_usable"], ctx["estimated_compact"]), (760000, 720000))
        self.assertEqual(estimate(model_auto_compact_token_limit=123000)["estimated_compact"], 123000)
        self.assertEqual(estimate(model_auto_compact_token_limit=900000)["estimated_compact"], 180000)
        self.assertEqual(estimate(model_context_window=1000000)["warning"], "above-cap")
        del item["max_context_window"]
        self.assertNotIn("estimated_usable", estimate(model_context_window=800000))
        data = {"profile": {"context_window": 1100000}, "t3_context": ctx}
        render = lambda: brief["focus_evidence"](data, ["context"])
        self.assertIn("t3-window=?", render())
        ctx.update(reported=190000, observed_at="2024-12-14T00:00:00Z")
        self.assertIn("t3-last=190000@2024-12-14", render())
        self.assertIn("verify-session", render())
        self.assertIn("public-window=1100000", render())
        del data["t3_context"]
        self.assertNotIn("t3-", render())

    def test_native_window_requires_matching_version_preference_and_age(self):
        read = brief["local_windows"]
        provider = "acpRegistry_qoder_cli"
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / ".qoder").mkdir()
            (p / ".qoder/settings.json").write_text('{"model":{"preferences":{"qoder/m":{"contextWindow":1000}}}}')
            (p / (provider + ".json")).write_text('{"version":"1","models":[{"slug":"m","name":"M"}]}')
            probe = {"name":"M", "configured":1000, "window":1000, "buffer":100}
            snapshot = {"version":"1", "checked_at":now.isoformat(), "models":{"m":probe}}
            with patch.dict(read.__globals__, HOME=p, QODER_WINDOWS=p / "probe", T3_CACHES_DIR=p):
                def sample():
                    (p / "probe").write_text(json.dumps(snapshot))
                    return read(now)[provider]["m"]
                self.assertEqual(sample()["native"], 1000)
                for field, bad in [("version","2"), ("checked_at","2024-10-01T00:00:00Z")]:
                    with patch.dict(snapshot, {field:bad}):
                        self.assertNotIn("native", sample())
                for field, bad in [("configured",200), ("name","old"), ("buffer",1010)]:
                    with patch.dict(probe, {field:bad}):
                        self.assertEqual(sample(), {"configured":1000})

    def test_quota_pool_and_freshness(self):
        windows = [window("gemini-5h", 15), window("gemini-weekly", 75), window("3p-weekly", 98)]
        gemini = quota("antigravity", "gemini-example", windows)
        self.assertEqual((gemini["remainingPercent"], gemini["selectionWeight"]), (25, 0.85))
        healthy_codex = quota("codex", "code", [window("weekly", 7)], fresh=True)
        self.assertEqual((healthy_codex["remainingPercent"], healthy_codex["selectionWeight"]), (93, 0.986))
        full_codex = quota("codex", "code", [window("weekly", 0)], fresh=True)
        self.assertEqual((full_codex["remainingPercent"], full_codex["selectionWeight"]), (100, 1.0))
        self.assertEqual(quota("antigravity", "claude-example", windows, fresh=False)["selectionWeight"], 0)
        # Unmetered providers have the same neutral weight.
        qoder_res = quota("acpRegistry_qoder_cli", "mode-123", [])
        self.assertEqual((qoder_res["state"], qoder_res["remainingPercent"], qoder_res["selectionWeight"]), ("UNREPORTED", None, 0.9))
        # Metered providers missing telemetry or stale/unknown/past-reset fall back to neutral 0.90 (never 1.0)
        for uncertain in ([], [window("3p-weekly", 100)], [window("gemini-weekly", None)],
                          [window("gemini-weekly", 98, "2024-12-10T00:00:00Z")],
                          [window("gemini-5h", 15), window("gemini-weekly", 101)]):
            result = quota("antigravity", "gemini-example", uncertain)
            self.assertEqual((result["remainingPercent"], result["selectionWeight"]), (None, 0.9))
        self.assertEqual(quota("codex", "code", [], fresh=True)["selectionWeight"], 0.9)
        self.assertEqual(quota("codex", "code", [window("weekly", 80)], fresh=False)["selectionWeight"], 0.9)
        self.assertEqual(quota("codex", "code", [window("weekly", 99, None)], fresh=False)["selectionWeight"], 0.9)
        # Healthy reported (0.986) > stale/missing reported (0.90) > tight reported (0.83)
        tight = quota("codex", "code", [window("weekly", 85)], fresh=True)
        self.assertGreater(1.0, healthy_codex["selectionWeight"])
        self.assertGreater(healthy_codex["selectionWeight"], 0.9)
        self.assertGreater(0.9, tight["selectionWeight"])

    def test_detect_meta_router_fallback(self):
        detect = brief["detect_meta_router"]
        self.assertTrue(detect("acpRegistry_qoder_cli", "mode-new", "旗舰（Ultra）", None))
        self.assertTrue(detect("antigravity", "gemini-pro-orchestrator-new", "Orchestrator", None))
        self.assertFalse(detect("acpRegistry_qoder_cli", "mode-123", "Sample-Small", None))
        self.assertFalse(detect("acpRegistry_qoder_cli", "mode-456", "Example-Mid", None))

    def test_weekly_budget_uses_partial_local_days_and_bucket_timestamp(self):
        pace = brief["weekly_pace"]
        start = datetime(2024, 1, 1, tzinfo=timezone.utc)
        reset = start + timedelta(days=7)
        observed = start + timedelta(hours=36)
        snapshot = pace(50, reset, observed)
        self.assertAlmostEqual(snapshot["elapsedPercent"], 1.5/7*100, places=2)
        self.assertAlmostEqual(snapshot["remainingPerWorkday"], 48/5.5, places=2)
        self.assertEqual(snapshot["pressure"], "conserve")
        self.assertEqual(pace(10, reset, observed)["pressure"], "normal")
        self.assertEqual(pace(27, reset, observed)["pressure"], "watch")
        self.assertEqual(pace(50, reset, reset - timedelta(hours=4))["pressure"], "normal")
        self.assertEqual(pace(97, reset, reset - timedelta(hours=19))["pressure"], "conserve")
        self.assertEqual(pace(97, reset, reset - timedelta(hours=1))["pressure"], "normal")
        self.assertIsNone(pace(20, reset, start + timedelta(minutes=30)))
        self.assertIsNone(pace(25, reset, reset))
        friday = start + timedelta(days=4, hours=12)
        self.assertEqual(brief["weighted_days"](friday, friday + timedelta(days=3)), 3)
        self.assertEqual(brief["weighted_days"](friday, friday + timedelta(days=7)), 7)

    def test_weekly_pressure_excludes_invalid_samples_and_respects_short_pool(self):
        evaluate, status = brief["evaluate_windows"], brief["model_quota_status"]
        week = dict(window("gemini-weekly", 50, (now + timedelta(days=6)).isoformat()), windowDurationMins=10080)
        for w, stamp in [(week, None), (week, now-timedelta(hours=7)), (week, now+timedelta(minutes=10)),
                         (dict(week, resetsAt=None), now), (dict(week, resetsAt=now.isoformat()), now),
                         (dict(week, usedPercent=None), now), (dict(week, windowDurationMins=300), now)]:
            self.assertIsNone(evaluate({"windows":[w]}, now, stamp)[0]["weeklyPace"])
        windows = evaluate({"windows":[week, window("3p-weekly", 99)]}, now, now)
        ag = lambda slug, fresh=True: status("antigravity", slug, windows, fresh=fresh)
        self.assertEqual(ag("gemini-example")["pressure"], "conserve")
        self.assertGreater(ag("gemini-example")["selectionWeight"], 0)
        self.assertEqual(ag("gemini-example", False)["pressure"], "unknown")
        self.assertEqual(ag("claude-example")["selectionWeight"], 0)
        week["usedPercent"] = 10
        for used, expected in [(15, "normal"), (85, "conserve"), (98, "blocked")]:
            short = dict(window("gemini-5h", used), windowDurationMins=300)
            windows = evaluate({"windows":[week, short]}, now, now)
            self.assertEqual(ag("gemini-example")["pressure"], expected)
        self.assertEqual(quota("new-provider", "m", [])["selectionWeight"], 0.9)
        self.assertEqual(quota("acpRegistry_qoder_cli", "m", [])["pressure"], "unknown")
        self.assertEqual(quota("acpRegistry_qoder_cli", "m", [window("weekly",100)])["pressure"], "blocked")
        expired = window("gemini-5h", 100, now.isoformat())
        week["usedPercent"] = 92
        windows = evaluate({"windows":[week, expired]}, now, now+timedelta(minutes=2))
        tight = ag("gemini-test")
        self.assertEqual((tight["state"],tight["pressure"],tight["remainingPercent"]), ("TIGHT","conserve",8))
        self.assertLess(tight["selectionWeight"], 0.9)
        self.assertEqual(tight["weeklyPace"]["observedAt"], now.isoformat())

    def test_quota_timestamp_takes_priority_over_catalog_age(self):
        collect = brief["collect_brief"]
        t = datetime.now(timezone.utc) - timedelta(minutes=1)
        fresh, stale = t.isoformat(), (t - timedelta(hours=8)).isoformat()
        reset = (t + timedelta(days=6)).isoformat()
        week = dict(window("primary", 50, reset), windowDurationMins=10080)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"settings.json").write_text(json.dumps({"providerInstances":{"codex":{}}}))
            with patch.dict(collect.__globals__, T3_SETTINGS=root/"settings.json", T3_CACHES_DIR=root,
                            T3_SQLITE=root/"absent", ORCA_SQLITE=root/"absent", HOME=root,
                            BENCHMARK_CACHE=root/"absent", OUTCOMES=root/"absent", QODER_WINDOWS=root/"absent"):
                for catalog, sample, expected in [(stale, fresh, "conserve"), (fresh, stale, "unknown")]:
                    (root/"codex.json").write_text(json.dumps({"models":[{"slug":"example","name":"Test"}],
                        "checkedAt":catalog, "usageLimits":{"checkedAt":sample, "windows":[week]}}))
                    data = collect(7, None, "t3")
                    provider = data["providers"][0]
                    self.assertEqual(provider["quotaCheckedAt"], sample)
                    self.assertEqual(provider["models"][0]["quota"]["pressure"], expected)
                    self.assertEqual("Conserve:" in "\n".join(brief["quota_guidance"](data)), expected=="conserve")

    def test_pressure_requires_real_comparison_and_preserves_core_quality(self):
        opt = {"id":"effort","options":["medium","high"]}
        def entry(name, tier, pressure, weight):
            m = model(name, name, opt, weight, tier=tier)
            m["quota"]["pressure"] = pressure
            return m
        data = {"providers":[
            {"instanceId":"codex", "models":[entry("a","workhorse","conserve",0.6),
                entry("b","workhorse","conserve",0.61), entry("f","frontier","conserve",0.59)]},
            {"instanceId":"antigravity","models":[entry("gemini-test","frontier","normal",0.96)]},
            {"instanceId":"acpRegistry_qoder_cli","models":[entry("c","workhorse","normal",1)]}]}
        choose = brief["select_t3_target"]
        a,b,c = ["codex","a","medium"], ["codex","b","medium"], ["qoder","c","medium"]
        with self.assertRaisesRegex(ValueError, "quota pressure"):
            choose(data, [a])
        with self.assertRaisesRegex(ValueError, "different quota pool"):
            choose(data, [a], against=b, model_reason="same pool")
        with self.assertRaisesRegex(ValueError, "another pool"):
            choose(data, [a,b], routine=2, equivalent=True)
        for order in ([a,c], [c,a]):
            with self.assertRaisesRegex(ValueError, "common criterion"):
                choose(data, order, routine=2, equivalent=True)
            self.assertEqual(choose(data, order, routine=2, equivalent=True,
                                    model_reason="相同字段完整性 | 各自通过同一回归集")["model"], "c")
        self.assertEqual(choose(data, [a], against=c, model_reason="verified specialist")["model"], "a")
        self.assertEqual(choose(data, [a], no_peer="explicit user request")["model"], "a")
        f = ["codex","f","high"]
        with self.assertRaisesRegex(ValueError, "named frontier"):
            choose(data, [f], core="causal", against=c, model_reason="insufficient")
        self.assertEqual(choose(data, [f], core="causal", against=["antigravity","gemini-test","high"],
                                model_reason="stronger counterexample evidence")["model"], "f")
        data["providers"][1]["models"][0]["quota"]["pressure"] = "conserve"
        with self.assertRaisesRegex(ValueError, "both pools"):
            choose(data, [f], core="causal", against=["antigravity","gemini-test","high"], model_reason="test")
        data["providers"][0]["models"][0]["is_legacy"] = True
        with self.assertRaisesRegex(ValueError, "legacy"):
            choose(data, [a])

    def test_candidate_uses_catalog_option_and_quota(self):
        qoder = model("Example Flash", "mode-123", {"id": "reasoning_effort", "options": ["none", "low"]}, 1.0, tier="economy")
        codex = model("Example Code", "code", {"id": "reasoningEffort", "options": ["low", "medium"]}, 0.986, tier="economy")
        frontier = model("Example Frontier", "front", {"id": "reasoningEffort", "options": ["high", "xhigh"]}, 0.986, tier="frontier")
        fixed = model("Fixed", "mode-456", None, 1.0, tier="economy")
        meta = model("旗舰（Ultra）", "mode-meta", {"id": "reasoning_effort", "options": ["low", "high"]}, 1.0, is_meta_router=True)
        catalog = {"providers": [{"instanceId": "codex", "models": [codex, frontier]},
                                 {"instanceId": "acpRegistry_qoder_cli", "models": [qoder, fixed, meta]}]}
        candidates = [["codex", "code", "low"], ["qoder", "Example Flash", "low"]]
        select = brief["select_t3_target"]
        with self.assertRaisesRegex(ValueError, "same effort"):
            select(catalog, [["codex", "code", "medium"], candidates[1]], routine=2, equivalent=True)
        with self.assertRaisesRegex(ValueError, "requires --routine"):
            select(catalog, candidates, equivalent=True)
        for order in (candidates, candidates[::-1]):
            with self.assertRaisesRegex(ValueError, "task fit"):
                select(catalog, order)
            with self.assertRaisesRegex(ValueError, "common criterion"):
                select(catalog, order, routine=1, equivalent=True)
            self.assertEqual(select(catalog, order, routine=1, equivalent=True,
                                    model_reason="固定词表映射 | 两者均通过全量验证"), {"providerInstanceId": "acpRegistry_qoder_cli",
                             "model": "mode-123", "options": {"reasoning_effort": "low"}})
        codex["quota"]["selectionWeight"] = 1.0
        for order in (candidates, candidates[::-1]):
            with self.assertRaisesRegex(ValueError, "quota tie"):
                select(catalog, order, routine=1, equivalent=True)
        self.assertEqual(select(catalog, [["qoder", "mode-123", "none"]])["options"], {"reasoning_effort": "none"})
        self.assertEqual(select(catalog, [["qoder", "Fixed", "-"]])["options"], {})
        # The only meta-route exception is a user's explicit confidential choice.
        with self.assertRaisesRegex(ValueError, "meta-router"):
            select(catalog, [["qoder", "旗舰（Ultra）", "low"]])
        with self.assertRaisesRegex(ValueError, "confidential"):
            select(catalog, [["qoder", "旗舰（Ultra）", "low"]], allow_meta=True)
        meta["name"] = "机密（Confidential）"
        self.assertEqual(select(catalog, [["qoder", "mode-meta", "low"]], allow_meta=True,
                                no_peer="user selected confidential")["model"], "mode-meta")
        # No cross-tier or core-role quota competition, even with an equivalence claim.
        with self.assertRaisesRegex(ValueError, "mixed candidate tiers"):
            select(catalog, [["codex", "front", "xhigh"], ["qoder", "Example Flash", "low"]], equivalent=True)
        with self.assertRaisesRegex(ValueError, "requires --routine"):
            select(catalog, [["codex", "front", "xhigh"], ["codex", "front", "high"]], equivalent=True)
        for invalid in (["qoder", "Example Flash", "medium"], ["qoder", "Fixed", "none"], ["qoder", "missing", "-"]):
            with self.assertRaises(ValueError):
                select(catalog, [invalid])
        codex["quota"]["selectionWeight"] = 0
        with self.assertRaisesRegex(ValueError, "common criterion"):
            select(catalog, candidates, routine=1, equivalent=True)
        self.assertEqual(select(catalog, candidates, routine=1, equivalent=True,
                                model_reason="固定词表映射 | 两者均通过全量验证")["model"], "mode-123")
        qoder["quota"]["selectionWeight"] = 0
        with self.assertRaisesRegex(ValueError, "exhausted"):
            select(catalog, candidates)

    def test_core_capability_and_effort_are_separate(self):
        select = brief["select_t3_target"]
        opt = {"id": "reasoningEffort", "options": ["medium", "high", "xhigh", "max", "ultra", "persistent"]}
        entries = [model("Reviewer", "review", opt, 0.6, tier="frontier"),
                   model("Coder", "code", opt, 1.0, tier="workhorse"),
                   model("Auto", "auto", opt, 1.0, tier="frontier", is_meta_router=True)]
        data = {"providers": [{"instanceId": "codex", "models": entries}]}
        for effort in ("medium", "high"):
            target = select(data, [["codex", "review", effort]], core="statistics", no_peer="only named frontier entry")
            self.assertEqual(target["options"], {"reasoningEffort": effort})
        for slug in ("code", "auto"):
            with self.assertRaisesRegex(ValueError, "named frontier"):
                select(data, [["codex", slug, "max"]], core="statistics", allow_meta=True,
                       effort_reason="test whether the adjusted score reverses the comparison")
        with self.assertRaisesRegex(ValueError, "mutually exclusive"):
            select(data, [["codex", "review", "medium"]], routine=2, core="statistics")
        for effort in ("xhigh", "max", "ultra", "persistent"):
            candidates = [["codex", "review", effort]]
            for blank in (None, "", "   "):
                with self.assertRaisesRegex(ValueError, "--effort-reason"):
                    select(data, candidates, effort_reason=blank)
            target = select(data, candidates, core="statistics", no_peer="only named frontier entry",
                            effort_reason="check a possible reversal of the primary endpoint")
            self.assertEqual(target, {"providerInstanceId":"codex", "model":"review",
                                      "options":{"reasoningEffort":effort}})
        for provider, key in (("antigravity", "thought_level"), ("acpRegistry_qoder_cli", "reasoning_effort")):
            entry = model("Example", "other", {"id":key, "options":["high","xhigh"]}, 1, tier="frontier")
            catalog = {"providers":[{"instanceId":provider, "models":[entry]}]}
            with self.assertRaisesRegex(ValueError, "--effort-reason"):
                select(catalog, [[provider, "other", "xhigh"]], core="statistics")
            self.assertEqual(select(catalog, [[provider, "other", "high"]], core="statistics",
                                    no_peer="only provider")["options"], {key:"high"})

    def test_review_compares_eligible_families_without_switching_the_target(self):
        def entry(slug, family, state, weight):
            m = model(slug.upper(), slug, {"id":"effort", "options":["medium","high"]}, weight,
                      family=family, tier="frontier", benchmark_freshness="FRESH")
            m["quota"]["state"] = state
            return m
        first = entry("one", "a", "OK", 0.7)
        other = entry("two", "b", "PAST_RESET", 0.9)
        blocked = entry("blocked", "c", "EXHAUSTED", 0)
        data = {"providers":[{"instanceId":"p", "models":[first, entry("sibling","a","OK",1)]},
                             {"instanceId":"q", "models":[other, blocked]}]}
        select = brief["select_t3_target"]
        chosen, peer = ["p","ONE","medium"], ["q","two","high"]
        reason = "validated on this loader, peer lacks native access"
        for order in (data["providers"][:], data["providers"][::-1]):
            data["providers"] = order
            pool = brief["render_core"](data)
            self.assertIn("PAST_RESET", pool)
            self.assertNotIn("blocked", pool)
            for target, alt in ((chosen, peer), (peer, chosen)):
                self.assertEqual(select(data, [target], core="statistics", review_of="a", against=alt, model_reason=reason),
                                 {"providerInstanceId":target[0], "model":target[1].lower(), "options":{"effort":target[2]}})
        for bad in (["p","one","high"], ["p","sibling","medium"], ["q","blocked","medium"],
                    ["q","two","max"], ["q","absent","medium"]):
            with self.assertRaises(ValueError):
                select(data, [chosen], core="statistics", review_of="a", against=bad, model_reason=reason)
        for flags in ({"core":"statistics"}, {"review_of":"a"}, {"against":peer,"model_reason":" "},
                      {"core":"statistics", "no_peer":" "}, {"review_of":"not-a-family"},
                      {"against":peer,"no_peer":"only choice"}):
            with self.assertRaises(ValueError):
                select(data, [chosen], **flags)
        data["previous_t3_target"] = ("p","one")
        with self.assertRaisesRegex(ValueError, "repeated choice"):
            select(data, [chosen])
        self.assertEqual(select(data, [chosen], against=peer, model_reason=reason)["model"], "one")
        self.assertEqual(select(data, [peer])["model"], "two")

    def test_review_entry_point_does_not_skip_unknown_family_or_allow_empty_exceptions(self):
        import contextlib
        import io
        import sys
        opt = {"id":"effort","options":["medium"]}
        catalog = {"providers":[{"instanceId":"p","models":[
            model(slug, slug, opt, 1, family=family, tier="workhorse")
            for slug, family in [("one","a"),("two","a"),("other","b")]]}]}
        base = ["agent-model-brief", "--host", "t3", "--flow", "review", "--routine", "2", "--review-of","unknown",
                "--candidate","p","one","medium"]
        entry = brief["main"]
        with patch.dict(entry.__globals__, collect_brief=lambda **kwargs: catalog):
            for args in [["--no-peer","x"],["--no-peer","..."],["--against","p","two","medium",
                         "--model-reason","same family"],["--core","design"]]:
                with patch.object(sys, "argv", base+args), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as err:
                        entry()
                    self.assertEqual(err.exception.code, 2)
            args = ["--against","p","other","medium","--model-reason","different verified skill"]
            with patch.object(sys, "argv", base+args), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(entry(), 0)
            self.assertEqual(json.loads(out.getvalue())["model"], "one")

    def test_previous_target_is_scoped_to_the_current_parent(self):
        previous = brief["previous_t3_target"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.db"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE orchestration_v2_projection_subagents "
                       "(thread_id, provider_instance_id, started_at, payload_json)")
            for tid, day, slug in (("first", 1, "old"), ("second", 9, "earlier"),
                                   ("second", 10, "last"), ("third", 11, "unrelated")):
                db.execute("INSERT INTO orchestration_v2_projection_subagents VALUES (?,?,?,?)",
                           (tid, "p", f"2024-12-{day:02d}T00:00:00Z", json.dumps({"modelSelection":{"model":slug}})))
            db.commit()
            db.close()
            with patch.dict(previous.__globals__, T3_SQLITE=path):
                for tid, expected in (("second", ("p","last")), ("first",None), ("",None)):
                    with patch.dict(os.environ, T3CODE_THREAD_ID=tid):
                        self.assertEqual(previous(7, now), expected)

    def test_specialty_uses_profile_not_model_name(self):
        evidence = brief["focus_evidence"]
        sample = {"name": "Unlisted model", "profile": {
            "modalities": ["text", "image"], "context_window": 9000,
            "benchmarks": {"swe_atlas": {"score": 0, "effort": "max", "harness": "Local"},
                           "aa_intelligence_index": {"score": 60, "effort_curve": {"low": {"score": 23}}},
                           "other": {"osworld_note": "visual GUI", "graphwalks_bfs_f1": 45}}}}
        gui = evidence(sample, ["gui"])
        self.assertIn("inputs=text,image", gui)
        self.assertIn("note[osworld_note]=visual GUI", gui)
        self.assertIn("osworld=?", gui)
        self.assertNotIn("swe_atlas", gui)
        self.assertIn("swe_atlas=0@Local/max", evidence(sample, ["code"]))
        self.assertIn("curve(low=23)", evidence(sample, ["reasoning"]))
        self.assertIn("window=9000 graphwalks_bfs_f1=45", evidence(sample, ["context"]))
        self.assertEqual(evidence({"name": "Terra"}, ["gui"]), "inputs=? osworld=?")
        self.assertEqual(evidence({"profile": {"benchmarks": None}}, ["terminal"]), "no matching evidence")

    def test_routine_effort_and_target_agree(self):
        def entry(name, tier, options, weight=1.0, **flags):
            opt = {"id": "thought_level", "options": options} if options else None
            m = model(name, name+"-slug", opt, weight, tier=tier, reasoning=opt,
                      receipts=brief["empty_receipt"](), benchmark_freshness="FRESH(0d)", **flags)
            m["quota"]["state"] = "OK" if weight else "EXHAUSTED"
            return m
        models = [entry("Small", "economy", ["none", "low", "medium", "high"]),
                  entry("Mid", "workhorse", ["low", "high"]),
                  entry("Pinned", "economy", []), entry("Large", "frontier", ["low"]),
                  entry("Blocked", "economy", ["low"], 0),
                  entry("Meta", "economy", ["low"], is_meta_router=True),
                  entry("Old", "economy", ["low"], is_legacy=True)]
        data = {"host_mode": "t3", "generated_at": "now", "receipt_window_days": 7,
                "providers": [{"instanceId": "antigravity", "orcaAgentId": "agy", "models": models,
                               "quotaStale": True, "quotaAge": "7h"}]}
        render, select = brief["render_routine"], brief["select_t3_target"]
        low, mid = render(data, 1), render(data, 2)
        self.assertIn("Small economy none/low", low)
        self.assertIn("STALE_SNAPSHOT", low)
        self.assertNotIn("Mid", low)
        self.assertIn("Small economy low/medium", mid)
        self.assertIn("Mid workhorse low [no-med] [conditional:high]", mid)
        models[0]["specialty_outcomes"] = {"code": {"high": {"pass":1, "miss":0}}}
        focused = render(data, 2, ["code"])
        small = next(row for row in focused.splitlines() if "Small economy" in row)
        self.assertIn("code@low/medium", small)
        self.assertIn("local-code@high(pass=1,miss=0)", small)
        self.assertNotIn("consider medium first", focused)
        self.assertNotIn("compare a medium peer", focused)
        self.assertEqual(brief["routine_efforts"](models[1], 2), ["low", "high"])
        self.assertIn("Pinned economy fixed(-):verify", low)
        for name in ("Large", "Blocked", "Meta", "Old"):
            self.assertNotIn(name, low + mid)
        for level, name, effort in [(1,"Small","none"), (2,"Small","medium"), (2,"Mid","low")]:
            target = select(data, [["antigravity",name,effort]], routine=level)
            self.assertEqual(target["options"], {"thought_level": effort})
            self.assertEqual(target["model"], name+"-slug")
        for level, name, effort in [(1,"Mid","low"), (1,"Small","medium"), (2,"Mid","high"),
                                    (2,"Mid","medium"), (1,"Pinned","-"), (1,"Old","low"),
                                    (2,"Large","low"), (1,"Blocked","low"), (1,"Meta","low")]:
            with self.assertRaises(ValueError):
                select(data, [["antigravity",name,effort]], routine=level)
        data["host_mode"] = "orca"
        models[2]["orca_reasoning"] = {"id": "effort", "options": ["low"]}
        self.assertEqual(brief["routine_efforts"](models[2], 1, "t3"), ["-"])
        self.assertIn("Pinned-slug economy low ", render(data, 1))
        self.assertIn("Small-slug economy", render(data, 1))
        self.assertIn("agy quota", render(data, 1))

    def test_specialist_choice_and_core_boundary(self):
        def entry(slug, tier, efforts):
            return model(slug, slug, {"id": "effort", "options": efforts}, 1, tier=tier, family=slug)
        models = [entry("single", "workhorse", ["none", "high", "max"]),
                  entry("gap", "workhorse", ["low", "high"]),
                  entry("regular", "workhorse", ["medium", "high"]),
                  entry("expert", "frontier", ["medium", "high"]),
                  entry("new", None, ["medium"])]
        data = {"providers":[{"instanceId":"p", "models":models}]}
        select = brief["select_t3_target"]
        opts = brief["routine_efforts"]
        self.assertEqual(opts(models[0], 2), ["high"])
        self.assertEqual(opts(models[1], 2), ["low", "high"])
        self.assertEqual(opts(models[2], 2), ["medium"])
        self.assertEqual(opts(models[3], 2, specialist=True), ["medium","high"])
        self.assertEqual(opts(models[4], 2, specialist=True), ["medium"])
        self.assertEqual(opts(models[3], 1, specialist=True), [])
        models[0]["orca_reasoning"] = {"options":["medium"]}
        self.assertEqual(opts(models[0], 2, "orca"), ["medium"])
        for name in ("single", "gap", "regular"):
            with self.assertRaisesRegex(ValueError, "effort-reason"):
                select(data, [["p",name,"high"]], routine=2, focuses=["code"])
            with self.assertRaisesRegex(ValueError, "--high-risk"):
                select(data, [["p",name,"high"]], routine=2, focuses=["code"],
                       effort_reason="parser precedence can change valid output | replay the boundary tests"
                       if name == "gap" else "multiple interacting parser constraints")
            target = select(data, [["p",name,"high"]], routine=2, focuses=["code"], high_risk="coupled",
                            no_peer="only compatible parser",
                            effort_reason="medium may miss parser precedence conflicts | replay boundary tests")
            self.assertEqual(target["options"], {"effort":"high"})
        for name in ("new","expert"):
            with self.assertRaisesRegex(ValueError, "--against"):
                select(data, [["p",name,"medium"]], routine=2, focuses=["data"])
            with self.assertRaisesRegex(ValueError, "routine model"):
                select(data, [["p",name,"medium"]], routine=2, focuses=["data"],
                       against=["p","expert" if name == "new" else "new","medium"], model_reason="check")
            target = select(data, [["p",name,"medium"]], routine=2, focuses=["data"],
                            against=["p","gap","low"], model_reason="locally verifiable extraction")
            self.assertEqual(target["model"], name)
        for bad in ("pool", "code", "review"):
            with self.assertRaisesRegex(ValueError, "name the decision"):
                select(data, [["p","expert","high"]], core=bad, no_peer="one expert")
        for decision in brief["CORE_DECISIONS"]:
            with self.assertRaisesRegex(ValueError, "named frontier"):
                select(data, [["p","gap","high"]], core=decision, no_peer="test")
            self.assertEqual(select(data, [["p","expert","high"]], core=decision,
                                    no_peer="one expert")["model"], "expert")

    def test_low_high_gap_checks_only_selected_tier_two_effort(self):
        opt = {"id":"effort", "options":["low","high"]}
        m = model("Gap", "gap", opt, 1, tier="workhorse")
        f = model("Expert", "expert", opt, 1, tier="frontier")
        data = {"providers":[{"instanceId":"p", "models":[m,f]}]}
        select = brief["select_t3_target"]
        for reason in ["no medium", "no medium | test", "无中档 | 复查", "risk | ", "| check"]:
            with self.assertRaisesRegex(ValueError, "low/high gap"):
                select(data, [["p","gap","high"]], routine=2, focuses=["data"], effort_reason=reason)
        risk = "may confuse model revisions | verify each revision against the source"
        with self.assertRaisesRegex(ValueError, "low/high gap"):
            select(data, [["p","gap","high"]], routine=2, effort_reason=risk)
        high = dict(routine=2, focuses=["data"], high_risk="conflict", effort_reason="low " + risk)
        with self.assertRaisesRegex(ValueError, "--against"):
            select(data, [["p","gap","high"]], **high, against=["p","expert","high"], model_reason="match")
        data["providers"][0]["models"].append(model("Mid","mid",{"id":"effort","options":["medium"]},
                                                   1, tier="workhorse"))
        self.assertEqual(select(data, [["p","gap","high"]], **high, against=["p","mid","medium"],
                                model_reason="revision history coverage")["options"], {"effort":"high"})
        self.assertEqual(select(data, [["p","gap","low"]], routine=2, focuses=["data"],
                                against=["p","expert","high"], model_reason="bounded check")["model"], "gap")
        self.assertEqual(select(data, [["p","expert","high"]], core="causal",
                                no_peer="only expert")["model"], "expert")

    def test_specialty_outcomes_are_local_and_deduplicated(self):
        m = model("Example", "one", {"options":["medium","high"]}, 1, tier="workhorse")
        data = {"host_mode":"t3", "providers":[{"instanceId":"p", "models":[m]}]}
        batch, load = record_verified, brief["load_outcomes"]
        def record(data, values):
            return batch(data, [values], "test")
        with tempfile.TemporaryDirectory() as temp, patch.dict(brief["record_outcomes"].__globals__, OUTCOMES=Path(temp)/"history"):
            file = Path(temp)/"check"
            args = ["p","Example","medium","data","pass",str(file)]
            with self.assertRaises(ValueError):
                record(data, args)
            file.write_text("private verification content")
            for index, invalid in enumerate(("absent","invalid-effort","invalid-focus","invalid-verdict"), start=1):
                wrong = args.copy()
                wrong[index] = invalid
                with self.assertRaises(ValueError):
                    record(data, wrong)
            self.assertEqual(record(data, args), 1)
            self.assertEqual(record(data, args), 0)
            lines = (Path(temp)/"history").read_text().splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0])["method"], "test")
            self.assertEqual(len(json.loads(lines[0])["sha256"]), 64)
            self.assertEqual(load("t3")[("p","one")]["data"]["medium"], {"pass":1,"miss":0})
            self.assertFalse(load("orca"))
            args[4] = "miss"
            record(data, args)
            m["specialty_outcomes"] = load("t3")[("p","one")]
            self.assertIn("local-data@medium(pass=0,miss=1)", brief["focus_evidence"](m,["data"]))
            self.assertNotIn("local-data", brief["focus_evidence"](m,["code"]))
            self.assertNotIn("private verification content", (Path(temp)/"history").read_text())
            file.unlink()
            self.assertFalse(load("t3"))

    def test_verified_coverage_is_not_a_pass_and_tracks_artifact_changes(self):
        m = model("Example", "one", {"options":["medium","high"]}, 1, tier="workhorse")
        data = {"host_mode":"t3", "providers":[{"instanceId":"p", "models":[m]}]}
        batch, load = record_verified, brief["load_outcomes"]
        with tempfile.TemporaryDirectory() as temp, patch.dict(brief["record_outcomes"].__globals__, OUTCOMES=Path(temp)/"history"):
            a, b = Path(temp)/"a", Path(temp)/"b"
            a.write_text("review of one sample")
            b.write_text("a separate review")
            first = ["p","one","medium","extraction","54/55",str(a)]
            second = [*first[:4], "2/3", str(b)]
            with self.assertRaisesRegex(ValueError, "--check-method"):
                batch(data, [first], "completed")
            for bad in ("failed", "2/0", "56/55", "-1/2", "0/0"):
                with self.assertRaises(ValueError):
                    batch(data, [first, [*second[:4],bad,str(b)]], "review")
            with self.assertRaisesRegex(ValueError, "conflicting"):
                batch(data, [first, [*first[:4],"55/55",str(a)]], "review")
            self.assertFalse((Path(temp)/"history").exists())
            self.assertEqual(batch(data, [first,first,second], "review"), 2)
            self.assertEqual(batch(data, [first,second], "review"), 0)
            m["specialty_outcomes"] = load("t3")[("p","one")]
            shown = brief["focus_evidence"](m, ["extraction"])
            self.assertIn("coverage=54/55,2/3", shown)
            self.assertNotIn("pass=", shown)
            self.assertNotIn("@high", shown)
            a.write_text("revised report with unverified new numbers")
            self.assertEqual(load("t3")[("p","one")]["extraction"]["medium"]["coverage"], ["2/3"])

    def test_tier_quick_map_excludes_exhausted_and_meta(self):
        fake = {
            "generated_at": "2024-12-14T15:00:00+00:00",
            "host_mode": "t3",
            "receipt_window_days": 7,
            "orca_runtime": {"reachable": False, "error": "skipped"},
            "benchmark_cache": {"updated_at": "2024-12-14", "ttl_days": 7},
            "providers": [
                {
                    "instanceId": "codex", "orcaAgentId": "codex", "displayName": "Codex", "version": "1",
                    "t3Enabled": True, "orcaInstalled": False, "orcaSupportsModelFlag": False,
                    "usageWindows": [], "quotaAge": "1m", "quotaStale": False, "modelCount": 3,
                    "models": [
                        {**model("Example-Small", "example-small", None, 0.986, tier="economy", cost_hint="synthetic"),
                         "family": "openai-gpt", "in_default_orchestrator_capabilities": True, "reasoning": None,
                         "benchmark_freshness": "FRESH(0d)", "benchmark_summary": "AA:28", "runtime_caveats": None,
                         "quota": {"state": "OK", "remainingPercent": 93.0, "selectionWeight": 0.986},
                         "receipts": brief["empty_receipt"](), "receipts_by_host": {"t3": brief["empty_receipt"](), "orca": brief["empty_receipt"]()}},
                        {**model("Example-Large", "example-large", None, 0.986, tier="frontier"),
                         "family": "openai-gpt", "in_default_orchestrator_capabilities": True, "reasoning": None,
                         "benchmark_freshness": "FRESH(0d)", "benchmark_summary": "AA:64", "runtime_caveats": None,
                         "quota": {"state": "OK", "remainingPercent": 93.0, "selectionWeight": 0.986},
                         "receipts": brief["empty_receipt"](), "receipts_by_host": {"t3": brief["empty_receipt"](), "orca": brief["empty_receipt"]()}},
                        {**model("Exhausted", "ex", None, 0.0, tier="frontier"),
                         "family": "openai-gpt", "in_default_orchestrator_capabilities": True, "reasoning": None,
                         "benchmark_freshness": "FRESH(0d)", "benchmark_summary": "AA:99", "runtime_caveats": None,
                         "quota": {"state": "EXHAUSTED", "remainingPercent": 0.0, "selectionWeight": 0.0},
                         "receipts": brief["empty_receipt"](), "receipts_by_host": {"t3": brief["empty_receipt"](), "orca": brief["empty_receipt"]()}},
                    ],
                },
                {
                    "instanceId": "acpRegistry_qoder_cli", "orcaAgentId": "qoder", "displayName": "Qoder CLI", "version": "1",
                    "t3Enabled": True, "orcaInstalled": False, "orcaSupportsModelFlag": False,
                    "usageWindows": [], "quotaAge": "unknown", "quotaStale": False, "modelCount": 3,
                    "models": [
                        {**model("Sample-Small", "mode-f", None, 1.0, tier="economy", cost_hint="flash"),
                         "family": "qwen", "in_default_orchestrator_capabilities": True, "reasoning": None,
                         "benchmark_freshness": "FRESH(0d)", "benchmark_summary": "AA:28", "runtime_caveats": None,
                         "quota": {"state": "UNREPORTED", "remainingPercent": None, "selectionWeight": 1.0},
                         "receipts": brief["empty_receipt"](), "receipts_by_host": {"t3": brief["empty_receipt"](), "orca": brief["empty_receipt"]()}},
                        {**model("Sample-Mid", "mode-w", None, 1.0, tier="workhorse", cost_hint="synthetic"),
                         "family": "sample-mid", "in_default_orchestrator_capabilities": True, "reasoning": None,
                         "benchmark_freshness": "FRESH(0d)", "benchmark_summary": "AA:47", "runtime_caveats": None,
                         "quota": {"state": "UNREPORTED", "remainingPercent": None, "selectionWeight": 1.0},
                         "receipts": brief["empty_receipt"](), "receipts_by_host": {"t3": brief["empty_receipt"](), "orca": brief["empty_receipt"]()}},
                        {**model("旗舰（Ultra）", "mode-u", None, 1.0, is_meta_router=True, tier="frontier"),
                         "family": "qoder-meta", "in_default_orchestrator_capabilities": True, "reasoning": None,
                         "benchmark_freshness": "FRESH(0d)", "benchmark_summary": "meta", "runtime_caveats": None,
                         "quota": {"state": "UNREPORTED", "remainingPercent": None, "selectionWeight": 1.0},
                         "receipts": brief["empty_receipt"](), "receipts_by_host": {"t3": brief["empty_receipt"](), "orca": brief["empty_receipt"]()}},
                    ],
                },
            ],
        }
        rendered = brief["render_text"](fake, include_all=False)
        self.assertIn("Tier Quick-Map", rendered)
        self.assertNotIn("prefer xhigh/max", rendered)
        self.assertIn("--effort-reason", rendered)
        self.assertIn("codex:Example-Small, qoder:Sample-Small", rendered)
        self.assertIn("NOT a preference order", rendered)
        self.assertIn("workhorse", rendered)
        self.assertIn("qoder:Sample-Mid", rendered)
        self.assertIn("frontier", rendered)
        self.assertIn("codex:Example-Large", rendered)
        self.assertNotIn("codex:Exhausted", rendered)
        self.assertNotIn("qoder:旗舰（Ultra）", rendered)


if __name__ == "__main__":
    unittest.main()
