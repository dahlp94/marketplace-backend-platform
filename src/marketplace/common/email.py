"""Shared email identifier normalization and HTTP validation."""

from email_validator import EmailNotValidError, validate_email

# Space, tab, line feed, vertical tab, form feed, and carriage return.
ASCII_WHITESPACE = " \t\n\r\v\f"
ASCII_WHITESPACE_SQL = "' ' || chr(9) || chr(10) || chr(11) || chr(12) || chr(13)"
EMAIL_MAX_LENGTH = 254


def normalize_email(value: str) -> str:
    """Trim ASCII whitespace and lowercase an ASCII email address."""
    return value.strip(ASCII_WHITESPACE).lower()


def canonical_http_email(value: str) -> str:
    """Reject non-ASCII input, then normalize and validate an HTTP email."""
    if not value.isascii():
        raise ValueError("must contain only ASCII characters")
    canonical = normalize_email(value)
    if not canonical:
        raise ValueError("must not be empty or whitespace-only")
    if len(canonical) > EMAIL_MAX_LENGTH:
        raise ValueError(f"must be at most {EMAIL_MAX_LENGTH} characters")
    if any(character.isspace() for character in canonical):
        raise ValueError("must not contain internal whitespace")
    try:
        validate_email(canonical, check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValueError("must be a valid email address") from exc
    return canonical


def canonical_email_sql() -> str:
    """Return the PostgreSQL check expression for a canonical ASCII email."""
    return (
        f"email = btrim(email, {ASCII_WHITESPACE_SQL}) "
        'AND email = lower(email COLLATE "C") '
        "AND octet_length(email) = char_length(email)"
    )
