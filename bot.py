"""
Vera Challenge bot — HTTP surface.

Implements the 5 endpoints from challenge-testing-brief.md §2:
    POST /v1/context
    POST /v1/tick
    POST /v1/reply
    GET  /v1/healthz
    GET  /v1/metadata

All decision logic lives in engine/*. This file is deliberately thin: parse
the request, call the engine, shape the response.

Run:
    uvicorn bot:app --host 0.0.0.0 --port 8080
"""
from __future__ import annotations

# Load .env BEFORE any engine.* import — engine/compose.py reads the LLM
# config from os.environ at *import time* (LLM_CONFIG = load_llm_config()),
# so if this happens after that import, your .env values arrive too late.
from dotenv import load_dotenv
load_dotenv()

import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from engine.store import context_store
from engine.suppression import suppression_ledger
from engine.conversation import conversation_store, next_action
from engine.compose import compose, rank_triggers, LLM_CONFIG
from engine import nlg

app = FastAPI(title="Vera Challenge Bot")
START_TIME = time.time()

# --- fill these in before you submit --------------------------------------
METADATA = {
    "team_name": "CHANGE_ME",
    "team_members": ["CHANGE_ME"],
    "model": (
        f"{LLM_CONFIG.provider}:{LLM_CONFIG.model or 'default'}"
        if LLM_CONFIG.usable else
        "none — LLM wording layer disabled/unconfigured, running on the deterministic template engine"
    ),
    "approach": (
        "Hybrid decision engine: deterministic feature extraction -> trigger "
        "scoring/ranking -> category+merchant-aware template composer -> "
        "constraint/suppression checks (all rule-based, fully deterministic, "
        "auditable). Wording is then optionally upgraded by an LLM that is "
        "shown ONLY a verified fact sheet (engine/facts.verified_fact_sheet) "
        "and required to respond in strict JSON; every response is validated "
        "against that fact sheet (no invented numbers/names, exactly the "
        "required CTA shape, length cap) before use — any failure, timeout, "
        "or disabled config falls back to the deterministic template body "
        "verbatim, so wording quality is a bonus layer, never a dependency. "
        "Reply handling (/v1/reply) keeps classification 100% rule-based "
        "(auto-reply / hostile / decline / wait / intent-yes / off-topic) "
        "for guaranteed replay behavior, with the same optional LLM wording "
        "upgrade applied only to the fixed response templates."
    ),
    "contact_email": "CHANGE_ME@example.com",
    "version": "0.2.0",
    "submitted_at": datetime.now(timezone.utc).isoformat(),
}
# ----------------------------------------------------------------------------

MAX_ACTIONS_PER_TICK = 20


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# GET /v1/healthz
# ---------------------------------------------------------------------------
@app.get("/v1/healthz")
async def healthz():
    return {
        "status": "ok",
        "uptime_seconds": int(time.time() - START_TIME),
        "contexts_loaded": context_store.counts(),
    }


# ---------------------------------------------------------------------------
# GET /v1/metadata
# ---------------------------------------------------------------------------
@app.get("/v1/metadata")
async def metadata():
    return METADATA


# ---------------------------------------------------------------------------
# POST /v1/context
# ---------------------------------------------------------------------------
class ContextBody(BaseModel):
    scope: str
    context_id: str
    version: int
    payload: dict[str, Any]
    delivered_at: Optional[str] = None


VALID_SCOPES = {"category", "merchant", "customer", "trigger"}


