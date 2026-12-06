"""Speech formatting helpers for natural voice output."""

from __future__ import annotations

_DIGIT_WORDS = {
    "0": "zero",
    "1": "one",
    "2": "two",
    "3": "three",
    "4": "four",
    "5": "five",
    "6": "six",
    "7": "seven",
    "8": "eight",
    "9": "nine",
}

_COUNTRY_NAMES = {
    "IN": "India",
    "US": "United States",
    "SG": "Singapore",
    "AE": "United Arab Emirates",
}


def spoken_card(card_id: str) -> str:
    """Format a card ID for speech with digits spoken one by one."""
    digits = [_DIGIT_WORDS[ch] for ch in str(card_id) if ch.isdigit()]
    if not digits:
        return str(card_id)
    return "card " + " ".join(digits)


def spoken_inr(amount: float | int) -> str:
    """Format an INR amount in the Indian numbering system, rounded to whole rupees."""
    total = round(float(amount))
    if total == 0:
        return "0 rupees"

    sign = "minus " if total < 0 else ""
    rem = abs(total)
    parts: list[str] = []

    crore, rem = divmod(rem, 10_000_000)
    if crore:
        parts.append(f"{crore} crore")

    lakh, rem = divmod(rem, 100_000)
    if lakh:
        parts.append(f"{lakh} lakh")

    thousand, rem = divmod(rem, 1_000)
    if thousand:
        parts.append(f"{thousand} thousand")

    if rem:
        parts.append(str(rem))

    return sign + " ".join(parts) + " rupees"


def spoken_country(code: str) -> str:
    """Return full country name for known codes, falling back to the code itself."""
    if not code:
        return code
    return _COUNTRY_NAMES.get(code.upper(), code)
