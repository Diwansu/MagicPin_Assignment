"""
One function per trigger `kind`. Each returns (body, cta, rationale_bits).

Design rule: every function only uses facts pulled via engine.facts — no
free-text invention. If the fact isn't there, fall back to a strictly-weaker
but still-true phrasing rather than making something up (brief §5.8).

cta values: "open_ended" | "binary_yes_no" | "slot_choice" | "none"
"""
from __future__ import annotations

from typing import Optional

from . import facts


def _greeting(merchant: dict) -> str:
    name = facts.first_name(merchant)
    return f"Dr. {name}" if merchant.get("category_slug") == "dentists" else name


# ---------------------------------------------------------------------------
# Merchant-facing, external triggers
# ---------------------------------------------------------------------------

def research_digest(category: dict, merchant: dict, trigger: dict, customer=None):
    item_id = trigger.get("payload", {}).get("top_item_id")
    item = facts.find_digest_item(category, item_id)
    who = _greeting(merchant)

    if not item:
        body = (
            f"{who}, there's a new item in this week's {category.get('display_name', 'category')} "
            f"digest that looked relevant to your patient mix. Want me to send the summary?"
        )
        return body, "open_ended", ["digest item id not resolvable in category context — degraded to safe generic phrasing"]

    segment = item.get("patient_segment", "").replace("_", " ")
    cohort_note = ""
    if segment and facts.has_signal(merchant, "high_risk_adult_cohort"):
        n = facts.high_risk_cohort_count(merchant)
        cohort_note = f" One item relevant to your {segment} cohort" + (f" ({n} patients)" if n else "") + ":"
    else:
        cohort_note = ":"

    source = item.get("source") or "this week's digest"
    trial_n = item.get("trial_n")
    trial_clause = f"{trial_n:,}-patient trial" if trial_n else "trial"
    body = (
        f"{who}, {source} landed.{cohort_note} "
        f"{item.get('title')} — {trial_clause}. Worth a look. Want me to pull the abstract "
        f"and draft a patient-ed WhatsApp you can share? — {source}"
    )
    return body, "open_ended", [
        f"external research_digest anchored on {item.get('id')}",
        "cohort match to merchant signal high_risk_adult_cohort" if cohort_note != ":" else "no cohort-specific merchant signal available",
    ]


def regulation_change(category: dict, merchant: dict, trigger: dict, customer=None):
    item_id = trigger.get("payload", {}).get("top_item_id")
    item = facts.find_digest_item(category, item_id)
    deadline = trigger.get("payload", {}).get("deadline_iso")
    who = _greeting(merchant)
    if not item:
        body = f"{who}, a compliance update dropped this week that may affect your practice. Want the details?"
        return body, "open_ended", ["regulation item id not resolvable — degraded to safe generic phrasing"]
    deadline_clause = f" Deadline: {deadline}." if deadline else ""
    body = (
        f"{who}, heads up — {item.get('title')} ({item.get('source')}).{deadline_clause} "
        f"Want me to check what it changes for your setup and draft a checklist?"
    )
    return body, "open_ended", [f"regulation_change anchored on {item.get('id')}", "compliance triggers get open_ended CTA, not a hard sell"]


def festival_upcoming(category: dict, merchant: dict, trigger: dict, customer=None):
    payload = trigger.get("payload", {})
    festival = payload.get("festival") or payload.get("festival_name", "the festival")
    days_to = payload.get("days_until", payload.get("days_to_event"))
    who = _greeting(merchant)
    offer = facts.top_active_offer(merchant)
    when = f"in {days_to} days" if days_to else "coming up"
    if offer:
        body = (
            f"{who}, {festival} is {when}. Your {offer.get('title')} offer is live — "
            f"want me to push a {festival}-themed post so it's visible before the rush?"
        )
        rationale = [f"festival_upcoming ({festival}, {when}) paired with active offer {offer.get('id')}"]
    else:
        body = (
            f"{who}, {festival} is {when} and search volume typically spikes for {category.get('display_name', 'your category').lower()} "
            f"around it. Want me to draft a seasonal post even without a live offer?"
        )
        rationale = [f"festival_upcoming ({festival}, {when}), no active offer to anchor on — offering a post instead of a promo"]
    return body, "binary_yes_no", rationale


