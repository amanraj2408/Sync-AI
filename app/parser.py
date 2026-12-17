from __future__ import annotations

import re

_SUPPORTED_QUESTION = "what are the payment terms?"
_PAYMENT_TERMS_LINE_RE = re.compile(r"^Payment terms: net ([1-9][0-9]*) days\.$")


def is_supported_question(question: str) -> bool:
    return question.strip().casefold() == _SUPPORTED_QUESTION


def extract_payment_term_lines(excerpt: str) -> list[tuple[int, str]]:
    """Extract (net_days, exact_line) pairs matching 'Payment terms: net N days.'."""
    matches: list[tuple[int, str]] = []
    for raw_line in excerpt.splitlines():
        line = raw_line.strip()
        match = _PAYMENT_TERMS_LINE_RE.fullmatch(line)
        if match:
            matches.append((int(match.group(1)), line))
    return matches
