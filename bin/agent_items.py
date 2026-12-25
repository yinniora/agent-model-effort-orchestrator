"""One host-specific item per selectable configuration. All views are derived, never persisted."""

import re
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
    return better_evidence(other, row)


def cost_order(tables, first, second, *, equivalent=False):
    """Return -1/0/1 or None. Different tasks' raw durations aren't prices."""
    a, b = (tables["cost"][k] for k in (first, second))
    if not _number(a["aa_usd"]) or not _number(b["aa_usd"]):
        return None
    if equivalent and a["pool"] != b["pool"]:
        levels = {"normal": 0, "watch": 1, "conserve": 2}
        x, y = (levels.get(tables["pools"][v["pool"]].get("pressure")) for v in (a, b))
        if x is None or y is None:
            return None
        if x != y:
            return -1 if x < y else 1
    for field in ("aa_usd", "aa_seconds"):
        x, y = a[field], b[field]
        if not (_number(x) and _number(y)):
            return None
        if x != y:
            return -1 if x < y else 1
    return 0


def requirements(focuses, specs):
    """A task contract uses exact source/version/metric names and their native units."""
    definitions = {}
    for metric, focus in boards.METRICS.values():
        ceiling = {"Index": 100, "Briefcase": 5000}.get(metric, 1)
        definitions[f"AA/{boards.SOURCES['AA'][1]}/{metric}"] = (focus, ceiling)
    targets = {}
    for spec in specs or []:
        metric, _, text = spec.rpartition("=")
        if not metric or metric in targets:
            raise ValueError("provide each --sufficient METRIC=MIN once")
        if metric.startswith("local/"):
            focus = metric[6:]
            if not re.fullmatch("[0-9a-f]{64}", text):
                raise ValueError(
                    "local quality requires a specific checked artifact SHA256"
                )
            floor = text
        else:
            prefix = f"TB/{boards.SOURCES['TB'][1]}/"
            if metric.startswith(prefix) and metric[len(prefix) :].strip():
                focus, ceiling = "terminal", 100
            elif metric in definitions:
                focus, ceiling = definitions[metric]
            else:
                raise ValueError("unknown or unversioned metric: " + metric)
            floor = float(text)
            if not _number(floor) or not 0 < floor <= ceiling:
                raise ValueError(f"{metric} requires a finite floor in (0,{ceiling}]")
        targets[metric] = (focus, floor)
    if targets and set(focuses) != {v[0] for v in targets.values()}:
        raise ValueError(
            "--sufficient must cover every requested focus, and only those focuses"
        )
    return targets


def ineligible(row, targets):
    if row["availability"] != "ready":
        return row["availability"]
    if row["quality"] == "miss":
        return "miss"
    for metric, (focus, floor) in targets.items():
        if metric.startswith("local/"):
            if floor not in row["local"].get(focus, {}).get("proofs", []):
                return "no shared verification: " + focus
        elif metric not in row["metrics"][focus]:
            return "missing: " + metric
        elif row["metrics"][focus][metric] < floor:
            return "below: " + metric
    if row["quality"] not in ("public", "verified"):
        return row["quality"]
    return None


def better_evidence(first, second):
    left, right = vector(first), vector(second)
    return (
        left.keys() == right.keys()
        and left != right
        and all(left[k] >= right[k] for k in left)
    )


def alternatives(tables, key):
    """Best evidence among cheaper full-pool comparators, independent of effort labels."""
    caps = tables["capability"]
    current = caps[key]
    scores = vector(current)
    if not scores:
        return []
    pool = [
        k
        for k in tables["eligible"]
        if k != key
        and scores.keys() <= vector(caps[k]).keys()
        and cost_order(tables, k, key) == -1
    ]
    # Compare all peers on the primary item's exact metrics. Extra observations
    # must not let a weaker peer escape comparison with a stronger one.
    values = {k: vector(caps[k]) for k in pool}

    def preferable(left, right):
        a, b = values[left], values[right]
        return all(a[m] >= b[m] for m in scores) and (
            any(a[m] > b[m] for m in scores) or cost_order(tables, left, right) == -1
        )

    return sorted(k for k in pool if not any(preferable(v, k) for v in pool))


