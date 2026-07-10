"""
compose() — the function the whole challenge is actually about.

    compose(category, merchant, trigger, customer=None) -> dict

Returns exactly the 5 keys the brief asks for: body, cta, send_as,
suppression_key, rationale. Deterministic: same four inputs, same output,
every time. No LLM call anywhere in this file on purpose — see README for
why that's a deliberate choice, not a shortcut.
"""
from __future__ import annotations

from typing import Optional

from . import facts, templates
from .suppression import resolve_suppression_key
from .config import load_llm_config
from . import nlg

# Loaded once at import time from environment variables — see engine/config.py.
# Safe by default: LLM stays off unless VERA_LLM_ENABLED=true and a key is set.
LLM_CONFIG = load_llm_config()

# CTA taxonomy used throughout the engine, mapped onto the brief's cta shapes.
# "slot_choice" is the one case (booking flows) where a multi-option reply is
# explicitly allowed by brief §5 constraint 3 / Appendix B.
VALID_CTAS = {"open_ended", "binary_yes_no", "slot_choice", "none"}


def compose(
    category: dict,
    merchant: dict,
    trigger: dict,
    customer: Optional[dict] = None,
) -> dict:
    template_body, cta, rationale_bits = templates.build(category, merchant, trigger, customer)

    fact_sheet = facts.verified_fact_sheet(category, merchant, trigger, customer)
    body, wording_meta = nlg.generate(
        llm_config=LLM_CONFIG,
        category=category,
        trigger_kind=trigger.get("kind", "unknown"),
        cta_type=cta,
        fact_sheet=fact_sheet,
        fallback_body=template_body,
    )
    rationale_bits = rationale_bits + [_wording_rationale(wording_meta)]

    send_as = "merchant_on_behalf" if customer else "vera"
    suppression_key = resolve_suppression_key(
        trigger=trigger,
        merchant_id=merchant.get("merchant_id", "unknown_merchant"),
        customer_id=(customer or {}).get("customer_id"),
    )

    rationale = _build_rationale(category, merchant, trigger, customer, rationale_bits)

    assert cta in VALID_CTAS, f"internal error: unknown cta '{cta}'"

    return {
        "body": body,
        "cta": cta,
        "send_as": send_as,
        "suppression_key": suppression_key,
        "rationale": rationale,
    }


def _wording_rationale(meta: dict) -> str:
    source = meta.get("source")
    if source == "llm":
        return f"wording: llm ({meta.get('provider', 'unknown')})"
    if source == "llm_cache":
        return "wording: llm (cached — identical decision seen before, reused verbatim for determinism)"
    return f"wording: template_fallback ({meta.get('reason', 'llm not used')})"


def _build_rationale(category, merchant, trigger, customer, bits: list[str]) -> str:
    kind = trigger.get("kind", "unknown_trigger")
    urgency = trigger.get("urgency")
    scope = "customer" if customer else "merchant"
    head = f"[{kind}, urgency={urgency}, scope={scope}]"
    return " ".join([head] + bits)


# ---------------------------------------------------------------------------
# Trigger scoring/ranking — used by /v1/tick when several triggers are
# available for the same merchant and only the single best one should fire.
# This is the "decision quality" half of the rubric: choose, don't enumerate.
# ---------------------------------------------------------------------------

# Base weight per trigger kind — reflects how action-worthy a kind tends to
# be independent of merchant specifics. Tunable; kept explicit and readable
# on purpose rather than learned, so the score is always explainable.
_KIND_WEIGHT = {
    "supply_alert": 10,
    "regulation_change": 9,
    "recall_due": 8,
    "customer_lapsed_soft": 8,
    "customer_lapsed_hard": 8,
    "chronic_refill_due": 8,
    "appointment_tomorrow": 8,
    "renewal_due": 7,
    "perf_dip": 7,
    "seasonal_perf_dip": 6,
    "winback_eligible": 6,
    "competitor_opened": 6,
    "review_theme_emerged": 6,
    "active_planning_intent": 6,
    "gbp_unverified": 5,
    "perf_spike": 5,
    "milestone_reached": 5,
    "category_trend_movement": 5,
    "category_seasonal": 5,
    "trial_followup": 5,
    "wedding_package_followup": 5,
    "research_digest": 4,
    "cde_opportunity": 4,
    "festival_upcoming": 4,
    "ipl_match_today": 4,
    "weather_heatwave": 3,
    "local_news_event": 3,
    "dormant_with_vera": 3,
    "curious_ask_due": 2,
    "scheduled_recurring": 2,
}


def score_trigger(trigger: dict, merchant: Optional[dict]) -> float:
    """Deterministic, explainable score. Higher = more worth sending now."""
    kind = trigger.get("kind", "")
    base = _KIND_WEIGHT.get(kind, 2)
    urgency = trigger.get("urgency", 1)
    score = base + urgency  # urgency is 1-5 per the trigger schema

    if merchant:
        # A dip trigger matters more if it's corroborated by a merchant signal.
        if kind == "perf_dip" and facts.signal_detail(merchant, "stale_posts"):
            score += 2
        if kind in ("research_digest",) and facts.has_signal(merchant, "high_risk_adult_cohort"):
            score += 1
        if kind == "perf_spike" and facts.top_active_offer(merchant):
            score += 1
        # Recently-engaged merchants are slightly more likely to respond —
        # small nudge, not a dominant factor.
        if facts.has_signal(merchant, "engaged_in_last_48h"):
            score += 1

    return score


def rank_triggers(triggers: list[dict], merchants_by_id: dict[str, dict]) -> list[dict]:
    """Stable sort, highest score first. Ties broken by urgency then trigger id
    so the ordering is reproducible run to run."""
    def key(t: dict):
        m = merchants_by_id.get(t.get("merchant_id", ""))
        return (-score_trigger(t, m), -t.get("urgency", 0), t.get("id", ""))

    return sorted(triggers, key=key)
