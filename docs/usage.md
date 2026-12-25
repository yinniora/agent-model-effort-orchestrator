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

For routine tasks, repeat `--item` in place of a peer to compare alternatives against the same criterion. Automatic selection requires a clear winner on comparable dimensions. Add `--equivalent` only with evidence of equivalent quality. A recorded miss, incompatible benchmark scopes or insufficient cost evidence can require a manual decision. The CLI checks evidence structure and known conflicts, not the truth of a written assertion.

## Versioned workflows

Use `python3 bin/agent-model-brief flow --help` for the checkpoint commands. Store the state in a private directory. The following example only creates and inspects a new review state.

```sh
work=$(mktemp -d)
python3 bin/agent-model-brief flow init "$work/state.json" \
  --task example --author builder --facts review --version v1
python3 bin/agent-model-brief --flow "@$work/state.json"
```

Review selections require `--review-of` with the author's family or `unknown`. Record the actual worker and revision in a receipt. Reuse the same state when revising a rejected artifact. Reconcile an uncertain external operation before doing anything that could repeat it. Model completion, independent acceptance and successful external execution are separate facts.
