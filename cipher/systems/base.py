"""Shared failure-injection switches and system reset helpers."""

from __future__ import annotations

SYSTEM_NAMES = (
    "card_system",
    "disputes_ledger",
    "customer_messaging",
    "case_system",
    "audit_log",
)

_system_down: dict[str, bool] = {name: False for name in SYSTEM_NAMES}


class SystemDownError(RuntimeError):
    """Raised when a simulated downstream system is toggled down."""

    def __init__(self, system_name: str, message: str | None = None) -> None:
        self.system_name = system_name
        super().__init__(message or f"Simulated outage: {system_name} is currently down.")


def _validate_system(system_name: str) -> None:
    if system_name not in _system_down:
        raise ValueError(f"Unknown system '{system_name}'. Valid: {SYSTEM_NAMES}")


def set_system_down(system_name: str, down: bool = True) -> dict[str, bool]:
    """Toggle failure injection on or off for a simulated system."""
    _validate_system(system_name)
    _system_down[system_name] = bool(down)
    return get_system_health()


def is_system_down(system_name: str) -> bool:
    _validate_system(system_name)
    return _system_down[system_name]


def check_system_up(system_name: str) -> None:
    if is_system_down(system_name):
        raise SystemDownError(system_name)


def get_system_health() -> dict[str, bool]:
    """Return {system_name: is_up} for UI status and diagnostics."""
    return {name: not down for name, down in _system_down.items()}


def reset_failures() -> None:
    for name in _system_down:
        _system_down[name] = False