def delta(tables, key, peer):
    costs = tables["cost"]
    a, b = (vector(tables["capability"][k]) for k in (key, peer))

    def diff(field):
        x, y = costs[key][field], costs[peer][field]
        return round(x - y, 8) if _number(x) and _number(y) else None

    return dict(
        item=peer,
        extra_usd=diff("aa_usd"),
        extra_seconds=diff("aa_seconds"),
        gain={metric: round(a[f, metric] - b[f, metric], 8) for f, metric in a},
    )


def recommend(tables, specs=None, *, advisory=False):
    """Evaluate the full host pool. A floor declares which improvements no longer affect acceptance."""
    targets = requirements(tables["focuses"], specs)
    caps = tables["capability"]
    excluded = {k: why for k, r in caps.items() if (why := ineligible(r, targets))}
    keys = sorted(set(caps) - set(excluded))
    tables.update(eligible=keys, excluded=excluded, requirements=targets)
    leaders = []
    front = []
    for k in keys:
        stronger = [v for v in keys if dominates(caps[v], caps[k])]
        caps[k]["dominated_by"] = stronger
        if not stronger:
            leaders.append(k)
        # Keep cheaper points on the frontier. With no prices at all, show the
        # quality leaders separately and leave the cost decision unresolved.
        if not stronger or not any(
            cost_order(tables, v, k) in (-1, 0) for v in stronger
        ):
            if not stronger or any(
                tables["cost"][v]["aa_usd"] is not None for v in [k, *stronger]
            ):
                front.append(k)
    tables.update(shortlist=front, quality_leaders=leaders)
    selected = None
    if advisory:
        reason = "advisory only"
    elif not keys:
        reason = "no eligible item"
    elif targets:
        selected = cheapest(tables, keys)
        reason = (
            "meets the declared requirements" if selected else "cost unknown or tied"
        )
    elif (
        len(keys) == 1
        and caps[keys[0]]["quality"] == "public"
        and not caps[keys[0]]["local"]
    ):
        selected, reason = keys[0], "only complete evidence"
    elif (
        len(keys) > 1
        and len(leaders) == 1
        and all(
            dominates(caps[leaders[0]], caps[k])
            and cost_order(tables, leaders[0], k) in (-1, 0)
            for k in keys
            if k != leaders[0]
        )
    ):
        selected, reason = leaders[0], "stronger comparable evidence at no higher cost"
    else:
        reason = "quality/cost trade-off or incomparable evidence"
    if selected and not _number(tables["cost"][selected]["aa_usd"]):
        selected, reason = None, "cost unknown"
    if selected:
        pools = tables["pools"]
        chosen_pool = tables["cost"][selected]["pool"]
        if pools[chosen_pool].get("pressure") == "conserve" and not any(
            tables["cost"][k]["pool"] != chosen_pool
            and pools[tables["cost"][k]["pool"]].get("pressure") != "conserve"
            for k in keys
        ):
            selected, reason = None, "no eligible comparison outside pressured pools"
    tables["recommendation"] = dict(item=selected, reason=reason)
    tables["tradeoffs"] = {
        k: [delta(tables, k, p) for p in alternatives(tables, k)] for k in front
    }
    return tables


def cheapest(tables, keys):
    if len(keys) == 1:
        return keys[0]
    return next(
        (
            k
            for k in keys
            if all(
                k == v or cost_order(tables, k, v, equivalent=True) == -1 for v in keys
            )
        ),
        None,
    )


def registry(
    data,
    focuses,
    core=False,
    guarded=None,
    *,
    sufficient=None,
    reserved=(),
    advisory=False,
):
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
                if m["slug"] in reserved or m["name"] in reserved:
                    state = "reserved"
                elif host == "t3" and (
                    p.get("status", "ready") != "ready"
                    or p.get("auth_status") == "unauthenticated"
                ):
                    state = "unavailable"
                elif quota["selectionWeight"] <= 0:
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
    if host == "orca" and data.get("orca_runtime", {}).get("error"):
        unavailable["orca"] = data["orca_runtime"]["error"]
    tables = dict(
        host=host,
        as_of=data.get("generated_at"),
        days=data.get("receipt_window_days"),
        unavailable=unavailable,
        sources=data.get("benchmark_cache", {}).get("leaderboards", {}),
        focuses=focuses,
        capability=caps,
        cost=costs,
        pools=pools,
    )
    return recommend(tables, sufficient, advisory=bool(core or advisory))


