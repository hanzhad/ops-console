#!/usr/bin/env python3
"""Pure Python 3.11+ stdlib stdio JSON-RPC 2.0 MCP server for ops-console."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import pathlib
import subprocess
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
CLI_PY = ROOT / "bin" / "ops_console.py"
PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "ops-console", "version": "1.0.0"}
DOMAINS = ("all", "host", "slots", "ci", "autoreview", "sessions", "cleaners")

TOOLS = [
    {
        "name": "ops_snapshot",
        "description": (
            "Collect a read-only JSON snapshot across ops-console domains "
            "(host, slots, ci, autoreview, sessions, cleaners) with zero secrets."
        ),
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
        },
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "domain": {
                    "type": "string",
                    "enum": list(DOMAINS),
                    "default": "all",
                    "description": "Domain to collect (default: all).",
                },
                "demo": {
                    "type": "boolean",
                    "default": False,
                    "description": "Use sanitized fixture data without probing live services.",
                },
            },
        },
    }
]


def _tool_result(payload: dict[str, Any]) -> dict[str, Any]:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": payload,
        "isError": not bool(payload.get("ok")),
    }


def _tool_error(code: str, message: str) -> dict[str, Any]:
    return _tool_result({"ok": False, "code": code, "error": message})


def _call_ops_snapshot(arguments: Any) -> dict[str, Any]:
    if arguments is None:
        args = {}
    elif isinstance(arguments, dict):
        args = arguments
    else:
        return _tool_error("INVALID_ARG", "Tool arguments must be a JSON object.")

    extra = sorted(set(args) - {"domain", "demo"})
    if extra:
        return _tool_error("INVALID_ARG", f"Unexpected argument(s): {', '.join(extra)}")

    domain = args.get("domain", "all")
    if not isinstance(domain, str) or domain not in DOMAINS:
        return _tool_error(
            "INVALID_DOMAIN",
            f"Invalid domain {domain!r}; expected one of {', '.join(DOMAINS)}.",
        )

    demo = args.get("demo", False)
    if not isinstance(demo, bool):
        return _tool_error("INVALID_ARG", "Argument 'demo' must be a boolean.")

    cmd = [sys.executable, "-B", str(CLI_PY), "snapshot", "--domain", domain, "--json"]
    if demo:
        cmd.append("--demo")

    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _tool_error("TIMEOUT", "ops-console snapshot timed out after 60s.")
    except OSError as exc:
        return _tool_error("EXEC_ERROR", str(exc))

    stdout_text = proc.stdout.decode("utf-8", errors="replace").strip()
    stderr_text = proc.stderr.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0:
        msg = stderr_text or stdout_text or f"ops-console exited with status {proc.returncode}"
        return _tool_error("CLI_FAILED", msg)

    try:
        payload = json.loads(stdout_text)
    except ValueError as exc:
        return _tool_error("INVALID_OUTPUT", f"Snapshot returned invalid JSON: {exc}")

    if not isinstance(payload, dict):
        return _tool_error("INVALID_OUTPUT", "Snapshot JSON root must be an object.")
    return _tool_result(payload)


def _handle_request(msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    req_id = msg.get("id")
    is_notification = "id" not in msg or (isinstance(method, str) and method.startswith("notifications/"))

    if is_notification:
        return None

    if not isinstance(method, str):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Invalid Request"},
        }

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        params = msg.get("params")
        if not isinstance(params, dict):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Invalid params"},
            }
        name = params.get("name")
        if name != "ops_snapshot":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": _tool_error("UNKNOWN_TOOL", f"Unknown tool: {name!r}"),
            }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": _call_ops_snapshot(params.get("arguments")),
        }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def _read_message(stream: Any) -> tuple[Any, str] | tuple[None, None]:
    while True:
        line = stream.readline()
        if not line:
            return None, None
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(b"{") or stripped.startswith(b"["):
            return json.loads(stripped.decode("utf-8")), "ndjson"

        headers = [line]
        while True:
            hline = stream.readline()
            if not hline or hline in (b"\r\n", b"\n"):
                break
            headers.append(hline)

        length: int | None = None
        for hdr in headers:
            text = hdr.decode("ascii", errors="replace").strip()
            if text.lower().startswith("content-length:"):
                length = int(text.split(":", 1)[1].strip())
        if length is None or length < 0:
            raise ValueError("Missing or invalid Content-Length header")
        body = stream.read(length)
        if len(body) != length:
            raise EOFError("Truncated Content-Length message body")
        return json.loads(body.decode("utf-8")), "cl"


def _write_message(stream: Any, payload: dict[str, Any], framing: str) -> None:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "cl":
        header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
        stream.write(header + body)
    else:
        stream.write(body + b"\n")
    stream.flush()


def main() -> int:
    stdin_buf = sys.stdin.buffer
    stdout_buf = sys.stdout.buffer
    last_framing = "ndjson"

    while True:
        try:
            msg, framing = _read_message(stdin_buf)
        except EOFError:
            break
        except (ValueError, UnicodeDecodeError) as exc:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            _write_message(stdout_buf, err_resp, last_framing)
            continue

        if msg is None or framing is None:
            break
        last_framing = framing

        if not isinstance(msg, dict):
            _write_message(
                stdout_buf,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Invalid Request"},
                },
                framing,
            )
            continue

        resp = _handle_request(msg)
        if resp is not None:
            _write_message(stdout_buf, resp, framing)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
