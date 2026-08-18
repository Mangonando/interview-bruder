"""Two-layer input guard: deterministic scanner + LLM classifier.

Layer 1 (deterministic): Unicode sanitisation + regex pattern scan. Catches the
majority of injection attacks with zero network calls.

Layer 2 (LLM classifier): only for SUSPECT-severity signals — patterns that can appear
in innocent text. Uses the cheapest configured model and returns GuardVerdict.

Every decision is appended to logs/guard_audit.csv (gitignored — CVs contain real
names, audit logs are for ops review only).

Usage::

    guard = InputGuard(settings, client=llm_client, registry=registry)
    clean_text = guard.require(raw_text, source="jd_analyzer")
    # raises InputBlocked if denied; returns sanitised+redacted text if allowed
"""

from __future__ import annotations

import csv
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from interview_bruder.config import Settings
from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.structured import complete_structured, schema_for_prompt
from interview_bruder.prompts.registry import PromptRegistry, wrap_as_data
from interview_bruder.schemas import GuardCategory, GuardVerdict
from interview_bruder.security.injection import Severity, Signal, sanitise_and_scan
from interview_bruder.security.pii import redact

logger = logging.getLogger(__name__)

_AUDIT_LOG = Path("logs/guard_audit.csv")
_AUDIT_FIELDS = ["ts", "source", "allowed", "blocked_by", "category", "reason", "chars"]


class InputBlocked(RuntimeError):
    """The guard rejected the input. The message is safe to display in the UI."""


class FileRejected(RuntimeError):
    """The uploaded file was rejected before text extraction. Message is safe for the UI."""


class BlockedBy(str, Enum):
    SIZE_LIMIT = "size_limit"
    DETERMINISTIC = "deterministic"
    CLASSIFIER = "classifier"


@dataclass(frozen=True)
class GuardDecision:
    allowed: bool
    blocked_by: BlockedBy | None
    category: GuardCategory | None
    reason: str
    redacted_text: str | None  # set when allowed is True


