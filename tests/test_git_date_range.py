"""Regression: inclusive calendar bounds at the user-facing Git evidence CLI."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "scripts" / "collect_git_evidence.py"


@unittest.skipUnless(shutil.which("git"), "needs git")
class GitDateRangeTests(unittest.TestCase):
    def test_date_only_and_explicit_time(self):
        # UTC+08 local day: midnight through 23:59:59, not the current clock.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = {**os.environ, "TZ": "CST-8", "GIT_CONFIG_NOSYSTEM": "1",
                   "HOME": temp, "GIT_CONFIG_GLOBAL": os.devnull}
            subprocess.run(["git", "init", "-q", temp], check=True, env=env)
            stamps = ["2020-07-01T15:59:59Z", "2020-07-01T16:00:00Z",
                      "2020-07-02T05:00:00Z", "2020-07-02T15:59:59Z",
                      "2020-07-02T16:00:00Z"]
            for stamp in stamps:
                subprocess.run(
                    ["git", "-C", temp, "-c", "user.name=Tester", "-c",
                     "user.email=fixture@example.invalid", "commit", "--allow-empty",
                     "-q", "-m", stamp],
                    env={**env, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp},
                    check=True,
                )

            def subjects(since, until):
                output = subprocess.check_output(
                    [sys.executable, str(CLI), "--repo", str(root), "--since", since,
                     "--until", until, "--representative-count", "0"], env=env,
                )
                data = json.loads(output)
                self.assertEqual((data["scope"]["since"], data["scope"]["until"]), (since, until))
                return [row["subject"] for row in data["commits"]]

            self.assertEqual(subjects("2020-07-02", "2020-07-02"), stamps[1:4][::-1])
            self.assertEqual(subjects(stamps[2], stamps[2]), [stamps[2]])
