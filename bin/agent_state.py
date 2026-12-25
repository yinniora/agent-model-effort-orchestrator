"""Explicit, local checkpoint updates. No host calls, timers or job execution."""

import argparse
import fcntl
import hashlib
import json
import math
import os
import sys
import tempfile
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path

import agent_pipeline as pipeline


@contextmanager
def locked(path):
    fd = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_symlink():
            raise ValueError("refuse to replace a symlink")
        yield


def write_json(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def version(args):
    if args.version is not None:
        if not pipeline.valid_text(args.version):
            raise ValueError("version must be a nonempty identifier")
        return args.version
    digest = hashlib.sha256()
    with args.artifact.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def verify_metrics(path, sources):
    """Recompute summaries for each named field, unit and observation window."""
    raw = path.read_bytes()
    rows = json.loads(raw)
    if not isinstance(rows, list) or not rows:
        raise ValueError("metrics must be a nonempty list")
    seen = set()
    for index, row in enumerate(rows, 1):
        error = f"metrics row {index}: "
        if not isinstance(row, dict):
            raise TypeError(error + "object required")
        identity = tuple(row.get(k) for k in ("source", "field", "window", "unit"))
        if not all(map(pipeline.valid_text, identity)) or identity in seen or identity[0] not in sources:
            raise ValueError(error + "use a recorded source and unique field, window and unit")
        seen.add(identity)
        values = row.get("values")
        if (
            not isinstance(values, list)
            or not values
            or any(
                type(v) not in (int, float) or not math.isfinite(v)
                for v in values + [row.get("mean"), row.get("max")]
            )
        ):
            raise ValueError(error + "finite values, mean and max required")
        expected = {"mean": math.fsum(values) / len(values), "max": max(values)}
        for key, val in expected.items():
            if not math.isclose(row[key], val, rel_tol=1e-9, abs_tol=1e-12):
                raise ValueError(error + key + " disagrees with input series")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def check_launch(value, model, effort):
    """Compare declared execution metadata with the actual native call, not its free-text prompt."""
    launch = json.loads(Path(value[1:]).read_text(encoding="utf-8") if value.startswith("@") else value)
    if not isinstance(launch, dict) or launch.get("fork_turns") != "none":
        raise ValueError("native dispatch must use an independent context (fork_turns=none)")
    if not model or pipeline.model_slug(model, "codex") != launch.get("model"):
        raise ValueError("native dispatch model missing or inconsistent")
    if not effort or effort == "-" or launch.get("reasoning_effort") != effort:
        raise ValueError("native reasoning_effort missing or inconsistent")


def update(state, a):
    """Never normalize historical scopes into new approvals."""
    current = pipeline.plan(state)
    v = version(a)
    if not current["scope"]:
        raise ValueError("initialize a checkpoint first")
    events = state.setdefault("events", [])
    if a.op == "revise":
        if current["action"] in {
            "arbitrate",
            "hold",
            "reconcile",
            "resume",
            "probe",
            "compare",
        } | pipeline.DELEGATED or any(e["status"] in ("running", "unknown", "insufficient") for e in events):
            raise ValueError(
                "record the outstanding decision before revising; use block --verdict REVISE for required changes"
            )
        if v == state["version"] or any(e["version"] == v for e in events):
            raise ValueError("revision requires a new artifact version")
        state["version"] = v
    else:
        if v != state["version"]:
            raise ValueError("stale receipt: version differs from the active checkpoint")
        if a.launch is not None:
            if a.stage not in pipeline.DELEGATED or a.origin != "native":
                raise ValueError("--launch needs a native delegated stage")
            check_launch(a.launch, a.model, a.effort)
        event = {
            "stage": a.stage,
            "version": v,
            "actor": a.actor,
            "ref": a.ref,
            "status": a.status,
            "origin": a.origin,
        }
        if a.stage != "investigate" and (a.lane or a.source_ref):
            raise ValueError("lane and source-ref are for investigate only")
        if a.metrics and (a.stage != "compare" or a.status != "pass"):
            raise ValueError("metrics are for compare pass only")
        for name in ("model", "effort", "verdict", "probe_ref", "lane", "source_ref", "failure"):
            if getattr(a, name) is not None:
                event[name] = getattr(a, name)
        if a.stage == "compare":
            lines = [
                e
                for e in events
                if e["stage"] == "investigate" and e["version"] == v and e["status"] == "pass"
            ]
            event["evidence_hash"] = pipeline.evidence_digest(lines)
            if a.status == "pass":
                if a.metrics:
                    event["metrics_hash"] = verify_metrics(a.metrics, {e.get("source_ref") for e in lines})
                elif "quantitative" in state["facts"]:
                    raise ValueError("quantitative comparison requires --metrics FILE")
        old = next((e for e in events if e["ref"] == a.ref), None)
        if old:
            for key in ("scope", "input_ref", "lane"):
                if key in old:
                    event.setdefault(key, old[key])
            if old == event:
                return current
            if old["status"] not in ("running", "unknown", "insufficient") or any(
                event.get(k) != val for k, val in old.items() if k != "status"
            ):
                raise ValueError("receipt is final or its identity changed")
            old.update(event)
        else:
            # A qualified lead contributes locally. The probe protects only
            # the affected outbound request, regardless of which line starts first.
            local_line = (
                a.stage == "investigate" and a.actor in state["authors"] and current.get("lead_allowed")
            )
            lead_during_probe = (
                local_line and current["action"] == "probe" and current.get("stage") == a.stage
            )
            if (
                a.stage != current["action"] and not lead_during_probe
            ) or a.stage not in pipeline.RECEIPT_STAGES:
                raise ValueError("expected next action: " + current["action"])
            event["scope"] = current["receipt_scope"]
            if "dependent" in state["facts"] and a.stage != "upstream":
                event["input_ref"] = next(
                    e["ref"] for e in events if e["stage"] == "upstream" and e["version"] == v
                )
            if (
                a.stage in pipeline.DELEGATED
                and "probe-required" in state["facts"]
                and not local_line
                and not a.probe_ref
            ):
                raise ValueError("record the validated probe_ref")
            if a.stage in pipeline.DELEGATED and not (a.model and a.effort):
                raise ValueError("delegated receipt requires actual --model and --effort")
            if a.status in ("block", "unknown", "failed", "insufficient"):
                # These outcomes short-circuit plan(). Validate the seat first.
                seat = dict(event, status="running")
                seat.pop("verdict", None)
                seat.pop("failure", None)
                check = pipeline.plan(dict(state, events=events + [seat]))
                if check["action"] == "hold":
                    raise ValueError(check["reason"])
            events.append(event)
    decision = pipeline.plan(state)
    if decision["action"] == "hold":
        raise ValueError(decision["reason"])
    return decision


def choice_context(state, decision, family):
    # Version changes are expected for rechecks. Keep the original decision,
    # role, authors and task requirements fixed.
    return {
        "policy": decision["policy"],
        "task": state["task"],
        "spec": state.get("spec"),
        "authors": sorted(state["authors"]),
        "facts": decision["facts"],
        "stage": decision["action"],
        "family": family,
    }


def choice_digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def save_choice(path, state, decision, args, target):
    data = {
        "context": choice_context(state, decision, args.review_of),
        "version": state["version"],
        "scope": decision["receipt_scope"],
        "candidate": [target["providerInstanceId"], target["model"], args.candidate[0][2]],
        "routine": args.routine,
        "focus": args.focus,
        "against": args.against,
        "model_reason": args.model_reason,
        "joint": bool(getattr(args,"item",None)),
    }
    with locked(path):
        if path.exists():
            raise ValueError("choice already exists; use another file")
        write_json(path, dict(data, checksum=choice_digest(data)))


def reuse_choice(path, state, decision, args):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.pop("checksum", None) != choice_digest(data):
        raise ValueError("invalid or edited choice; reselect")
    if data.get("context") != choice_context(state, decision, args.review_of):
        raise ValueError("task, role or requirements changed; reselect")
    if data["version"] == state["version"] or not any(
        e["stage"] == decision["action"]
        and e["version"] == data["version"]
        and e["scope"] == data["scope"]
        and e["status"] in ("block", "pass")
        and e.get("origin", "native") == "native"
        and pipeline.matches_choice(e.get("model"), e.get("effort"), data["candidate"])
        for e in state.get("events", [])
    ):
        raise ValueError("need a different version and a matching prior native review receipt")
    # The saved effort identifies the previous receipt only.
    args.candidate = [[*data["candidate"][:2], args.effort]]
    args.routine, args.focus = data["routine"], data["focus"]
    args.against, args.model_reason = data["against"], data["model_reason"]
    if data.get("joint"):
        import agent_items
        args.item = [agent_items.identity("t3", *args.candidate[0])]
        args.peer = agent_items.identity("t3", *args.against)
        args.model_reason = args.effort_reason


def check_reuse(data, args):
    if not data.get("t3_receipts_readable"):
        raise ValueError("cannot verify native history; reselect after checking the host")
    for provider, slug, _ in (args.candidate[0], args.against):
        p = next((p for p in data["providers"] if p["instanceId"] == provider), None)
        if not p or not p.get("auth_confirmed") or p.get("quotaStale", True):
            raise ValueError("refresh provider login and quota before reusing")
        entry = next((m for m in p["models"] if m["slug"] == slug), None)
        if not entry:
            raise ValueError("original model unavailable")
        if args.core and not entry.get("benchmark_freshness", "").startswith("FRESH"):
            raise ValueError("refresh core benchmark evidence before reusing")


def observe(state, a):
    """Single job observation, with durable notifications until explicitly acknowledged."""
    previous = state.get("latest")
    if (state or a.file.exists()) and state.get("kind") != "observation-v1":
        raise ValueError("expected a separate observation file")
    if a.op == "ack":
        if not any(e["event"] == a.event for e in state["pending"]):
            raise ValueError("unknown event")
        state["pending"] = [e for e in state["pending"] if e["event"] != a.event]
    now = a.at if a.at is not None else int(time.time())
    expired = bool(
        previous
        and previous["status"] not in ("failed", "succeeded")
        and previous["due"] is not None
        and now > previous["due"]
    )
    unresolved = expired or any(e["missed_due"] or e["status"] == "unknown" for e in state.get("pending", []))
    if a.op != "observe":
        return {
            "action": "reconcile" if unresolved else "notify" if state["pending"] else "quiet",
            "pending": state["pending"],
            "latest": previous,
        }
    if not all(map(pipeline.valid_text, (a.job, a.phase, a.ref))) or now < 0:
        raise ValueError("job, phase, timestamp and evidence ref required")
    if (a.status == "running" and a.due is None) or (
        a.status not in ("failed", "succeeded") and a.due is not None and a.due <= now
    ):
        raise ValueError("use a future --due timestamp for unfinished work")
    item = {"job": a.job, "phase": a.phase, "status": a.status, "at": now, "due": a.due, "ref": a.ref}
    if previous:
        if previous["job"] != a.job or now < previous["at"]:
            raise ValueError("another job or outdated observation")
        if previous["status"] in ("failed", "succeeded") and (
            a.status != previous["status"] or a.phase != previous["phase"]
        ):
            raise ValueError("use a new file for a new job attempt")
    else:
        state.update(kind="observation-v1", pending=[])
    changed = (not previous and a.status != "running") or (
        previous and (previous["phase"], previous["status"]) != (a.phase, a.status)
    )
    state["latest"] = item
    if not changed and not expired:
        return {"action": "quiet", "pending_count": len(state["pending"]), "due": a.due}
    # Serialize same-second changes using a counter independent of observation time.
    last = state.get("last_event", previous["at"] if previous else -1)
    state["last_event"] = max(now, last + 1)
    event = dict(item, event=str(state["last_event"]), missed_due=expired)
    state["pending"].append(event)
    return dict(event, action="reconcile" if unresolved or a.status == "unknown" else "notify")


def observation_time(value):
    if value.isdecimal():
        return int(value)
    try:
        dt = datetime.fromisoformat(value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else ""))
        if dt.tzinfo is not None:
            return int(dt.timestamp())
    except (ValueError, OverflowError):
        pass
    raise argparse.ArgumentTypeError("use Unix seconds or ISO 8601 with an explicit offset")


