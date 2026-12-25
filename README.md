# Agent Model Effort Orchestrator

A Python CLI for deciding when to delegate work and which model configuration fits a task. It returns a plan or a validated request. The host application controls execution.

**中文** · 将宿主、提供方、型号与推理档位视为一个候选项。先判断任务是否值得委派，再比较专项能力。只有质量相当时才用成本取舍。[中文使用指南](docs/guide.zh-CN.md)

## Install with an agent

Give your coding agent the URL of this repository and this instruction.

> Read [AGENTS.md](AGENTS.md), install the CLI for my user, and verify it offline. Keep existing commands and host settings intact. Report the installed revision and command path.

也可以直接告诉 Agent「请阅读仓库根目录的 [AGENTS.md](AGENTS.md)，为当前用户安装并离线验证。保留已有命令和宿主配置，报告安装版本和可执行路径。」

## Try it locally

Requires Python 3.11+ on macOS or Linux. No package installation or account is needed for the demo.

```sh
python3 -B examples/demo.py
python3 -B bin/agent-model-brief --flow quick
python3 -B bin/agent-model-brief --flow product,architecture
python3 -B -m unittest discover -s tests
```

The demo creates two fictional models with two effort levels each in a temporary directory. All four configurations start with unknown quality. The example supplies a tool constraint to validate one choice. It never starts a worker.

## How selection works

1. **Decide what is needed.** The offline planner distinguishes direct work, scripted checks, independent reviews, and work that should resume from an existing receipt.
2. **Inspect the available items.** An item ID identifies the host, provider instance, model slug, and effort. A fixed configuration uses `-`, distinct from an explicit `none`.
3. **Compare evidence.** The capability table separates exact local outcomes from public metrics. The cost table records observed duration, failure counts and available task-cost estimates. Each item references its quota pool, so alternatives do not multiply the available budget.
4. **Validate a target.** Compare a primary item with a peer or supply a set of comparable alternatives. Unknown evidence is never a zero price or an automatic pass. Core and independent review decisions require explicit selection.

## Using a local host

The optional T3 Code and Orca adapters depend on the installed version and its local data formats. These commands inspect local state. Read [Privacy and local inputs](docs/usage.md) before using real data.

```sh
python3 bin/agent-model-brief --host t3 --recommend --focus code
python3 bin/agent-model-brief --host orca --items --focus reasoning --json
```

For a routine T3 dispatch, start with [full-pool automatic selection](docs/usage.md#routine-execution). Use an explicit task standard only when meeting it is sufficient for acceptance. If manual comparison is needed, copy two IDs from your own list. The example assumes a task with a capability gap. Replace the variables with the actual acceptance criterion and evidence.

```sh
python3 bin/agent-model-brief --host t3 --flow gap --focus code \
  --item "$ITEM" --peer "$PEER" --model-reason "$CRITERION | $EVIDENCE"
```

No private catalog, account, prompt history, benchmark dataset, or periodic job is included. Supply your own permitted data. See the [usage guide](docs/usage.md) for schema examples, evidence limits, and review workflows.

## License

[MIT](LICENSE). The license covers the project code and documentation. External applications, services and datasets retain their own terms. [Design references](docs/references.md)