def _choose_subset(tables, keys, equivalent):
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
    if not all(
        r["quality"] == "public" and vector(r) == vector(rows[0]) and not r["local"]
        for r in rows
    ):
        raise ValueError(
            "quality not established as equal; use a shared acceptance criterion or select one item"
        )
    selected = cheapest(tables, keys)
    if selected:
        return selected
    raise ValueError("cost unknown or tied; select one --item with --peer")


def choose(tables, keys, equivalent):
    """A supplied subset cannot silently discard a viable quality/cost trade-off."""
    selected = _choose_subset(tables, keys, equivalent)
    caps = tables["capability"]
    if not equivalent and alternatives(tables, selected):
        raise ValueError(
            "lower-cost alternative available; use --auto or compare one --item with --peer"
        )
    for k in tables["eligible"]:
        if k in keys:
            continue
        a, b = caps[selected], caps[k]
        equal = (
            a["quality"] == b["quality"] == "public"
            and not a["local"]
            and not b["local"]
            and vector(a) == vector(b)
        )
        if equal and cost_order(tables, selected, k, equivalent=True) == -1:
            continue
        if dominates(a, b) and cost_order(tables, selected, k) in (-1, 0):
            continue
        raise ValueError(
            f"omitted full-pool candidate {k}; use --auto or compare explicitly"
        )
    return selected


def summary(tables):
    """An abbreviated view, never a filter on the selection inputs."""
    result = {
        k: tables[k]
        for k in (
            "host",
            "as_of",
            "focuses",
            "requirements",
            "recommendation",
            "quality_leaders",
            "shortlist",
            "tradeoffs",
            "unavailable",
        )
    }
    result["total"] = len(tables["capability"])
    result["eligible_count"] = len(tables["eligible"])
    result["excluded_counts"] = {}
    for reason in tables["excluded"].values():
        counts = result["excluded_counts"]
        counts[reason] = counts.get(reason, 0) + 1
    show = set(tables["shortlist"])
    if tables["recommendation"]["item"]:
        show.add(tables["recommendation"]["item"])
    result["choices"] = {
        k: dict(
            metrics=tables["capability"][k]["metrics"],
            quality=tables["capability"][k]["quality"],
            aa_usd=tables["cost"][k]["aa_usd"],
            aa_seconds=tables["cost"][k]["aa_seconds"],
            pool=tables["cost"][k]["pool"],
        )
        for k in sorted(show)
    }
    result["pools"] = tables["pools"]
    return result


def render(tables, *, compact=False):
    lines = [
        "Item | evidence (raw scores) | execution failures/attempts | AA USD,seconds | pool",
        "Shortlist (*) is advisory. Only identical metric sets are compared. ? = unknown.",
    ]
    rec = tables["recommendation"]
    lines.append(
        f"Catalog: {len(tables['eligible'])}/{len(tables['capability'])} eligible. "
        f"{rec['reason']} -> {rec['item'] or 'compare alternatives'}"
    )
    if not tables["eligible"]:
        lines.append(
            "No complete evidence. Inspect --items --json for per-item exclusions."
        )
    for main, choices in tables["tradeoffs"].items():
        if main not in tables["quality_leaders"]:
            continue
        for alt in choices:
            gain = " ".join(f"{k}={v:+.4g}" for k, v in alt["gain"].items())
            lines.append(
                f"Compare {main} vs {alt['item']}: delta USD={alt['extra_usd']} seconds={alt['extra_seconds']} {gain}"
            )
    caps = tables["capability"]
    order = {"verified": 0, "public": 1, "partial": 2, "unknown": 3, "miss": 4}
    for key in sorted(
        caps,
        key=lambda k: (
            k != rec["item"],
            k not in tables["shortlist"],
            order[caps[k]["quality"]],
            k,
        ),
    ):
        if compact and key not in tables["shortlist"] and key != rec["item"]:
            continue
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
            f"{r['availability']} {r['quality']} {tables['excluded'].get(key, '')} {grades} {local} | {obs['failed']}/{obs['attempts']} "
            f"| {price} | {c['pool']}"
        )
    for pool, quota in tables["pools"].items():
        lines.append(
            f"{pool}: {quota.get('pressure', 'unknown')} {quota.get('summary', '')}"
        )
    for provider, reason in tables["unavailable"].items():
        lines.append(f"{provider} unavailable: {reason}")
    return "\n".join(lines)
