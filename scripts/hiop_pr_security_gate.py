"""Pull-request and release finding gate.

A blocking result fails the check. A non-blocking result does not approve the
pull request, clear an unresolved finding, or certify a control. This module
does not call Aikido, GitHub, or AWS.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

GATED_REPOSITORIES = (
    "hood-intelligence/hiop-platform",
    "hood-intelligence/hiop-governed-operations-agent",
)
BLOCKING_SEVERITIES = {"critical", "high"}
CLOSED_STATUSES = {"closed", "resolved", "fixed"}
OPEN_OVERRIDE_STATUSES = {"ignored", "snoozed", "ignored_manual", "suppressed"}
ACCEPTED_SOURCES = {"aikido_export", "aikido_ci", "aikido_webhook"}
ACCEPTED_SCOPES = {"pull_request_diff", "release"}
FORBIDDEN_MODES = {
    "always_pass",
    "always_green",
    "auto_approve",
    "auto_approve_pull_request",
    "approve",
}
FORBIDDEN_AUTHORIZERS = {
    "auto",
    "automatic",
    "aikido",
    "scanner",
    "ci",
    "github",
    "always_pass",
    "always_green",
    "bot",
    "system",
    "unknown",
    "none",
}
STRUCTURAL_EXCEPTION_REASONS = {
    "EXCEPTION_OBJECT_REQUIRED",
    "EXCEPTION_MUST_BE_NARROW",
    "EXCEPTION_SCOPE_NOT_NARROW",
    "EXCEPTION_COVERS_ONE_FINDING",
    "EXCEPTION_AUTHORIZER_FORBIDDEN",
}
RUN_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
SCAN_MAX_AGE = timedelta(hours=24)
REASON_MIN = 24
STATEMENT = (
    "This gate records a check result. It does not approve a pull request, "
    "establish SOC 2 certification, or prove that an Aikido scan ran."
)


def _parse_time(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _now(value):
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("NOW_MUST_BE_TIMEZONE_AWARE")
        return value.astimezone(timezone.utc)
    parsed = _parse_time(value)
    if parsed is None:
        raise ValueError("NOW_INVALID")
    return parsed


def _mode(value):
    if not isinstance(value, str):
        return "invalid"
    return value.strip().casefold().replace("-", "_").replace(" ", "_")


def _result(**fields):
    body = {
        "gate": fields["gate"],
        "exit_code": fields["exit_code"],
        "repository": fields.get("repository"),
        "scope": fields.get("scope"),
        "source": fields.get("source"),
        "scanner_run_id": fields.get("scanner_run_id"),
        "reason": fields.get("reason"),
        "blocking_findings": fields.get("blocking_findings", []),
        "reported_findings": fields.get("reported_findings", []),
        "rejected_exceptions": fields.get("rejected_exceptions", []),
        "applied_exceptions": fields.get("applied_exceptions", []),
        "statement": STATEMENT,
        "reported_as_clean": False,
        "failures_retained": True,
        "findings_suppressed": False,
        "merge_authorized": False,
        "pull_request_approved": False,
        "release_cleared": False,
        "provenance_verified": False,
        "aikido_scan_executed_by_this_program": False,
        "exception_is_permit": False,
        "soc2_certified": False,
        "production_certified": False,
        "authority_delta": 0,
        "permission_delta": 0,
        "dispatched": False,
        "grants_execution": False,
    }
    return body


def _refuse(gate, exit_code, repository, reason):
    return _result(gate=gate, exit_code=exit_code, repository=repository, reason=reason)


def _finding_id(raw):
    for key in ("finding_id", "issue_id", "event_key"):
        value = raw.get(key)
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return str(value)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _normalize_finding(raw, scope):
    if not isinstance(raw, dict):
        return None, "FINDING_OBJECT_REQUIRED"
    finding_id = _finding_id(raw)
    if finding_id is None:
        return None, "FINDING_ID_REQUIRED"
    severity = raw.get("severity")
    if severity is None:
        severity_key = None
        severity_reason = "SEVERITY_UNSTATED"
    elif not isinstance(severity, str):
        severity_key = None
        severity_reason = "SEVERITY_UNKNOWN"
    else:
        severity_key = severity.strip().casefold()
        if severity_key in {"critical", "high", "medium", "low"}:
            severity_reason = None
        else:
            severity_reason = "SEVERITY_UNKNOWN"
    status_raw = raw.get("status", raw.get("issue_status", "open"))
    status = status_raw.strip().casefold() if isinstance(status_raw, str) else "open"
    closed = status in CLOSED_STATUSES
    if raw.get("suppress") is True or status in OPEN_OVERRIDE_STATUSES:
        closed = False
    introduced_flag = raw.get("introduced")
    return {
        "finding_id": finding_id,
        "severity": severity_key,
        "severity_reason": severity_reason,
        "status": status,
        "closed": closed,
        "introduced_flag": introduced_flag if isinstance(introduced_flag, bool) else None,
        "issue_type": raw.get("type", raw.get("issue_type")),
        "scope": scope,
    }, None


def _structural_exception_problem(exception):
    if not isinstance(exception, dict):
        return "EXCEPTION_OBJECT_REQUIRED"
    if exception.get("narrow") is not True:
        return "EXCEPTION_MUST_BE_NARROW"
    scope = exception.get("scope")
    if not isinstance(scope, str) or scope.strip().casefold() in {"*", "repo", "repository", "all"}:
        return "EXCEPTION_SCOPE_NOT_NARROW"
    if isinstance(exception.get("finding_ids"), list):
        return "EXCEPTION_COVERS_ONE_FINDING"
    authorizer = exception.get("authorized_by")
    if isinstance(authorizer, str) and authorizer.strip().casefold() in FORBIDDEN_AUTHORIZERS:
        return "EXCEPTION_AUTHORIZER_FORBIDDEN"
    return None


def _exception_covers(exception, finding, now):
    finding_id = exception.get("finding_id")
    scope = exception.get("scope")
    if not isinstance(finding_id, str) or finding_id != finding["finding_id"] or scope != finding_id:
        return False, "EXCEPTION_FINDING_MISMATCH"
    authorizer = exception.get("authorized_by")
    if not isinstance(authorizer, str) or len(authorizer.strip()) < 3:
        return False, "EXCEPTION_AUTHORIZER_REQUIRED"
    reason = exception.get("reason")
    if not isinstance(reason, str) or len(reason.strip()) < REASON_MIN:
        return False, "EXCEPTION_REASON_REQUIRED"
    expires = _parse_time(exception.get("expires_at"))
    if expires is None:
        return False, "EXCEPTION_EXPIRY_REQUIRED"
    if expires <= now:
        return False, "EXCEPTION_EXPIRED"
    stated = exception.get("severity")
    if finding["severity"] is None or not isinstance(stated, str):
        return False, "EXCEPTION_SEVERITY_MISMATCH"
    if stated.strip().casefold() != finding["severity"]:
        return False, "EXCEPTION_SEVERITY_MISMATCH"
    return True, "EXCEPTION_APPLIED"


def _review_exceptions(exception_rows, findings, now):
    rejected = []
    covered = set()
    applied = []
    structural = False
    for index, exception in enumerate(exception_rows):
        problem = _structural_exception_problem(exception)
        if problem:
            structural = True
            rejected.append({"index": index, "reason": problem, "retained": True})
            continue
        target = exception.get("finding_id")
        matched = next((item for item in findings if item["finding_id"] == target), None)
        if matched is None:
            rejected.append({
                "index": index,
                "finding_id": target,
                "reason": "EXCEPTION_FINDING_MISMATCH",
                "retained": True,
            })
            continue
        ok, why = _exception_covers(exception, matched, now)
        if not ok:
            rejected.append({
                "index": index,
                "finding_id": matched["finding_id"],
                "reason": why,
                "retained": True,
            })
            continue
        if matched["finding_id"] not in covered:
            covered.add(matched["finding_id"])
            applied.append({
                "finding_id": matched["finding_id"],
                "reason": why,
                "authorized_by": exception.get("authorized_by"),
                "authorizer_verified": False,
                "exception_is_permit": False,
                "expires_at": exception.get("expires_at"),
            })
    return covered, applied, rejected, structural


def evaluate_document(document, *, repository, exceptions=None, now=None, baseline_ids=None):
    """Evaluate one scan document. Never authorizes a merge."""
    current = _now(now)
    if repository not in GATED_REPOSITORIES:
        return _refuse("REPOSITORY_OUT_OF_SCOPE", 3, repository, "REPOSITORY_OUT_OF_SCOPE")
    if document is None:
        return _refuse("SCAN_EVIDENCE_ABSENT", 2, repository, "SCAN_EVIDENCE_ABSENT")
    if not isinstance(document, dict):
        return _refuse("SCAN_DOCUMENT_INVALID", 2, repository, "SCAN_DOCUMENT_OBJECT_REQUIRED")
    mode = _mode(document.get("mode", "enforce"))
    if mode in FORBIDDEN_MODES or mode != "enforce":
        return _refuse("GATE_MODE_FORBIDDEN", 3, repository, "GATE_MODE_FORBIDDEN")
    source = document.get("source")
    if source not in ACCEPTED_SOURCES:
        return _refuse("SCAN_SOURCE_UNACCEPTED", 2, repository, "SCAN_SOURCE_UNACCEPTED")
    scope = document.get("scope")
    if scope not in ACCEPTED_SCOPES:
        return _refuse("SCAN_SCOPE_REQUIRED", 2, repository, "SCAN_SCOPE_REQUIRED")
    if document.get("repository") != repository:
        return _refuse("SCAN_REPOSITORY_MISMATCH", 2, repository, "SCAN_REPOSITORY_MISMATCH")
    run_id = document.get("scanner_run_id")
    if not isinstance(run_id, str) or RUN_ID_RE.fullmatch(run_id) is None:
        return _refuse("SCAN_PROVENANCE_REQUIRED", 2, repository, "SCAN_PROVENANCE_REQUIRED")
    collected = _parse_time(document.get("collected_at"))
    if collected is None or abs(current - collected) > SCAN_MAX_AGE:
        return _refuse("SCAN_STALE", 2, repository, "SCAN_STALE")
    findings_raw = document.get("findings")
    if not isinstance(findings_raw, list):
        return _refuse("SCAN_DOCUMENT_INVALID", 2, repository, "FINDINGS_LIST_REQUIRED")
    raw_baseline = baseline_ids if baseline_ids is not None else document.get("baseline_ids", [])
    if not isinstance(raw_baseline, list):
        return _refuse("SCAN_DOCUMENT_INVALID", 2, repository, "BASELINE_LIST_REQUIRED")
    baseline = {item.strip() for item in raw_baseline if isinstance(item, str) and item.strip()}
    findings = []
    invalid = []
    for raw in findings_raw:
        finding, error = _normalize_finding(raw, scope)
        if error:
            invalid.append({"reason": error, "retained": True})
        else:
            findings.append(finding)
    if invalid:
        return _result(
            gate="BLOCKING",
            exit_code=1,
            repository=repository,
            scope=scope,
            source=source,
            scanner_run_id=run_id,
            reason="FINDING_RECORD_INVALID",
            blocking_findings=invalid,
        )
    exception_rows = exceptions if exceptions is not None else document.get("exceptions", [])
    if exception_rows is None:
        exception_rows = []
    if not isinstance(exception_rows, list):
        return _refuse("EXCEPTIONS_DOCUMENT_INVALID", 2, repository, "EXCEPTIONS_LIST_REQUIRED")
    covered, applied, rejected, structural = _review_exceptions(exception_rows, findings, current)
    blocking = []
    reported = []
    for finding in findings:
        introduced = scope == "pull_request_diff" or finding["finding_id"] not in baseline
        if finding["introduced_flag"] is True:
            introduced = True
        row = {
            "finding_id": finding["finding_id"],
            "severity": finding["severity"],
            "status": finding["status"],
            "introduced": introduced,
            "issue_type": finding["issue_type"],
        }
        if finding["closed"]:
            reported.append({**row, "disposition": "CLOSED_RETAINED"})
            continue
        blocks = finding["severity"] in BLOCKING_SEVERITIES or finding["severity_reason"] is not None
        if not blocks:
            reported.append({**row, "disposition": "REPORTED_NOT_BLOCKING"})
            continue
        if finding["finding_id"] in covered:
            reported.append({**row, "disposition": "EXCEPTED_UNVERIFIED"})
            continue
        reason = finding["severity_reason"] or (
            "NEW_CRITICAL_OR_HIGH" if introduced else "EXISTING_UNRESOLVED_CRITICAL_OR_HIGH"
        )
        blocking.append({**row, "reason": reason, "disposition": "BLOCKING"})
    if blocking:
        gate_reason = "UNRESOLVED_BLOCKING_FINDINGS"
    elif structural:
        gate_reason = "EXCEPTION_REJECTED"
    else:
        gate_reason = "NO_BLOCKING_FINDINGS"
    gate = "BLOCKING" if blocking or structural else "NOT_BLOCKING"
    return _result(
        gate=gate,
        exit_code=1 if gate == "BLOCKING" else 0,
        repository=repository,
        scope=scope,
        source=source,
        scanner_run_id=run_id,
        reason=gate_reason,
        blocking_findings=blocking,
        reported_findings=reported,
        rejected_exceptions=rejected,
        applied_exceptions=applied,
    )


def _load_json(path):
    if path is None:
        return None, None
    file = Path(path)
    if not file.is_file():
        return None, "MISSING"
    try:
        return json.loads(file.read_text(encoding="utf-8")), None
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, "INVALID"


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "gate":
        argv = argv[1:]
    parser = argparse.ArgumentParser(prog="hiop-pr-security-gate")
    parser.add_argument("--repository", required=True)
    parser.add_argument("--findings")
    parser.add_argument("--exceptions")
    parser.add_argument("--now")
    args = parser.parse_args(argv)
    document, findings_state = _load_json(args.findings)
    if findings_state == "INVALID":
        result = _refuse("SCAN_DOCUMENT_INVALID", 2, args.repository, "SCAN_DOCUMENT_INVALID")
    else:
        exceptions, exceptions_state = _load_json(args.exceptions)
        if exceptions_state == "INVALID":
            result = _refuse(
                "EXCEPTIONS_DOCUMENT_INVALID", 2, args.repository, "EXCEPTIONS_DOCUMENT_INVALID"
            )
        else:
            if findings_state == "MISSING":
                document = None
            if exceptions_state == "MISSING":
                exceptions = []
            result = evaluate_document(
                document,
                repository=args.repository,
                exceptions=exceptions,
                now=args.now,
            )
    json.dump(result, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
