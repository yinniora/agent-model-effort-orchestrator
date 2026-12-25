"""Exercise the public CLI in a throwaway home. All names and inputs are synthetic."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

CLI = Path(__file__).resolve().parents[1] / "bin" / "agent-model-brief"


def run(root, *args):
    output = subprocess.check_output(
        [sys.executable, "-B", str(CLI), "--host", "t3", *args],
        env={"HOME": str(root), "PATH": os.defpath, "PYTHONNOUSERSITE": "1"},
        text=True,
    )
    return json.loads(output)


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def main():
    with TemporaryDirectory() as temp:
        root = Path(temp)
        names = ["demo-a", "demo-b"]
        write(root / ".t3/userdata/settings.json", {"providerInstances": {"sample": {}}})
        option = {"id": "effort", "role": "reasoning", "options": [{"id": "low"}, {"id": "high"}]}
        models = [{"slug": n, "name": n, "capabilities": {"optionDescriptors": [option]}} for n in names]
        write(root / ".t3/caches/sample.json", {"models": models, "enabled": True, "status": "ready"})
        write(root / ".agent-model-effort-orchestrator/cache/live-model-benchmarks.json",
              {"models": {n: {"family": n, "tier": "workhorse"} for n in names}})

        print("Synthetic example. No live accounts, scores, or calls.")
        print("Next action:", run(root, "--flow", "gap")["action"])
        view = run(root, "--items", "--focus", "code", "--json")
        for key, item in view["capability"].items():
            print(key, item["quality"], view["cost"][key]["pool"])
        target = run(root, "--flow", "gap", "--focus", "code",
                     "--item", "t3/sample/demo-a/low", "--peer", "t3/sample/demo-b/high",
                     "--model-reason", "Preserve JSON order | In this example only demo-a supports the required tool")
        print("Validated request only:", json.dumps(target, sort_keys=True))


if __name__ == "__main__":
    main()