@app.post("/v1/context")
async def push_context(body: ContextBody, response: Response):
    if body.scope not in VALID_SCOPES:
        response.status_code = 400
        return {"accepted": False, "reason": "invalid_scope", "details": f"scope must be one of {sorted(VALID_SCOPES)}"}

    result = context_store.put(body.scope, body.context_id, body.version, body.payload)
    if not result["accepted"]:
        response.status_code = 409
        return result

    return {
        "accepted": True,
        "ack_id": f"ack_{body.context_id}_v{body.version}",
        "stored_at": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# POST /v1/tick
# ---------------------------------------------------------------------------
class TickBody(BaseModel):
    now: str
    available_triggers: list[str] = []


@app.post("/v1/tick")
async def tick(body: TickBody):
    sim_now = _parse_iso(body.now) or datetime.now(timezone.utc)

    # Resolve every hinted trigger up front so we can rank across all of them,
    # not just accept them in the order the judge listed.
    resolved: list[dict] = []
    for trg_id in body.available_triggers:
        trg = context_store.get("trigger", trg_id)
        if trg:
            resolved.append(trg)

    merchants_by_id = {}
    for trg in resolved:
        mid = trg.get("merchant_id")
        if mid and mid not in merchants_by_id:
            merchants_by_id[mid] = context_store.get("merchant", mid)

    # Group by merchant so we pick the single best trigger per merchant per
    # scope (merchant-facing vs customer-facing), rather than firing every
    # active trigger at once — that's the "decision quality" dimension.
    by_merchant: dict[str, list[dict]] = {}
    for trg in resolved:
        mid = trg.get("merchant_id")
        if mid:
            by_merchant.setdefault(mid, []).append(trg)

    actions = []
    for merchant_id, triggers in by_merchant.items():
        merchant = merchants_by_id.get(merchant_id)
        if not merchant:
            continue
        category = context_store.get("category", merchant.get("category_slug", ""))
        if not category:
            continue

        merchant_scope = [t for t in triggers if t.get("scope") == "merchant"]
        customer_scope = [t for t in triggers if t.get("scope") == "customer"]

        candidates = []
        if merchant_scope:
            top = rank_triggers(merchant_scope, merchants_by_id)[0]
            candidates.append((top, None))
        # One best customer trigger too — a customer-facing recall and a
        # merchant-facing digest are different concerns, both can be worth
        # sending in the same tick.
        if customer_scope:
            top_c = rank_triggers(customer_scope, merchants_by_id)[0]
            cust_id = top_c.get("customer_id")
            customer = context_store.get("customer", cust_id) if cust_id else None
            if customer:
                candidates.append((top_c, customer))

        for trg, customer in candidates:
            if len(actions) >= MAX_ACTIONS_PER_TICK:
                break

            composed = compose(category, merchant, trg, customer)

            if suppression_ledger.is_suppressed(composed["suppression_key"], now=sim_now):
                continue  # restraint — already sent for this reason recently

            conversation_id = f"conv_{merchant_id}_{trg.get('id')}_{uuid.uuid4().hex[:6]}"
            conversation_store.get_or_create(
                conversation_id,
                merchant_id=merchant_id,
                customer_id=(customer or {}).get("customer_id"),
                goal=trg.get("kind"),
            )
            conversation_store.record_sent(conversation_id, composed["body"])
            suppression_ledger.mark_sent(composed["suppression_key"], trg.get("expires_at"), now=sim_now)

            actions.append({
                "conversation_id": conversation_id,
                "merchant_id": merchant_id,
                "customer_id": (customer or {}).get("customer_id"),
                "send_as": composed["send_as"],
                "trigger_id": trg.get("id"),
                "template_name": f"vera_{trg.get('kind', 'generic')}_v1",
                "template_params": [merchant.get("identity", {}).get("name", "")],
                "body": composed["body"],
                "cta": composed["cta"],
                "suppression_key": composed["suppression_key"],
                "rationale": composed["rationale"],
            })

    return {"actions": actions}


# ---------------------------------------------------------------------------
# POST /v1/reply
# ---------------------------------------------------------------------------
class ReplyBody(BaseModel):
    conversation_id: str
    merchant_id: Optional[str] = None
    customer_id: Optional[str] = None
    from_role: str
    message: str
    received_at: Optional[str] = None
    turn_number: int = 1


@app.post("/v1/reply")
async def reply(body: ReplyBody):
    state = conversation_store.get_or_create(
        body.conversation_id,
        merchant_id=body.merchant_id,
        customer_id=body.customer_id,
    )

    category = None
    merchant_name = None
    merchant = context_store.get("merchant", state.merchant_id) if state.merchant_id else None
    if merchant:
        merchant_name = merchant.get("identity", {}).get("name")
        category = context_store.get("category", merchant.get("category_slug", ""))

    result = next_action(state, body.message, llm_config=LLM_CONFIG, category=category, merchant_name=merchant_name)
    if result.get("action") == "send" and result.get("body"):
        conversation_store.record_sent(body.conversation_id, result["body"])
    return result


# ---------------------------------------------------------------------------
# POST /v1/teardown (optional, per testing-brief §11 privacy requirement)
# ---------------------------------------------------------------------------
@app.post("/v1/teardown")
async def teardown():
    context_store.clear()
    suppression_ledger.clear()
    conversation_store.clear()
    nlg.response_cache.clear()
    return {"status": "wiped"}
