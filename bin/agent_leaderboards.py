"""Read local benchmark snapshots provided by the operator. No network requests."""
import json
import sys
from datetime import datetime, timedelta

SOURCES = {
    "AA": ("https://artificialanalysis.ai/leaderboards/models", "5.1.1"),
    "TB": ("https://www.tbench.ai/?efforts=all&version=4.1", "4.1"),
}
# (short label, focus). Some tasks provide indirect evidence only.
METRICS = {
    "intelligenceIndex": ("Index", "reasoning"),
    "hle-diamond": ("HLE-D", "reasoning"),
    "frontiercode-2-0": ("FrontierCode2", "code"),
    "terminalbench-4-1": ("Terminal4.1", "terminal"),
    "terminal-bench-science": ("TB-Science", "terminal"),
    "artificial-analysis-long-context-reasoning": ("LongContext", "context"),
    "aa-briefcase": ("Briefcase", "language"),
    "automationbench-aa": ("Automation", "data"),
    "gdp-pdf": ("GDP.pdf", "extraction"),
    "ifbench": ("IFBench", "language"),
    "mmmu-pro": ("MMMU-Pro", "image"),
    "mlcr-aa": ("Medical-LCR", "context"),
    "omniscience-accuracy": ("Omniscience-accuracy", "reasoning"),
    "frontierphysics": ("FrontierPhysics", "reasoning"),
    "aa-analyst-agent": ("AnalystAgent", "data"),
}
EFFORTS = ("none", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")


def snapshots(cache, now):
    active = {}
    for key, (url, version) in SOURCES.items():
        try:
            doc = json.loads((cache / f"leaderboard-{key}.json").read_text())
            age = now - datetime.fromisoformat(doc["fetched_at"])
            if (
                doc["source"] == url
                and doc["version"] == version
                and isinstance(doc["models"], dict)
                and timedelta(0) <= age <= timedelta(days=7)
            ):
                active[key] = doc
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return active


def legend(data):
    metadata = data.get("benchmark_cache", {}).get("leaderboards", {})
    if not metadata:
        return []
    dates = ", ".join(
        f"{k} v{v['version']} {v['fetched_at'][:10]}" for k, v in metadata.items()
    )
    return [
        f"Public snapshots ({dates}, UTC): AA #rank/n computed per metric across listed configurations; "
        "TB #rank as published per agent. Indirect evidence only. See --json for source links."
    ]


def evidence(model, focuses):
    boards = model.get("leaderboards", {})
    parts = []
    options = (model.get("reasoning") or {}).get("options", [])
    aa = boards.get("AA", {})
    for ref in model.get("references", []):
        for focus in dict.fromkeys(focuses):
            value = ref["tasks"].get(focus)
            if value:
                parts.append(f"ref[{ref['label']},{ref['checked_at']}] {value}")
    for key, (label, focus) in METRICS.items():
        if focus not in focuses:
            continue
        series = aa.get(label, {})
        values = []
        for effort in (options or list(series)) + (["?"] if options else []):
            if effort not in series:
                continue
            v = series[effort]
            score = (
                f"{v['score']:.2f}"
                if key in ("intelligenceIndex", "aa-briefcase")
                else f"{100 * v['score']:.2f}%"
            )
            tag = (
                "unreported"
                if effort == "?"
                else effort
                if options
                else "external@" + effort
            )
            values.append(f"{tag}={score}#{v['rank']}/{v['total']}")
        if values:
            parts.append(f"AA{SOURCES['AA'][1]}/{label}(" + ",".join(values) + ")")
    if "terminal" in focuses:
        for v in boards.get("TB", []):
            if not options or v["effort"] in options:
                ci = "" if v["ci"] is None else f"±{v['ci']}"
                label = v["effort"] if options else "external@" + v["effort"]
                parts.append(
                    f"TB4.1/{v['harness']}@{label}={v['score']}%{ci}#{v['rank']}"
                )
    return parts


def coverage(brief):
    """List host gaps. Never count reference-only scores as effort coverage."""
    for provider in brief["providers"]:
        for model in provider["models"]:
            if model["is_meta_router"] or model["is_legacy"]:
                continue
            boards = model.get("leaderboards", {})
            aa = boards.get("AA", {})
            efforts = (model.get("reasoning") or {}).get("options", [])
            seen = {k for values in aa.values() for k in values if k in EFFORTS}
            seen.update(v["effort"] for v in boards.get("TB", []))
            matched = [k for k in efforts if k in seen]
            refs = model.get("references", [])
            flags = []
            if not model["benchmark_key"]:
                flags.append("unmapped")
            if not efforts:
                flags.append("fixed")
            if any("?" in v for v in aa.values()):
                flags.append("unreported")
            if seen.difference(efforts):
                flags.append("external-only-efforts")
            if refs:
                flags.append("references")
            if not matched:
                flags.append("no-matched-effort")
            yield dict(
                provider=provider["instanceId"],
                model=model["name"],
                flags=flags,
                catalog=model["benchmark_freshness"],
                matched=matched,
                missing=[k for k in efforts if k not in seen],
                by_metric={
                    label: [e for e in efforts if e in values]
                    for label, values in aa.items()
                },
                terminal=[
                    v["effort"] for v in boards.get("TB", []) if v["effort"] in efforts
                ],
            )


if __name__ == "__main__":
    if sys.argv[1:] == ["--coverage"]:
        print(
            json.dumps(
                list(coverage(json.load(sys.stdin))), ensure_ascii=False, indent=2
            )
        )
    else:
        sys.exit("usage: agent-model-brief --host t3 --json | python3 bin/agent_leaderboards.py --coverage")
