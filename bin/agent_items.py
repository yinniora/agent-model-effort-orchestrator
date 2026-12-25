"""One host-specific item per selectable configuration. All views are derived, never persisted."""

from math import ceil, isfinite
from urllib.parse import quote, unquote

import agent_leaderboards as boards


def identity(host, provider, slug, effort):
    return "/".join(quote(part, safe="") for part in (host, provider, slug, effort))


def decode(key, host):
    parts = [unquote(part) for part in key.split("/")]
    if len(parts) != 4 or not all(parts) or parts[0] != host or identity(*parts) != key:
        raise ValueError(
            "expected canonical host/provider/model/effort from --items on this host"
        )
    return parts[1:]


def sample(receipt, option, effort, status, start, end):
    """Operational observations only. Missing effort never means fixed or none."""
    if not option or not effort or status not in ("completed", "failed"):
        return
    counts = (
        receipt.setdefault("by_effort", {})
        .setdefault(option, {})
        .setdefault(effort, {"completed": 0, "failed": 0, "durations": []})
    )
    counts[status] += 1
    if status == "completed" and end and start and end >= start:
        counts["durations"].append((end - start).total_seconds())


def operational(history, option_id, effort):
    row = history.get("by_effort", {}).get(option_id, {}).get(effort, {})
    n = row.get("completed", 0) + row.get("failed", 0)
    times = sorted(row.get("durations", []))
    return dict(
        attempts=n,
        failed=row.get("failed", 0),
        failure_rate=row["failed"] / n if n else None,
        timed=len(times),
        mean_seconds=round(sum(times) / len(times), 3) if times else None,
        p90_seconds=times[ceil(len(times) * 0.9) - 1] if times else None,
    )


def _number(x):
    return type(x) in (int, float) and isfinite(x) and x >= 0


def measurements(model, effort, focuses):
    """Values are compared only within the same source, benchmark and harness."""
    result = {f: {} for f in focuses}
    if effort == "-":
        return result
    public = model.get("leaderboards", {})
    for _, (metric, focus) in boards.METRICS.items():
        if focus in result:
            row = public.get("AA", {}).get(metric, {}).get(effort)
            if row and _number(row.get("score")):
                result[focus][f"AA/{boards.SOURCES['AA'][1]}/{metric}"] = row["score"]
    if "terminal" in result:
        for row in public.get("TB", []):
            if row["effort"] == effort and _number(row.get("score")):
                result["terminal"][f"TB/{boards.SOURCES['TB'][1]}/{row['harness']}"] = (
                    row["score"]
                )
    return result


def has_miss(counts):
    return bool(counts.get("miss")) or any(
        int(a) < int(b) for a, b in (v.split("/") for v in counts.get("coverage", []))
    )


def quality(metrics, local):
    if any(has_miss(x) for x in local.values()):
        return "miss"
    if all(local.get(f, {}).get("pass") for f in metrics):
        return "verified"
    if all(scores or local.get(f, {}).get("pass") for f, scores in metrics.items()):
        return "public"
    return "partial" if any(metrics.values()) or local else "unknown"


def vector(row):
    return {
        (focus, key): v
        for focus, metrics in row["metrics"].items()
        for key, v in metrics.items()
    }


def dominates(other, row):
    """No arithmetic across tests. Missing dimensions and local samples stay incomparable."""
    if (
        row["quality"] != "public"
        or other["quality"] != "public"
        or row["local"]
        or other["local"]
    ):
        return False
    x, y = vector(other), vector(row)
    return x.keys() == y.keys() and all(x[k] >= y[k] for k in y) and x != y


