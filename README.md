# Vera Challenge Bot

A hybrid decision engine for Magicpin's Vera AI Challenge: **the decision
layer is 100% deterministic and rule-based; the wording layer is an
optional, strictly guardrailed LLM call that falls back to a deterministic
template on any failure.**

## Why hybrid, not template-only or LLM-only

An earlier fully-deterministic version of this bot scored well on Decision
Quality (8.5/10) and Specificity (7.5/10) — the parts that are genuinely a
code problem — but scored weaker on Engagement Compulsion (5.5/10) and
Merchant Fit (6.5/10), because templates can't *reason* about a merchant's
numbers the way the rubric wants ("your CTR 2.1% vs peer median 3.0%",
contrarian calls like "skip the IPL promo, Saturday matches drop covers
12%"). That kind of synthesis needs a language model.

At the same time, an LLM with no constraints is exactly what the challenge
brief warns against: invented numbers, inconsistent CTAs, non-deterministic
output. So the fix isn't "add an LLM" or "remove the LLM" — it's:

- **Decisions never touch the LLM.** Which trigger to act on, which goal,
  which CTA shape, whether to suppress — all of that is still the same
  explicit scoring/ranking/rule logic as before (`engine/compose.py`,
  `engine/suppression.py`). Same input → same decision, always.
- **The LLM only rewrites the wording**, and only from a **verified fact
  sheet** (`engine/facts.verified_fact_sheet`) — a flat allow-list of real
  numbers/names/dates pulled deterministically from the context. It cannot
  see or invent anything outside that sheet.
- **Every LLM response is validated before use** (`engine/nlg.validate`):
  reject if it mentions any number not in the fact sheet, reject if it
  doesn't match the required CTA shape (exactly one question for
  yes/no-style CTAs, no question at all for `cta=none`, etc.), reject if
  it's too long or isn't valid JSON. **Any rejection — or a disabled LLM, a
  missing key, a timeout, a provider outage — falls straight back to the
  deterministic template body, verbatim.** There is no code path where a bad
  LLM response breaks the bot or produces an ungrounded message.
- **A same-decision cache** (`engine.nlg.response_cache`) means the *same*
  merchant+trigger+fact-sheet+CTA combination returns byte-identical wording
  every time within a run, even though the LLM call itself isn't perfectly
  deterministic — this is what keeps "same input → same output" true with an
  LLM in the loop.

Net effect: worst case (LLM off/down) you get exactly the prior
fully-deterministic bot. Best case (LLM configured and healthy) you get
LLM-quality reasoning and phrasing, with a hard ceiling on what it's allowed
to claim.

## Layout

```
bot.py                      FastAPI app — the 5 endpoints, thin glue only
engine/
  store.py                  versioned in-memory context store (/v1/context)
  facts.py                  fact extraction + verified_fact_sheet() (the LLM's allow-list)
  templates.py               deterministic per-trigger-kind message builders (the guaranteed fallback)
  compose.py                  compose(category, merchant, trigger, customer): decision layer + LLM wording call
  suppression.py             suppression_key derivation + send-dedup ledger
  conversation.py            /v1/reply state machine — classification stays rule-based; wording optionally LLM-assisted
  config.py                   LLM config from environment variables only (never hardcode a key)
  llm_client.py               provider clients: openai / anthropic / gemini / deepseek / groq / openrouter / ollama
  nlg.py                       prompt building + guardrail validation + fallback + response cache
dataset/                     expanded seed dataset (50 merchants / 200 customers / 100 triggers) + test_pairs.json
generate_submission.py       runs compose() over test_pairs.json -> submission.jsonl
tests/
  test_compose.py             sanity checks on the deterministic path
  test_nlg_guardrails.py      proves the guardrails reject hallucinated/malformed/wrong-shape LLM output
```

## Configuring the LLM (optional — off by default)

Set these as environment variables wherever you deploy (never in source):