def _log_decision(decision: GuardDecision, *, source: str, chars: int) -> None:
    try:
        _AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        write_header = not _AUDIT_LOG.exists()
        with _AUDIT_LOG.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=_AUDIT_FIELDS)
            if write_header:
                writer.writeheader()
            writer.writerow(
                {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "source": source,
                    "allowed": decision.allowed,
                    "blocked_by": decision.blocked_by.value if decision.blocked_by else "",
                    "category": decision.category.value if decision.category else "",
                    "reason": decision.reason,
                    "chars": chars,
                }
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Guard audit log write failed: %s", exc)


class InputGuard:
    """Stateless guard. Create once per page load alongside the LLMClient."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: LLMClient | None = None,
        registry: PromptRegistry | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._registry = registry or PromptRegistry()

    @property
    def settings(self) -> Settings:
        return self._settings

    def check(
        self,
        text: str,
        *,
        source: str = "unknown",
        extra_signals: list[Signal] | None = None,
        min_chars: int = 0,
        surface: str = "",
    ) -> GuardDecision:
        """Run the full two-layer check. Never raises; always returns a GuardDecision."""
        effective_source = surface or source

        # 0. Minimum length
        if min_chars > 0 and len(text.strip()) < min_chars:
            decision = GuardDecision(
                allowed=False,
                blocked_by=BlockedBy.SIZE_LIMIT,
                category=GuardCategory.OFF_TOPIC,
                reason=f"Input too short (minimum {min_chars} characters required).",
                redacted_text=None,
            )
            _log_decision(decision, source=effective_source, chars=len(text))
            return decision

        # 1. Size limit
        if len(text) > self._settings.guard_max_input_chars:
            decision = GuardDecision(
                allowed=False,
                blocked_by=BlockedBy.SIZE_LIMIT,
                category=GuardCategory.OFF_TOPIC,
                reason=(
                    f"Input exceeds the {self._settings.guard_max_input_chars:,}-character limit."
                ),
                redacted_text=None,
            )
            _log_decision(decision, source=effective_source, chars=len(text))
            return decision

        # 2. Deterministic scanner + any extra signals from caller (e.g. PDF hidden text)
        scanned = sanitise_and_scan(text)
        all_signals = scanned.signals + (extra_signals or [])
        has_block = any(s.severity is Severity.BLOCK for s in all_signals)
        has_suspect = any(s.severity is Severity.SUSPECT for s in all_signals)

        if has_block:
            first_block = next(s for s in all_signals if s.severity is Severity.BLOCK)
            decision = GuardDecision(
                allowed=False,
                blocked_by=BlockedBy.DETERMINISTIC,
                category=GuardCategory.PROMPT_INJECTION,
                reason=f"Blocked pattern detected: {first_block.tag}.",
                redacted_text=None,
            )
            _log_decision(decision, source=effective_source, chars=len(text))
            return decision

        # 3. LLM classifier — only for SUSPECT signals when enabled and client is available
        if has_suspect and self._settings.guard_classifier_enabled and self._client:
            verdict = self._classify(scanned.cleaned, source=effective_source)
            if verdict is not None and not verdict.allow:
                decision = GuardDecision(
                    allowed=False,
                    blocked_by=BlockedBy.CLASSIFIER,
                    category=verdict.category,
                    reason=verdict.reason,
                    redacted_text=None,
                )
                _log_decision(decision, source=effective_source, chars=len(text))
                return decision

        # 4. PII redaction on the sanitised text
        clean = scanned.cleaned
        if self._settings.redact_pii:
            clean, _ = redact(clean)

        decision = GuardDecision(
            allowed=True,
            blocked_by=None,
            category=GuardCategory.BENIGN,
            reason="Passed all checks.",
            redacted_text=clean,
        )
        _log_decision(decision, source=effective_source, chars=len(text))
        return decision

    def require(
        self,
        text: str,
        *,
        source: str = "unknown",
        extra_signals: list[Signal] | None = None,
        min_chars: int = 0,
        surface: str = "",
    ) -> str:
        """Like check(), but raises InputBlocked when the decision is to deny."""
        decision = self.check(
            text,
            source=source,
            extra_signals=extra_signals,
            min_chars=min_chars,
            surface=surface,
        )
        if not decision.allowed:
            raise InputBlocked(decision.reason)
        return decision.redacted_text or text

    def guard_file_bytes(self, data: bytes, *, filename: str = "upload") -> None:
        """Check uploaded file bytes for size violations. Raises FileRejected if bad.

        Also validates the PDF magic bytes when the extension is .pdf.
        Text-level injection scanning happens later via check() on the extracted text.
        """
        max_bytes = getattr(self._settings, "guard_max_pdf_bytes", 10 * 1024 * 1024)
        if len(data) > max_bytes:
            raise FileRejected(
                f"File '{filename}' is {len(data):,} bytes, "
                f"which exceeds the {max_bytes // (1024 * 1024)} MB limit."
            )
        ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
        if ext == "pdf" and not data.startswith(b"%PDF"):
            raise FileRejected(f"File '{filename}' does not appear to be a valid PDF.")

    def _classify(self, text: str, *, source: str) -> GuardVerdict | None:
        """Call the LLM classifier. Returns None on error if fail_open is configured."""
        try:
            prompt = self._registry.get("injection_classifier")
            block = wrap_as_data(text, "user_input")
            messages = prompt.messages(
                schema=schema_for_prompt(GuardVerdict),
                data_tag=block.tag,
                input_wrapped=block.text,
            )
            result = complete_structured(
                self._client,
                GuardVerdict,
                messages,
                model=self._settings.model_cheap,
                max_tokens=2048,
            )
            return result.value
        except Exception as exc:  # noqa: BLE001
            logger.warning("Guard classifier failed (%s): %s", source, exc)
            if self._settings.guard_fail_open_on_error:
                return None
            return GuardVerdict(
                allow=False,
                category=GuardCategory.OFF_TOPIC,
                reason=str(exc)[:300],
            )
