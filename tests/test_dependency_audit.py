from __future__ import annotations

import os
import subprocess
import unittest
from itertools import takewhile
from pathlib import Path
from textwrap import dedent

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/dependency-audit.yml"
ALERT = '[{"dependency":{"package":{"name":"example"}}}]'

# Feed one response per API call, without credentials, network access or real delays.
STUBS = r"""
gh() {
  local response
  IFS= read -r response || return 1
  printf '%s\n' "$response"
}
sleep() { echo "delay $1"; }
"""


def alert_script() -> str:
    # Exercise the literal Bash block without installing a YAML parser in CI.
    step = WORKFLOW.read_text(encoding="utf-8").split(
        "      - name: Require no open Dependabot alerts\n", 1
    )[1]
    block = step.split("        run: |\n", 1)[1].splitlines(keepends=True)
    return dedent("".join(takewhile(lambda line: not line.strip() or line.startswith("          "), block)))


class DependabotAuditTests(unittest.TestCase):
    def run_check(
        self, event: str, *responses: str, configured: bool = True
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/bash", "--noprofile", "--norc", "-c", STUBS + alert_script()],
            env={
                "PATH": os.environ["PATH"],
                "GH_TOKEN": "fixture" if configured else "",
                "GITHUB_EVENT_NAME": event,
                "GITHUB_REPOSITORY": "a/b",
                "GH_REPO": "a/b",
            },
            input="".join(f"{response}\n" for response in responses),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    def test_push_stops_at_first_clean_response(self) -> None:
        for delays in (0, 1, 6):
            with self.subTest(delays=delays):
                result = self.run_check("push", *([ALERT] * delays), "[]")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.count("delay 30"), delays)
                self.assertIn("No open Dependabot alerts", result.stdout)

    def test_persistent_alerts_report_the_last_result_after_three_minutes(self) -> None:
        last = ALERT.replace("example", "remaining")
        result = self.run_check("push", *([ALERT] * 6), last, "[]")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count("delay 30"), 6)
        self.assertIn("remaining", result.stderr)
        self.assertNotIn("example", result.stderr)

    def test_schedule_and_manual_checks_do_not_retry(self) -> None:
        for event in ("schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                result = self.run_check(event, ALERT, "[]")
                self.assertEqual(result.returncode, 1)
                self.assertNotIn("delay", result.stdout)
                self.assertIn("example", result.stderr)

    def test_api_errors_and_malformed_results_fail_immediately(self) -> None:
        for responses in ((), ("",), ("null",), ("{}",), ("invalid",), ("[] []",)):
            with self.subTest(responses=responses):
                result = self.run_check("push", *responses)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("delay", result.stdout)
                self.assertNotIn("No open Dependabot alerts", result.stdout)

    def test_missing_token_is_reported_as_unchecked(self) -> None:
        result = self.run_check("push", configured=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("::warning::", result.stdout)
        self.assertNotIn("No open Dependabot alerts", result.stdout)


if __name__ == "__main__":
    unittest.main()