```bash
export VERA_LLM_ENABLED=true
export VERA_LLM_PROVIDER=groq            # openai | anthropic | gemini | deepseek | groq | openrouter | ollama
export VERA_LLM_API_KEY=your_key_here
export VERA_LLM_MODEL=llama-3.3-70b-versatile   # optional — check the provider's current model list first
export VERA_LLM_TIMEOUT_SECONDS=8         # keep this well under the judge's 30s /tick timeout
```

If `VERA_LLM_ENABLED` is unset/false, or the key is missing, the bot runs
exactly as the deterministic template engine — nothing else changes.

**Model note:** provider model lineups change often (Groq in particular
deprecates models frequently). Check the provider's current docs before
deploying rather than trusting the default baked into `engine/llm_client.py`.

## Running the bot

```bash
pip install -r requirements.txt
uvicorn bot:app --host 0.0.0.0 --port 8080
```

Endpoints implemented exactly per challenge-testing-brief.md §2:

```
GET  /v1/healthz
GET  /v1/metadata
POST /v1/context
POST /v1/tick
POST /v1/reply
POST /v1/teardown   (wipes all in-memory state, incl. the LLM response cache — bonus, for repeated local runs)
```

**Before you submit:** fill in `METADATA` at the top of `bot.py` (team name,
contact, etc.).

## Generating submission.jsonl

```bash
python generate_submission.py > submission.jsonl
```

Runs `compose()` directly over the 30 canonical pairs in
`dataset/test_pairs.json` (produced by the challenge's own
`generate_dataset.py`, same seed as everyone gets). If LLM env vars are set
when you run this, the LLM wording path is exercised too — worth diffing
against an LLM-off run to see exactly what the LLM changed and confirm
nothing got rejected unexpectedly.

## What the guardrails actually check

`engine/nlg.validate(body, cta_type, fact_sheet)`:

1. **Non-empty, under 340 characters** (WhatsApp-length, not an essay).
2. **Every number in the response must trace back to the fact sheet.** The
   validator extracts all digit runs from the LLM's text and checks each one
   appears somewhere in the fact sheet's values — this is the core
   anti-hallucination check.
3. **CTA shape must match what the decision layer already chose:**
   `open_ended`/`binary_yes_no` → exactly one `?`; `slot_choice` → must
   reference both "1" and "2"; `none` → no question at all.
4. Response must be valid JSON in the exact `{"body": "..."}` shape the
   system prompt demands (markdown code-fence wrapping is stripped first, in
   case a provider adds it despite instructions).

Any failure returns `(False, reason)`, and `compose()`/`conversation.py` use
that reason directly in the outgoing `rationale` field — so even a rejected
LLM attempt is fully auditable, not silently swallowed.

## Reply handling

`/v1/reply` classification (auto-reply / hostile / decline / wait /
intent-yes / off-topic) is unchanged and still 100% rule-based — replay-test
behavior needs to be guaranteed, and a regex classifier guarantees it in a
way an LLM call can't. What's new: the four "send" branches now route their
wording through the same guardrailed LLM path (`engine.conversation._wordable_send`),
with the exact same fallback-to-deterministic-string behavior if the LLM is
off, fails, or produces something that doesn't validate.

## Known gaps / next steps

- Trigger kinds not seen in the sample dataset fall back to
  `templates.fallback_generic` for the guaranteed-fallback body — still
  worth a dedicated handler if the judge's adaptive-injection phase throws a
  genuinely new kind at you, since the LLM path's *quality* is capped by how
  good the fallback and fact sheet are, even when the LLM is healthy.
- The numeric anti-hallucination check is a substring match, not semantic —
  it would let through "218" appearing in a place that doesn't actually mean
  what the fact sheet meant it to mean. Cheap and effective for this use
  case, but not airtight.
- `ContextStore`, `SuppressionLedger`, and the LLM response cache are
  in-process — fine for the single-process judge run this challenge
  describes; swap for Redis if you ever need multiple workers.
