"""
The LLM wording layer — this is what turns "your CTR is below peer median"
from a static template sentence into something that reasons about the
merchant's specific numbers, while staying inside guardrails strict enough
that a bad/absent LLM response never breaks the bot.

Contract with engine/compose.py:

    generate(category, merchant, trigger, customer, decision) -> (body, meta)

`decision` carries the already-decided, non-negotiable parts: trigger kind,
cta type, the deterministic fallback body, and the verified fact sheet
(engine.facts.verified_fact_sheet). The LLM may ONLY:
  - choose different wording,
  - reference facts that appear in the fact sheet,
  - respect the already-decided cta type (open_ended / binary_yes_no /
    slot_choice / none) and category voice.

The LLM may NOT:
  - invent a number, name, date, or claim not in the fact sheet,
  - change the CTA type or add a second call to action,
  - exceed a length cap (this is WhatsApp-style messaging, not an essay).

Any violation -> validate() rejects it -> compose() uses the deterministic
template body instead. This is the guardrail. There is no code path where a
failed/invalid LLM call means the bot sends nothing or crashes.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from typing import Optional

from .config import LLMConfig
from .llm_client import build_provider

MAX_BODY_CHARS = 340  # roughly two WhatsApp message bubbles' worth

_CATEGORY_VOICE_HINT = {
    "dentists": "clinical, trustworthy, reassuring — never alarmist about health",
    "salons": "warm, visual, transformation-and-confidence focused",
    "restaurants": "hunger-driven, timely, food-forward",
    "gyms": "motivational, consistency-and-progress focused, energetic but not shouty",
    "pharmacies": "utility-first, compliance-aware, plain and reassuring",
}

SYSTEM_PROMPT = """You are Vera, magicpin's assistant that writes ONE outbound WhatsApp-style \
message on behalf of a merchant (or, when a customer fact sheet is present, on the merchant's \
behalf to their customer).

HARD RULES — breaking any of these makes your output unusable:
1. You may reference ONLY facts present in the FACT SHEET given to you. Never invent a number, \
name, date, offer, or claim that isn't there. If a fact sheet field is null/missing, don't \
mention it — don't guess a plausible-sounding substitute either.
2. Exactly ONE call to action, matching the required CTA_TYPE:
   - open_ended: end with a single open question, no forced yes/no.
   - binary_yes_no: end with a question answerable "yes/no" in one word.
   - slot_choice: end by asking the reader to reply with a number (1 or 2) matching a real slot \
in the fact sheet — do not invent slot times not present in the fact sheet.
   - none: no question at all, just an acknowledgement/statement.
