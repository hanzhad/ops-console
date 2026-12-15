"""Acceptance tests for the ops-console plugin bundle, install.py, and README."""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "plugin"
INSTALLER = ROOT / "scripts" / "install.py"
SCAN_SCRIPT = ROOT / "scripts" / "scan.py"
README = ROOT / "README.md"
AGENTS = ROOT / "AGENTS.md"

BUNDLE_FILES = (
    PLUGIN_DIR / "plugin.json",
    PLUGIN_DIR / "README.md",
    PLUGIN_DIR / "mcp_config.json",
    PLUGIN_DIR / "skills" / "ops-console" / "SKILL.md",
)


def _read_utf8_lf(path: pathlib.Path, case: unittest.TestCase) -> str:
    raw = path.read_bytes()
    case.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM in {path}")
    case.assertNotIn(b"\r", raw, f"CRLF line ending in {path}")
    return raw.decode("utf-8")


def _parse_frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not match:
        return {}
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "\t", "-")):
            key, val = line.split(":", 1)
            fields[key.strip()] = val.strip().strip("\"'")
    return fields


def _run_installer(
    args: list[str],
    *,
    home_dir: pathlib.Path,
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "HOME": str(home_dir),
        "USERPROFILE": str(home_dir),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    return subprocess.run(
        [sys.executable, "-B", str(INSTALLER), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


class TestPluginBundle(unittest.TestCase):
    def test_bundle_files_exist_with_lf_and_valid_metadata(self):
        for path in BUNDLE_FILES:
            self.assertTrue(path.is_file(), f"missing bundle file: {path.relative_to(ROOT)}")
            _read_utf8_lf(path, self)

        plugin_meta = json.loads(_read_utf8_lf(PLUGIN_DIR / "plugin.json", self))
        self.assertIsInstance(plugin_meta, dict)
        self.assertEqual(plugin_meta.get("name"), "ops-console")
        self.assertTrue(str(plugin_meta.get("version", "")).strip())
        self.assertTrue(str(plugin_meta.get("description", "")).strip())

        mcp_cfg = json.loads(_read_utf8_lf(PLUGIN_DIR / "mcp_config.json", self))
        servers = mcp_cfg.get("mcpServers")
        self.assertIsInstance(servers, dict)
        self.assertIn("ops-console", servers)
        entry = servers["ops-console"]
        self.assertIsInstance(entry.get("command"), str)
        self.assertIsInstance(entry.get("args"), list)

        skill_text = _read_utf8_lf(PLUGIN_DIR / "skills" / "ops-console" / "SKILL.md", self)
        fm = _parse_frontmatter(skill_text)
        self.assertEqual(fm.get("name"), "ops-console")
        self.assertTrue(fm.get("description"), "SKILL.md frontmatter missing description")
        self.assertIn("ops_snapshot", skill_text)
        self.assertIn("read-only", skill_text.lower())

        plugin_readme = _read_utf8_lf(PLUGIN_DIR / "README.md", self)
        self.assertIn("ops_snapshot", plugin_readme)
        self.assertIn("read-only", plugin_readme.lower())

    def test_plugin_bundle_has_zero_scan_findings(self):
        self.assertTrue(PLUGIN_DIR.is_dir(), "plugin/ directory missing")
        proc = subprocess.run(
            [sys.executable, "-B", str(SCAN_SCRIPT), "--tree", str(PLUGIN_DIR)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, f"scan.py findings:\n{proc.stdout}\n{proc.stderr}")
        self.assertIn("findings: 0", proc.stdout)


class TestInstallerScript(unittest.TestCase):
    def test_installer_exists_with_lf(self):
        self.assertTrue(INSTALLER.is_file(), "scripts/install.py missing")
        _read_utf8_lf(INSTALLER, self)

    def test_local_install_preserves_config_json_and_detects_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home_dir = tmp_path / "home"
            target_dir = tmp_path / "gemini"
            config_dir = target_dir / "config"
            config_dir.mkdir(parents=True)
            config_json = config_dir / "config.json"
            original_cfg = '{"owner": "preserved", "nested": {"flag": true}}\n'
            config_json.write_text(original_cfg, encoding="utf-8")

            res = _run_installer(
                ["local", "--target", str(target_dir), "--json"],
                home_dir=home_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
            payload = json.loads(res.stdout)
            self.assertTrue(payload.get("ok"))
            self.assertEqual(payload.get("mode"), "local")
            self.assertIsNone(payload.get("host"))
            self.assertEqual(payload.get("client"), "antigravity")
            for key in ("changed", "removed", "snippets"):
                self.assertIn(key, payload)

            self.assertEqual(config_json.read_text(encoding="utf-8"), original_cfg)
            self.assertFalse((home_dir / ".claude.json").exists())
            self.assertFalse((home_dir / ".cursor" / "mcp.json").exists())

            installed_root = target_dir / "config" / "plugins" / "ops-console"
            for rel in ("plugin.json", "README.md", "mcp_config.json", "skills/ops-console/SKILL.md"):
                _read_utf8_lf(installed_root / rel, self)

            mcp_data = json.loads((installed_root / "mcp_config.json").read_text(encoding="utf-8"))
            entry = mcp_data["mcpServers"]["ops-console"]
            self.assertIsInstance(entry["command"], str)
            self.assertIsInstance(entry["args"], list)

            chk_ok = _run_installer(
                ["local", "--target", str(target_dir), "--check", "--json"],
                home_dir=home_dir,
            )
            self.assertEqual(chk_ok.returncode, 0, chk_ok.stderr or chk_ok.stdout)
            chk_payload = json.loads(chk_ok.stdout)
            self.assertTrue(chk_payload.get("ok"))
            self.assertEqual(chk_payload.get("changed"), [])

            # Introduce drift and verify --check exits 1 without overwriting.
            drifted_readme = installed_root / "README.md"
            drifted_readme.write_text("drifted\n", encoding="utf-8")
            chk_drift = _run_installer(
                ["local", "--target", str(target_dir), "--check", "--json"],
                home_dir=home_dir,
            )
            self.assertEqual(chk_drift.returncode, 1, chk_drift.stdout)
            self.assertEqual(drifted_readme.read_text(encoding="utf-8"), "drifted\n")
            self.assertEqual(config_json.read_text(encoding="utf-8"), original_cfg)

    def test_ssh_mode_renders_remote_mcp_and_rejects_invalid_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home_dir = tmp_path / "home"
            target_dir = tmp_path / "gemini"

            res = _run_installer(
                [
                    "--ssh",
                    "dev-engine",
                    "--remote-bin",
                    "ops-console",
                    "--target",
                    str(target_dir),
                    "--json",
                ],
                home_dir=home_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
            payload = json.loads(res.stdout)
            self.assertTrue(payload.get("ok"))
            self.assertEqual(payload.get("mode"), "ssh")
            self.assertEqual(payload.get("host"), "dev-engine")

            mcp_path = target_dir / "config" / "plugins" / "ops-console" / "mcp_config.json"
            entry = json.loads(mcp_path.read_text(encoding="utf-8"))["mcpServers"]["ops-console"]
            self.assertEqual(entry.get("command"), "ssh")
            self.assertEqual(
                entry.get("args"),
                ["-T", "-o", "BatchMode=yes", "dev-engine", "ops-console", "mcp"],
            )

            for bad_host in ("-oProxyCommand=id", "bad host", "host;rm", "a/b"):
                bad = _run_installer(
                    [f"--ssh={bad_host}", "--target", str(target_dir)],
                    home_dir=home_dir,
                )
                self.assertNotEqual(bad.returncode, 0, f"invalid ssh host accepted: {bad_host}")

    def test_clients_claude_cursor_and_all_with_yes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home_dir = tmp_path / "home"
            home_dir.mkdir(parents=True)
            target_dir = tmp_path / "gemini"

            claude_cfg = home_dir / ".claude.json"
            claude_cfg.write_text(
                json.dumps({"theme": "dark", "mcpServers": {"other": {"command": "other"}}}) + "\n",
                encoding="utf-8",
            )
            cursor_cfg = home_dir / ".cursor" / "mcp.json"
            cursor_cfg.parent.mkdir(parents=True)
            cursor_cfg.write_text(
                json.dumps({"mcpServers": {"existing": {"command": "existing"}}}) + "\n",
                encoding="utf-8",
            )

            res_claude = _run_installer(
                ["--ssh", "dev-engine", "--remote-bin", "ops-console", "--client", "claude", "--yes", "--json"],
                home_dir=home_dir,
            )
            self.assertEqual(res_claude.returncode, 0, res_claude.stderr or res_claude.stdout)
            claude_data = json.loads(claude_cfg.read_text(encoding="utf-8"))
            self.assertEqual(claude_data.get("theme"), "dark")
            self.assertIn("other", claude_data["mcpServers"])
            self.assertEqual(
                claude_data["mcpServers"]["ops-console"]["args"],
                ["-T", "-o", "BatchMode=yes", "dev-engine", "ops-console", "mcp"],
            )

            res_cursor = _run_installer(
                ["local", "--client", "cursor", "--yes", "--json"],
                home_dir=home_dir,
            )
            self.assertEqual(res_cursor.returncode, 0, res_cursor.stderr or res_cursor.stdout)
            cursor_data = json.loads(cursor_cfg.read_text(encoding="utf-8"))
            self.assertIn("existing", cursor_data["mcpServers"])
            self.assertIn("ops-console", cursor_data["mcpServers"])

            target_all = tmp_path / "gemini-all"
            home_all = tmp_path / "home-all"
            res_all = _run_installer(
                ["local", "--client", "all", "--target", str(target_all), "--yes", "--json"],
                home_dir=home_all,
            )
            self.assertEqual(res_all.returncode, 0, res_all.stderr or res_all.stdout)
            self.assertTrue((target_all / "config" / "plugins" / "ops-console" / "mcp_config.json").is_file())
            self.assertTrue((home_all / ".claude.json").is_file())
            self.assertTrue((home_all / ".cursor" / "mcp.json").is_file())

    def test_claude_client_preserves_unrelated_non_ascii_keys_without_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home_dir = tmp_path / "home"
            home_dir.mkdir(parents=True)
            claude_cfg = home_dir / ".claude.json"

            seed_home = tmp_path / "seed-home"
            seed_home.mkdir(parents=True)
            seed_res = _run_installer(
                ["local", "--client", "claude", "--yes", "--json"],
                home_dir=seed_home,
            )
            self.assertEqual(seed_res.returncode, 0, seed_res.stderr or seed_res.stdout)
            exact_entry = json.loads((seed_home / ".claude.json").read_text(encoding="utf-8"))["mcpServers"][
                "ops-console"
            ]

            non_ascii_key = "/home/user/caf\u00e9"
            initial_text = (
                json.dumps(
                    {non_ascii_key: {"history": ["item"]}, "mcpServers": {"ops-console": exact_entry}},
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n"
            )
            claude_cfg.write_text(initial_text, encoding="utf-8")
            raw_before = claude_cfg.read_bytes()

            chk = _run_installer(
                ["local", "--client", "claude", "--yes", "--check", "--json"],
                home_dir=home_dir,
            )
            self.assertEqual(chk.returncode, 0, chk.stderr or chk.stdout)
            chk_payload = json.loads(chk.stdout)
            self.assertTrue(chk_payload.get("ok"))
            self.assertEqual(chk_payload.get("changed"), [])
            self.assertEqual(claude_cfg.read_bytes(), raw_before)

            real = _run_installer(
                ["local", "--client", "claude", "--yes", "--json"],
                home_dir=home_dir,
            )
            self.assertEqual(real.returncode, 0, real.stderr or real.stdout)
            real_payload = json.loads(real.stdout)
            self.assertTrue(real_payload.get("ok"))
            self.assertEqual(real_payload.get("changed"), [])
            self.assertEqual(claude_cfg.read_bytes(), raw_before)


class TestReadmeAndAgentsContract(unittest.TestCase):
    def test_readme_documents_three_layer_standard_matrix_and_configs(self):
        text = _read_utf8_lf(README, self)
        lower = text.lower()
        for token in (
            "linux / vps",
            "macos",
            "windows",
            "ops-console snapshot --json",
            "ops_snapshot",
            "allow",
            "scripts/install.py",
            "antigravity",
            "claude code",
            "cursor",
            "mcpservers",
            "read-only",
        ):
            self.assertIn(token, lower, f"README.md missing expected content: {token}")
        self.assertRegex(lower, r"zero[- ]secret|no secret|secret")
        _read_utf8_lf(AGENTS, self)


if __name__ == "__main__":
    unittest.main()
