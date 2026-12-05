"""Generate deterministic synthetic fraud alerts and 24-hour card history.

Matches the exact data shape and four rules of `engine-reference`:
- HIGH_AMOUNT: amount > 50,000 INR
- VELOCITY: > 10 transactions on one card within 60 seconds
- COUNTRY_CHANGE: country differs from previous transaction within 30 minutes
- HIGH_RISK_MERCHANT: merchant_category in {"GAMBLING", "CRYPTO_EXCHANGE"}
"""

from __future__ import annotations

import json
import random
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

SEED = 42
HIGH_AMOUNT_THRESHOLD = 50000.0
VELOCITY_MAX_TX = 10
VELOCITY_WINDOW_SECONDS = 60
COUNTRY_WINDOW_MINUTES = 30
HIGH_RISK_CATEGORIES = {"GAMBLING", "CRYPTO_EXCHANGE"}
NORMAL_CATEGORIES = ["GROCERY", "FUEL", "RESTAURANT", "ONLINE_RETAIL"]
FOREIGN_COUNTRIES = ["US", "SG", "AE"]

# Fixed anchor so repeated runs produce identical timestamps and IDs.
ANCHOR_UTC = datetime(2026, 12, 5, 10, 30, 0, tzinfo=timezone.utc)


def _det_uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _evaluate_rules(tx: dict, card_history: list[dict]) -> tuple[list[str], dict[str, str]]:
    """Evaluate the 4 engine-reference rules in deterministic order."""
    rules: list[str] = []
    reasons: dict[str, str] = {}
    tx_time = datetime.fromisoformat(tx["timestamp"].replace("Z", "+00:00"))

    if tx["amount"] > HIGH_AMOUNT_THRESHOLD:
        rules.append("HIGH_AMOUNT")
        reasons["HIGH_AMOUNT"] = (
            f"Amount {tx['amount']:.2f} is above the threshold {int(HIGH_AMOUNT_THRESHOLD)}"
        )

    # Check velocity within last 60 seconds (inclusive of current tx)
    recent_60s = [
        h for h in card_history
        if 0 <= (tx_time - datetime.fromisoformat(h["timestamp"].replace("Z", "+00:00"))).total_seconds() <= VELOCITY_WINDOW_SECONDS
    ]
    count_60s = len(recent_60s) + 1
    if count_60s > VELOCITY_MAX_TX:
        rules.append("VELOCITY")
        reasons["VELOCITY"] = (
            f"Card {tx['card_id']} made {count_60s} transactions within "
            f"{VELOCITY_WINDOW_SECONDS} seconds (limit {VELOCITY_MAX_TX})"
        )

    # Check country change against previous tx within 30 minutes
    prev_30m = [
        h for h in card_history
        if 0 < (tx_time - datetime.fromisoformat(h["timestamp"].replace("Z", "+00:00"))).total_seconds() <= COUNTRY_WINDOW_MINUTES * 60
    ]
    if prev_30m:
        prev_country = prev_30m[-1]["country"]
        if prev_country != tx["country"]:
            rules.append("COUNTRY_CHANGE")
            reasons["COUNTRY_CHANGE"] = (
                f"Card {tx['card_id']} changed country from {prev_country} "
                f"to {tx['country']} within {COUNTRY_WINDOW_MINUTES} minutes"
            )

    if tx["merchant_category"] in HIGH_RISK_CATEGORIES:
        rules.append("HIGH_RISK_MERCHANT")
        reasons["HIGH_RISK_MERCHANT"] = (
            f"Merchant category {tx['merchant_category']} is on the high-risk list"
        )

    return rules, reasons


