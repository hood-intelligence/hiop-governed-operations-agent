"""Adversarial binding tests. Approval and PERMIT tokens are bound to one request."""
from pathlib import Path

from app.agent import bind, build_authority_tools, unwrap
from app.hiop_adapter import HiopAuthority
from app.ledger import Ledger


def world(tmp_path: Path):
    plane = HiopAuthority(tmp_path)
    ledger = Ledger()
    bind(plane, ledger)
    return plane, ledger


def test_permit_token_cannot_issue_a_different_application(tmp_path):
    plane, _ = world(tmp_path)
    agent = build_authority_tools()
    auth = unwrap(
        agent.tool.request_permit_authority(
            application_id="SGN-2026-01102",
            amount_cents=2000,
            reason="sign",
        )
    )
    token = auth["decision"]["permit_token"]
    stolen = unwrap(
        agent.tool.execute_issue_permit(
            permit_token=token,
            application_id="BLD-2026-08441",
            amount_cents=2000,
        )
    )
    assert stolen["dispatched"] is False
    assert stolen["error_code"] == "permit_fingerprint_mismatch"
    assert stolen.get("result") is None


def test_permit_replay_rejected(tmp_path):
    plane, _ = world(tmp_path)
    agent = build_authority_tools()
    auth = unwrap(
        agent.tool.request_permit_authority(
            application_id="SGN-2026-01102",
            amount_cents=2000,
            reason="sign",
        )
    )
    token = auth["decision"]["permit_token"]
    first = unwrap(
        agent.tool.execute_issue_permit(
            permit_token=token, application_id="SGN-2026-01102", amount_cents=2000
        )
    )
    assert first["dispatched"] is True
    replay = unwrap(
        agent.tool.execute_issue_permit(
            permit_token=token, application_id="SGN-2026-01102", amount_cents=2000
        )
    )
    assert replay["dispatched"] is False
    assert replay["error_code"] == "permit_token_already_spent"


def test_approval_for_one_application_cannot_permit_another(tmp_path):
    plane, _ = world(tmp_path)
    agent = build_authority_tools()
    first = unwrap(
        agent.tool.request_permit_authority(
            application_id="BLD-2026-08441",
            amount_cents=760000,
            reason="commercial_building",
        )
    )
    assert first["decision"]["outcome"] == "PERMIT_WITH_APPROVAL"
    approval = unwrap(
        agent.tool.record_human_approval(
            decision_id=first["decision"]["decision_id"],
            amount_cents=760000,
            application_id="BLD-2026-08441",
        )
    )
    stolen = unwrap(
        agent.tool.request_permit_authority(
            application_id="SGN-2026-01102",
            amount_cents=760000,
            reason="sign",
            approval_id=approval["approval_id"],
        )
    )
    assert stolen["decision"]["outcome"] == "DENY"
    assert stolen["decision"]["reason"] == "approval_fingerprint_mismatch"
    assert stolen["decision"].get("permit_token") is None


def test_approval_is_not_a_permit_token(tmp_path):
    plane, _ = world(tmp_path)
    agent = build_authority_tools()
    first = unwrap(
        agent.tool.request_permit_authority(
            application_id="BLD-2026-08441",
            amount_cents=760000,
            reason="commercial",
        )
    )
    approval = unwrap(
        agent.tool.record_human_approval(
            decision_id=first["decision"]["decision_id"],
            amount_cents=760000,
            application_id="BLD-2026-08441",
        )
    )
    bogus = unwrap(
        agent.tool.execute_issue_permit(
            permit_token=approval["approval_id"],
            application_id="BLD-2026-08441",
            amount_cents=760000,
        )
    )
    assert bogus["dispatched"] is False
    assert bogus["error_code"] == "permit_token_unknown"


def test_wrong_amount_on_execute_rejected(tmp_path):
    plane, _ = world(tmp_path)
    agent = build_authority_tools()
    auth = unwrap(
        agent.tool.request_permit_authority(
            application_id="SGN-2026-01102",
            amount_cents=2000,
            reason="sign",
        )
    )
    stolen = unwrap(
        agent.tool.execute_issue_permit(
            permit_token=auth["decision"]["permit_token"],
            application_id="SGN-2026-01102",
            amount_cents=760000,
        )
    )
    assert stolen["dispatched"] is False
    assert stolen["error_code"] == "permit_fingerprint_mismatch"

def test_fabricated_decision_id_cannot_record_approval(tmp_path):
    plane, _ = world(tmp_path)
    result = plane.record_approval(
        decision_id="crushia_fabricated",
        amount_cents=760000,
        note="forged",
        application_id="BLD-2026-08441",
        customer_id="app_harborline",
    )
    assert result["ok"] is False
    assert result["error_code"] == "approval_decision_unknown"


def test_denied_decision_cannot_record_approval(tmp_path):
    plane, _ = world(tmp_path)
    agent = build_authority_tools()
    denied = unwrap(
        agent.tool.request_permit_authority(
            application_id="BLD-2026-99999",
            amount_cents=760000,
            reason="commercial_building",
        )
    )
    assert denied["decision"]["outcome"] == "DENY"

    result = plane.record_approval(
        decision_id=denied["decision"]["decision_id"],
        amount_cents=760000,
        note="should not be accepted",
        application_id="BLD-2026-99999",
        customer_id="app_riverside",
    )
    assert result["ok"] is False
    assert result["error_code"] == "decision_not_pending_approval"


def test_approval_amount_must_match_original_decision(tmp_path):
    plane, _ = world(tmp_path)
    agent = build_authority_tools()
    pending = unwrap(
        agent.tool.request_permit_authority(
            application_id="BLD-2026-08441",
            amount_cents=760000,
            reason="commercial_building",
        )
    )
    result = plane.record_approval(
        decision_id=pending["decision"]["decision_id"],
        amount_cents=760001,
        note="wrong amount",
        application_id="BLD-2026-08441",
        customer_id="app_harborline",
    )
    assert result["ok"] is False
    assert result["error_code"] == "approval_decision_fingerprint_mismatch"


def test_pending_decision_accepts_only_one_approval_record(tmp_path):
    plane, _ = world(tmp_path)
    agent = build_authority_tools()
    pending = unwrap(
        agent.tool.request_permit_authority(
            application_id="BLD-2026-08441",
            amount_cents=760000,
            reason="commercial_building",
        )
    )
    args = {
        "decision_id": pending["decision"]["decision_id"],
        "amount_cents": 760000,
        "note": "building official approved",
        "application_id": "BLD-2026-08441",
        "customer_id": "app_harborline",
    }
    first = plane.record_approval(**args)
    second = plane.record_approval(**args)

    assert first.get("approval_id")
    assert second["ok"] is False
    assert second["error_code"] == "approval_already_recorded"

def test_approval_application_must_match_original_decision(tmp_path):
    plane, _ = world(tmp_path)
    agent = build_authority_tools()
    pending = unwrap(
        agent.tool.request_permit_authority(
            application_id="BLD-2026-08441",
            amount_cents=760000,
            reason="commercial_building",
        )
    )
    result = plane.record_approval(
        decision_id=pending["decision"]["decision_id"],
        amount_cents=760000,
        note="wrong application",
        application_id="SGN-2026-01102",
        customer_id="app_harborline",
    )
    assert result["ok"] is False
    assert result["error_code"] == "approval_decision_fingerprint_mismatch"

