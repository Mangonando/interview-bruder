"""PII(personal identifible information) detection and stable-token redaction.

Tokens are stable within a vault instance: [[EMAIL_1]] always decodes to the same
address, so repair calls see consistent text. A new vault per pipeline call means
tokens do not leak across sessions.

Why not a third-party library: spaCy and Presidio are accurate but add ~300 MB of
models and seconds of cold-start time. The regex approach here catches the forms
that actually appear in job applications without the weight.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum


class PIIKind(str, Enum):
    EMAIL = "EMAIL"
    PHONE = "PHONE"
    CREDIT_CARD = "CREDIT_CARD"
    IBAN = "IBAN"
    NATIONAL_ID = "NATIONAL_ID"


# Ordered: more specific patterns first so IBAN is not consumed as a phone number.
_PATTERNS: list[tuple[PIIKind, re.Pattern]] = [  # type: ignore[type-arg]
    (PIIKind.EMAIL, re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    (PIIKind.IBAN, re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")),
    (PIIKind.CREDIT_CARD, re.compile(r"\b(?:\d{4}[\s\-]?){3}\d{4}\b")),
    (
        PIIKind.NATIONAL_ID,
        re.compile(
            r"\b[A-Z]{2}\s?\d{6}\s?[A-Z]\b"  # UK NI number
            r"|\b\d{3}-\d{2}-\d{4}\b",  # US SSN
        ),
    ),
    (
        PIIKind.PHONE,
        re.compile(
            r"(?<!\d)(\+?\d{1,3}[\s\-\.]?)?(\(?\d{2,4}\)?[\s\-\.]?)?\d{3,4}[\s\-\.]?\d{3,5}(?!\d)"
        ),
    ),
]


@dataclass
class PIIVault:
    """Maps stable placeholder tokens back to their original values."""

    _store: dict[str, str] = field(default_factory=dict)
    _counters: dict[str, int] = field(default_factory=dict)

    def _token(self, kind: PIIKind, value: str) -> str:
        for token, original in self._store.items():
            if original == value:
                return token
        n = self._counters.get(kind.value, 0) + 1
        self._counters[kind.value] = n
        token = f"[[{kind.value}_{n}]]"
        self._store[token] = value
        return token

    def restore(self, text: str) -> str:
        """Replace all placeholder tokens with their original values."""
        for token, original in self._store.items():
            text = text.replace(token, original)
        return text

    def __len__(self) -> int:
        return len(self._store)

    @property
    def is_empty(self) -> bool:
        return not self._store


def redact(text: str) -> tuple[str, PIIVault]:
    """Replace PII with stable [[KIND_N]] tokens. Returns (redacted_text, vault)."""
    vault = PIIVault()
    result = text
    for kind, pattern in _PATTERNS:

        def _replace(m: re.Match, k: PIIKind = kind) -> str:  # type: ignore[type-arg]
            return vault._token(k, m.group(0))

        result = pattern.sub(_replace, result)
    return result, vault
