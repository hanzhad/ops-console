#!/usr/bin/env python3
"""Cross-platform installer for the ops-console plugin bundle and MCP configs."""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

sys.dont_write_bytecode = True

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN_SRC = REPO_ROOT / "plugin"
SERVER_NAME = "ops-console"
HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")
TEXT_SUFFIXES = {".json", ".md", ".txt", ".py", ".sh", ".yml", ".yaml", ".toml"}


def validate_host(host: str) -> str:
    """Validate an SSH host alias or hostname without shell metacharacters."""
    if not host or host.startswith("-") or not HOST_RE.fullmatch(host):
        raise ValueError(f"invalid ssh host: {host!r}")
    return host


def validate_remote_bin(remote_bin: str) -> str:
    """Validate the remote executable name passed after ssh host."""
    if not remote_bin or any(ch.isspace() or ch in ";|&$`><\"'\\" for ch in remote_bin):
        raise ValueError(f"invalid remote binary: {remote_bin!r}")
    return remote_bin


def build_server_entry(
    mode: str,
    host: str | None,
    python_cmd: str,
    remote_bin: str,
) -> dict[str, object]:
    """Build the mcpServers entry for local or SSH stdio transport."""
    if mode == "ssh":
        if not host:
            raise ValueError("--ssh requires a host")
        return {
            "command": "ssh",
            "args": ["-T", "-o", "BatchMode=yes", host, remote_bin, "mcp"],
        }
    return {
        "command": python_cmd,
        "args": ["-B", str(REPO_ROOT / "mcp" / "ops_console_mcp.py")],
    }


def normalize_bytes(raw: bytes, is_text: bool) -> bytes:
    """Strip UTF-8 BOM and normalize line endings to LF on text files."""
    if not is_text:
        return raw
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def render_json_bytes(data: dict[str, object]) -> bytes:
    """Serialize JSON with 2-space indent, UTF-8 encoding, and trailing LF."""
    return (json.dumps(data, indent=2) + "\n").encode("utf-8")


