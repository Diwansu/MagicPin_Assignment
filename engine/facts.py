"""
Fact extraction — small, boring, pure functions that pull specific verifiable
facts out of the raw context dicts.

Rule: nothing in here invents data. If a fact isn't present, the function
returns None and the caller must degrade gracefully (never fabricate a
number, a citation, or a competitor name — brief §5 constraint 8).
"""
from __future__ import annotations

from typing import Any, Optional


def first_name(merchant: dict) -> str:
    identity = merchant.get("identity", {})
    return identity.get("owner_first_name") or identity.get("name", "there")


def merchant_name(merchant: dict) -> str:
    return merchant.get("identity", {}).get("name", "your business")


def locality(merchant: dict) -> Optional[str]:
    return merchant.get("identity", {}).get("locality")


def language_pref(entity: dict) -> str:
    """entity is a merchant or customer identity block owner."""
    if "identity" in entity and "language_pref" in entity.get("identity", {}):
        return entity["identity"]["language_pref"]
    languages = entity.get("identity", {}).get("languages")
    if languages and "hi" in languages:
        return "hi-en mix"
    return "en"


def uses_hindi_mix(entity: dict) -> bool:
    pref = language_pref(entity)
    return "hi" in pref.lower()


def active_offers(merchant: dict) -> list[dict]:
    return [o for o in merchant.get("offers", []) if o.get("status") == "active"]


def top_active_offer(merchant: dict) -> Optional[dict]:
    offers = active_offers(merchant)
    return offers[0] if offers else None


def find_digest_item(category: dict, item_id: Optional[str]) -> Optional[dict]:
    if not item_id:
        return None
    for item in category.get("digest", []):
        if item.get("id") == item_id:
            return item
    return None


def signals(merchant: dict) -> list[str]:
    return merchant.get("signals", [])


def has_signal(merchant: dict, needle: str) -> bool:
    return any(needle in s for s in signals(merchant))


def signal_detail(merchant: dict, prefix: str) -> Optional[str]:
    """e.g. signal_detail(m, 'stale_posts') -> '22d' from 'stale_posts:22d'."""
    for s in signals(merchant):
        if s.startswith(prefix):
            parts = s.split(":", 1)
            return parts[1] if len(parts) > 1 else ""
    return None


def perf(merchant: dict) -> dict:
    return merchant.get("performance", {})


def perf_delta_pct(merchant: dict, metric: str) -> Optional[float]:
    return merchant.get("performance", {}).get("delta_7d", {}).get(f"{metric}_pct")


def peer_ctr(category: dict) -> Optional[float]:
    return category.get("peer_stats", {}).get("avg_ctr")


def below_peer_ctr(merchant: dict, category: dict) -> bool:
    m_ctr = perf(merchant).get("ctr")
    p_ctr = peer_ctr(category)
    if m_ctr is None or p_ctr is None:
        return False
    return m_ctr < p_ctr


def customer_first_name(customer: dict) -> str:
    return customer.get("identity", {}).get("name", "there")


def customer_lang(customer: dict) -> str:
    return customer.get("identity", {}).get("language_pref", "en")


def available_slots(trigger: dict) -> list[dict]:
    return trigger.get("payload", {}).get("available_slots", [])


def high_risk_cohort_count(merchant: dict) -> Optional[int]:
    return merchant.get("customer_aggregate", {}).get("high_risk_adult_count")


def review_theme(trigger: dict) -> tuple[Optional[str], Optional[int]]:
    payload = trigger.get("payload", {})
    return payload.get("theme"), payload.get("mention_count")


def peer_comparison_note(merchant: dict, category: dict) -> Optional[str]:
    """e.g. 'CTR 2.1% vs peer median 3.0%' — only produced when both real
    numbers are present; never fabricated."""
    m_ctr = perf(merchant).get("ctr")
    p_ctr = peer_ctr(category)
    if m_ctr is None or p_ctr is None:
        return None
    return f"CTR {round(m_ctr * 100, 1)}% vs peer median {round(p_ctr * 100, 1)}%"


def verified_fact_sheet(category: dict, merchant: dict, trigger: dict, customer: Optional[dict] = None) -> dict:
    """
    The single allow-list of facts an LLM wording pass may reference.
    Anything not present here is not available to it — this dict IS the
    guardrail's ground truth for the numeric/entity check in engine.nlg.

    Deliberately flat and small: every value is something that already went
    through a deterministic, verifiable extraction (no computed guesses).
    """
    sheet: dict = {
        "merchant_name": merchant_name(merchant),
        "owner_first_name": first_name(merchant),
        "locality": locality(merchant),
        "category": category.get("display_name") or category.get("slug"),
    }
    offer = top_active_offer(merchant)
    if offer:
        sheet["active_offer_title"] = offer.get("title")
        sheet["active_offer_id"] = offer.get("id")
    peer_note = peer_comparison_note(merchant, category)
    if peer_note:
        sheet["peer_comparison"] = peer_note
    if signals(merchant):
        sheet["merchant_signals"] = signals(merchant)

    payload = trigger.get("payload", {}) or {}
    # Only pass through payload fields that are plain scalars/short lists —
    # this is intentionally permissive on trigger-provided facts (the judge
    # already vouches for those being real) but never invents beyond them.
    for k, v in payload.items():
        if k == "placeholder":
            continue
        if isinstance(v, (str, int, float, bool)) or v is None:
            sheet[f"trigger.{k}"] = v
        elif isinstance(v, list) and all(isinstance(x, (str, int, float)) for x in v):
            sheet[f"trigger.{k}"] = v

    if customer:
        sheet["customer_first_name"] = customer_first_name(customer)
        sheet["customer_language_pref"] = customer_lang(customer)

    return sheet
