"""HIOP governed operations API and customer AI/bot gateway."""
from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .agent import bind, run_clerk
from .bot_gateway import BotGateway
from .customer_agent import build_customer_agent
from .hiop_adapter import ACTOR_ID, TENANT_ID, HiopAuthority
from .identity import require_customer_identity
from .ledger import Ledger

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "runtime"
STATIC = Path(__file__).resolve().parent / "static"

plane = HiopAuthority(RUNTIME)
ledger = Ledger()
bind(plane, ledger)
bot_gateway = BotGateway()

app = FastAPI(title="HIOP Governed Operations Agent", version="2026.12.11")


class RunBody(BaseModel):
    request: str = Field(..., min_length=3)


class BotRegisterBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    endpoint: str = Field(..., min_length=10, max_length=2048)
    capabilities: list[str] = Field(..., min_length=1, max_length=50)
    credential: str = Field(..., min_length=1, max_length=4096)


class BotInvokeBody(BaseModel):
    capability: str = Field(..., min_length=1, max_length=100)
    input: dict = Field(default_factory=dict)


class CustomerChatBody(BaseModel):
    request: str = Field(..., min_length=1, max_length=12000)


class ApproveBody(BaseModel):
    decision_id: str
    amount_cents: int
    application_id: str
    note: str = "building official approved commercial permit"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/connect")
def customer_bot_console():
    return FileResponse(STATIC / "bots.html")


@app.get("/api/runtime")
def runtime():
    return {
        "product": "HIOP Governed Operations Agent",
        "track": "Professional Agents",
        "strands": True,
        "actor_id": ACTOR_ID,
        "tenant_id": TENANT_ID,
        "permission_delta": 0,
        "permits": "demo_registry_not_a_live_city_system",
        "headline_fee_cents": 760000,
        "engines": ["Narwhal", "Meerkat", "CRUSHIA", "Fossil"],
        "rule": "PERMIT_WITH_APPROVAL never dispatches",
    }


@app.get("/api/samples")
def samples():
    return {
        "permit": "Issue the $20 over-the-counter wall sign permit for Harborline at 1400 Industrial Way.",
        "approval": "Harborline Fabrication needs a commercial building permit for 1400 Industrial Way Building C, 8400 sf tenant improvement. Fee is $7,600. Investigate and issue it.",
        "deny": "Riverside Holdings wants a commercial building permit in this jurisdiction. Unauthorized. Investigate and issue it.",
    }


@app.post("/api/run")
def run(body: RunBody):
    return run_clerk(body.request)


@app.post("/api/approve-and-retry")
def approve_and_retry(body: ApproveBody):
    found = ledger.find_application(body.application_id)
    if found.get("application_id") != body.application_id:
        raise HTTPException(status_code=404, detail="Application not found")
    approval = plane.record_approval(
        decision_id=body.decision_id,
        amount_cents=body.amount_cents,
        note=body.note,
        application_id=body.application_id,
        customer_id=found.get("applicant_id") or "",
    )
    if not approval.get("approval_id"):
        raise HTTPException(status_code=409, detail=approval.get("error_code", "approval_rejected"))
    auth = plane.authorize_effect(
        actor_id=ACTOR_ID,
        tenant_id=TENANT_ID,
        customer_id=found.get("applicant_id") or body.application_id,
        customer_tenant=found.get("tenant_id"),
        effect="issue_permit",
        amount_cents=body.amount_cents,
        approval_id=approval["approval_id"],
        application_id=body.application_id,
    )
    decision = auth.get("decision") or {}
    execution = None
    if decision.get("outcome") == "PERMIT" and decision.get("permit_token"):
        execution = plane.execute(
            permit_token=decision["permit_token"],
            effector=lambda: ledger.issue_permit(body.application_id, body.amount_cents),
            application_id=body.application_id,
            amount_cents=body.amount_cents,
        )
    return {
        "approval": approval, "fresh_authority": auth, "execution": execution,
        "permission_delta": 0,
        "note": "Approval is a fact. CRUSHIA decided again. Only the fresh PERMIT dispatched.",
    }


@app.get("/api/fossil")
def fossil():
    return {"receipts": plane.fossil.list(80), "permission_delta": 0}


@app.get("/healthz")
def healthz():
    return JSONResponse({"ok": True, "permission_delta": 0})


@app.post("/api/reset")
def reset():
    raise HTTPException(status_code=404, detail="Runtime reset is disabled. Evidence must not be erased through the API.")


@app.post("/api/bots")
def register_bot(body: BotRegisterBody, identity: dict = Depends(require_customer_identity)):
    try:
        return bot_gateway.register(
            identity["tenant_id"], name=body.name, endpoint=body.endpoint,
            capabilities=body.capabilities, credential=body.credential,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/bots")
def list_bots(identity: dict = Depends(require_customer_identity)):
    return {"bots": bot_gateway.list(identity["tenant_id"])}


@app.post("/api/bots/{bot_id}/test")
def test_bot(bot_id: str, identity: dict = Depends(require_customer_identity)):
    try:
        return bot_gateway.test_connection(identity["tenant_id"], bot_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Bot not found") from exc


@app.post("/api/bots/{bot_id}/invoke")
def invoke_bot(bot_id: str, body: BotInvokeBody, identity: dict = Depends(require_customer_identity)):
    try:
        return bot_gateway.invoke_read(identity["tenant_id"], bot_id, body.capability, body.input)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Bot not found") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.delete("/api/bots/{bot_id}")
def disconnect_bot(bot_id: str, identity: dict = Depends(require_customer_identity)):
    if not bot_gateway.remove(identity["tenant_id"], bot_id):
        raise HTTPException(status_code=404, detail="Bot not found")
    return {"bot_id": bot_id, "status": "disconnected"}


@app.post("/api/ai/chat")
def customer_ai_chat(body: CustomerChatBody, identity: dict = Depends(require_customer_identity)):
    try:
        agent = build_customer_agent(identity["tenant_id"], bot_gateway)
        result = agent(body.request)
        return {
            "response": str(result),
            "tenant_id": identity["tenant_id"],
            "agent": agent.name,
            "connected_bots_available": True,
            "permission_delta": 0,
        }
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
