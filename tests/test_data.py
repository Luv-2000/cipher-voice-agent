"""Tests for synthetic dataset shape, rules, and queue ordering."""

from __future__ import annotations

import json
from pathlib import Path

from cipher.data_loader import (
    close_alert,
    get_alert,
    get_alert_queue,
    get_card_history_24h,
    get_other_open_alerts,
    reload_data,
    reopen_alert,
)
from scripts.generate_data import generate_dataset

VALID_RULES = {"HIGH_AMOUNT", "VELOCITY", "COUNTRY_CHANGE", "HIGH_RISK_MERCHANT"}
VALID_REPLIES = {"confirmed", "denied", "no_reply", "pending"}


def test_generated_dataset_shape_and_determinism(tmp_path: Path) -> None:
    run1 = tmp_path / "r1"
    run2 = tmp_path / "r2"
    generate_dataset(run1)
    generate_dataset(run2)

    assert (run1 / "alerts.json").read_text(encoding="utf-8") == (
        run2 / "alerts.json"
    ).read_text(encoding="utf-8")

    alerts = json.loads((run1 / "alerts.json").read_text(encoding="utf-8"))
    assert len(alerts) == 100

    for a in alerts:
        assert a["card_id"].startswith("CARD-")
        assert a["currency"] == "INR"
        assert a["amount"] > 0
        assert a["rules_fired"]
        assert set(a["rules_fired"]).issubset(VALID_RULES)
        assert a["customer_reply"] in VALID_REPLIES


def test_queue_sort_order_and_card_history() -> None:
    reload_data()
    queue = get_alert_queue()
    assert len(queue) == 100

    # Strict sort: rule count descending, then amount descending
    for prev, curr in zip(queue, queue[1:]):
        assert (len(prev["rules_fired"]), prev["amount"]) >= (
            len(curr["rules_fired"]),
            curr["amount"],
        )

    # Top hero alert CARD-10001 has 24h history and other open alerts
    top = queue[0]
    assert top["card_id"] == "CARD-10001"
    history = get_card_history_24h("CARD-10001")
    assert len(history) >= 6
    others = get_other_open_alerts("CARD-10001", exclude_alert_id=top["alert_id"])
    assert len(others) >= 2


def test_close_and_reopen_alert() -> None:
    reload_data()
    res = close_alert("ALT-0001", "False alarm confirmed")
    assert res["after"]["status"] == "closed"
    assert get_alert("ALT-0001")["status"] == "closed"

    reopen_alert("ALT-0001")
    assert get_alert("ALT-0001")["status"] == "open"
