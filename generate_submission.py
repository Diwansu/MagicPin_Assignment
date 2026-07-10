"""
Builds submission.jsonl by calling compose() directly (no HTTP) over the
canonical 30 (merchant, trigger[, customer]) test pairs in dataset/test_pairs.json.

dataset/ here is the *expanded* dataset (50 merchants, 200 customers, 100
triggers, one file per record) produced by dataset/generate_dataset.py — the
same generator + SEED the challenge repo ships, so test_pairs.json is the
same 30 pairs every participant gets.

If magicpin hands you a different/official test_pairs.json at submission
time, just drop it in dataset/test_pairs.json — nothing else changes.

Usage:
    python generate_submission.py > submission.jsonl
    python generate_submission.py --pretty   # human-readable, to stdout only
"""
from __future__ import annotations

from dotenv import load_dotenv
load_dotenv()

import argparse
import json
import sys
from pathlib import Path

from engine.compose import compose

DATASET_DIR = Path(__file__).parent / "dataset"


def load_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_dir(path: Path, id_key: str) -> dict[str, dict]:
    out = {}
    for p in path.glob("*.json"):
        rec = load_json(p)
        out[rec[id_key]] = rec
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pretty", action="store_true", help="pretty-print instead of writing jsonl")
    parser.add_argument("--test-pairs", default=str(DATASET_DIR / "test_pairs.json"))
    args = parser.parse_args()

    categories = load_dir(DATASET_DIR / "categories", "slug")
    merchants = load_dir(DATASET_DIR / "merchants", "merchant_id")
    customers = load_dir(DATASET_DIR / "customers", "customer_id")
    triggers = load_dir(DATASET_DIR / "triggers", "id")

    pairs = load_json(Path(args.test_pairs))["pairs"]
    lines = []

    for pair in pairs:
        test_id = pair.get("test_id", pair["trigger_id"])
        trigger = triggers.get(pair["trigger_id"])
        if not trigger:
            print(f"WARN: unknown trigger_id {pair['trigger_id']}", file=sys.stderr)
            continue
        merchant_id = pair.get("merchant_id") or trigger.get("merchant_id")
        merchant = merchants.get(merchant_id)
        if not merchant:
            print(f"WARN: unknown merchant_id {merchant_id}", file=sys.stderr)
            continue
        category = categories.get(merchant.get("category_slug"))
        if not category:
            print(f"WARN: unknown category {merchant.get('category_slug')}", file=sys.stderr)
            continue
        customer = None
        cust_id = pair.get("customer_id") or trigger.get("customer_id")
        if cust_id:
            customer = customers.get(cust_id)

        composed = compose(category, merchant, trigger, customer)
        record = {"test_id": test_id, **composed}
        lines.append(record)

    if args.pretty:
        print(json.dumps(lines, indent=2, ensure_ascii=False))
    else:
        for record in lines:
            print(json.dumps(record, ensure_ascii=False))


if __name__ == "__main__":
    main()