def main(argv):
    p = argparse.ArgumentParser(prog="agent-model-brief flow")
    sub = p.add_subparsers(dest="op", required=True)
    for op in ("init", "record", "revise", "observe", "inspect", "ack"):
        c = sub.add_parser(op)
        c.add_argument("file", type=Path)
        if op in ("init", "record", "revise"):
            group = c.add_mutually_exclusive_group(required=True)
            group.add_argument("--version")
            group.add_argument("--artifact", type=Path)
        else:
            c.add_argument(
                "--at", type=observation_time, help="Unix seconds or ISO 8601 with timezone, default now"
            )
        if op == "init":
            c.add_argument("--task", required=True)
            c.add_argument("--facts", required=True)
            c.add_argument("--author", action="append", required=True)
            c.add_argument("--prior-actor", action="append")
            c.add_argument("--spec")
        elif op == "record":
            c.add_argument("stage", choices=sorted(pipeline.RECEIPT_STAGES))
            c.add_argument(
                "status", choices=["running", "unknown", "pass", "block", "failed", "insufficient"]
            )
            c.add_argument(
                "--failure",
                choices=sorted(pipeline.FAILURES),
                help="Cause of a failed attempt, not a verdict",
            )
            c.add_argument(
                "--launch",
                metavar="JSON|@FILE",
                help="Check actual Codex spawn arguments against this receipt",
            )
            c.add_argument(
                "--metrics", type=Path, help="Unrounded source series and claimed mean/max for compare pass"
            )
            for name in ("actor", "ref", "model", "effort", "verdict", "probe-ref", "lane", "source-ref"):
                c.add_argument("--" + name, required=name in ("actor", "ref"))
            c.add_argument("--origin", choices=sorted(pipeline.ORIGINS), default="native")
        elif op == "observe":
            for name in ("job", "phase", "ref"):
                c.add_argument("--" + name, required=True)
            c.add_argument(
                "--status", choices=["running", "blocked", "unknown", "failed", "succeeded"], required=True
            )
            c.add_argument(
                "--due",
                type=observation_time,
                help="next expected observation, Unix seconds or ISO 8601 with timezone",
            )
        elif op == "ack":
            c.add_argument("--event", required=True)
    a = p.parse_args(argv)
    try:
        with nullcontext() if a.op == "inspect" else locked(a.file):
            if a.op == "init":
                if a.file.exists():
                    raise ValueError("checkpoint already exists")
                state = {
                    "task": a.task,
                    "facts": a.facts.split(","),
                    "authors": a.author,
                    "version": version(a),
                    "events": [],
                }
                if a.spec:
                    state["spec"] = a.spec
                if a.prior_actor:
                    state["prior_actors"] = a.prior_actor
                result = pipeline.plan(state)
            else:
                state = (
                    {}
                    if a.op == "observe" and not a.file.exists()
                    else json.loads(a.file.read_text(encoding="utf-8"))
                )
                if not isinstance(state, dict):
                    raise ValueError("invalid checkpoint")
                if a.op in ("observe", "inspect", "ack"):
                    result = observe(state, a)
                else:
                    result = update(state, a)
            if a.op != "inspect":
                write_json(a.file, state)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ValueError, OSError, KeyError, TypeError, OverflowError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
