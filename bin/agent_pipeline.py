"""Offline decision graph. It returns obligations, never executes work or authorizes a side effect."""
import hashlib
import json
from pathlib import Path

POLICY = "1.0"
CORE = ("design", "algorithm", "causal", "statistics", "conclusion", "training-change")
DOMAINS = {"product", "ui", "data", "architecture", "delivery"}
REVIEW = {"review", "conflict", "coupled", "tradeoff", "critical-change", "policy-change"}
BASIS = {"explicit", "counterexample", "recurring"}
SIGNALS = DOMAINS | REVIEW | set(CORE) | BASIS | {
    "quick", "script", "gap", "separable", "benefit", "pressure", "isolated",
    "external", "uncertain", "existing", "progress", "child", "solo", "unavailable",
    "dependent", "probe-required", "engineering", "research", "route", "quantitative",
}
INDEPENDENT = {"independent_design", "crosscheck", "acceptance", "adjudicate"}
DELEGATED = INDEPENDENT | {"dispatch", "investigate"}
RECEIPT_STAGES = DELEGATED | {"settle_design", "implement", "script", "verify", "resolve", "direct", "preflight", "upstream", "compare"}
ORIGINS = {"native", "imported", "cache", "fallback", "replacement"}
FAILURES = {"quota", "auth", "region", "network", "timeout", "service", "cancelled"}
T3_TO_ORCA_AGENT = {"antigravity": "antigravity", "codex": "codex", "claudeAgent": "claude",
                    "acpRegistry_qoder_cli": "qoder"}
ORCA_TO_T3_INSTANCE = {v: k for k, v in T3_TO_ORCA_AGENT.items()}


def model_slug(value, provider=None):
    """Only strip a recognized provider prefix. Other slashes may belong to the slug."""
    prefix, sep, slug = (value or "").partition("/")
    instance = ORCA_TO_T3_INSTANCE.get(prefix, prefix)
    if sep and (instance in T3_TO_ORCA_AGENT or instance == provider):
        if provider and provider != instance:
            raise ValueError("receipt provider differs from selected provider")
        if not valid_text(slug):
            raise ValueError("missing model slug")
        return slug
    return value


def matches_choice(model, effort, choice):
    """Read old receipts without treating an explicit provider mismatch as a match."""
    provider, slug, previous = choice
    aliases = {provider, T3_TO_ORCA_AGENT.get(provider, provider)}
    return (model == slug or any(model == p + "/" + slug for p in aliases)) and (
        effort or "").casefold() == previous.casefold()


def parse_flow(value):
    if value.startswith("@"):
        return json.loads(Path(value[1:]).read_text(encoding="utf-8"))
    return {"facts": value.split(",")}


def _count(facts, key):
    values = [f.split("=", 1)[1] for f in facts if f.startswith(key + "=")]
    if not values:
        return 0
    if len(values) != 1 or not values[0].isdecimal() or int(values[0]) < 1:
        raise ValueError(f"use one positive {key}=N")
    return int(values[0])


