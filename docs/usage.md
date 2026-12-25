# Privacy and local inputs

## Operating modes

- `--flow quick` and other inline planning queries do not require a host. A plan does not execute jobs or grant permission.
- `examples/demo.py` runs the T3 adapter with synthetic inputs under a disposable home directory.
- Real catalog commands can read installed host settings, model IDs, context limits, usage windows, and local execution receipts. T3 reads local files and SQLite projections. Orca can run its installed CLI to discover agents and models. An agent that cannot pin a model at launch may be unavailable for item selection.
- The package has no telemetry client or built-in benchmark downloader. Host applications and their CLIs have their own network behavior. Use trusted local installations only.

Keep generated JSON, receipts, logs, and state files outside a source checkout. They can contain private model identifiers, project paths, quota history and task metadata. Avoid pasting raw output into public issues. Use synthetic cases to reproduce problems.

## Optional local catalog

The tool reads `~/.agent-model-effort-orchestrator/cache/live-model-benchmarks.json`. For a real host, replace the fictional key with the exact local model slug. Do not assign the same alias to different models.

```json
{
  "schema_version": 1,
  "ttl_days": 7,
  "models": {
    "demo-a": {
      "display_name": "Demo A",
      "family": "example-family",
      "tier": "workhorse",
      "aliases": [],
      "modalities": ["text"],
      "benchmarks": {}
    }
  }
}
```

Use `economy`, `workhorse`, or `frontier` as curated model tiers. Reserve frontier for supported core decisions. Set `is_meta_router` on automatic routers and `is_legacy` on retired entries. Missing timestamps are treated as unknown. Add `fetched_at` only when you have checked a source.

## Capability and cost

Use `--host t3 --items --focus code,reasoning --json` to get the `capability`, `cost` and `pools` maps. Use exact, URL-encoded item IDs from the same host. Fixed items never borrow another platform's effort-specific results.

The optional snapshot reader accepts operator-supplied JSON files named `leaderboard-AA.json` or `leaderboard-TB.json` in the same cache. It checks source, version and freshness against `bin/agent_leaderboards.py`. Use only data you are authorized to store. The top level contains `source`, `version`, a timezone-aware ISO `fetched_at`, and `models` keyed by catalog ID.

- AA entries map a metric label to effort keys and then to a record with score, rank, and total. An Index record may include cost_usd and seconds. Unknown effort uses `?`.
- TB entries are lists of records with effort, harness, score, rank and optional uncertainty (set ci to null when unknown). Keep harnesses and benchmark versions separate.

Use `--items --core design --focus reasoning` for a core shortlist. A shortlist is advisory. Task-specific tool requirements, authorization and independent review remain the caller's responsibility. Unmetered quota is unknown. Weekly pacing uses UTC and equal calendar-day weights. Task-cost estimates do not predict subscription charges.

### Full-pool recommendation

Start with the task and its acceptance criteria. Avoid filtering the catalog by provider or effort labels first. The compact view evaluates the whole host catalog. Use `--items --json` to inspect excluded entries and their reasons.

```sh
python3 bin/agent-model-brief --host t3 --recommend --focus code --json
python3 bin/agent-model-brief --host orca --recommend --focus code
python3 bin/agent-model-brief --host t3 --recommend --core design --focus reasoning
```

The quality leaders are the items no other comparable configuration strictly outperforms in all the requested dimensions together. Comparisons use identical sets of metrics, with no weights across tests. The shortlist also retains lower-priced alternatives that a raw-score ranking might hide. Trade-offs report the primary item minus the comparator in raw score, benchmark dollars and seconds. Unknown cost is not zero. Small score differences alone do not prove a meaningful improvement. No measured cost means no automated cost decision.

### Routine execution

Use automatic selection only when the workflow calls for routine dispatch. The following example assumes a real capability gap. The CLI validates a request and does not start a worker.

```sh
python3 bin/agent-model-brief --host t3 --flow gap --focus code --auto \
  --model-reason "$CRITERION | $EVIDENCE"
```

The selector rechecks the live pool, including availability, reservations and authentication. It excludes entries with incomplete evidence or a recorded miss. Without an explicit standard it requires a sole complete public candidate or a unique comparable quality winner at no higher cost. If evidence is mixed it returns a nonzero status and no target. Core decisions, probes and independent reviews require explicit selection.

When a task has a pre-established sufficient standard, use one or more `--sufficient METRIC=MIN` arguments with `--recommend` or `--auto`. Cover every requested focus and use exact metric keys from the Item view. All criteria must pass. For example, `--sufficient AA/5.1.1/FrontierCode2=0.80` uses a fictional requirement of 80% on that specific metric. It is not a suggested threshold. Only use it when further gains would not change acceptance. For a shared local verification use `--sufficient "local/code=$SHA256"`. The digest must match the same checked artifact with a recorded pass for each configuration being compared. Confirm that the artifact actually covers this task. Price comparisons require known prices and consider pool pressure, dollars and time in that order. A tie requires an explicit decision.

### Explicit choices

Use `--item`, `--peer` and `--model-reason 'acceptance criterion | evidence'` when a judgment is required. If the shortlist exposes a stronger lower-cost alternative, compare it or retain an independent peer and add `--tradeoff "$ALTERNATIVE" "$RISK"` to state which acceptance risk warrants the extra cost. Extra comparisons do not cause extra dispatches. The CLI checks structure and evidence availability, not the truth of prose.

Repeated `--item` and legacy `--candidate` inputs still undergo full-pool checks for omitted alternatives. They cannot narrow `--auto`. A stronger, incomparable or unresolved lower-cost option outside the supplied set requires a full-pool or explicit decision. Both forms of multi-item equivalence require a stated focus and identical public evidence. Pool pressure is compared before benchmark price for such ties. If the old interface lacks a task focus, switch to `--item` with `--focus`. Individual passes on unrelated artifacts do not establish equivalent quality. For repeated Items, use `--equivalent` only with a shared acceptance rationale and identical public evidence. Rechecks require fresh reasons and never inherit an earlier exception.

## Versioned workflows

Use `python3 bin/agent-model-brief flow --help` for the checkpoint commands. Store the state in a private directory. The following example only creates and inspects a new review state.

```sh
work=$(mktemp -d)
python3 bin/agent-model-brief flow init "$work/state.json" \
  --task example --author builder --facts review --version v1
python3 bin/agent-model-brief --flow "@$work/state.json"
```

Review selections require `--review-of` with the author's family or `unknown`. Record the actual worker and revision in a receipt. Reuse the same state when revising a rejected artifact. Reconcile an uncertain external operation before doing anything that could repeat it. Model completion, independent acceptance and successful external execution are separate facts.