def weather_heatwave(category: dict, merchant: dict, trigger: dict, customer=None):
    temp = trigger.get("payload", {}).get("temp_c")
    city = merchant.get("identity", {}).get("city", "your city")
    who = _greeting(merchant)
    temp_clause = f"{temp}°C" if temp else "a heatwave"
    body = (
        f"{who}, {temp_clause} in {city} today — footfall patterns usually shift for a few hours. "
        f"Want me to check if your posted hours still match what people expect right now?"
    )
    return body, "binary_yes_no", ["weather_heatwave, framed as an operational check, not a sales pitch"]


def local_news_event(category: dict, merchant: dict, trigger: dict, customer=None):
    headline = trigger.get("payload", {}).get("headline")
    who = _greeting(merchant)
    if not headline:
        body = f"{who}, something local came up that might affect footfall today. Want details?"
        return body, "open_ended", ["local_news_event, no headline in payload — degraded phrasing"]
    body = f"{who}, {headline}. Might affect footfall in your area today — want me to flag it on your listing?"
    return body, "binary_yes_no", [f"local_news_event anchored on payload headline"]


def competitor_opened(category: dict, merchant: dict, trigger: dict, customer=None):
    payload = trigger.get("payload", {})
    distance = payload.get("distance_km")
    name = payload.get("competitor_name")
    their_offer = payload.get("their_offer")
    who = _greeting(merchant)
    dist_clause = f"{distance}km away" if distance else "nearby"
    who_clause = name if name else f"a new {category.get('display_name', 'competitor').lower()} listing"
    offer_clause = f", running {their_offer}" if their_offer else ""
    body = (
        f"{who}, {who_clause} just went live {dist_clause} on Google{offer_clause}. "
        f"Want me to check how your profile compares on photos, reviews, and response time?"
    )
    dist_note = f"{distance}km" if distance is not None else "unknown distance"
    rationale = [f"competitor_opened: {name or 'unnamed'} at {dist_note}" + (f", their offer '{their_offer}'" if their_offer else "")]
    return body, "binary_yes_no", rationale


def category_trend_movement(category: dict, merchant: dict, trigger: dict, customer=None):
    query = trigger.get("payload", {}).get("query")
    delta = trigger.get("payload", {}).get("delta_yoy")
    who = _greeting(merchant)
    matching_offer = None
    if query:
        q_tokens = set(query.lower().split())
        for o in facts.active_offers(merchant):
            if q_tokens & set(o.get("title", "").lower().split()):
                matching_offer = o
                break
    if not query or delta is None:
        body = f"{who}, search interest is shifting in your category this month. Want me to show you where?"
        return body, "open_ended", ["category_trend_movement, incomplete payload — degraded phrasing"]
    pct = round(delta * 100)
    if matching_offer:
        body = (
            f"{who}, searches for \"{query}\" are up {pct}% YoY near you, and you already run "
            f"{matching_offer.get('title')}. Want me to promote it against this trend?"
        )
        rationale = [f"category_trend_movement matched to active offer {matching_offer.get('id')}"]
    else:
        body = f"{who}, searches for \"{query}\" are up {pct}% YoY near you. Want me to draft an offer around it?"
        rationale = ["category_trend_movement, no matching active offer — proposing to draft one"]
    return body, "binary_yes_no", rationale


# ---------------------------------------------------------------------------
# Merchant-facing, internal triggers
# ---------------------------------------------------------------------------

