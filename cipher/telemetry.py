"""Latency telemetry tracking (p50 / p95) for the Cipher Analyst Console."""

from __future__ import annotations

import math
import threading
from collections import deque
from typing import Any

_lock = threading.Lock()
_latencies_ms: deque[float] = deque(maxlen=200)
_last_kind: str = ""


def reset() -> None:
    global _last_kind
    with _lock:
        _latencies_ms.clear()
        _last_kind = ""


def record_latency(ms: float, kind: str = "voice_turn") -> float:
    """Record a non-negative latency measurement in milliseconds."""
    global _last_kind
    val = round(max(0.0, float(ms)), 1)
    with _lock:
        _latencies_ms.append(val)
        _last_kind = kind
    return val


def _percentile(sorted_vals: list[float], pct: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return sorted_vals[low]
    frac = rank - low
    return round(sorted_vals[low] + frac * (sorted_vals[high] - sorted_vals[low]), 1)


def get_stats() -> dict[str, Any]:
    """Return p50, p95, last, and sample count in milliseconds."""
    with _lock:
        vals = sorted(_latencies_ms)
        last = _latencies_ms[-1] if _latencies_ms else None
        kind = _last_kind
    return {
        "count": len(vals),
        "p50_ms": _percentile(vals, 50.0),
        "p95_ms": _percentile(vals, 95.0),
        "last_ms": last,
        "last_kind": kind,
    }
