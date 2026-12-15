# ops-console Plugin

Read-only MCP bundle for `ops-console`.

## Tool

| Tool | Approval | Purpose |
| --- | --- | --- |
| `ops_snapshot` | `allow` | Return a read-only JSON snapshot for one domain or all domains. |

## Security Boundaries

- `ops_snapshot` is strictly read-only.
- The server never invokes `evict`, `setcap`, `setlimit`, or `session_send`.
- The server never returns tokens, keys, or secret values.

## Installation

Run the cross-platform installer from the repository root:

```sh
# Local workstation
python3 scripts/install.py local

# Remote VPS over SSH
python3 scripts/install.py --ssh dev-engine --remote-bin ops-console
```
