# ops-console

[![CI](https://github.com/hanzhad/ops-console/actions/workflows/ci.yml/badge.svg)](https://github.com/hanzhad/ops-console/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3 stdlib](https://img.shields.io/badge/Python-3%20stdlib-3776AB)

Zero-dependency local operations console (`server.py`, `ops-console snapshot --json`, and read-only `ops_snapshot` MCP) for monitoring leased agent dev slots, CI runner gates, automated PR reviews, and active coding sessions.

![ops-console dashboard](https://github.com/hanzhad/ops-console/releases/download/v0.1.0/ops-console-demo.png)

## Why

Running coding agents, Docker CI runners, and automated PR reviewers spreads live state across containers, lease files, and GitHub rate limits.

`ops-console` collects that state with **zero third-party Python or Node dependencies**:

- **Push-based SSE (`/api/events`):** domain pollers update a SQLite read model (`~/.cache/ops-console/state.db`), and `sw/bus.py` streams incremental updates over Server-Sent Events.
- **Headless CLI & Thin MCP (`ops-console snapshot --json` / `ops_snapshot`):** query read-only telemetry locally or over SSH without starting the HTTP UI.
- **Instant `--demo` preview:** render realistic fixture data without Docker, WSL, or GitHub tokens.

## Platform Matrix

| Platform | Dashboard & Local CLI | MCP Transport | Notes |
| --- | --- | --- | --- |
| **Linux / VPS** | Native (`python3 server.py`, `ops-console snapshot --json`) | Local stdio (`ops-console mcp`) or `ssh -T` | Primary headless host target |
| **macOS** | Native (`--demo` or local Docker/tools) | Local stdio or `ssh -T` to Linux VPS | Python 3.11+ stdlib only |
| **Windows** | Native `--demo` / SSH client | `ssh -T -o BatchMode=yes <host> ops-console mcp` | Connect to remote Linux host |

## Quick Start & One-Command Install

```sh
# Instant demo preview (no Docker or external services required)
python3 server.py --demo
# -> open http://127.0.0.1:7631

# Live local mode (polls local services; port configurable via OPS_CONSOLE_PORT)
python3 server.py

# Install Antigravity plugin bundle locally
python3 scripts/install.py local

# Configure Antigravity, Claude Code, or Cursor for a remote VPS over SSH
python3 scripts/install.py --ssh dev-engine --remote-bin ops-console --client all --yes
```

## CLI & MCP Contract

### Layer 2: `ops-console snapshot --json`

Run `ops-console snapshot [--domain <name>] [--demo] [--json]` to print one UTF-8 JSON object:

- `domain`: `all` (default), `host`, `slots`, `ci`, `autoreview`, `sessions`, or `cleaners`.
- `demo`: emit fixture data without live services.
- Offline services (`docker`, `ci-runner`, `auto-review`, `dev-container`) degrade gracefully to per-domain `{"ok": false, "error": "..."}` entries inside `"errors"`.

### Layer 3: Read-Only MCP (`ops_snapshot`)

`ops-console mcp` runs a pure Python 3.11+ stdlib stdio JSON-RPC 2.0 server with one tool:

| Tool | Approval | Arguments | Behavior |
| --- | --- | --- | --- |
| `ops_snapshot` | `allow` | `domain?: string`, `demo?: boolean` | Strictly read-only telemetry snapshot |

#### Copy-Paste MCP Snippets

**Antigravity** (`mcp_config.json`, or install via `python3 scripts/install.py local`):

```json
{
  "mcpServers": {
    "ops-console": {
      "command": "ops-console",
      "args": ["mcp"]
    }
  }
}
```

**Claude Code** (`~/.claude.json`, or run `python3 scripts/install.py --ssh dev-engine --client claude --yes`):

```json
{
  "mcpServers": {
    "ops-console": {
      "command": "ssh",
      "args": ["-T", "-o", "BatchMode=yes", "dev-engine", "ops-console", "mcp"]
    }
  }
}
```

**Cursor** (`~/.cursor/mcp.json`, or run `python3 scripts/install.py --ssh dev-engine --client cursor --yes`):

```json
{
  "mcpServers": {
    "ops-console": {
      "command": "ssh",
      "args": ["-T", "-o", "BatchMode=yes", "dev-engine", "ops-console", "mcp"]
    }
  }
}
```

## Security & Zero-Secret Guarantees

- **Read-only MCP surface:** `ops_snapshot` is the only MCP tool and performs zero mutations.
- **CLI-only actions excluded:** `server.py`, `bin/evict.py`, `bin/setcap.py`, `bin/setlimit.py`, and `bin/session_send.py` never run through MCP.
- **Zero-secret output:** `snapshot --json` and `ops_snapshot` scrub and exclude tokens, credentials, and private keys.
- **Strict SSH host validation:** `scripts/install.py --ssh` accepts only `^[A-Za-z0-9._-]+$` hosts that never start with `-`, and never edits `config/config.json`.

## Architecture

```mermaid
flowchart LR
  Domains["sw/domains/* (8 domain pollers)"] --> Watchers["sw/watch.py"]
  Watchers --> Store["SQLite Read Model (sw/store.py)"]
  Store --> Bus["Bus + SSE /api/events (sw/bus.py, sw/http.py)"]
  Bus --> UI["Single-Page UI (page.html + static/*.js)"]
```

## Monitored Domains (8 Blocks)

| Block | What it tracks |
| --- | --- |
| `slots` | Active dev-container leases, branches, ports, CPU/RAM, and machine cap |
| `sessions` | Parent/child coding-agent sessions (`antigravity`, `claude`) and slot limits |
| `cleaners` | Fast/slow cleaner cadence and rescue archive bundles |
| `host` | Host load average, memory usage, and Docker CPU % |
| `runners` | Running `docker-ci-gate` containers (`big`/`little`, busy/idle) |
| `ci_gate` | Gate lock/pause state, core budget, and GitHub API rate-limit quota |
| `gh_queue` | Queued/in-progress GitHub Actions workflow runs |
| `autoreview` | `pr-auto-review` container health, harness credentials, and repo switches |

> **Layout note:** `sw/` is the core Python package.

## Documentation & Tests

- [Architecture & Domain Contract](docs/architecture.md) — `BlockSpec`/`RouteSpec` discovery, SQLite read model, SSE replay ring, and environment variables.
- [Security Policy](SECURITY.md) & [Contributing](CONTRIBUTING.md)

```bash
python3 scripts/ci/run-tests.py --report test-report.json
git ls-files -- 'tests/test_*.py' | python3 scripts/ci/check-test-legs.py test-report.json
python3 -m unittest discover -s tests -v
python3 scripts/scan.py --tree .
python3 scripts/scan.py --history
```

## Local Agentic Engineering Stack

| Repository | Role |
| --- | --- |
| [`agent-dev-slots`](https://github.com/hanzhad/agent-dev-slots) | Isolated, leased dev containers for parallel coding agents |
| [`pin-vault`](https://github.com/hanzhad/pin-vault) | PIN-protected, machine-bound credential vault with `stdin` daemon unlock |
| [`docker-ci-gate`](https://github.com/hanzhad/docker-ci-gate) | Single-use Docker GitHub Actions runners behind a tmpfs credential gate |
| [`pr-auto-review`](https://github.com/hanzhad/pr-auto-review) | Sandboxed continuous PR auto-reviewer across repositories |
| [`pr-gate`](https://github.com/hanzhad/pr-gate) | Deterministic zero-dependency PR merge gate and NDJSON watcher |
| [`ops-console`](https://github.com/hanzhad/ops-console) *(this repo)* | Local operations console for slots, CI gate queue, and GitHub API quota |
