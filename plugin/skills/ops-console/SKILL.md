---
name: ops-console
description: Inspect read-only operations console telemetry for slots, sessions, CI gates, and auto-review status through ops_snapshot.
---

# ops-console

Use `ops_snapshot` to inspect local or remote operations telemetry without changing host state.

## Tool Contract

- **Tool:** `ops_snapshot` (`allow`, strictly read-only)
- **Arguments:**
  - `domain` (optional string): `"all"`, `"host"`, `"slots"`, `"ci"`, `"autoreview"`, `"sessions"`, or `"cleaners"`. Default: `"all"`.
  - `demo` (optional boolean): Return fixture data when local services are offline. Default: `false`.

## Rules

1. Call `ops_snapshot` instead of scraping dashboard HTML or SQLite files directly.
2. Check per-domain `"ok"` fields; offline services degrade gracefully inside `"errors"`.
3. Never attempt write actions through MCP; `ops-console` exposes zero mutating MCP tools and zero secret values.