3. Match the category voice given to you exactly.
4. Maximum 340 characters. Shorter is better. No emoji spam — at most one, only if it fits the \
category voice (never for dentists/pharmacies).
5. No medical, legal, or financial guarantees beyond what's literally in the fact sheet.
6. Output ONLY raw JSON: {"body": "..."} — no markdown fences, no commentary, nothing else.
"""


def _render_fact_sheet(fact_sheet: dict) -> str:
    return json.dumps({k: v for k, v in fact_sheet.items() if v is not None}, ensure_ascii=False, indent=2)


def build_prompt(category: dict, trigger_kind: str, cta_type: str, fact_sheet: dict, extra_instruction: str = "") -> str:
    slug = category.get("slug", "")
    voice_hint = _CATEGORY_VOICE_HINT.get(slug, "professional, direct, useful")
    lines = [
        f"TRIGGER_KIND: {trigger_kind}",
        f"CTA_TYPE: {cta_type}",
        f"CATEGORY_VOICE: {voice_hint}",
        "",
        "FACT SHEET (the ONLY facts you may reference):",
        _render_fact_sheet(fact_sheet),
    ]
    if extra_instruction:
        lines += ["", extra_instruction]
    lines += ["", 'Write the message now. Output ONLY: {"body": "..."}']
    return "\n".join(lines)


def _extract_numbers(text: str) -> set[str]:
    """All digit runs in a string, stripped of thousands separators/punct
    noise, e.g. '218', '2.1', '299'. Used for the anti-hallucination check."""
    return set(re.findall(r"\d[\d,]*\.?\d*", text))


def _fact_sheet_number_pool(fact_sheet: dict) -> set[str]:
    pool: set[str] = set()
    for v in fact_sheet.values():
        if isinstance(v, (int, float)):
            pool.add(str(v))
            pool.add(str(round(v)))
        elif isinstance(v, str):
            pool |= _extract_numbers(v)
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, (int, float, str)):
                    pool |= _extract_numbers(str(item))
    return pool


def validate(body: str, cta_type: str, fact_sheet: dict) -> tuple[bool, str]:
    """Returns (ok, reason). reason is only meaningful when ok is False —
    it goes straight into the rationale so a fallback is always explainable."""
    if not body or not body.strip():
        return False, "empty body"
    if len(body) > MAX_BODY_CHARS:
        return False, f"body exceeds {MAX_BODY_CHARS} chars ({len(body)})"

    # anti-hallucination: every number mentioned must trace back to the fact sheet
    body_numbers = _extract_numbers(body)
    allowed_numbers = _fact_sheet_number_pool(fact_sheet)
    stray = {n for n in body_numbers if n.replace(",", "") not in allowed_numbers and n not in allowed_numbers}
    if stray:
        return False, f"numbers not in fact sheet: {sorted(stray)}"

    question_count = body.count("?")
    if cta_type in ("open_ended", "binary_yes_no"):
        if question_count != 1:
            return False, f"expected exactly 1 question for cta={cta_type}, found {question_count}"
    elif cta_type == "slot_choice":
        if "1" not in body or "2" not in body:
            return False, "slot_choice cta must reference both slot options"
    elif cta_type == "none":
        if question_count > 0:
            return False, "cta=none must not ask a question"

    return True, "ok"


def _parse_llm_json(raw: str) -> Optional[str]:
    raw = raw.strip()
    # strip accidental markdown fences
    raw = re.sub(r"^```(json)?", "", raw).strip()
    raw = re.sub(r"```$", "", raw).strip()
    try:
        data = json.loads(raw)
        return data.get("body")
    except (json.JSONDecodeError, AttributeError):
        return None


class _ResponseCache:
    """Keeps repeated identical decisions (same merchant/trigger/category/
    cta/fact-sheet) returning identical wording within a process lifetime —
    this is what keeps 'same input -> same output' true even with an LLM in
    the loop, without needing the LLM call itself to be perfectly
    deterministic."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, str] = {}

    def key_for(self, trigger_kind: str, cta_type: str, fact_sheet: dict) -> str:
        raw = json.dumps({"kind": trigger_kind, "cta": cta_type, "facts": fact_sheet}, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            return self._store.get(key)

    def put(self, key: str, body: str) -> None:
        with self._lock:
            self._store[key] = body

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


response_cache = _ResponseCache()


def generate(
    llm_config: LLMConfig,
    category: dict,
    trigger_kind: str,
    cta_type: str,
    fact_sheet: dict,
    fallback_body: str,
) -> tuple[str, dict]:
    """Returns (body, meta). meta always has 'source' in {'llm', 'llm_cache',
    'template_fallback'} and, on fallback, a 'reason'."""
    if not llm_config.usable:
        return fallback_body, {"source": "template_fallback", "reason": "llm disabled or unconfigured"}

    cache_key = response_cache.key_for(trigger_kind, cta_type, fact_sheet)
    cached = response_cache.get(cache_key)
    if cached is not None:
        return cached, {"source": "llm_cache"}

    try:
        provider = build_provider(llm_config)
        prompt = build_prompt(category, trigger_kind, cta_type, fact_sheet)
        raw = provider.complete(prompt, SYSTEM_PROMPT, timeout=llm_config.timeout_seconds, temperature=0.0)
        body = _parse_llm_json(raw)
        if body is None:
            return fallback_body, {"source": "template_fallback", "reason": "llm response was not valid JSON"}

        ok, reason = validate(body, cta_type, fact_sheet)
        if not ok:
            return fallback_body, {"source": "template_fallback", "reason": f"llm output failed guardrail: {reason}"}

        response_cache.put(cache_key, body)
        return body, {"source": "llm", "provider": provider.name()}

    except Exception as exc:  # noqa: BLE001 — any provider/network failure must degrade, never raise
        return fallback_body, {"source": "template_fallback", "reason": f"llm call failed: {type(exc).__name__}: {exc}"}