def perf_spike(category: dict, merchant: dict, trigger: dict, customer=None):
    payload = trigger.get("payload", {})
    who = _greeting(merchant)
    offer = facts.top_active_offer(merchant)
    metric = payload.get("metric")
    delta = payload.get("delta_pct")
    window = payload.get("window", "7d")
    driver = (payload.get("likely_driver") or "").replace("_", " ")
    # fall back to merchant delta_7d if this trigger's own payload is a placeholder
    if delta is None:
        delta = facts.perf_delta_pct(merchant, "views")
        metric = metric or "views"
    if delta is None:
        body = f"{who}, your listing had a strong week. Want me to check what drove it?"
        return body, "open_ended", ["perf_spike, no delta available in trigger payload or merchant context — generic acknowledgement"]
    pct = round(delta * 100)
    driver_clause = f" — looks driven by {driver}" if driver else ""
    if offer:
        body = (
            f"{who}, {metric} are up {pct}% ({window}){driver_clause} — good time to have {offer.get('title')} front and center. "
            f"Want me to pin it to your profile?"
        )
        rationale = [f"perf_spike (+{pct}% {metric}, {window}) paired with active offer {offer.get('id')}"]
    else:
        body = f"{who}, {metric} are up {pct}% ({window}){driver_clause}. Want me to draft a quick offer to convert the extra traffic?"
        rationale = [f"perf_spike (+{pct}% {metric}, {window}), no active offer to lean on"]
    return body, "binary_yes_no", rationale


def perf_dip(category: dict, merchant: dict, trigger: dict, customer=None):
    payload = trigger.get("payload", {})
    who = _greeting(merchant)
    stale_days = facts.signal_detail(merchant, "stale_posts")
    metric = payload.get("metric")
    delta = payload.get("delta_pct")
    window = payload.get("window", "7d")
    baseline = payload.get("vs_baseline")
    if delta is None:
        delta = facts.perf_delta_pct(merchant, "calls")
        metric = metric or "calls"
    if delta is None:
        body = f"{who}, things dipped a bit this week. Want me to look at what might be causing it?"
        return body, "open_ended", ["perf_dip, no delta available in trigger payload or merchant context — generic"]
    pct = round(abs(delta) * 100)
    baseline_clause = f" (baseline {baseline})" if baseline else ""
    if stale_days:
        body = (
            f"{who}, {metric} are down {pct}% ({window}){baseline_clause}, and your last Google post was {stale_days} ago — "
            f"those two often move together. Want me to draft 2-3 posts to refresh it?"
        )
        rationale = [f"perf_dip (-{pct}% {metric}, {window}) correlated with stale_posts:{stale_days}"]
    else:
        body = f"{who}, {metric} are down {pct}% ({window}){baseline_clause}. Want me to pull up what changed?"
        rationale = [f"perf_dip (-{pct}% {metric}, {window}), no stale_posts signal to correlate"]
    return body, "binary_yes_no", rationale


def milestone_reached(category: dict, merchant: dict, trigger: dict, customer=None):
    payload = trigger.get("payload", {})
    who = _greeting(merchant)
    metric = payload.get("metric")
    value_now = payload.get("value_now")
    milestone_value = payload.get("milestone_value")
    is_imminent = payload.get("is_imminent")
    legacy_milestone = payload.get("milestone")

    if metric and value_now is not None and milestone_value is not None:
        metric_label = metric.replace("_", " ")
        if is_imminent and value_now < milestone_value:
            gap = milestone_value - value_now
            body = f"{who}, you're {gap} {metric_label} away from {milestone_value} — want me to draft a post for when you hit it?"
            rationale = [f"milestone_reached (imminent): {value_now}/{milestone_value} {metric}"]
        else:
            body = f"{who}, you just crossed {milestone_value} {metric_label} (now at {value_now}) 🎉 Want me to draft a post announcing it?"
            rationale = [f"milestone_reached: {value_now} {metric}, threshold {milestone_value}"]
        return body, "binary_yes_no", rationale

    if legacy_milestone:
        body = f"{who}, you just crossed {legacy_milestone} 🎉 Want me to draft a post announcing it?"
        return body, "binary_yes_no", [f"milestone_reached: {legacy_milestone}"]

    body = f"{who}, you hit a nice milestone this week. Want me to turn it into a post?"
    return body, "open_ended", ["milestone_reached, no metric/value in payload — degraded"]


