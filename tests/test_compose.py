"""
Minimal sanity checks — not exhaustive, just enough to catch regressions.

Run: python -m pytest tests/ -q   (or just: python tests/test_compose.py)
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from engine.compose import compose, VALID_CTAS

DATASET_DIR = Path(__file__).parent.parent / "dataset"


def _load_dir(path, id_key):
    out = {}
    for p in path.glob("*.json"):
        rec = json.load(open(p, encoding="utf-8"))
        out[rec[id_key]] = rec
    return out


def _fixtures():
    categories = _load_dir(DATASET_DIR / "categories", "slug")
    merchants = _load_dir(DATASET_DIR / "merchants", "merchant_id")
    customers = _load_dir(DATASET_DIR / "customers", "customer_id")
    triggers = _load_dir(DATASET_DIR / "triggers", "id")
    pairs = json.load(open(DATASET_DIR / "test_pairs.json"))["pairs"]
    return categories, merchants, customers, triggers, pairs


def test_all_pairs_produce_valid_shape():
    categories, merchants, customers, triggers, pairs = _fixtures()
    for pair in pairs:
        trigger = triggers[pair["trigger_id"]]
        merchant = merchants[pair.get("merchant_id") or trigger["merchant_id"]]
        category = categories[merchant["category_slug"]]
        customer = None
        cust_id = pair.get("customer_id") or trigger.get("customer_id")
        if cust_id:
            customer = customers.get(cust_id)

        result = compose(category, merchant, trigger, customer)

        assert set(result.keys()) == {"body", "cta", "send_as", "suppression_key", "rationale"}
        assert isinstance(result["body"], str) and len(result["body"]) > 0
        assert result["cta"] in VALID_CTAS
        assert result["send_as"] in {"vera", "merchant_on_behalf"}
        assert "  " not in result["body"], f"double space in body for {pair['trigger_id']}: {result['body']!r}"


def test_determinism():
    categories, merchants, customers, triggers, pairs = _fixtures()
    pair = pairs[0]
    trigger = triggers[pair["trigger_id"]]
    merchant = merchants[pair.get("merchant_id") or trigger["merchant_id"]]
    category = categories[merchant["category_slug"]]

    r1 = compose(category, merchant, trigger, None)
    r2 = compose(category, merchant, trigger, None)
    assert r1 == r2


def test_no_fabricated_send_as_for_merchant_scope():
    categories, merchants, customers, triggers, pairs = _fixtures()
    for pair in pairs:
        trigger = triggers[pair["trigger_id"]]
        if trigger.get("scope") == "merchant":
            merchant = merchants[pair.get("merchant_id") or trigger["merchant_id"]]
            category = categories[merchant["category_slug"]]
            result = compose(category, merchant, trigger, None)
            assert result["send_as"] == "vera"


if __name__ == "__main__":
    test_all_pairs_produce_valid_shape()
    test_determinism()
    test_no_fabricated_send_as_for_merchant_scope()
    print("All sanity checks passed.")
