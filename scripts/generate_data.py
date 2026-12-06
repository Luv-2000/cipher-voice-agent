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


def _alert_severity(alert: dict) -> str:
    rules_count = len(alert["rules_fired"])
    amt = float(alert["amount"])
    if rules_count >= 3 or amt >= 100000:
        return "High"
    if rules_count == 2 or amt >= 25000:
        return "Medium"
    return "Low"


def _alert_verdict(alert: dict) -> str:
    reply = alert["customer_reply"]
    rules = set(alert["rules_fired"])
    if reply == "confirmed":
        if len(rules) >= 3 or ("HIGH_RISK_MERCHANT" in rules and "COUNTRY_CHANGE" in rules):
            return "risky_but_genuine"
        return "false_alarm"
    if reply == "denied":
        return "stolen_card"
    if len(rules) >= 3 or ("HIGH_AMOUNT" in rules and "HIGH_RISK_MERCHANT" in rules) or "VELOCITY" in rules:
        return "stolen_card"
    return "risky_but_genuine"


def _order_demo_alerts(flagged_alerts: list[dict], rng: random.Random) -> list[dict]:
    """Order alerts into a randomized, interleaved demo queue.

    - Keeps CARD-10001 hero (240k, High, stolen_card) at position 0 (ALT-0001).
    - Places risky_but_genuine (Medium) at position 1 (ALT-0002) and false_alarm (Low) at position 2 (ALT-0003).
    - Mixes remaining alerts so consecutive items do not share the same verdict type (and vary severity),
      while keeping special demo cards (CARD-10002..CARD-10006) inside the first 25 items.
    """
    hero_idx = next(
        i for i, a in enumerate(flagged_alerts)
        if a["card_id"] == "CARD-10001" and a["amount"] == 240000.0
    )
    pool = list(flagged_alerts)
    hero = pool.pop(hero_idx)
    rng.shuffle(pool)

    ordered: list[dict] = [hero]
    special_cards = {"CARD-10001", "CARD-10002", "CARD-10003", "CARD-10004", "CARD-10005", "CARD-10006", "CARD-10007"}
    priority_cards = {"CARD-10002", "CARD-10003", "CARD-10004", "CARD-10005", "CARD-10006"}

    def pop_best(score_fn) -> dict:
        best_i = min(range(len(pool)), key=lambda idx: (score_fn(pool[idx]), idx))
        return pool.pop(best_i)

    # ALT-0002: risky_but_genuine (prefer Medium on a standard card)
    ordered.append(
        pop_best(
            lambda a: (
                0 if _alert_verdict(a) == "risky_but_genuine" else 10,
                0 if _alert_severity(a) == "Medium" else (1 if _alert_severity(a) == "Low" else 2),
                0 if a["card_id"] not in special_cards else 1,
            )
        )
    )

    # ALT-0003: false_alarm (prefer Low on a standard card)
    ordered.append(
        pop_best(
            lambda a: (
                0 if _alert_verdict(a) == "false_alarm" else 10,
                0 if _alert_severity(a) == "Low" else (1 if _alert_severity(a) == "Medium" else 2),
                0 if a["card_id"] not in special_cards else 1,
            )
        )
    )

    verdict_cycle = ("stolen_card", "risky_but_genuine", "false_alarm")
    sev_cycle = ("High", "Medium", "Low")

    while pool:
        pos = len(ordered)
        prev_v = _alert_verdict(ordered[-1])
        prev_s = _alert_severity(ordered[-1])
        target_v = verdict_cycle[pos % 3]
        target_s = sev_cycle[pos % 3]
        need_priority = 8 <= pos < 25

        ordered.append(
            pop_best(
                lambda a, pv=prev_v, ps=prev_s, tv=target_v, ts=target_s, np=need_priority: (
                    0 if _alert_verdict(a) != pv else 5,
                    0 if _alert_verdict(a) == tv else 1,
                    0 if (np and a["card_id"] in priority_cards) else 1,
                    0 if _alert_severity(a) != ps else 3,
                    0 if _alert_severity(a) == ts else 1,
                )
            )
        )

    return ordered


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
                weights=[0.30, 0.24, 0.32, 0.14],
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
            ["low_risky_cat", "low_country", "med_high_amount", "med_country_combo", "high_amount_big", "multi_high"],
            weights=[0.18, 0.16, 0.20, 0.20, 0.12, 0.14],
            k=1,
        )[0]

        if pattern == "low_risky_cat":
            amt = round(rng.uniform(1500.0, 24000.0), 2)
            cat = rng.choice(list(HIGH_RISK_CATEGORIES))
            add_tx(card_id, amt, cat, "IN", tx_time)
        elif pattern == "low_country":
            add_tx(card_id, round(rng.uniform(300.0, 2500.0), 2), "GROCERY", "IN", tx_time - timedelta(minutes=8))
            amt = round(rng.uniform(3500.0, 24000.0), 2)
            cat = rng.choice(NORMAL_CATEGORIES)
            ctry = rng.choice(FOREIGN_COUNTRIES)
            add_tx(card_id, amt, cat, ctry, tx_time)
        elif pattern == "med_high_amount":
            amt = round(rng.uniform(52000.0, 98000.0), 2)
            cat = rng.choice(NORMAL_CATEGORIES)
            add_tx(card_id, amt, cat, "IN", tx_time)
        elif pattern == "med_country_combo":
            add_tx(card_id, round(rng.uniform(300.0, 2500.0), 2), "GROCERY", "IN", tx_time - timedelta(minutes=8))
            amt = round(rng.uniform(26000.0, 95000.0), 2)
            cat = rng.choice(NORMAL_CATEGORIES + list(HIGH_RISK_CATEGORIES))
            ctry = rng.choice(FOREIGN_COUNTRIES)
            add_tx(card_id, amt, cat, ctry, tx_time)
        elif pattern == "high_amount_big":
            amt = round(rng.uniform(105000.0, 245000.0), 2)
            cat = rng.choice(NORMAL_CATEGORIES)
            add_tx(card_id, amt, cat, "IN", tx_time)
        else:
            add_tx(card_id, round(rng.uniform(400.0, 1500.0), 2), "FUEL", "IN", tx_time - timedelta(minutes=5))
            amt = round(rng.uniform(110000.0, 235000.0), 2)
            cat = rng.choice(list(HIGH_RISK_CATEGORIES))
            ctry = rng.choice(FOREIGN_COUNTRIES)
            add_tx(card_id, amt, cat, ctry, tx_time)

    # Trim if a multi-rule burst overshot 100
    flagged_alerts = flagged_alerts[:100]

    # Mixed demo queue order: preserve hero ALT-0001, then interleave verdict types
    # and severities so no two consecutive alerts share the same verdict type.
    flagged_alerts = _order_demo_alerts(flagged_alerts, rng)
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
