#!/usr/bin/env python3
"""Black-box acceptance tests for ops-console snapshot CLI and stdio MCP."""

from __future__ import annotations

import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
BIN_SH = ROOT / "bin" / "ops-console"
BIN_PY = ROOT / "bin" / "ops_console.py"
MCP_PY = ROOT / "mcp" / "ops_console_mcp.py"

DOMAINS = ("host", "slots", "ci", "autoreview", "sessions", "cleaners")
TOKEN_PATTERNS = (
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_-]{16,}"),
    re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"),
)


def _clean_env(tmp: pathlib.Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    home = tmp / "home"
    home.mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(home)
    env["DEV_CONTAINER_HOME"] = str(tmp / "dev-containers")
    env["AGENT_SLOT_STATE"] = str(tmp / "agent-slots")
    env["OPS_CONSOLE_CI_RUNNER"] = str(tmp / "missing-ci-runner.sh")
    env["OPS_CONSOLE_AUTOREVIEW_REPO"] = str(tmp / "missing-auto-review")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update(extra)
    return env


def _write_exe(path: pathlib.Path, body: str) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IRUSR)
    return path


def _frame_cl(payload: dict) -> bytes:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw


def _read_cl_messages(data: bytes) -> list[dict]:
    msgs: list[dict] = []
    pos = 0
    while pos < len(data):
        sep = data.find(b"\r\n\r\n", pos)
        if sep == -1:
            raise AssertionError(f"Missing Content-Length header terminator at {pos}: {data[pos:]!r}")
        headers = data[pos:sep].decode("ascii")
        length = None
        for line in headers.split("\r\n"):
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1].strip())
        if length is None:
            raise AssertionError(f"Missing Content-Length header in {headers!r}")
        body_start = sep + 4
        body_end = body_start + length
        body = data[body_start:body_end]
        if len(body) != length:
            raise AssertionError(f"Truncated Content-Length body: expected {length}, got {len(body)}")
        msgs.append(json.loads(body.decode("utf-8")))
        pos = body_end
    return msgs


def _read_cl_from_stream(stream) -> dict:
    headers: list[bytes] = []
    while True:
        line = stream.readline()
        if not line:
            raise EOFError("EOF while reading Content-Length headers")
        if line in (b"\r\n", b"\n"):
            break
        headers.append(line)
    length = None
    for h in headers:
        text = h.decode("ascii").strip()
        if text.lower().startswith("content-length:"):
            length = int(text.split(":", 1)[1].strip())
    if length is None:
        raise AssertionError(f"Missing Content-Length header: {headers!r}")
    body = stream.read(length)
    return json.loads(body.decode("utf-8"))


