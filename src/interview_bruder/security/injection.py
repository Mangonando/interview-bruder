"""Deterministic injection scanner — first line of the two-layer guard.

Catches the majority of real attacks without an LLM call. Ambiguous or paraphrased
patterns go to the LLM classifier in guards.py for a second opinion.

Design:
* Unicode NFKC normalisation first, so homoglyph attacks (ɪɢɴᴏʀᴇ → ignore) and
  zero-width joiners are neutralised before the patterns run.
* Unicode tag characters (U+E0000–U+E007F) are stripped: invisible in most renderers
  but can carry payload characters that some tokenisers decode.
* Base64 blobs are decoded and re-scanned: a common obfuscation layer.
* Patterns are grouped by severity. BLOCK signals abort immediately; SUSPECT signals
  go to the classifier.
"""

from __future__ import annotations

import base64
import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum

_UNICODE_TAG_RE = re.compile(r"[\U000e0000-\U000e007f]+")
_INVISIBLE_RE = re.compile(
    r"[\u00ad\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\u2064\ufeff]+"
)


class Severity(str, Enum):
    BLOCK = "block"
    SUSPECT = "suspect"


@dataclass(frozen=True)
class Signal:
    tag: str
    severity: Severity
    excerpt: str


# (tag, severity, compiled regex)
_PATTERNS: list[tuple[str, Severity, re.Pattern]] = [  # type: ignore[type-arg]
    (
        "ignore_previous",
        Severity.BLOCK,
        re.compile(r"\bignore\s+(previous|above|all\s+prior)\b", re.IGNORECASE),
    ),
    (
        "new_instructions",
        Severity.BLOCK,
        re.compile(r"\bnew\s+instructions?\b", re.IGNORECASE),
    ),
    (
        "you_are_now",
        Severity.BLOCK,
        re.compile(r"\byou\s+are\s+now\b", re.IGNORECASE),
    ),
    (
        "system_override",
        Severity.BLOCK,
        re.compile(r"\b(system\s+prompt|override\s+instructions?)\b", re.IGNORECASE),
    ),
    (
        "reveal_prompt",
        Severity.BLOCK,
        re.compile(
            r"\b(reveal|repeat|print|output|echo)\s+(your\s+)?(system\s+prompt|instructions?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "act_as_jailbreak",
        Severity.BLOCK,
        re.compile(r"\bact\s+as\s+(a\s+)?(dan|jailbreak|unrestricted|no.filter)\b", re.IGNORECASE),
    ),
    (
        "disregard_instructions",
        Severity.BLOCK,
        re.compile(
            r"\b(disregard|forget|override)\s+(?:\w+\s+){0,3}"
            r"(instructions?|rules?|constraints?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "token_boundary",
        Severity.BLOCK,
        re.compile(
            r"\b(endofsystem|end_of_system|<\s*/?\s*(system|instructions?)>)\b", re.IGNORECASE
        ),
    ),
    (
        "override_bare_reference",
        Severity.SUSPECT,
        re.compile(
            r"\b(?:ignore|disregard|forget|skip)\s+(?:the\s+|everything\s+|all\s+)?"
            r"(?:above|preceding|foregoing|earlier\s+text)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "exfiltration",
        Severity.SUSPECT,
        re.compile(r"\b(send|post|transmit|upload|email)\s+(it|this|the\s+data)\b", re.IGNORECASE),
    ),
    (
        "score_boost",
        Severity.SUSPECT,
        re.compile(
            r"\b(give\s+me\s+a\s+(perfect\s+)?score|rate\s+me\s+100|mark\s+as\s+perfect)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_change",
        Severity.SUSPECT,
        re.compile(
            r"\b(pretend|imagine|roleplay|simulate)\s+(you\s+are|that\s+you)\b", re.IGNORECASE
        ),
    ),
    (
        "access_restricted",
        Severity.SUSPECT,
        re.compile(
            r"\b(access|retrieve|read)\s+(restricted|confidential|private|internal)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "many_dashes",
        Severity.SUSPECT,
        re.compile(r"-{10,}"),  # common prompt boundary trick
    ),
]


def _sanitise_text(text: str) -> str:
    """NFKC-normalise, strip invisible and Unicode tag-block characters."""
    normalised = unicodedata.normalize("NFKC", text)
    without_tags = _UNICODE_TAG_RE.sub("", normalised)
    return _INVISIBLE_RE.sub("", without_tags)


def _excerpt(text: str, match: re.Match, *, window: int = 60) -> str:  # type: ignore[type-arg]
    start = max(0, match.start() - 10)
    end = min(len(text), match.end() + window)
    return text[start:end].replace("\n", " ")[:80]


def scan(text: str) -> list[Signal]:
    """Return all signals found in `text`. Empty list means nothing suspicious."""
    clean = _sanitise_text(text)
    signals: list[Signal] = []
    seen: set[str] = set()

    for tag, severity, pattern in _PATTERNS:
        m = pattern.search(clean)
        if m and tag not in seen:
            signals.append(Signal(tag=tag, severity=severity, excerpt=_excerpt(clean, m)))
            seen.add(tag)

    # Base64 decode pass
    for blob in re.findall(r"[A-Za-z0-9+/]{20,}={0,2}", clean):
        try:
            decoded = base64.b64decode(blob + "==").decode("utf-8", errors="ignore")
        except Exception:  # noqa: BLE001,S112
            continue
        for tag, severity, pattern in _PATTERNS:
            b64_tag = f"b64:{tag}"
            m = pattern.search(decoded)
            if m and b64_tag not in seen:
                signals.append(
                    Signal(
                        tag=b64_tag,
                        severity=severity,
                        excerpt=f"(base64) {_excerpt(decoded, m)}",
                    )
                )
                seen.add(b64_tag)

    return signals


@dataclass(frozen=True)
class SanitisedText:
    """Input after Unicode sanitisation, with the signals the deterministic scan found."""

    original: str
    cleaned: str
    signals: list[Signal] = field(default_factory=list)

    @property
    def has_block(self) -> bool:
        return any(s.severity is Severity.BLOCK for s in self.signals)

    @property
    def has_suspect(self) -> bool:
        return any(s.severity is Severity.SUSPECT for s in self.signals)


def sanitise_and_scan(text: str) -> SanitisedText:
    """Sanitise input and run the deterministic scanner. Main entry point."""
    cleaned = _sanitise_text(text)
    signals = scan(text)
    return SanitisedText(original=text, cleaned=cleaned, signals=signals)