def dormant_with_vera(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    payload = trigger.get("payload", {})
    dormant_days = payload.get("days_since_last_merchant_message") or payload.get("days_dormant")
    last_topic = (payload.get("last_topic") or "").replace("_", " ")
    days_clause = f"It's been {dormant_days} days" if dormant_days else "It's been a bit"
    topic_clause = f" — last time we were talking about {last_topic}" if last_topic else ""
    body = f"{who}, {days_clause} since we last spoke{topic_clause}. What's been your most-asked question from customers this week?"
    days_bit = f"{dormant_days} days dormant" if dormant_days else "dormancy duration unknown"
    rationale = [f"dormant_with_vera: {days_bit}" + (f", last_topic={last_topic}" if last_topic else "") + " — compulsion lever #7 (asking the merchant)"]
    return body, "open_ended", rationale


def review_theme_emerged(category: dict, merchant: dict, trigger: dict, customer=None):
    payload = trigger.get("payload", {})
    theme = payload.get("theme")
    who = _greeting(merchant)
    if not theme:
        body = f"{who}, a pattern showed up across your recent reviews. Want me to summarize it?"
        return body, "open_ended", ["review_theme_emerged, no theme in payload — degraded"]
    occurrences = payload.get("occurrences_30d")
    trend = payload.get("trend")
    quote = payload.get("common_quote")
    count_clause = f"{occurrences} reviews in the last 30 days mention" if occurrences else "Recent reviews mention"
    trend_clause = f", and it's {trend}" if trend else ""
    quote_clause = f" One reads: \"{quote}\"." if quote else ""
    body = (
        f"{who}, {count_clause} \"{theme.replace('_', ' ')}\"{trend_clause}.{quote_clause} "
        f"Want me to draft a reply that addresses it directly?"
    )
    rationale = [f"review_theme_emerged: '{theme}' ({occurrences} mentions, trend={trend})"]
    return body, "binary_yes_no", rationale


def scheduled_recurring(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    body = f"{who}, quick one for this week — what's the one treatment/service you wish more people knew you offer?"
    return body, "open_ended", ["scheduled_recurring cadence — curiosity/ask-the-merchant lever, avoids repeating a functional nudge"]


def curious_ask_due(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    ask_template = trigger.get("payload", {}).get("ask_template", "")
    prompts = {
        "what_service_in_demand_this_week": "what's been your most-requested service this week?",
    }
    question = prompts.get(ask_template, "what's one thing customers keep asking you about lately?")
    body = f"{who}, quick one — {question}"
    return body, "open_ended", ["curious_ask_due — compulsion lever #7 (asking the merchant), zero pitch"]


def active_planning_intent(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    payload = trigger.get("payload", {})
    topic = payload.get("intent_topic", "").replace("_", " ")
    last_message = payload.get("merchant_last_message", "")
    if not topic:
        body = f"{who}, picking up where we left off — want me to draft the next step?"
        return body, "open_ended", ["active_planning_intent, no intent_topic in payload — degraded"]
    # Merchant already said yes/asked a direct question — brief §9 Pattern D:
    # never re-qualify here, move straight into a concrete proposal.
    body = (
        f"{who}, on {topic} — here's a simple starting point: a short intro offer, "
        f"a Google post announcing it, and 2 lines your team can use when customers ask. "
        f"Want me to draft all three now?"
    )
    rationale = [f"active_planning_intent: merchant already said \"{last_message}\" — skipping qualification, proposing concrete deliverables directly (avoids Pattern D anti-pattern)"]
    return body, "binary_yes_no", rationale


def category_seasonal(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    payload = trigger.get("payload", {})
    trends = payload.get("trends", [])
    season = payload.get("season", "")
    if not trends:
        body = f"{who}, a seasonal shift is worth checking on your shelf/stock mix. Want details?"
        return body, "open_ended", ["category_seasonal, no trends in payload — degraded"]
    top = trends[0]
    # trend strings look like "ORS_demand_+40" — split into readable pieces
    parts = top.rsplit("_", 1)
    label = parts[0].replace("_", " ") if len(parts) == 2 else top
    body = (
        f"{who}, {season.replace('_', ' ')} demand shift: {label} {parts[1] if len(parts)==2 else ''}%. "
        f"Want me to flag which shelf items to stock up on this week?"
    )
    return body, "binary_yes_no", [f"category_seasonal anchored on real trend '{top}'"]


def cde_opportunity(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    payload = trigger.get("payload", {})
    item = facts.find_digest_item(category, payload.get("digest_item_id"))
    credits = payload.get("credits")
    fee = payload.get("fee", "").replace("_", " ")
    if not item:
        body = f"{who}, a relevant CDE opportunity came up this week. Want the details?"
        return body, "open_ended", ["cde_opportunity, digest item not resolvable — degraded"]
    credit_clause = f" ({credits} CDE credits, {fee})" if credits else ""
    body = f"{who}, {item.get('title')}{credit_clause} — {item.get('source')}. Want me to send the registration link?"
    return body, "open_ended", [f"cde_opportunity anchored on {item.get('id')}"]


def chronic_refill_due(category: dict, merchant: dict, trigger: dict, customer):
    mname = facts.merchant_name(merchant)
    payload = trigger.get("payload", {})
    molecules = payload.get("molecule_list", [])
    stock_out = payload.get("stock_runs_out_iso", "")
    cust_name = facts.customer_first_name(customer) if customer else "there"
    hi_mix = facts.uses_hindi_mix(customer) if customer else False
    mol_clause = ", ".join(molecules) if molecules else "regular medicines"
    date_clause = f" by {stock_out[:10]}" if stock_out else " soon"
    if hi_mix:
        body = f"Hi {cust_name}, {mname} se reminder — your {mol_clause} ka stock khatam hone wala hai{date_clause}. Refill book karu?"
    else:
        body = f"Hi {cust_name}, reminder from {mname} — your {mol_clause} runs out{date_clause}. Want me to place the refill?"
    return body, "binary_yes_no", [f"chronic_refill_due for {mol_clause}" + (f", stock out {stock_out}" if stock_out else "")]


def gbp_unverified(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    payload = trigger.get("payload", {})
    path = payload.get("verification_path", "").replace("_", " ")
    uplift = payload.get("estimated_uplift_pct")
    uplift_clause = f" — verified listings typically see ~{round(uplift*100)}% more views" if uplift else ""
    body = f"{who}, your Google profile isn't verified yet{uplift_clause}. Verification is quick via {path}. Want me to start it?"
    return body, "binary_yes_no", ["gbp_unverified, using real estimated_uplift_pct from payload" if uplift else "gbp_unverified, no uplift estimate in payload"]


def ipl_match_today(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    payload = trigger.get("payload", {})
    match = payload.get("match")
    match_time = payload.get("match_time_iso", "")
    offer = facts.top_active_offer(merchant)
    if not match:
        body = f"{who}, tonight's match is likely to bring in extra footfall. Want a quick promo?"
        return body, "open_ended", ["ipl_match_today, no match in payload — degraded"]
    time_clause = f" ({match_time[11:16]} kickoff)" if len(match_time) >= 16 else ""
    if offer:
        body = f"{who}, {match} tonight{time_clause} — good night for walk-ins. Want me to push {offer.get('title')} as a match-night special?"
        rationale = [f"ipl_match_today ({match}) paired with active offer {offer.get('id')}"]
    else:
        body = f"{who}, {match} tonight{time_clause} — good night for walk-ins. Want me to draft a quick match-night post?"
        rationale = [f"ipl_match_today ({match}), no active offer to anchor a promo on"]
    return body, "binary_yes_no", rationale


def customer_lapsed_hard(category: dict, merchant: dict, trigger: dict, customer: dict):
    cust_name = facts.customer_first_name(customer)
    mname = facts.merchant_name(merchant)
    hi_mix = facts.uses_hindi_mix(customer)
    payload = trigger.get("payload", {})
    days = payload.get("days_since_last_visit")
    focus = payload.get("previous_focus", "").replace("_", " ")
    days_clause = f"{days} days" if days else "a while"
    focus_clause = f"your {focus} goals" if focus else "your goals"
    offer = facts.top_active_offer(merchant)
    offer_clause = f" We've also got {offer.get('title')} running right now." if offer else ""
    if hi_mix:
        body = f"Hi {cust_name}, {mname} se — {days_clause} ho gaye. Kaise chal raha hai {focus_clause.replace('your ', 'aapka ')}?{offer_clause} Wapas try karna chahenge?"
    else:
        body = f"Hi {cust_name}, it's been {days_clause} — how's {focus_clause} going?{offer_clause} Want to pick back up?"
    return body, "binary_yes_no", [f"customer_lapsed_hard: {days_clause} since last visit, previous_focus={payload.get('previous_focus')}"]


def trial_followup(category: dict, merchant: dict, trigger: dict, customer: dict):
    cust_name = facts.customer_first_name(customer)
    mname = facts.merchant_name(merchant)
    hi_mix = facts.uses_hindi_mix(customer)
    options = trigger.get("payload", {}).get("next_session_options", [])
    if options:
        slot = options[0]
        if hi_mix:
            body = f"Hi {cust_name}, {mname} se — trial session kaisa laga? Next session {slot.get('label')} par ready hai. Book karu?"
        else:
            body = f"Hi {cust_name}, hope you enjoyed the trial with {mname}! Next session's open for {slot.get('label')}. Want me to book it?"
        return body, "binary_yes_no", [f"trial_followup, real next-session slot {slot.get('label')} used"]
    body = f"Hi {cust_name}, hope you enjoyed the trial with {mname}! Want to book your next session?"
    return body, "open_ended", ["trial_followup, no session options in payload — open-ended ask"]


def renewal_due(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    payload = trigger.get("payload", {})
    days = payload.get("days_remaining")
    plan = payload.get("plan")
    amount = payload.get("renewal_amount")
    if days is None:
        body = f"{who}, your subscription renewal is coming up. Want me to check the details?"
        return body, "open_ended", ["renewal_due, no days_remaining in payload — degraded"]
    amount_clause = f" (₹{amount:,})" if amount else ""
    plan_clause = f"your {plan} plan" if plan else "your plan"
    body = f"{who}, {plan_clause} renews in {days} days{amount_clause}. Want me to confirm it's set to auto-renew, or would you like to review it first?"
    return body, "binary_yes_no", [f"renewal_due: {days} days remaining, plan={plan}, amount={amount}"]


def winback_eligible(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    payload = trigger.get("payload", {})
    dip = payload.get("perf_dip_pct")
    lapsed_added = payload.get("lapsed_customers_added_since_expiry")
    if dip is None:
        body = f"{who}, your account looks eligible for a win-back push. Want me to check what's changed?"
        return body, "open_ended", ["winback_eligible, no perf_dip_pct in payload — degraded"]
    pct = round(abs(dip) * 100)
    lapsed_clause = f", and {lapsed_added} customers have lapsed since" if lapsed_added else ""
    body = f"{who}, performance is down {pct}% since your offer expired{lapsed_clause}. Want me to help relaunch it?"
    return body, "binary_yes_no", [f"winback_eligible: perf_dip_pct={dip}, lapsed_customers_added_since_expiry={lapsed_added}"]


def supply_alert(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    payload = trigger.get("payload", {})
    molecule = payload.get("molecule")
    batches = payload.get("affected_batches", [])
    manufacturer = payload.get("manufacturer")
    if not molecule:
        body = f"{who}, a supply/recall alert came up that may affect your stock. Want details?"
        return body, "open_ended", ["supply_alert, no molecule in payload — degraded"]
    batch_clause = f" (batches {', '.join(batches)})" if batches else ""
    mfr_clause = f" from {manufacturer}" if manufacturer else ""
    body = f"{who}, recall alert on {molecule}{mfr_clause}{batch_clause}. Want me to send the full advisory so you can check your stock?"
    return body, "binary_yes_no", [f"supply_alert: molecule={molecule}, batches={batches}"]


def wedding_package_followup(category: dict, merchant: dict, trigger: dict, customer: dict):
    cust_name = facts.customer_first_name(customer)
    mname = facts.merchant_name(merchant)
    hi_mix = facts.uses_hindi_mix(customer)
    payload = trigger.get("payload", {})
    days_to_wedding = payload.get("days_to_wedding")
    next_window = payload.get("next_step_window_open", "").replace("_", " ")
    if not next_window:
        body = f"Hi {cust_name}, following up on your bridal trial with {mname} — ready for the next step?"
        return body, "open_ended", ["wedding_package_followup, no next_step_window in payload — degraded"]
    days_clause = f" ({days_to_wedding} days to go)" if days_to_wedding else ""
    if hi_mix:
        body = f"Hi {cust_name}, {mname} se — trial ke baad ab {next_window} shuru karne ka sahi time hai{days_clause}. Book karu?"
    else:
        body = f"Hi {cust_name}, following your trial with {mname} — now's the right window to start your {next_window}{days_clause}. Want me to book it?"
    return body, "binary_yes_no", [f"wedding_package_followup: window={next_window}, days_to_wedding={days_to_wedding}"]


def seasonal_perf_dip(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    payload = trigger.get("payload", {})
    metric = payload.get("metric", "traffic")
    delta = payload.get("delta_pct")
    is_seasonal = payload.get("is_expected_seasonal")
    note = payload.get("season_note", "").replace("_", " ")
    if delta is None:
        body = f"{who}, {metric} dipped a bit recently — likely seasonal. Want me to double check?"
        return body, "open_ended", ["seasonal_perf_dip, no delta_pct in payload — degraded"]
    pct = round(abs(delta) * 100)
    context_clause = f" — this lines up with {note}, so likely seasonal, not a red flag" if is_seasonal and note else ""
    body = f"{who}, {metric} is down {pct}% this week{context_clause}. Want me to suggest a small nudge to offset it anyway?"
    return body, "binary_yes_no", [f"seasonal_perf_dip: {metric} -{pct}%, expected_seasonal={is_seasonal}"]


# ---------------------------------------------------------------------------
# Customer-facing triggers (send_as = merchant_on_behalf)
# ---------------------------------------------------------------------------

def recall_due(category: dict, merchant: dict, trigger: dict, customer: dict):
    cust_name = facts.customer_first_name(customer)
    mname = facts.merchant_name(merchant)
    hi_mix = facts.uses_hindi_mix(customer)
    slots = facts.available_slots(trigger)
    service_due = (trigger.get("payload", {}).get("service_due") or "check-up").replace("_", " ")

    # find a matching active offer for the due service, without inventing one
    offer = None
    for o in facts.active_offers(merchant):
        if any(tok in o.get("title", "").lower() for tok in service_due.lower().split()):
            offer = o
            break

    last_visit = customer.get("relationship", {}).get("last_visit")
    months_note = ""
    if last_visit:
        months_note = f" It's been a while since your last visit ({last_visit})" if not hi_mix else f" Aapki last visit {last_visit} ko thi"

    price_clause = f" {offer.get('title')}." if offer else ""

    if len(slots) >= 2:
        s1, s2 = slots[0], slots[1]
        if hi_mix:
            body = (
                f"Hi {cust_name}, {mname} here 🦷{months_note} — {service_due} recall is due. "
                f"Apke liye 2 slots ready hain: {s1.get('label')} ya {s2.get('label')}.{price_clause} "
                f"Reply 1 for {s1.get('label')}, 2 for {s2.get('label')}."
            )
        else:
            body = (
                f"Hi {cust_name}, {mname} here.{months_note} — your {service_due} recall is due. "
                f"Two slots open: {s1.get('label')} or {s2.get('label')}.{price_clause} "
                f"Reply 1 for {s1.get('label')}, 2 for {s2.get('label')}."
            )
        return body, "slot_choice", [
            f"recall_due for {service_due}, {len(slots)} real slots offered",
            "matched active offer" if offer else "no matching active offer — price omitted rather than invented",
        ]

    if hi_mix:
        body = f"Hi {cust_name}, {mname} here 🦷{months_note} — {service_due} recall due hai. Book karne ke liye reply karein."
    else:
        body = f"Hi {cust_name}, {mname} here.{months_note} — your {service_due} recall is due. Reply to book."
    return body, "open_ended", ["recall_due, no slots in payload — open-ended booking ask instead of inventing times"]


def appointment_tomorrow(category: dict, merchant: dict, trigger: dict, customer: dict):
    cust_name = facts.customer_first_name(customer)
    mname = facts.merchant_name(merchant)
    hi_mix = facts.uses_hindi_mix(customer)
    slot_label = trigger.get("payload", {}).get("slot_label")
    time_clause = f" for {slot_label}" if slot_label else " is tomorrow"
    if hi_mix:
        appt_clause = f" for {slot_label}" if slot_label else " kal hai"
        body = f"Hi {cust_name}, {mname} se reminder — aapki appointment{appt_clause}. Confirm karne ke liye reply karein."
    else:
        body = f"Hi {cust_name}, quick reminder from {mname} — your appointment{time_clause}. Reply to confirm."
    return body, "binary_yes_no", ["appointment_tomorrow reminder, real slot label used" if slot_label else "appointment_tomorrow, no slot label in payload"]


# ---------------------------------------------------------------------------
# Dispatch table + fallback
# ---------------------------------------------------------------------------

def fallback_generic(category: dict, merchant: dict, trigger: dict, customer=None):
    who = _greeting(merchant)
    offer = facts.top_active_offer(merchant)
    kind = trigger.get("kind", "an update")
    if offer:
        body = f"{who}, quick note on {kind.replace('_', ' ')} — your {offer.get('title')} offer is still live. Want me to check performance on it?"
    else:
        body = f"{who}, there's a {kind.replace('_', ' ')} update worth a look. Want details?"
    return body, "open_ended", [f"unrecognized trigger kind '{kind}' — used safe fallback template, no invented specifics"]


DISPATCH = {
    "research_digest": research_digest,
    "regulation_change": regulation_change,
    "festival_upcoming": festival_upcoming,
    "weather_heatwave": weather_heatwave,
    "local_news_event": local_news_event,
    "competitor_opened": competitor_opened,
    "category_trend_movement": category_trend_movement,
    "perf_spike": perf_spike,
    "perf_dip": perf_dip,
    "milestone_reached": milestone_reached,
    "dormant_with_vera": dormant_with_vera,
    "review_theme_emerged": review_theme_emerged,
    "scheduled_recurring": scheduled_recurring,
    "recall_due": recall_due,
    "customer_lapsed_soft": recall_due,
    "appointment_tomorrow": appointment_tomorrow,
    "curious_ask_due": curious_ask_due,
    "active_planning_intent": active_planning_intent,
    "category_seasonal": category_seasonal,
    "cde_opportunity": cde_opportunity,
    "chronic_refill_due": chronic_refill_due,
    "gbp_unverified": gbp_unverified,
    "ipl_match_today": ipl_match_today,
    "customer_lapsed_hard": customer_lapsed_hard,
    "trial_followup": trial_followup,
    "renewal_due": renewal_due,
    "winback_eligible": winback_eligible,
    "supply_alert": supply_alert,
    "wedding_package_followup": wedding_package_followup,
    "seasonal_perf_dip": seasonal_perf_dip,
}


def build(category: dict, merchant: dict, trigger: dict, customer: Optional[dict]):
    kind = trigger.get("kind", "")
    handler = DISPATCH.get(kind, fallback_generic)
    return handler(category, merchant, trigger, customer)
