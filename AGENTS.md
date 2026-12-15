# Agent Rules (hanzhad/ops-console)

## Layout & Boundaries

- **Directories:** `bin/` (CLI and domain helpers), `mcp/` (stdio MCP server), `plugin/` (client bundle and skill), `scripts/` (cross-platform installer, CI, scanner), `sw/` (core server package), `static/` (UI scripts), `tests/` (unittest suite).
- **CLI / MCP boundaries:** Expose only the read-only `ops_snapshot` tool (`allow`) through `ops-console mcp` and `ops-console snapshot --json`. Keep `server.py`, `bin/evict.py`, `bin/setcap.py`, `bin/setlimit.py`, and `bin/session_send.py` CLI-only; never expose mutating actions or secret values over MCP.
- **Dependencies:** Use Python 3.11+ standard library only on the backend. Use vanilla JS with classic `<script>` tags (no `type="module"`, no bundler) for the UI.

## Verification

- Run the full CI test suite and leg completeness check:
  - `python3 scripts/ci/run-tests.py --report /tmp/test-report.json`
  - `git ls-files -- 'tests/test_*.py' | python3 scripts/ci/check-test-legs.py /tmp/test-report.json`
  - `python3 -m unittest discover -s tests -v`
- Run public-repo safety scans before every commit and PR:
  - `python3 scripts/scan.py --tree .`
  - `python3 scripts/scan.py --history`

## Workflow & Prose

- **Workflow:** Work on a feature branch, open a pull request with full context, and verify `test` and `scan` pass before merge.
- **Commits:** Use Conventional Commits (`feat:`, `fix:`, `chore:`, `docs:`, `test:`).
- **Prose & encoding:** Write docs, comments, and commit messages in ASD-STE100 controlled technical prose (active voice, one idea per sentence, steps `<= 20` words). Encode all files as UTF-8 without BOM and LF (`\n`).
- **Public safety:** Never commit tokens, credentials, personal emails, cross-repo issue references, issue numbers above 99, binary files, or host-specific home paths.
