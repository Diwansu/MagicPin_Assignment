"""
Tests engine.nlg's guardrails using a fake LLMProvider (no real network/API
calls). Proves: a good response is accepted verbatim, a response that
invents a number is rejected and falls back to the template body, and a
malformed/non-JSON response also falls back cleanly.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from engine import nlg
from engine.config import LLMConfig


class _FakeProvider:
    def __init__(self, response_text: str):
        self._response_text = response_text
        self.calls = 0

    def complete(self, prompt, system, timeout, temperature=0.0):
        self.calls += 1
        return self._response_text

    def name(self):
        return "fake"


def _patch_provider(monkeypatch_target, fake):
    import engine.nlg as nlg_module
    nlg_module.build_provider = lambda cfg: fake


def _cfg():
    return LLMConfig(enabled=True, provider="groq", api_key="fake-key", model="", timeout_seconds=5, ollama_url="")


CATEGORY = {"slug": "dentists", "display_name": "Dentists"}
FACT_SHEET = {
    "merchant_name": "Bright Smile Dental",
    "active_offer_title": "₹299 Cleaning",
    "trigger.search_count": 218,
    "trigger.query": "Teeth Cleaning",
}


def test_valid_llm_response_is_used():
    nlg.response_cache.clear()
    good = json.dumps({"body": "218 nearby users searched Teeth Cleaning today. Push the ₹299 Cleaning offer?"})
    _patch_provider(None, _FakeProvider(good))
    body, meta = nlg.generate(_cfg(), CATEGORY, "category_trend_movement", "binary_yes_no", FACT_SHEET, "fallback body")
    assert meta["source"] == "llm"
    assert "218" in body


def test_hallucinated_number_falls_back():
    nlg.response_cache.clear()
    bad = json.dumps({"body": "512 nearby users searched Teeth Cleaning today. Push the offer?"})  # 512 not in fact sheet
    _patch_provider(None, _FakeProvider(bad))
    body, meta = nlg.generate(_cfg(), CATEGORY, "category_trend_movement", "binary_yes_no", FACT_SHEET, "fallback body")
    assert meta["source"] == "template_fallback"
    assert body == "fallback body"
    assert "not in fact sheet" in meta["reason"]


def test_malformed_json_falls_back():
    nlg.response_cache.clear()
    _patch_provider(None, _FakeProvider("this is not json at all"))
    body, meta = nlg.generate(_cfg(), CATEGORY, "category_trend_movement", "binary_yes_no", FACT_SHEET, "fallback body")
    assert meta["source"] == "template_fallback"
    assert body == "fallback body"


def test_wrong_cta_shape_falls_back():
    nlg.response_cache.clear()
    # binary_yes_no requires exactly one '?' — this has zero
    bad = json.dumps({"body": "218 nearby users searched Teeth Cleaning today. Pushing the offer now."})
    _patch_provider(None, _FakeProvider(bad))
    body, meta = nlg.generate(_cfg(), CATEGORY, "category_trend_movement", "binary_yes_no", FACT_SHEET, "fallback body")
    assert meta["source"] == "template_fallback"
    assert "question" in meta["reason"]


def test_disabled_llm_never_calls_provider():
    nlg.response_cache.clear()
    cfg = LLMConfig(enabled=False, provider="groq", api_key="", model="", timeout_seconds=5, ollama_url="")
    body, meta = nlg.generate(cfg, CATEGORY, "category_trend_movement", "binary_yes_no", FACT_SHEET, "fallback body")
    assert meta["source"] == "template_fallback"
    assert body == "fallback body"


def test_cache_returns_identical_wording_for_identical_decision():
    nlg.response_cache.clear()
    good = json.dumps({"body": "218 nearby users searched Teeth Cleaning today. Push the ₹299 Cleaning offer?"})
    fake = _FakeProvider(good)
    _patch_provider(None, fake)
    b1, m1 = nlg.generate(_cfg(), CATEGORY, "category_trend_movement", "binary_yes_no", FACT_SHEET, "fallback body")
    b2, m2 = nlg.generate(_cfg(), CATEGORY, "category_trend_movement", "binary_yes_no", FACT_SHEET, "fallback body")
    assert b1 == b2
    assert m1["source"] == "llm"
    assert m2["source"] == "llm_cache"
    assert fake.calls == 1  # second call served from cache, provider not hit again


if __name__ == "__main__":
    test_valid_llm_response_is_used()
    test_hallucinated_number_falls_back()
    test_malformed_json_falls_back()
    test_wrong_cta_shape_falls_back()
    test_disabled_llm_never_calls_provider()
    test_cache_returns_identical_wording_for_identical_decision()
    print("All LLM guardrail tests passed.")
