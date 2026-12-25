# Agent installation guide

Use this guide when the user asks to install or verify Agent Model Effort Orchestrator. Reading this file alone does not grant permission to install software, start workers, access a real account, or change host settings.

## Installation contract

- Supported systems are macOS and Linux with Python 3.11 or newer. Only the Python standard library is needed.
- Work from the root of a trusted, persistent checkout. If the user provided a repository URL, clone that URL into an unused location first. Honor any pinned tag or commit. Keep the checkout in place after installation.
- The default user command is `~/.local/bin/agent-model-brief`. The executable imports sibling Python files. Preserve the entire `bin/` directory.
- For repository-only use, skip the link and run `python3 -B bin/agent-model-brief` directly.
- No administrator access, package manager, API key, login, scheduled job or shell profile edit is required.

## Install and verify

Run this block in a POSIX shell from the checkout root. It tests the demo with synthetic data, creates a user-local link, then verifies a deterministic planning result. Repeating it from the same checkout is safe. A conflicting file, directory or symlink is left untouched.

```sh
(
  set -eu
  root=$(pwd -P)
  src="$root/bin/agent-model-brief"
  dst="$HOME/.local/bin/agent-model-brief"
  python3 -B -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) and sys.platform in ("darwin", "linux") else "Requires Python 3.11+ on macOS or Linux")'
  test -x "$src"
  python3 -B examples/demo.py
  mkdir -p "$HOME/.local/bin"
  if [ -L "$dst" ] && [ "$(readlink "$dst")" = "$src" ]; then
    printf '%s\n' 'Existing link verified.'
  elif [ -e "$dst" ] || [ -L "$dst" ]; then
    printf '%s\n' 'Command path is occupied. Use the checkout command instead.' >&2
    exit 2
  else
    ln -s "$src" "$dst"
  fi
  result=$(PYTHONDONTWRITEBYTECODE=1 "$dst" --flow quick)
  printf '%s\n' "$result" | python3 -B -c 'import json,sys; r=json.load(sys.stdin); sys.exit(0 if r.get("action")=="direct" and not r.get("delegate") else "Unexpected plan")'
  printf 'Verified %s\n' "$dst"
)
```

Success requires exit status zero and a final `Verified` line. Check `command -v agent-model-brief` separately. If another command wins or the directory is outside PATH, report the verified absolute command and keep using it. For a temporary checkout use repository-only mode until a persistent location is available.

## After installation

Report the installed revision (`git rev-parse HEAD` for a Git checkout), executable path, verification result and any PATH conflict. Do not claim a host or provider is connected based on the offline test.

For a live integration that the user has requested, first read [local inputs and privacy](docs/usage.md). Use only the requested host. A catalog listing may contain private information. Never paste raw receipts, settings, tokens, personal data or database contents into issues, prompts or commits. A selection is a proposed request, not permission to execute it.

## Upgrade and uninstall

For an upgrade requested by the user, confirm the checkout, trusted remote and revision. Preserve local edits. On a clean tracking branch, use `git pull --ff-only` and repeat the verification block. For pinned installations, update only to the requested revision.

For an uninstall requested by the user, run this block from the original checkout. It only unlinks this installation. Preserve user data, host settings and the checkout.

```sh
(
  set -eu
  dst="$HOME/.local/bin/agent-model-brief"
  if [ -L "$dst" ] && [ "$(readlink "$dst")" = "$(pwd -P)/bin/agent-model-brief" ]; then
    unlink "$dst"
    printf '%s\n' 'Removed the user-local link.'
  else
    printf '%s\n' 'No matching link. Nothing changed.'
  fi
)
```
