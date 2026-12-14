#!/usr/bin/env python3
"""Read-only CLI snapshot collector for ops-console."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import os
import pathlib
import re
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
for _p in (str(ROOT), str(BIN_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sw import demo  # noqa: E402
from sw.domains import autoreview as dom_autoreview  # noqa: E402
from sw.domains import ci as dom_ci  # noqa: E402
from sw.domains import cleaners as dom_cleaners  # noqa: E402
from sw.domains import host as dom_host  # noqa: E402
from sw.domains import runners as dom_runners  # noqa: E402
from sw.domains import sessions as dom_sessions  # noqa: E402
from sw.domains import slots as dom_slots  # noqa: E402

DOMAINS = ("host", "slots", "ci", "autoreview", "sessions", "cleaners")
COLLECT_ORDER = ("host", "sessions", "slots", "ci", "autoreview", "cleaners")

_SENSITIVE_KEYS = frozenset({
    "lease_token",
    "api_key",
    "secret",
    "password",
    "private_key",
    "access_token",
    "refresh_token",
    "auth_token",
})
_SECRET_ENV_VARS = (
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "ANTHROPIC_API_KEY",
    "OPS_CONSOLE_TOKEN",
    "OPENAI_API_KEY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "DEV_CONTAINER_LEASE_TOKEN",
)
_SECRET_PATTERNS = (
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(
        r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
        r"[\s\S]*?"
        r"-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    ),
    re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"),
    re.compile(r"(?i)(lease_token\s*[:=]\s*)\S+"),
)


class _MemoryStore:
    """In-memory block store for demo seeding and single-pass domain reuse."""

    def __init__(self) -> None:
        self._blocks: dict[str, Any] = {}
        self.events: list[str] = []

    def put_block(self, name: str, data: Any, pass_seq: int = 1, period: int = 0) -> None:
        self._blocks[name] = data

    def add_event(self, text: str) -> None:
        self.events.append(text)

    def block_data(self, name: str) -> Any:
        return self._blocks.get(name)


def _env_secrets() -> list[str]:
    vals = []
    for name in _SECRET_ENV_VARS:
        val = os.environ.get(name, "")
        if len(val) >= 8:
            vals.append(val)
    return vals


def _scrub_str(text: str, env_secrets: list[str]) -> str:
    out = text
    for secret in env_secrets:
        if secret in out:
            out = out.replace(secret, "[REDACTED]")
    for idx, rx in enumerate(_SECRET_PATTERNS):
        if idx == len(_SECRET_PATTERNS) - 1:
            out = rx.sub(r"\1[REDACTED]", out)
        else:
            out = rx.sub("[REDACTED]", out)
    return out


def _scrub(obj: Any, env_secrets: list[str] | None = None) -> Any:
    secrets_list = _env_secrets() if env_secrets is None else env_secrets
    if isinstance(obj, str):
        return _scrub_str(obj, secrets_list)
    if isinstance(obj, list):
        return [_scrub(item, secrets_list) for item in obj]
    if isinstance(obj, tuple):
        return [_scrub(item, secrets_list) for item in obj]
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if ks.lower() in _SENSITIVE_KEYS:
                cleaned[ks] = "[REDACTED]"
            else:
                cleaned[ks] = _scrub(v, secrets_list)
        return cleaned
    return obj


def _collect_host(store: _MemoryStore) -> dict[str, Any]:
    data = dom_host.read_host(store)
    store.put_block("host", data)
    return {"ok": True, **data}


def _collect_sessions(store: _MemoryStore) -> dict[str, Any]:
    data = dom_sessions.read_sessions(store)
    store.put_block("sessions", data)
    return {"ok": True, **data}


def _collect_slots(store: _MemoryStore) -> dict[str, Any]:
    data = dom_slots.read_slots(store)
    store.put_block("slots", data)
    return {"ok": True, **data}


def _collect_ci(store: _MemoryStore) -> dict[str, Any]:
    gate = dom_ci.read_ci_gate(store)
    store.put_block("ci_gate", gate)
    queue = dom_ci.read_gh_queue(store)
    store.put_block("gh_queue", queue)
    try:
        runners = dom_runners.read_runners(store)
    except Exception:
        runners = []
    store.put_block("runners", runners)
    return {
        "ok": True,
        "gate": gate,
        "queue": [] if queue is None else queue,
        "queue_unknown": queue is None,
        "runners": runners,
    }


def _collect_autoreview(store: _MemoryStore) -> dict[str, Any]:
    data = dom_autoreview.read_autoreview(store)
    store.put_block("autoreview", data)
    return {"ok": True, **data}


def _collect_cleaners(store: _MemoryStore) -> dict[str, Any]:
    data = dom_cleaners.read_cleaners(store)
    store.put_block("cleaners", data)
    return {"ok": True, **data}


_COLLECTORS = {
    "host": _collect_host,
    "sessions": _collect_sessions,
    "slots": _collect_slots,
    "ci": _collect_ci,
    "autoreview": _collect_autoreview,
    "cleaners": _collect_cleaners,
}


def _demo_domains() -> dict[str, dict[str, Any]]:
    store = _MemoryStore()
    demo.seed_demo(store)
    return {
        "host": {"ok": True, **(store.block_data("host") or {})},
        "slots": {"ok": True, **(store.block_data("slots") or {})},
        "ci": {
            "ok": True,
            "gate": store.block_data("ci_gate") or {},
            "queue": store.block_data("gh_queue") or [],
            "queue_unknown": False,
            "runners": store.block_data("runners") or [],
        },
        "autoreview": {"ok": True, **(store.block_data("autoreview") or {})},
        "sessions": {"ok": True, **(store.block_data("sessions") or {})},
        "cleaners": {"ok": True, **(store.block_data("cleaners") or {})},
    }


def collect_snapshot(domain: str = "all", demo_mode: bool = False) -> dict[str, Any]:
    """Collect a read-only JSON snapshot across one or all domains."""
    if domain != "all" and domain not in DOMAINS:
        raise ValueError(f"Unknown domain: {domain}")
    selected = DOMAINS if domain == "all" else (domain,)

    if demo_mode:
        all_demo = _demo_domains()
        payload = {
            "version": 1,
            "ok": True,
            "demo": True,
            "domains": {name: all_demo[name] for name in selected},
            "errors": {},
        }
        return _scrub(payload)

    store = _MemoryStore()
    collected: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}
    order = [name for name in COLLECT_ORDER if name in selected]

    for name in order:
        try:
            raw = _COLLECTORS[name](store)
            if not isinstance(raw, dict):
                raw = {"ok": True, "data": raw}
            elif "ok" not in raw:
                raw = {"ok": True, **raw}
            collected[name] = raw
        except Exception as exc:
            msg = str(exc).strip() or exc.__class__.__name__
            collected[name] = {"ok": False, "error": msg}
            errors[name] = msg

    payload = {
        "version": 1,
        "ok": True,
        "demo": False,
        "domains": {name: collected[name] for name in selected},
        "errors": {name: errors[name] for name in selected if name in errors},
    }
    return _scrub(payload)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ops-console", description="ops-console read-only snapshot CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    snap = sub.add_parser("snapshot", help="Collect read-only domain state as JSON")
    snap.add_argument(
        "--domain",
        choices=(*DOMAINS, "all"),
        default="all",
        help="Domain to collect (default: all)",
    )
    snap.add_argument("--demo", action="store_true", help="Emit sanitized fixture snapshot without live probes")
    snap.add_argument("--json", action="store_true", help="Emit compact single-line JSON (default)")
    return parser


def _write_json(payload: dict[str, Any], compact: bool = True) -> None:
    if compact:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(payload, ensure_ascii=False, indent=2)
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "snapshot":
        payload = collect_snapshot(domain=args.domain, demo_mode=bool(args.demo))
        _write_json(payload, compact=True if args.json else False)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
