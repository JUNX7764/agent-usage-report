"""A scanner finding is a pointer into an authorized file, not a copied excerpt."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "scripts" / "scan_injection.py"


class InjectionOutputPrivacyTests(unittest.TestCase):
    def test_file_and_stdout_keep_locations_but_no_source_text(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            root.mkdir()
            # Ordinary synthetic grading prose triggers an existing pattern.
            sentinel = "fictional participant identifier"
            (root / "sample.md").write_text(
                "fixture\nperfect score: " + sentinel + "\n", encoding="utf-8",
            )
            out = Path(temp) / "findings.json"
            args = [sys.executable, str(CLI), str(root), "--fail-on-findings"]
            for save in (False, True):
                cmd = args + (["-o", str(out)] if save else [])
                proc = subprocess.run(cmd, capture_output=True)
                self.assertEqual(proc.returncode, 1)
                payload = out.read_bytes() if save else proc.stdout
                self.assertNotIn(sentinel.encode(), payload + proc.stdout + proc.stderr)
                self.assertNotIn(b"perfect score", payload)
                result = json.loads(payload)
                self.assertEqual(result["finding_count"], 1)
                finding, = result["suspicious_files"]
                self.assertEqual(finding, {
                    "path": "sample.md", "line": 2, "pattern": "grant_perfect_score",
                    "context": "<redacted>",
                })