def collect_plugin_files(entry: dict[str, object]) -> dict[str, bytes]:
    """Collect expected plugin files with normalized LF text and rendered mcp_config.json."""
    if not PLUGIN_SRC.is_dir():
        raise FileNotFoundError(f"plugin source directory missing: {PLUGIN_SRC}")
    expected: dict[str, bytes] = {}
    for path in sorted(PLUGIN_SRC.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(PLUGIN_SRC).as_posix()
        if rel == "mcp_config.json":
            expected[rel] = render_json_bytes({"mcpServers": {SERVER_NAME: entry}})
        else:
            raw = path.read_bytes()
            expected[rel] = normalize_bytes(raw, path.suffix.lower() in TEXT_SUFFIXES)
    return expected


def sync_antigravity(
    target_dir: pathlib.Path,
    entry: dict[str, object],
    *,
    dry_run: bool,
) -> tuple[list[str], list[str]]:
    """Sync plugin/ into <target>/config/plugins/ops-console without touching config.json."""
    plugin_dst = target_dir / "config" / "plugins" / SERVER_NAME
    expected = collect_plugin_files(entry)
    changed: list[str] = []
    removed: list[str] = []

    for rel, content in expected.items():
        dst_file = plugin_dst / rel
        if not dst_file.is_file() or dst_file.read_bytes() != content:
            changed.append(str(dst_file))
            if not dry_run:
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                dst_file.write_bytes(content)

    if plugin_dst.is_dir():
        existing_files = sorted(p for p in plugin_dst.rglob("*") if p.is_file())
        for existing in existing_files:
            rel = existing.relative_to(plugin_dst).as_posix()
            if rel not in expected:
                removed.append(str(existing))
                if not dry_run:
                    existing.unlink()
        if not dry_run:
            for directory in sorted(
                (p for p in plugin_dst.rglob("*") if p.is_dir()),
                key=lambda p: len(p.parts),
                reverse=True,
            ):
                if not any(directory.iterdir()):
                    directory.rmdir()

    return changed, removed


def update_mcp_json_file(
    cfg_path: pathlib.Path,
    entry: dict[str, object],
    *,
    write_allowed: bool,
    dry_run: bool,
) -> list[str]:
    """Update mcpServers.<server> in an existing or new JSON config file."""
    if cfg_path.is_file():
        raw_text = cfg_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
        if not isinstance(data, dict):
            raise ValueError(f"expected JSON object in {cfg_path}")
    else:
        data = {}

    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
        data["mcpServers"] = servers
    if not isinstance(servers, dict):
        raise ValueError(f"expected mcpServers object in {cfg_path}")

    if servers.get(SERVER_NAME) == entry:
        return []

    if not write_allowed:
        return []

    servers[SERVER_NAME] = entry
    rendered = render_json_bytes(data)
    if not dry_run:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_bytes(rendered)
    return [str(cfg_path)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Install the ops-console plugin bundle and MCP configuration.",
    )
    parser.add_argument(
        "--ssh",
        metavar="HOST",
        help="Configure remote SSH stdio transport (`ssh -T -o BatchMode=yes HOST ... mcp`).",
    )
    parser.add_argument(
        "--remote-bin",
        default=SERVER_NAME,
        help=f"Remote ops-console command for --ssh mode (default: {SERVER_NAME}).",
    )
    parser.add_argument(
        "--client",
        choices=("antigravity", "claude", "cursor", "all"),
        default="antigravity",
        help="Target client to configure (default: antigravity).",
    )
    parser.add_argument(
        "--target",
        help="Antigravity base directory (default: ~/.gemini).",
    )
    parser.add_argument(
        "--python-cmd",
        default="python3",
        help="Python executable for local MCP stdio config (default: python3).",
    )
    parser.add_argument(
        "--write-mcp",
        action="store_true",
        help="Write ~/.claude.json or ~/.cursor/mcp.json when configuring Claude or Cursor.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check for drift without modifying files; exit 1 if drift exists.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report planned changes without modifying files.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Approve updating ~/.claude.json or ~/.cursor/mcp.json non-interactively.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    return parser


def split_mode_and_flags(argv: list[str]) -> tuple[str | None, list[str]]:
    """Extract optional leading 'local' positional mode before argparse parsing."""
    if argv and argv[0] == "local":
        return "local", argv[1:]
    if "local" in argv:
        idx = argv.index("local")
        prev = argv[idx - 1] if idx > 0 else ""
        if prev not in ("--ssh", "--remote-bin", "--client", "--target", "--python-cmd"):
            return "local", argv[:idx] + argv[idx + 1 :]
    return None, argv


def run(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    explicit_mode, flag_argv = split_mode_and_flags(raw_argv)
    parser = build_parser()
    args = parser.parse_args(flag_argv)

    if explicit_mode == "local" and args.ssh is not None:
        msg = "cannot combine 'local' mode with --ssh"
        if args.json:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"error: {msg}", file=sys.stderr)
        return 2

    mode = "ssh" if args.ssh is not None else "local"
    host: str | None = None
    try:
        if mode == "ssh":
            host = validate_host(args.ssh)
        remote_bin = validate_remote_bin(args.remote_bin)
    except ValueError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2

    entry = build_server_entry(mode, host, args.python_cmd, remote_bin)
    snippet = {"mcpServers": {SERVER_NAME: entry}}

    home_dir = pathlib.Path.home()
    target_dir = pathlib.Path(args.target).expanduser() if args.target else (home_dir / ".gemini")
    dry_run = args.check or args.dry_run
    write_mcp = args.yes or args.write_mcp

    changed: list[str] = []
    removed: list[str] = []
    snippets: dict[str, object] = {}

    if args.client in ("antigravity", "all"):
        snippets["antigravity"] = snippet
        agy_changed, agy_removed = sync_antigravity(target_dir, entry, dry_run=dry_run)
        changed.extend(agy_changed)
        removed.extend(agy_removed)

    if args.client in ("claude", "all"):
        snippets["claude"] = snippet
        claude_path = home_dir / ".claude.json"
        changed.extend(
            update_mcp_json_file(
                claude_path,
                entry,
                write_allowed=write_mcp,
                dry_run=dry_run,
            )
        )

    if args.client in ("cursor", "all"):
        snippets["cursor"] = snippet
        cursor_path = home_dir / ".cursor" / "mcp.json"
        changed.extend(
            update_mcp_json_file(
                cursor_path,
                entry,
                write_allowed=write_mcp,
                dry_run=dry_run,
            )
        )

    has_drift = bool(changed or removed)
    ok = not (args.check and has_drift)
    payload = {
        "ok": ok,
        "mode": mode,
        "host": host,
        "client": args.client,
        "changed": changed,
        "removed": removed,
        "snippets": snippets,
    }

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        status = "drift detected" if (args.check and has_drift) else "ok"
        print(f"ops-console install ({mode}, client={args.client}): {status}")
        for path_str in changed:
            print(f"  changed: {path_str}")
        for path_str in removed:
            print(f"  removed: {path_str}")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(run())
