"""
Everything /v1/reply needs: per-conversation memory + a deterministic
rule-based classifier for the merchant's/customer's reply.

Classification is kept rule-based on purpose (brief §12 replay tests
specifically probe auto-reply detection, intent transitions, and
hostile/off-topic handling — a keyword/regex classifier guarantees the same
behavior every run). What's optionally LLM-assisted is only the *wording* of
the reply the classifier decides to send, through the same guardrailed path
as engine/nlg.py uses for /v1/tick — see next_action()'s use of
_wordable_send(). If the LLM is off, unconfigured, or its output fails
validation, the original deterministic string is used verbatim.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Optional

from . import nlg
from .config import LLMConfig

MAX_REPLAY_TURNS = 5

# Canned WhatsApp-Business auto-reply phrases seen in production (brief §9
# Pattern B + §12.1). Matching any of these on a merchant/customer reply is
# a strong auto-reply signal even the first time we see it.
_AUTO_REPLY_MARKERS = [
    r"automated (assistant|reply|response)",
    r"team tak pahuncha",
    r"will get back to you",
    r"thank you for (contacting|reaching out|your message)",
    r"we (have received|will respond)",
    r"currently (unavailable|away|closed)",
    r"business hours",
]

_INTENT_YES_MARKERS = [
    r"\byes\b", r"\bok(ay)?\b", r"\bsure\b", r"\bgo ahead\b", r"\blet'?s do it\b",
    r"\bhaan\b", r"\bchalo\b", r"\bkar do\b", r"\bkijiye\b", r"\bplease do\b",
    r"^\s*1\s*$", r"^\s*2\s*$",
]

_DECLINE_MARKERS = [
    r"\bnot interested\b", r"\bno thanks\b", r"\bstop\b", r"\bnahi chahiye\b",
    r"\bunsubscribe\b", r"\bplease don'?t\b", r"\bleave me alone\b",
]

_HOSTILE_MARKERS = [
    r"\bidiot\b", r"\bstupid\b", r"\bshut up\b", r"\bnonsense\b", r"\bfraud\b",
    r"\bscam\b", r"f+u+c*k", r"\bbakwas\b", r"\bbewakoof\b",
]

_WAIT_MARKERS = [
    r"\bnot now\b", r"\blater\b", r"\bbusy right now\b", r"\bcall (you|me) back\b",
    r"\bgive me (a )?(minute|min|sec|second)\b",
]


def _matches_any(patterns: list[str], text: str) -> bool:
    low = text.lower()
    return any(re.search(p, low) for p in patterns)


@dataclass
class ConversationState:
    conversation_id: str
    merchant_id: Optional[str] = None
    customer_id: Optional[str] = None
    goal: Optional[str] = None  # e.g. trigger kind that started this thread
    sent_bodies: list[str] = field(default_factory=list)
    incoming_messages: list[str] = field(default_factory=list)
    turns: int = 0
    auto_reply_strikes: int = 0
    off_topic_strikes: int = 0
    ended: bool = False


class ConversationStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._states: dict[str, ConversationState] = {}

    def get_or_create(self, conversation_id: str, merchant_id=None, customer_id=None, goal=None) -> ConversationState:
        with self._lock:
            state = self._states.get(conversation_id)
            if state is None:
                state = ConversationState(
                    conversation_id=conversation_id,
                    merchant_id=merchant_id,
                    customer_id=customer_id,
                    goal=goal,
                )
                self._states[conversation_id] = state
            return state

    def record_sent(self, conversation_id: str, body: str) -> None:
        with self._lock:
            state = self._states.get(conversation_id)
            if state:
                state.sent_bodies.append(body)

    def clear(self) -> None:
        with self._lock:
            self._states.clear()


conversation_store = ConversationStore()


def classify_reply(state: ConversationState, message: str, is_repeat: bool = False) -> str:
    """Returns one of: auto_reply, decline, hostile, wait, intent_yes, off_topic, normal."""
    # Verbatim repeat of a prior incoming message is the strongest auto-reply
    # signal (brief §12.1 hint: "same message verbatim 3+ times = auto-reply",
    # we act a turn earlier — on the 2nd occurrence — to save turns).
    if is_repeat:
        return "auto_reply"
    if _matches_any(_AUTO_REPLY_MARKERS, message):
        return "auto_reply"
    if _matches_any(_HOSTILE_MARKERS, message):
        return "hostile"
    if _matches_any(_DECLINE_MARKERS, message):
        return "decline"
    if _matches_any(_WAIT_MARKERS, message):
        return "wait"
    if _matches_any(_INTENT_YES_MARKERS, message):
        return "intent_yes"
    return "off_topic_or_normal"


def _wordable_send(
    action: str,
    cta_type: str,
    fallback_body: str,
    rationale: str,
    llm_config: Optional[LLMConfig],
    category: Optional[dict],
    fact_sheet: dict,
) -> dict:
    """Builds the {'action': 'send', ...} response, upgrading wording via the
    LLM layer when configured/usable, always falling back to fallback_body."""
    body = fallback_body
    if llm_config is not None and llm_config.usable and category is not None:
        body, meta = nlg.generate(
            llm_config=llm_config,
            category=category,
            trigger_kind=f"reply:{action}",
            cta_type=cta_type,
            fact_sheet=fact_sheet,
            fallback_body=fallback_body,
        )
        source = meta.get("source")
        if source in ("llm", "llm_cache"):
            rationale = rationale + f" [wording: {source}]"
        else:
            rationale = rationale + f" [wording: template_fallback — {meta.get('reason', '')}]"
    return {"action": "send", "body": body, "cta": cta_type, "rationale": rationale}


def next_action(
    state: ConversationState,
    message: str,
    llm_config: Optional[LLMConfig] = None,
    category: Optional[dict] = None,
    merchant_name: Optional[str] = None,
) -> dict:
    """Decides send / wait / end for /v1/reply, and produces the body+rationale
    when the action is 'send'. `llm_config`/`category`/`merchant_name` are
    optional — pass them to get LLM-assisted wording on the fixed set of
    reply templates below; omit them (or leave LLM disabled) and the
    deterministic strings are used exactly as written."""
    is_repeat = message in state.incoming_messages  # check before appending, or it always matches itself
    state.incoming_messages.append(message)
    state.turns += 1

    base_facts = {"goal": state.goal, "merchant_name": merchant_name, "last_incoming_message": message}

    if state.turns >= MAX_REPLAY_TURNS:
        return {"action": "end", "rationale": "Reached max conversation depth for this thread; ending cleanly."}

    classification = classify_reply(state, message, is_repeat)

    if classification == "auto_reply":
        state.auto_reply_strikes += 1
        if state.auto_reply_strikes >= 2:
            return {
                "action": "end",
                "rationale": "Second auto-reply detected in this thread — this is WhatsApp Business canned text, not the owner. Exiting to avoid wasting turns.",
            }
        fallback = "Samajh gayi — before this goes to the team, want to take 2 minutes yourself? Quick to check."
        return _wordable_send(
            "auto_reply_nudge", "binary_yes_no", fallback,
            "First auto-reply detected — one lightweight nudge to reach the actual owner before disengaging.",
            llm_config, category, base_facts,
        )

    if classification == "hostile":
        fallback = "Understood, no worries — I'll step back. If anything changes and you'd like help, just say the word."
        return _wordable_send(
            "hostile_deescalate", "none", fallback,
            "Hostile reply detected — de-escalating with a short, calm message, no further push.",
            llm_config, category, base_facts,
        )

    if classification == "decline":
        return {
            "action": "end",
            "rationale": "Explicit decline/stop signal detected — ending the conversation gracefully per opt-out expectations.",
        }

    if classification == "wait":
        return {
            "action": "wait",
            "wait_seconds": 1800,
            "rationale": "Merchant asked for time — backing off 30 minutes before trying again.",
        }

    if classification == "intent_yes":
        fallback = _action_mode_body(state)
        return _wordable_send(
            "intent_action_mode", "open_ended", fallback,
            "Explicit intent/agreement detected — switching straight to action mode instead of re-qualifying (brief §9 Pattern D anti-pattern avoided).",
            llm_config, category, base_facts,
        )

    # off-topic or genuinely novel question — stay on-mission, answer briefly once
    state.off_topic_strikes += 1
    if state.off_topic_strikes >= 2:
        return {
            "action": "end",
            "rationale": "Second off-topic turn — politely wrapping up rather than derailing further.",
        }
    fallback = (
        "That's outside what I can help with directly, but happy to point you elsewhere. "
        "Coming back to this — want me to go ahead with what I proposed?"
    )
    return _wordable_send(
        "off_topic_redirect", "binary_yes_no", fallback,
        "Off-topic/curveball reply — acknowledged briefly, redirected once back to the original ask, staying on-mission per replay-test expectations.",
        llm_config, category, base_facts,
    )


def _action_mode_body(state: ConversationState) -> str:
    goal = state.goal or "this"
    return f"Great — starting on {goal.replace('_', ' ')} now. I'll confirm here once it's done."