class TestSnapshotCli(unittest.TestCase):
    def _run_cli(self, cmd: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(cmd, capture_output=True, env=env, timeout=20, check=False)

    def _assert_utf8_lf_json(self, raw: bytes) -> dict:
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM is forbidden")
        self.assertNotIn(b"\r\n", raw, "CRLF is forbidden in CLI JSON output")
        return json.loads(raw.decode("utf-8"))

    def test_demo_snapshot_via_wrapper_and_python(self):
        with tempfile.TemporaryDirectory() as td:
            env = _clean_env(pathlib.Path(td))
            for cmd in ([str(BIN_SH), "snapshot", "--demo", "--json"],
                        [sys.executable, "-B", str(BIN_PY), "snapshot", "--demo", "--json"]):
                with self.subTest(cmd=cmd[0]):
                    res = self._run_cli(cmd, env)
                    self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", errors="replace"))
                    data = self._assert_utf8_lf_json(res.stdout)
                    self.assertEqual(data.get("version"), 1)
                    self.assertIs(data.get("ok"), True)
                    self.assertIs(data.get("demo"), True)
                    self.assertEqual(data.get("errors"), {})
                    domains = data.get("domains")
                    self.assertIsInstance(domains, dict)
                    self.assertEqual(set(domains.keys()), set(DOMAINS))
                    for name in DOMAINS:
                        self.assertIsInstance(domains[name], dict, name)
                        self.assertIsNot(domains[name].get("ok"), False, name)
                    self.assertIn("0-slot-1-acme-api", json.dumps(domains["slots"]))
                    self.assertIn("sess-api-1", json.dumps(domains["sessions"]))
                    self.assertIn("acme/api", json.dumps(domains["ci"]))
                    self.assertIn("acme/api", json.dumps(domains["autoreview"]))

    def test_demo_snapshot_domain_filter(self):
        with tempfile.TemporaryDirectory() as td:
            env = _clean_env(pathlib.Path(td))
            for domain in (*DOMAINS, "all"):
                with self.subTest(domain=domain):
                    res = self._run_cli(
                        [sys.executable, "-B", str(BIN_PY), "snapshot", "--demo", "--domain", domain, "--json"],
                        env,
                    )
                    self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", errors="replace"))
                    data = self._assert_utf8_lf_json(res.stdout)
                    self.assertEqual(data.get("version"), 1)
                    self.assertIs(data.get("ok"), True)
                    self.assertIs(data.get("demo"), True)
                    expected = set(DOMAINS) if domain == "all" else {domain}
                    self.assertEqual(set(data["domains"].keys()), expected)

            bad = self._run_cli(
                [sys.executable, "-B", str(BIN_PY), "snapshot", "--demo", "--domain", "unknown", "--json"],
                env,
            )
            self.assertNotEqual(bad.returncode, 0)

    def test_offline_services_degrade_without_crashing(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            fake_bin = tmp / "bin"
            for tool in ("docker", "dev-container", "gh"):
                _write_exe(fake_bin / tool, "#!/bin/sh\necho 'service offline' >&2\nexit 1\n")
            not_a_dir = tmp / "not-a-dir"
            not_a_dir.write_text("file\n", encoding="utf-8")
            env = _clean_env(tmp, {
                "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
                "DEV_CONTAINER_HOME": str(not_a_dir),
            })
            res = self._run_cli([str(BIN_SH), "snapshot", "--json"], env)
            self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", errors="replace"))
            data = self._assert_utf8_lf_json(res.stdout)
            self.assertEqual(data.get("version"), 1)
            self.assertIs(data.get("ok"), True)
            self.assertIs(data.get("demo"), False)
            self.assertEqual(set(data["domains"].keys()), set(DOMAINS))
            self.assertIsInstance(data.get("errors"), dict)
            for name, entry in data["domains"].items():
                self.assertIsInstance(entry, dict, name)
                if entry.get("ok") is False:
                    self.assertIsInstance(entry.get("error"), str)
                    self.assertTrue(entry["error"].strip())

    def test_collector_exception_yields_domain_error_object(self):
        self.assertTrue(BIN_PY.is_file(), f"missing {BIN_PY}")
        script = "\n".join([
            "import pathlib, sys",
            f"root = pathlib.Path({str(ROOT)!r})",
            "sys.path.insert(0, str(root))",
            "sys.path.insert(0, str(root / 'bin'))",
            "import ci, autoreview",
            "from sw.domains import ci as dom_ci, autoreview as dom_ar",
            "def _boom(*a, **kw): raise RuntimeError('ci-runner offline')",
            "def _ar_boom(*a, **kw): raise RuntimeError('auto-review offline')",
            "ci.gate_status = _boom; ci.status = _boom; dom_ci.read_ci_gate = _boom",
            "autoreview.status = _ar_boom; dom_ar.read_autoreview = _ar_boom",
            "import runpy",
            f"sys.argv = [{str(BIN_PY)!r}, 'snapshot', '--domain', 'all', '--json']",
            f"runpy.run_path({str(BIN_PY)!r}, run_name='__main__')",
        ])
        with tempfile.TemporaryDirectory() as td:
            env = _clean_env(pathlib.Path(td))
            res = self._run_cli([sys.executable, "-B", "-c", script], env)
            self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", errors="replace"))
            data = self._assert_utf8_lf_json(res.stdout)
            self.assertIs(data.get("ok"), True)
            for failed in ("ci", "autoreview"):
                dom = data["domains"][failed]
                self.assertIs(dom.get("ok"), False, failed)
                self.assertIsInstance(dom.get("error"), str, failed)
                self.assertIn("offline", dom["error"].lower(), failed)
                self.assertTrue(data["errors"].get(failed), failed)

    def test_zero_secrets_emitted_in_snapshot(self):
        fake_gh = "gh" + "p_" + ("A1b2C3d4" * 5)
        fake_pat = "github" + "_pat_" + ("Z9y8X7w6" * 4)
        fake_ant = "sk" + "-ant-" + ("M1n2B3v4" * 4)
        fake_lease = "deadbeef" * 8
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            dc_home = tmp / "dev-containers"
            (dc_home / "leases").mkdir(parents=True)
            (dc_home / "lease-tokens").mkdir(parents=True)
            (dc_home / "leases" / "0-slot-1-demo.json").write_text(
                json.dumps({"project": "0-slot-1-demo", "holder": "demo", "lease_token": fake_lease, "token": fake_gh}),
                encoding="utf-8",
            )
            (dc_home / "lease-tokens" / "0-slot-1-demo.token").write_text(fake_lease, encoding="utf-8")

            env = _clean_env(tmp, {
                "DEV_CONTAINER_HOME": str(dc_home),
                "GITHUB_TOKEN": fake_gh,
                "GH_TOKEN": fake_pat,
                "ANTHROPIC_API_KEY": fake_ant,
                "OPS_CONSOLE_TOKEN": fake_lease,
            })

            for args in (["snapshot", "--demo", "--json"], ["snapshot", "--json"]):
                res = self._run_cli([sys.executable, "-B", str(BIN_PY), *args], env)
                self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", errors="replace"))
                combined = res.stdout.decode("utf-8") + res.stderr.decode("utf-8", errors="replace")
                for secret in (fake_gh, fake_pat, fake_ant, fake_lease):
                    self.assertNotIn(secret, combined)
                for rx in TOKEN_PATTERNS:
                    self.assertIsNone(rx.search(combined), f"token pattern matched in {args}")


class TestOpsConsoleMcp(unittest.TestCase):
    def _mcp_cmd(self, via_wrapper: bool = False) -> list[str]:
        if via_wrapper:
            return [str(BIN_SH), "mcp"]
        return [sys.executable, "-B", str(MCP_PY)]

    def test_ndjson_framing_and_tools_contract(self):
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "ops_snapshot", "arguments": {"demo": True, "domain": "all"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "ops_snapshot", "arguments": {"demo": True, "domain": "host"}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
             "params": {"name": "ops_snapshot", "arguments": {"demo": True, "domain": "invalid"}}},
        ]
        stdin_bytes = ("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8")

        with tempfile.TemporaryDirectory() as td:
            env = _clean_env(pathlib.Path(td))
            for via_wrapper in (False, True):
                with self.subTest(via_wrapper=via_wrapper):
                    res = subprocess.run(
                        self._mcp_cmd(via_wrapper=via_wrapper),
                        input=stdin_bytes,
                        capture_output=True,
                        env=env,
                        timeout=20,
                        check=False,
                    )
                    self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", errors="replace"))
                    self.assertFalse(res.stdout.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM is forbidden")
                    self.assertNotIn(b"\r\n", res.stdout, "NDJSON replies must use LF")
                    lines = [l for l in res.stdout.decode("utf-8").splitlines() if l.strip()]
                    self.assertEqual(len(lines), 6, f"notifications/* must emit no reply; got {lines}")
                    by_id = {msg["id"]: msg for msg in (json.loads(l) for l in lines)}

                    self.assertEqual(by_id[1]["result"]["protocolVersion"], "2024-11-05")
                    self.assertIsInstance(by_id[2]["result"], dict)

                    tools = by_id[3]["result"]["tools"]
                    self.assertEqual([t["name"] for t in tools], ["ops_snapshot"])

                    call_all = by_id[4]["result"]
                    self.assertIs(call_all["isError"], False)
                    sc_all = call_all["structuredContent"]
                    self.assertIs(sc_all["ok"], True)
                    self.assertIs(sc_all["demo"], True)
                    self.assertEqual(set(sc_all["domains"].keys()), set(DOMAINS))
                    self.assertEqual(json.loads(call_all["content"][0]["text"]), sc_all)

                    call_host = by_id[5]["result"]
                    self.assertIs(call_host["isError"], False)
                    self.assertEqual(set(call_host["structuredContent"]["domains"].keys()), {"host"})
                    self.assertEqual(json.loads(call_host["content"][0]["text"]), call_host["structuredContent"])

                    call_err = by_id[6]["result"]
                    self.assertIs(call_err["isError"], True)
                    self.assertIs(call_err["structuredContent"]["ok"], False)
                    self.assertTrue(call_err["structuredContent"].get("error"))
                    self.assertEqual(json.loads(call_err["content"][0]["text"]), call_err["structuredContent"])

    def test_content_length_framing_and_unknown_tool(self):
        requests = [
            {"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 11, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 12, "method": "tools/call",
             "params": {"name": "ops_snapshot", "arguments": {"demo": True, "domain": "ci"}}},
            {"jsonrpc": "2.0", "id": 13, "method": "tools/call",
             "params": {"name": "ops_evict", "arguments": {}}},
        ]
        stdin_bytes = b"".join(_frame_cl(r) for r in requests)

        with tempfile.TemporaryDirectory() as td:
            env = _clean_env(pathlib.Path(td))
            res = subprocess.run(
                self._mcp_cmd(),
                input=stdin_bytes,
                capture_output=True,
                env=env,
                timeout=20,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", errors="replace"))
            self.assertFalse(res.stdout.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM is forbidden")
            msgs = _read_cl_messages(res.stdout)
            self.assertEqual(len(msgs), 4)
            by_id = {m["id"]: m for m in msgs}
            self.assertEqual([t["name"] for t in by_id[11]["result"]["tools"]], ["ops_snapshot"])
            self.assertIs(by_id[12]["result"]["isError"], False)
            self.assertEqual(set(by_id[12]["result"]["structuredContent"]["domains"].keys()), {"ci"})

            unknown = by_id[13]
            if "error" in unknown:
                self.assertIsInstance(unknown["error"], dict)
            else:
                self.assertIs(unknown["result"]["isError"], True)
                self.assertIs(unknown["result"]["structuredContent"]["ok"], False)

    def test_child_subprocess_stdin_isolated_to_devnull(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            ci_stub = _write_exe(
                tmp / "ci-stub.sh",
                "#!/bin/sh\n"
                "# If stdin is not DEVNULL, cat blocks on open MCP stdin pipe or steals next JSON-RPC msg.\n"
                "drained=$(cat)\n"
                "if [ -n \"$drained\" ]; then echo \"STOLEN_STDIN:$drained\" >&2; exit 2; fi\n"
                "echo 'gate stopped'\n",
            )
            env = _clean_env(tmp, {"OPS_CONSOLE_CI_RUNNER": str(ci_stub)})
            proc = subprocess.Popen(
                self._mcp_cmd(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            watchdog = threading.Timer(10.0, proc.kill)
            watchdog.start()
            try:
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(_frame_cl({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}))
                proc.stdin.flush()
                init_resp = _read_cl_from_stream(proc.stdout)
                self.assertEqual(init_resp["id"], 1)

                # Keep stdin open while calling ops_snapshot(demo=False, domain="ci") and immediately queue ping.
                proc.stdin.write(_frame_cl({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                            "params": {"name": "ops_snapshot", "arguments": {"demo": False, "domain": "ci"}}}))
                proc.stdin.write(_frame_cl({"jsonrpc": "2.0", "id": 3, "method": "ping"}))
                proc.stdin.flush()

                call_resp = _read_cl_from_stream(proc.stdout)
                ping_resp = _read_cl_from_stream(proc.stdout)
                self.assertEqual(call_resp["id"], 2)
                self.assertIs(call_resp["result"]["isError"], False)
                self.assertEqual(ping_resp["id"], 3)

                proc.stdin.close()
                proc.wait(timeout=5)
                stderr_text = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
                self.assertNotIn("STOLEN_STDIN", stderr_text)
                self.assertEqual(proc.returncode, 0, stderr_text)
            finally:
                watchdog.cancel()
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
