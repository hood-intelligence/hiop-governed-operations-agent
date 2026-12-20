"""Gate rules vendored from the HIOP security evidence program.

A passing test is not an Aikido scan and does not approve a pull request.
"""
from __future__ import annotations

import importlib.util
import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "hiop_pr_security_gate.py"
SPEC = importlib.util.spec_from_file_location("hiop_pr_security_gate", SCRIPT)
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)

NOW = datetime(2026, 12, 20, 18, 0, tzinfo=timezone.utc)
REPO = "hood-intelligence/hiop-governed-operations-agent"


def document(findings, **changes):
    body = {
        "source": "aikido_ci",
        "scope": "pull_request_diff",
        "repository": REPO,
        "collected_at": "2026-12-20T17:50:00Z",
        "scanner_run_id": "run-20261220-001",
        "mode": "enforce",
        "findings": findings,
    }
    body.update(changes)
    return body


class AgentGateTests(unittest.TestCase):
    def test_missing_scan_fails_closed(self):
        result = gate.evaluate_document(None, repository=REPO, now=NOW)
        self.assertEqual(result["reason"], "SCAN_EVIDENCE_ABSENT")
        self.assertFalse(result["merge_authorized"])
        self.assertFalse(result["pull_request_approved"])

    def test_critical_blocks_and_medium_does_not(self):
        critical = gate.evaluate_document(
            document([{"finding_id": "CVE-1", "severity": "critical", "status": "open"}]),
            repository=REPO,
            now=NOW,
            exceptions=[],
        )
        medium = gate.evaluate_document(
            document([{"finding_id": "MED-1", "severity": "medium", "status": "open"}]),
            repository=REPO,
            now=NOW,
            exceptions=[],
        )
        self.assertEqual(critical["gate"], "BLOCKING")
        self.assertEqual(medium["gate"], "NOT_BLOCKING")
        self.assertFalse(medium["reported_as_clean"])
        self.assertFalse(medium["merge_authorized"])

    def test_ignored_critical_still_blocks(self):
        result = gate.evaluate_document(
            document([{"finding_id": "CVE-1", "severity": "critical", "status": "ignored"}]),
            repository=REPO,
            now=NOW,
            exceptions=[],
        )
        self.assertEqual(result["gate"], "BLOCKING")

    def test_always_pass_is_forbidden(self):
        result = gate.evaluate_document(
            document([], mode="always_pass"), repository=REPO, now=NOW, exceptions=[]
        )
        self.assertEqual(result["exit_code"], 3)
        self.assertFalse(result["pull_request_approved"])

    def test_narrow_exception_does_not_approve(self):
        result = gate.evaluate_document(
            document([{"finding_id": "CVE-1", "severity": "critical", "status": "open"}]),
            repository=REPO,
            now=NOW,
            exceptions=[{
                "narrow": True,
                "finding_id": "CVE-1",
                "scope": "CVE-1",
                "severity": "critical",
                "authorized_by": "control owner example",
                "reason": "Tracked migration removes this dependency before release.",
                "expires_at": "2026-12-27T18:00:00Z",
            }],
        )
        self.assertEqual(result["gate"], "NOT_BLOCKING")
        self.assertFalse(result["applied_exceptions"][0]["exception_is_permit"])
        self.assertFalse(result["pull_request_approved"])

    def test_cli_missing_file_fails_closed(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = gate.main([
                "--repository",
                REPO,
                "--findings",
                "security-evidence/scan.json",
                "--now",
                "2026-12-20T17:50:00Z",
            ])
        body = json.loads(buffer.getvalue())
        self.assertEqual(code, 2)
        self.assertEqual(body["gate"], "SCAN_EVIDENCE_ABSENT")
        self.assertEqual(body["authority_delta"], 0)


if __name__ == "__main__":
    unittest.main()