def registry(data, focuses, core=False, guarded=None):
    host = data["host_mode"]
    caps, costs, pools = {}, {}, {}
    unavailable = {}
    for p in data["providers"]:
        provider = p["instanceId"]
        if host == "orca" and p.get("orcaNote"):
            unavailable[provider] = p["orcaNote"]
        for m in p["models"]:
            if (
                not m.get(host + "_launchable")
                or m.get("is_legacy")
                or m.get("is_meta_router")
                or (core and m.get("tier") != "frontier")
            ):
                continue
            opt = m.get(host + "_reasoning")
            levels = opt["options"] if opt else ["-"]
            quota = m["quota"]
            pool = quota.get("pool") or provider
            if pool in pools and pools[pool] != quota:
                raise ValueError(f"inconsistent quota snapshot for {pool}")
            pools[pool] = quota
            for effort in levels:
                key = identity(host, provider, m["slug"], effort)
                if key in caps:
                    raise ValueError("duplicate item: " + key)
                metrics = measurements(m, effort, focuses)
                local = {
                    f: values[effort]
                    for f, values in m.get("specialty_outcomes", {}).items()
                    if f in focuses and effort in values
                }
                option_id = opt["id"] if opt else None
                native = {option_id: effort} if opt else {}
                state = "ready"
                if quota["selectionWeight"] <= 0:
                    state = "exhausted"
                elif guarded and guarded(provider, m["slug"], native):
                    state = "probe"
                caps[key] = dict(
                    name=m["name"],
                    provider=provider,
                    model=m["slug"],
                    effort=effort,
                    family=m.get("family"),
                    tier=m.get("tier"),
                    option=option_id,
                    availability=state,
                    metrics=metrics,
                    local=local,
                    quality=quality(metrics, local),
                    benchmark_key=m.get("benchmark_key"),
                    benchmark_freshness=m.get("benchmark_freshness"),
                    modalities=(m.get("profile") or {}).get("modalities"),
                    context=m.get("t3_context") if host == "t3" else None,
                )
                # No interpolating unpinned prices, stale curves or another effort.
                index = (
                    m.get("leaderboards", {})
                    .get("AA", {})
                    .get("Index", {})
                    .get(effort, {})
                    if opt
                    else {}
                )
                observed = operational(
                    m.get("receipts_by_host", {}).get(host, {}), option_id, effort
                )
                costs[key] = dict(
                    pool=pool,
                    observed=observed,
                    aa_usd=index.get("cost_usd"),
                    aa_seconds=index.get("seconds"),
                    subscription_units=None,
                )
    candidates = [
        k
        for k, r in caps.items()
        if r["availability"] == "ready" and r["quality"] in ("verified", "public")
    ]
    for k in candidates:
        caps[k]["dominated_by"] = [v for v in candidates if dominates(caps[v], caps[k])]
    shortlist = [k for k in candidates if not caps[k]["dominated_by"]]
    if host == "orca" and data.get("orca_runtime", {}).get("error"):
        unavailable["orca"] = data["orca_runtime"]["error"]
    return dict(
        host=host,
        as_of=data.get("generated_at"),
        days=data.get("receipt_window_days"),
        unavailable=unavailable,
        sources=data.get("benchmark_cache", {}).get("leaderboards", {}),
        focuses=focuses,
        capability=caps,
        cost=costs,
        pools=pools,
        shortlist=shortlist,
    )


def choose(tables, keys, equivalent):
    """Ties require explicit equivalence and no conflicting exact evidence."""
    caps = tables["capability"]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate item")
    rows = [caps[k] for k in keys]
    if any(
        r["availability"] != "ready" or r["quality"] not in ("verified", "public")
        for r in rows
    ):
        raise ValueError(
            "unavailable, missing, partial or missed evidence; compare one --item with --peer"
        )
    if not equivalent:
        winners = [
            k for k in keys if all(dominates(caps[k], caps[j]) for j in keys if j != k)
        ]
        if len(winners) == 1:
            return winners[0]
        raise ValueError("no clear quality winner; compare one --item with --peer")
    if not all(r["quality"] == "verified" for r in rows):
        if not all(
            r["quality"] == "public" and vector(r) == vector(rows[0]) and not r["local"]
            for r in rows
        ):
            raise ValueError(
                "quality not established as equal; compare one --item with --peer"
            )
    costs = tables["cost"]
    pools = tables["pools"]

    def pressure(cost):
        return {"normal": 0, "watch": 1, "conserve": 2}.get(
            pools[cost["pool"]].get("pressure")
        )

    # Operational history mixes tasks. Do not price a new task from their failure rate or duration.
    for measure in (pressure, lambda c: c["aa_usd"], lambda c: c["aa_seconds"]):
        vals = {k: measure(costs[k]) for k in keys}
        if not all(_number(x) for x in vals.values()):
            if any(x is not None for x in vals.values()):
                break
            continue
        best = min(vals.values())
        keys = [k for k in keys if vals[k] == best]
        if len(keys) == 1:
            return keys[0]
    raise ValueError("cost unknown or tied; select one --item with --peer")


def render(tables):
    lines = [
        "Item | evidence (raw scores) | execution failures/attempts | AA USD,seconds | pool",
        "Shortlist (*) is advisory. Only identical metric sets are compared. ? = unknown.",
    ]
    caps = tables["capability"]
    order = {"verified": 0, "public": 1, "partial": 2, "unknown": 3, "miss": 4}
    for key in sorted(
        caps, key=lambda k: (k not in tables["shortlist"], order[caps[k]["quality"]], k)
    ):
        r, c = caps[key], tables["cost"][key]
        obs = c["observed"]
        grades = " ".join(
            f"{name}={score:.4g}" for (_, name), score in vector(r).items()
        )
        local = " ".join(
            f"{f}:pass={v.get('pass', 0)},miss={v.get('miss', 0)}"
            for f, v in r["local"].items()
        )
        price = ",".join(
            f"{c[k]:.4g}" if c[k] is not None else "?" for k in ("aa_usd", "aa_seconds")
        )
        lines.append(
            f"{'*' if key in tables['shortlist'] else '-'} {key} {r['name']} "
            f"{r['availability']} {r['quality']} {grades} {local} | {obs['failed']}/{obs['attempts']} "
            f"| {price} | {c['pool']}"
        )
    for pool, quota in tables["pools"].items():
        lines.append(
            f"{pool}: {quota.get('pressure', 'unknown')} {quota.get('summary', '')}"
        )
    for provider, reason in tables["unavailable"].items():
        lines.append(f"{provider} unavailable: {reason}")
    return "\n".join(lines)
