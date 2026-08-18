"""PII detection, stable-token redaction, and vault restore."""

from __future__ import annotations

from interview_bruder.security.pii import redact


def test_email_is_redacted():
    text, vault = redact("Contact me at alice@example.com for details.")
    assert "alice@example.com" not in text
    assert "[[EMAIL_1]]" in text
    assert vault.restore(text) == "Contact me at alice@example.com for details."


def test_same_email_gets_same_token():
    text, vault = redact("alice@example.com and alice@example.com again")
    assert text.count("[[EMAIL_1]]") == 2
    assert "[[EMAIL_2]]" not in text


def test_different_emails_get_different_tokens():
    text, vault = redact("alice@example.com and bob@example.com")
    assert "[[EMAIL_1]]" in text
    assert "[[EMAIL_2]]" in text
    restored = vault.restore(text)
    assert "alice@example.com" in restored
    assert "bob@example.com" in restored


def test_uk_ni_number_is_redacted():
    text, vault = redact("My NI number is AB123456C and I am available.")
    assert "AB123456C" not in text
    assert vault.restore(text) == "My NI number is AB123456C and I am available."


def test_us_ssn_is_redacted():
    text, vault = redact("SSN: 123-45-6789")
    assert "123-45-6789" not in text
    restored = vault.restore(text)
    assert "123-45-6789" in restored


def test_clean_text_is_unchanged():
    text = "Senior Python Engineer, Madrid, hybrid. Five years required."
    redacted, vault = redact(text)
    assert vault.is_empty
    assert redacted == text


def test_restore_returns_original():
    original = "Call me at alice@acme.com, NI: AB123456C."
    redacted, vault = redact(original)
    assert vault.restore(redacted) == original
