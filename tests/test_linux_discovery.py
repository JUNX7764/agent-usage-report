"""Exercise the documented discovery CLI without scanning the real user profile."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "scripts" / "scan_agents.py"


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux XDG layout")
class LinuxDiscoveryTests(unittest.TestCase):
    def check_layout(self, layout):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            home.mkdir()
            env = {"HOME": str(home), "PATH": ""}
            if layout == "custom":
                config, data = root / "config", root / "data"
                env.update(XDG_CONFIG_HOME=str(config), XDG_DATA_HOME=str(data))
            else:
                config, data = home / ".config", home / ".local" / "share"
                if layout == "invalid":
                    env.update(XDG_CONFIG_HOME="relative", XDG_DATA_HOME="")
            locations = {
                "Cursor": config / "Cursor",
                "Cline": config / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev",
                "OpenCode": data / "opencode",
            }
            for location in locations.values():
                location.mkdir(parents=True)
                (location / "session.jsonl").touch()
            unknown = data / "unregistered"
            (unknown / "sessions").mkdir(parents=True)
            output = subprocess.check_output([sys.executable, str(CLI)], env=env)
            result = json.loads(output)
            found = {row["name"]: row for row in result["agents_found"]}
            for name, location in locations.items():
                self.assertIn(name, found)
                self.assertEqual(found[name]["paths"], [str(location)])
                self.assertEqual(found[name]["file_count"], 1)
            candidates = {row["path"] for row in result["unknown_data_dir_candidates"]}
            self.assertIn(str(unknown), candidates)
            self.assertFalse({str(path) for path in locations.values()} & candidates)

    def test_default_roots(self):
        self.check_layout("default")

    def test_custom_absolute_roots(self):
        self.check_layout("custom")

    def test_invalid_roots_use_defaults(self):
        self.check_layout("invalid")
