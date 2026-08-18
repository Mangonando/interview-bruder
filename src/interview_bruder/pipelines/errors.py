"""Every exception a page needs to handle, re-exported from one place.

Pages call pipelines. They should not also know that a schema failure lives in
llm/structured.py, a refused input in security/guards.py, and a spend cap in
security/budget.py. Reaching into three modules for three except clauses is how a page
ends up importing half the internals — one exception type at a time.

So: pipelines raise, this module names, pages catch.

`PIPELINE_ERRORS` is the catch-all tuple for a bare handler. Use the specific classes first,
because the message a user should see differs — a blocked input is not a rate limit is not a
schema failure — and a bare catch-all would flatten all three into "something went wrong".
"""

from __future__ import annotations

from interview_bruder.llm.client import (
    LLMAuthError,
    LLMBadRequest,
    LLMBadResponse,
    LLMError,
    LLMRateLimited,
    LLMServerError,
    LLMTimeout,
)
from interview_bruder.llm.structured import StructuredOutputError, TruncatedOutputError
from interview_bruder.prompts.registry import PromptError
from interview_bruder.security.budget import BudgetExceeded
from interview_bruder.security.guards import FileRejected, InputBlocked

# Order matters only for readability; except matches on type, not position.
PIPELINE_ERRORS: tuple[type[Exception], ...] = (
    InputBlocked,
    BudgetExceeded,
    FileRejected,
    StructuredOutputError,
    PromptError,
    LLMError,
)

__all__ = [
    "PIPELINE_ERRORS",
    "BudgetExceeded",
    "FileRejected",
    "InputBlocked",
    "LLMAuthError",
    "LLMBadRequest",
    "LLMBadResponse",
    "LLMError",
    "LLMRateLimited",
    "LLMServerError",
    "LLMTimeout",
    "PromptError",
    "StructuredOutputError",
    "TruncatedOutputError",
]