def generate_dataset(output_dir: Path | None = None) -> dict[str, int]:
    """Generate ~100 flagged transactions plus 24h card histories into data/."""
    if output_dir is None:
        output_dir = Path(__file__).resolve().parent.parent / "data"
    output_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(SEED)
    cards = [f"CARD-{10001 + i}" for i in range(30)]
    transactions_by_card: dict[str, list[dict]] = {c: [] for c in cards}
    flagged_alerts: list[dict] = []

    def add_tx(
        card_id: str,
        amount: float,
        merchant_category: str,
        country: str,
        ts: datetime,
        reply_override: str | None = None,
    ) -> dict:
        tx = {
            "id": _det_uuid(rng),
            "card_id": card_id,
            "amount": round(amount, 2),
            "currency": "INR",
            "merchant_category": merchant_category,
            "country": country,
            "timestamp": _iso(ts),
        }
        history = transactions_by_card[card_id]
        rules, reasons = _evaluate_rules(tx, history)
        history.append(tx)
        if rules:
            reply = reply_override or rng.choices(
                ["no_reply", "denied", "confirmed", "pending"],
                weights=[0.35, 0.30, 0.20, 0.15],
                k=1,
            )[0]
            flagged_alerts.append(
                {
                    "alert_id": "",  # assigned after sorting
                    "transaction_id": tx["id"],
                    "card_id": card_id,
                    "amount": tx["amount"],
                    "currency": "INR",
                    "merchant_category": merchant_category,
                    "country": country,
                    "timestamp": tx["timestamp"],
                    "rules_fired": rules,
                    "rule_reasons": reasons,
                    "customer_reply": reply,
                    "status": "open",
                }
            )
        return tx

    # 1. Baseline 24-hour history for all 30 cards (normal IN transactions)
    for card_id in cards:
        base_count = rng.randint(6, 12)
        offsets = sorted(rng.randint(45, 23 * 60) for _ in range(base_count))
        for mins_ago in offsets:
            ts = ANCHOR_UTC - timedelta(minutes=mins_ago)
            amt = round(rng.uniform(150.0, 4950.0), 2)
            cat = rng.choice(NORMAL_CATEGORIES)
            add_tx(card_id, amt, cat, "IN", ts)

    # 2. Curated demo & edge-case scenarios across specific cards
    # CARD-10001: Wireframe/demo hero card — 3 rules, INR 2,40,000, GAMBLING, SG, no_reply,
    # plus 2 other open alerts on the same card.
    t_hero = ANCHOR_UTC - timedelta(minutes=12)
    add_tx("CARD-10001", 1850.0, "GROCERY", "IN", t_hero - timedelta(minutes=15))
    add_tx("CARD-10001", 240000.0, "GAMBLING", "SG", t_hero, reply_override="no_reply")
    add_tx("CARD-10001", 62000.0, "ONLINE_RETAIL", "SG", t_hero - timedelta(minutes=120), reply_override="denied")
    add_tx("CARD-10001", 14500.0, "CRYPTO_EXCHANGE", "IN", t_hero - timedelta(minutes=240), reply_override="no_reply")

    # CARD-10002: Over-limit escalation case (> 2,50,000 INR) requiring Sophia approval
    t_over = ANCHOR_UTC - timedelta(minutes=18)
    add_tx("CARD-10002", 480000.0, "CRYPTO_EXCHANGE", "AE", t_over, reply_override="denied")

    # CARD-10003: Pre-blocked card (tests "Card already blocked: skip that step")
    t_blk = ANCHOR_UTC - timedelta(minutes=22)
    add_tx("CARD-10003", 135000.0, "GAMBLING", "US", t_blk, reply_override="denied")

    # CARD-10004: Pre-existing open case (tests "Case already open: link it, no duplicate")
    t_case = ANCHOR_UTC - timedelta(minutes=25)
    add_tx("CARD-10004", 95000.0, "ONLINE_RETAIL", "SG", t_case, reply_override="denied")

    # CARD-10005: Unreachable customer (no_reply + unreachable flag)
    t_unreach = ANCHOR_UTC - timedelta(minutes=28)
    add_tx("CARD-10005", 78000.0, "CRYPTO_EXCHANGE", "IN", t_unreach, reply_override="no_reply")

    # CARD-10006: Clear false alarm (customer confirmed genuine)
    t_fa = ANCHOR_UTC - timedelta(minutes=30)
    add_tx("CARD-10006", 54500.0, "ONLINE_RETAIL", "IN", t_fa, reply_override="confirmed")

    # CARD-10007: Velocity burst (12 tx inside 60s -> triggers VELOCITY on #11 and #12)
    t_burst = ANCHOR_UTC - timedelta(minutes=35)
    for idx in range(12):
        add_tx(
            "CARD-10007",
            round(rng.uniform(1200.0, 4800.0), 2),
            "ONLINE_RETAIL",
            "IN",
            t_burst + timedelta(seconds=idx * 4),
            reply_override="denied",
        )

    # 3. Generate additional flagged transactions until we reach exactly 100 alerts
    cursor_offset_min = 40
    while len(flagged_alerts) < 100:
        card_id = rng.choice(cards[7:])  # keep curated cards clean
        tx_time = ANCHOR_UTC - timedelta(minutes=cursor_offset_min)
        cursor_offset_min += rng.randint(2, 9)

        pattern = rng.choices(
            ["high_amount", "risky_cat", "country_combo", "multi_high"],
            weights=[0.35, 0.25, 0.25, 0.15],
            k=1,
        )[0]

        if pattern == "high_amount":
            amt = round(rng.uniform(55000.0, 320000.0), 2)
            cat = rng.choice(NORMAL_CATEGORIES)
            ctry = "IN"
            add_tx(card_id, amt, cat, ctry, tx_time)
        elif pattern == "risky_cat":
            amt = round(rng.uniform(1500.0, 48000.0), 2)
            cat = rng.choice(list(HIGH_RISK_CATEGORIES))
            ctry = "IN"
            add_tx(card_id, amt, cat, ctry, tx_time)
        elif pattern == "country_combo":
            # Ensure a prior IN tx within 30 minutes so COUNTRY_CHANGE fires
            add_tx(card_id, round(rng.uniform(300.0, 2500.0), 2), "GROCERY", "IN", tx_time - timedelta(minutes=8))
            amt = round(rng.uniform(12000.0, 180000.0), 2)
            cat = rng.choice(NORMAL_CATEGORIES + list(HIGH_RISK_CATEGORIES))
            ctry = rng.choice(FOREIGN_COUNTRIES)
            add_tx(card_id, amt, cat, ctry, tx_time)
        else:
            add_tx(card_id, round(rng.uniform(400.0, 1500.0), 2), "FUEL", "IN", tx_time - timedelta(minutes=5))
            amt = round(rng.uniform(110000.0, 235000.0), 2)
            cat = rng.choice(list(HIGH_RISK_CATEGORIES))
            ctry = rng.choice(FOREIGN_COUNTRIES)
            add_tx(card_id, amt, cat, ctry, tx_time)

    # Trim if a multi-rule burst overshot 100
    flagged_alerts = flagged_alerts[:100]

    # Queue order: number of rules fired (desc), then amount (desc)
    flagged_alerts.sort(
        key=lambda a: (-len(a["rules_fired"]), -a["amount"], a["timestamp"])
    )
    for idx, alert in enumerate(flagged_alerts, start=1):
        alert["alert_id"] = f"ALT-{idx:04d}"

    # Flatten all transactions sorted newest first
    all_transactions = [tx for hist in transactions_by_card.values() for tx in hist]
    all_transactions.sort(key=lambda t: t["timestamp"], reverse=True)

    # Initial simulated system state seeds for exception scenarios
    pre_open_alert = next(
        (a["alert_id"] for a in flagged_alerts if a["card_id"] == "CARD-10004"),
        "ALT-0010",
    )
    initial_state = {
        "blocked_cards": ["CARD-10003"],
        "unreachable_cards": ["CARD-10005"],
        "existing_open_cases": [
            {
                "case_id": "CASE-0001",
                "card_id": "CARD-10004",
                "linked_alerts": [pre_open_alert],
                "summary": "Prior suspicious foreign activity under review for CARD-10004.",
                "assigned_to": "Sophia",
                "status": "open",
                "notes": ["Initial case opened by automated pre-screen."],
                "created_at": _iso(ANCHOR_UTC - timedelta(minutes=90)),
            }
        ],
    }

    (output_dir / "alerts.json").write_text(
        json.dumps(flagged_alerts, indent=2), encoding="utf-8"
    )
    (output_dir / "transactions.json").write_text(
        json.dumps(all_transactions, indent=2), encoding="utf-8"
    )
    (output_dir / "initial_state.json").write_text(
        json.dumps(initial_state, indent=2), encoding="utf-8"
    )

    return {
        "alerts": len(flagged_alerts),
        "transactions": len(all_transactions),
        "cards": len(cards),
    }


if __name__ == "__main__":
    stats = generate_dataset()
    print(f"Generated {stats['alerts']} alerts across {stats['transactions']} transactions ({stats['cards']} cards).")