def valid_text(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def evidence_digest(events):
    """Bind the neutral comparison to the actual independent returns, in any arrival order."""
    return "sha256:" + hashlib.sha256(json.dumps(sorted(events, key=lambda x: x["ref"]),
                                                sort_keys=True).encode()).hexdigest()


def research_lanes(facts, workers, batch, authors, prior):
    need = max(2, workers)
    lanes = [e.get("lane","").casefold() for e in batch]
    missing = sorted({"evidence", "alternative"} - set(lanes))
    owner_seats = sum(e["actor"] in authors for e in batch)
    owner_allowed = not (workers >= 2 or facts & {"gap", "isolated"})
    if workers == 1 and not owner_allowed:
        raise ValueError("one isolated worker cannot cover two independent lines without a qualified lead")
    if owner_seats > int(owner_allowed) or any(e["actor"] in prior - authors for e in batch):
        raise ValueError("independent research needs fresh contexts and at most one qualified lead")
    if workers == 1 and len(batch) - owner_seats > 1:
        raise ValueError("workers=1 reserves one line for the qualified lead")
    if not all(lanes) or len(set(lanes)) != len(batch) or len(missing) > need - len(batch):
        raise ValueError("use distinct --lane names, including evidence and alternative")
    return need, dict(remaining_lanes=missing, lead_allowed=owner_allowed and not owner_seats,
                      brief="Separate contexts: share only the problem, constraints, raw sources and tests. "
                            "Return evidence, counterexamples and uncertainties before reading other proposals.")


def plan(state):
    """Pure reducer over caller-supplied facts and version-bound native receipts."""
    if not isinstance(state, dict) or set(state) - {"facts","task","version","authors","events","spec","prior_actors","probes"}:
        raise ValueError("unknown flow fields")
    raw = state.get("facts")
    if not isinstance(raw, list) or not raw or not all(map(valid_text, raw)):
        raise ValueError("supply a nonempty list of facts")
    facts = set(raw)
    unknown = sorted(f for f in facts - SIGNALS if not f.startswith(("workers=", "reviews=")))
    if unknown:
        raise ValueError("unknown facts: " + ", ".join(unknown))
    workers, reviews = _count(facts, "workers"), _count(facts, "reviews")
    if facts & BASIS and "policy-change" not in facts:
        raise ValueError("change basis requires policy-change")
    if "child" in facts and (workers or reviews):
        raise ValueError("a child cannot fulfill new delegation slots")
    core = sorted(facts.intersection(CORE))
    if len(core) > 1:
        raise ValueError("classify one substantive decision at a time")
    authors, events = state.get("authors", []), state.get("events", [])
    if not isinstance(authors, list) or not all(map(valid_text, authors)) or not isinstance(events, list):
        raise ValueError("authors and events must be lists")
    task, version = state.get("task"), state.get("version")
    bound = all(map(valid_text, (task, version))) and bool(authors)
    history = state.get("prior_actors", [])
    if not isinstance(history, list) or not all(map(valid_text, history)):
        raise ValueError("prior_actors must be a list of context IDs")
    if (events or any(k in state for k in ("task","version","authors","spec","prior_actors","probes"))) and not bound:
        raise ValueError("a checkpoint requires task, version and author context IDs")
    probes = state.get("probes", [])
    if not isinstance(probes, list) or any(
            not isinstance(p, dict) or set(p) != {"challenge","ref","status","origin","scope","stage","model"}
            or p["stage"] not in DELEGATED
            or not all(map(valid_text,p.values())) or p["origin"] != "native" or p["status"] != "pass"
            for p in probes):
        raise ValueError("probes require a validated native sample, challenge and receipt")
    if "spec" in state and not valid_text(state["spec"]):
        raise ValueError("spec must identify the frozen requirements")
    project = len(facts & DOMAINS) >= 2 or bool(facts & {"policy-change","engineering"})
    if "route" in facts and not core:
        core = ["design"]
    research = bool(facts & {"research","route"} or (core and "tradeoff" in facts))
    if "quantitative" in facts and not research:
        raise ValueError("quantitative requires research, route or a core tradeoff")
    check = bool(core or reviews or facts & REVIEW)
    required = bool(workers or facts & {"gap","isolated"})
    optional = {"separable","benefit"} <= facts and "script" not in facts
    stages = ["upstream"] if "dependent" in facts else []
    if research:
        stages.extend(["investigate", "compare", "crosscheck"])
        if facts & {"conflict", "gap"}:
            stages.append("adjudicate")
        stages.append("settle_design" if project else "resolve")
    elif project:
        stages.extend(["independent_design", "settle_design"])
    started = any(isinstance(e, dict) and e.get("stage") == "dispatch" and e.get("status") != "failed"
                  and e.get("version") == version for e in events)
    if not research and (required or (optional and (started or not facts & {"solo","unavailable"}))):
        stages.append("dispatch")
    if project:
        # Research workers cover the search, not the subsequent implementation.
        stages.append("dispatch" if research and "gap" in facts else "implement")
    if project or ("script" in facts and not research):
        stages.append("script" if not project else "verify")
    elif "dispatch" in stages:
        stages.append("verify")
    if project or (check and not research):
        stages.extend(["acceptance" if project else "crosscheck", "resolve"])
    if not stages or stages == ["upstream"]:
        stages.append("direct")
    if "external" in facts and not facts & {"progress", "child"}:
        stages.extend(["preflight","handoff"])

    # Execution constraints can add a preflight or prevent a new dispatch without
    # changing what was reviewed. Scientific risk and requested coverage still bind.
    stable = sorted(facts - {"pressure","unavailable","progress","uncertain","existing","external","solo","probe-required"})
    def scope_for(rev, part="artifact"):
        return hashlib.sha256(json.dumps([POLICY, task, part, state.get("spec"), rev, stable, sorted(authors)]).encode()).hexdigest()
    scope = scope_for(version) if bound else None
    reuse_design = project and not research and state.get("spec") and "dependent" not in facts
    design_scope = scope_for(state["spec"], "design") if reuse_design else scope
    early = {"independent_design","settle_design"}
    result = dict(policy=POLICY, facts=sorted(facts), scope=scope, stages=stages,
                  core=core[0] if core else None, workers=workers, reviews=reviews)
    def emit(action, reason, **fields):
        return dict(result, action=action, reason=reason,
                    receipt_scope=design_scope if action in early else scope, **fields)

    if "uncertain" in facts:
        return emit("reconcile", "check native receipt before any retry")
    if "existing" in facts:
        return emit("resume", "follow the original external operation, never resubmit")
    if "child" in facts:
        return emit("direct", "assigned scope only; return gaps to owner without recursion", stages=["direct"])
    if "progress" in facts and len(facts - {"pressure","progress"}) > 0:
        raise ValueError("use progress alone only for a wake without a new decision")
    if "progress" in facts:
        return emit("ack", "no new decision or dependency", stages=[])
    if "policy-change" in facts and not facts & BASIS:
        return emit("observe", "repair the instance and record evidence before changing policy", stages=[])
    records = {}
    refs = {p["ref"] for p in probes}
    if len(refs) != len(probes):
        raise ValueError("one sample receipt cannot cover multiple probes")
    rejected = set()
    participants = set(authors)
    prior_contexts = set(history)
    for event in events:
        keys = {"stage","version","scope","actor","ref","status"}
        extra = {"model","origin","input_ref","probe_ref","effort","verdict","lane","source_ref","evidence_hash","metrics_hash","failure"}
        if (not isinstance(event, dict) or not keys <= event.keys() or set(event) - keys - extra
                or not all(valid_text(v) for v in event.values())):
            raise ValueError(f"invalid receipt {len(refs)+1}: check fields and use flow record")
        if event["ref"] in refs:
            raise ValueError("one receipt cannot cover multiple slots; update its current status in place")
        refs.add(event["ref"])
        stage, actor, status = event["stage"], event["actor"], event["status"]
        if status == "failed":
            if stage not in DELEGATED or event.get("failure") not in FAILURES or "verdict" in event:
                raise ValueError("failed requires a delegated stage, --failure and no review verdict")
        elif "failure" in event:
            raise ValueError("use failed --failure for execution errors, not block")
        # Validate each terminal research record before another slot can short-circuit the join.
        if stage == "investigate" and status == "pass" and not event.get("source_ref"):
            raise ValueError("completed research needs --source-ref pointing to primary evidence")
        if "verdict" in event:
            if event["verdict"].casefold() in {"quota_exhausted", "auth_error", "timeout", "network_error"}:
                raise ValueError("execution error: record failed --failure quota|auth|timeout|network, without --verdict")
            allowed = {"pass": {"PASS","APPROVE","APPROVED","APPROVE_WITH_REVISIONS","PASS_WITH_REVISIONS"},
                       "block": {"BLOCK","BLOCKED","REJECT","REJECTED","REVISE"}}
            if event["verdict"].upper() not in allowed.get(status, set()):
                raise ValueError("verdict contradicts status or is not recognized; use block for REVISE")
        if event.get("origin","native") not in ORIGINS:
            raise ValueError("unknown result origin")
        if stage not in RECEIPT_STAGES or status not in ("pass","block","running","unknown","failed","insufficient"):
            raise ValueError("unrecognized receipt stage or status")
        # Preserve failed attempts and reviewer history without consuming a
        # seat, supplying evidence or counting an execution error as rejection.
        if status == "failed":
            prior_contexts.add(actor)
            continue
        design_receipt = stage in early and design_scope != scope
        expected = design_scope if design_receipt else scope_for(event["version"])
        if (stage == "dispatch" and optional and not required and stage not in stages
                and status == "block" and event["version"] != version and event["scope"] == expected):
            rejected.add(event["version"])
            prior_contexts.add(actor)
            continue
        if event["scope"] != expected or stage not in stages:
            # Stale evidence cannot approve new work, but its author is still known.
            prior_contexts.add(actor)
            if status != "pass" or event["version"] == version:
                return emit("reconcile", "check the original version and coverage; never rewrite an old receipt",
                            receipt_ref=event["ref"], expected_scope=expected, actual_scope=event["scope"])
            continue
        if status == "block":
            rejected.add(event["version"])
        if event["version"] != version and not (design_receipt and status == "pass"):
            if status in ("unknown","running","insufficient"):
                return emit("reconcile", "earlier work may still be active")
            prior_contexts.add(actor)
            continue
        records.setdefault(stage, []).append(event)
        if stage in ("dispatch","independent_design","implement","verify","script","upstream",
                     "investigate","compare"):
            participants.add(actor)

    if len(rejected) >= 2:
        return emit("arbitrate", "repeated blockers; no automatic retry or release")
    if version in rejected:
        return emit("repair", "resolve blocker on a new version, never overwrite rejection")
    for stage in stages:
        batch = records.get(stage, [])
        details = {}
        if stage == "handoff":
            return emit("handoff", "owner must verify current authorization, dependencies and unique identity")
        if any(x["status"] == "unknown" for x in batch):
            return emit("reconcile", "unknown native outcome", stage=stage)
        if any(x["status"] == "insufficient" for x in batch):
            return emit("reconcile", "supplement evidence before resolving the existing receipt", stage=stage)
        if any(x.get("origin","native") != "native" and (stage in DELEGATED or "model" in x)
               for x in batch):
            return emit("hold", "non-native work cannot claim a delegated slot or model", stage=stage)
        if "dependent" in facts:
            if stage == "upstream" and len(batch) > 1:
                return emit("hold", "bind one verified input manifest per unit", stage=stage)
            if stage != "upstream" and any(x.get("input_ref") != records["upstream"][0]["ref"] for x in batch):
                return emit("hold", "downstream work must reference the accepted input", stage=stage)
        guarded = stage in DELEGATED and "probe-required" in facts
        # New faults constrain new assignments. Check an existing probe against
        # the version on which the work actually ran, even for reused designs.
        samples = {p["ref"]: p["model"] for p in probes if p["scope"] == scope and p["stage"] == stage}
        for x in batch:
            if "probe_ref" in x and not any(
                    p["ref"] == x["probe_ref"] and p["model"] == model_slug(x.get("model"))
                    and p["scope"] == scope_for(x["version"]) and p["stage"] == stage for p in probes):
                return emit("hold", "mismatched sample for guarded work", stage=stage)
        if stage in INDEPENDENT:
            excluded = (set(authors) | {x["actor"] for x in records.get("upstream", [])}
                        if stage == "independent_design" else participants)
            if stage in ("adjudicate","acceptance"):
                excluded = excluded | {x["actor"] for k in ("crosscheck","adjudicate") if k != stage
                                       for x in records.get(k, [])}
            if stage == "acceptance":
                excluded = excluded | {x["actor"] for x in records.get("settle_design", [])}
            if any(x["actor"] in excluded | prior_contexts for x in batch):
                return emit("hold", "review requires a fresh independent context", stage=stage)
        if stage == "dispatch" and (workers or facts & {"gap","isolated"}) and any(x["actor"] in authors for x in batch):
            return emit("hold", "an isolated worker cannot be the assigning context", stage=stage)
        need = max(1, workers if stage == "dispatch" and not research else reviews if stage in ("acceptance","crosscheck") else 1)
        if stage == "investigate":
            need, details = research_lanes(facts, workers, batch, set(authors), prior_contexts)
            if workers == 1 and len(batch) == 1 and batch[0]["actor"] not in authors:
                details["lead_only"] = True
        elif stage == "compare":
            digest = evidence_digest(records["investigate"])
            if any(e.get("evidence_hash") != digest for e in batch):
                return emit("reconcile", "research inputs changed; compare current evidence", stage=stage)
            if "quantitative" in facts and any(e["status"]=="pass" and not e.get("metrics_hash") for e in batch):
                return emit("hold", "verify numerical summaries before review", stage=stage)
            details = dict(evidence_hash=digest, sources=[e["source_ref"] for e in records["investigate"]],
                           metrics_required="quantitative" in facts)
        elif research and stage in ("crosscheck","adjudicate"):
            details = dict(sources=[e["source_ref"] for e in records["investigate"]],
                           comparison=records["compare"][0]["ref"],
                           brief="Verify primary evidence and strongest counterarguments before ruling.")
            if stage == "adjudicate":
                details["objections"] = [e["ref"] for e in records["crosscheck"]]
        elif stage == "crosscheck" and result["core"] in ("design","algorithm"):
            details = dict(scope_check="For open alternatives use research; for a consequential route choice use route before drafting.")
        if need > 1 and any(not valid_text(x.get("model")) for x in batch):
            raise ValueError("multi-model stages require a canonical model ID on each receipt")
        if need > 1:
            if len({x["actor"] for x in batch}) != len(batch) or len({model_slug(x["model"]) for x in batch}) != len(batch):
                return emit("hold", "duplicate model, evidence or actor in isolated work", stage=stage)
        have = len({x["actor"] for x in batch})
        busy = any(x["status"] == "running" for x in batch)
        if have < need or busy:
            if any(records.get(k) for k in stages[stages.index(stage)+1:]):
                return emit("hold", "later evidence cannot bypass an incomplete prerequisite", stage=stage)
            if busy and have >= need:
                return emit("resume", "reuse existing work and follow native wake", stage=stage)
            if details.get("lead_only"):
                return emit(stage, "only the qualified lead's line remains", remaining=1, delegate=False, **details)
            if stage in DELEGATED and facts & {"solo","unavailable"}:
                return emit("hold", "required role unavailable; continue safe preparation only", stage=stage)
            reserved = sorted({model_slug(x["model"]) for x in batch if valid_text(x.get("model"))})
            if guarded and not set(samples.values()).difference(reserved):
                return emit("probe", "validate one sample on the affected route before dispatch",
                            stage=stage, delegate=False, independent=stage in INDEPENDENT,
                            reserved_models=reserved, remaining=1, **details)
            return emit(stage, "next uncovered obligation", remaining=need-have,
                        reserved_models=reserved,
                        independent=stage in INDEPENDENT, delegate=stage in DELEGATED, **details)
    return emit("deliver", "declared checks complete; report evidence and limitations")


def bind_candidate(result, args):
    """Apply the same graph decision at the existing T3 selection boundary."""
    if not result.get("delegate") and not (result["action"] == "probe" and args.sample_only):
        raise ValueError(f"flow requires {result['action']} before a new delegation")
    if not result["scope"] and (result["core"] or "independent_design" in result["stages"] or "investigate" in result["stages"]):
        raise ValueError("project/research/core dispatch needs --flow @FILE; start with flow init and retain the same checkpoint")
    if result["independent"] and not args.review_of:
        raise ValueError("independent phase requires --review-of FAMILY")
    if not result["independent"] and args.review_of:
        raise ValueError("use --review-of for the independent phase, not execution")
    if result["core"]:
        if args.routine or args.core not in (None, "pool", result["core"]):
            raise ValueError("flow and requested capability disagree")
        args.core = result["core"]
    elif args.core:
        raise ValueError("declare the actual core decision in the flow")
    elif not args.routine and not args.allow_meta and not (len(args.candidate) == 1 and args.candidate[0][2] == "-"):
        args.routine = 2
