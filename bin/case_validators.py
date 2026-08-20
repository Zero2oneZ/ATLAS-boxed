"""case_validators — field validators for Case spec intake forms.

Each validator takes a raw string value, returns a normalized string on success,
or raises ValidationError on failure.

Integration:
    case_validators.validate("vin", "vin_field", "1HGCM82633A123456")

Consumed by:
- case_grammar.py (validates intake[].validator against known_validators())
- Wave-B intake flow (validates submitted form fields)
"""

from __future__ import annotations

import re
from datetime import datetime


class ValidationError(Exception):
    """Raised when a field value fails its validator."""

    def __init__(self, field: str, value: str, reason: str):
        self.field = field
        self.value = value
        self.reason = reason
        super().__init__(f"{field}: {reason}")


# ---------------------------------------------------------------------------
# VIN (ISO 3779)
# ---------------------------------------------------------------------------

_VIN_DISALLOWED = set("IOQ")
_VIN_TRANSLITERATION = {
    "A": 1, "B": 2, "C": 3, "D": 4, "E": 5, "F": 6, "G": 7, "H": 8,
    "J": 1, "K": 2, "L": 3, "M": 4, "N": 5,            "P": 7,         "R": 9,
    "S": 2, "T": 3, "U": 4, "V": 5, "W": 6, "X": 7, "Y": 8, "Z": 9,
    "0": 0, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8, "9": 9,
}
_VIN_WEIGHTS = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2]


def vin(value: str) -> str:
    """ISO 3779 VIN: 17 chars, no I/O/Q, alphanumeric, ISO check digit at pos 9.

    Returns uppercase-normalized VIN on success.
    """
    if not isinstance(value, str):
        raise ValidationError("vin", str(value), "must be a string")
    v = value.strip().upper()
    if len(v) != 17:
        raise ValidationError("vin", value, f"VIN must be exactly 17 characters (got {len(v)})")
    if not v.isalnum():
        raise ValidationError("vin", value, "VIN must be alphanumeric only")
    bad = [c for c in v if c in _VIN_DISALLOWED]
    if bad:
        raise ValidationError("vin", value, f"VIN cannot contain I, O, or Q (found: {','.join(set(bad))})")

    # ISO 3779 check-digit verification.
    try:
        total = sum(_VIN_TRANSLITERATION[c] * w for c, w in zip(v, _VIN_WEIGHTS))
    except KeyError as e:
        raise ValidationError("vin", value, f"unmappable character: {e.args[0]}")
    remainder = total % 11
    expected = "X" if remainder == 10 else str(remainder)
    actual = v[8]
    if actual != expected:
        # STUB: ISO check-digit table verified against public references but a
        # small number of legitimate manufacturer VINs fail this check in the
        # wild. Severity low — carriers do full validation downstream.
        raise ValidationError(
            "vin", value,
            f"VIN check digit mismatch (position 9: expected {expected}, got {actual})"
        )
    return v


# ---------------------------------------------------------------------------
# ZIP codes
# ---------------------------------------------------------------------------

_US_ZIP_RE = re.compile(r"^(\d{5})(?:-(\d{4}))?$")


def us_zip(value: str) -> str:
    """Generic US ZIP: 5 digits or 5+4 hyphenated."""
    if not isinstance(value, str):
        raise ValidationError("us_zip", str(value), "must be a string")
    v = value.strip()
    m = _US_ZIP_RE.match(v)
    if not m:
        raise ValidationError("us_zip", value, "ZIP must be 5 digits or ZIP+4 (NNNNN-NNNN)")
    base, plus4 = m.group(1), m.group(2)
    return f"{base}-{plus4}" if plus4 else base


def ma_zip(value: str) -> str:
    """MA ZIP code: 5 digits in 01001-02791 range, OR 5+4 hyphenated."""
    if not isinstance(value, str):
        raise ValidationError("ma_zip", str(value), "must be a string")
    v = value.strip()
    m = _US_ZIP_RE.match(v)
    if not m:
        raise ValidationError("ma_zip", value, "ZIP must be 5 digits or ZIP+4 (NNNNN-NNNN)")
    base, plus4 = m.group(1), m.group(2)
    base_int = int(base)
    if not (1001 <= base_int <= 2791):
        raise ValidationError(
            "ma_zip", value,
            "ZIP is not in the Massachusetts range (01001-02791)"
        )
    return f"{base}-{plus4}" if plus4 else base


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------

# Intentionally permissive: RFC 5322 is enormous. We require:
# - exactly one @
# - non-empty local part with no whitespace
# - domain has at least one dot, no whitespace, and a 2+ char TLD
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")


def email(value: str) -> str:
    """RFC 5322 basic check: has @ + . in domain, no whitespace. Lowercased."""
    if not isinstance(value, str):
        raise ValidationError("email", str(value), "must be a string")
    v = value.strip()
    if not v:
        raise ValidationError("email", value, "email is empty")
    if not _EMAIL_RE.match(v):
        raise ValidationError("email", value, "not a valid email address")
    return v.lower()


# ---------------------------------------------------------------------------
# Phone
# ---------------------------------------------------------------------------

def phone_us(value: str) -> str:
    """Normalize to E.164 +1XXXXXXXXXX. Accepts (xxx) xxx-xxxx, xxx-xxx-xxxx, etc."""
    if not isinstance(value, str):
        raise ValidationError("phone_us", str(value), "must be a string")
    digits = re.sub(r"\D", "", value)
    if len(digits) == 10:
        return f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"
    raise ValidationError(
        "phone_us", value,
        f"US phone must be 10 digits or 11 digits starting with 1 (got {len(digits)} digits)"
    )


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------

_TEXT_MAX_LEN = 256


def text(value: str) -> str:
    """Pass-through with whitespace strip + length cap (256 chars)."""
    if not isinstance(value, str):
        raise ValidationError("text", str(value), "must be a string")
    v = value.strip()
    if len(v) > _TEXT_MAX_LEN:
        raise ValidationError(
            "text", value,
            f"text exceeds maximum length of {_TEXT_MAX_LEN} characters (got {len(v)})"
        )
    return v


# ---------------------------------------------------------------------------
# Date
# ---------------------------------------------------------------------------

def date_iso(value: str) -> str:
    """ISO 8601 date YYYY-MM-DD. Returns the canonical YYYY-MM-DD string."""
    if not isinstance(value, str):
        raise ValidationError("date_iso", str(value), "must be a string")
    v = value.strip()
    try:
        d = datetime.strptime(v, "%Y-%m-%d").date()
    except ValueError as e:
        raise ValidationError("date_iso", value, f"not a valid YYYY-MM-DD date ({e})")
    return d.isoformat()


# ---------------------------------------------------------------------------
# MA license plate
# ---------------------------------------------------------------------------

_MA_PLATE_STRIP_RE = re.compile(r"[\s\-]")
_MA_PLATE_VALID_RE = re.compile(r"^[A-Z0-9]{1,6}$")


def license_plate_ma(value: str) -> str:
    """MA plate: 1-6 alphanumeric (allows space/hyphen in input). Uppercase normalized.

    Spaces and hyphens are stripped before validation; the returned plate is the
    bare uppercase alphanumeric string.
    """
    if not isinstance(value, str):
        raise ValidationError("license_plate_ma", str(value), "must be a string")
    v = _MA_PLATE_STRIP_RE.sub("", value).upper()
    if not v:
        raise ValidationError("license_plate_ma", value, "plate is empty")
    if not _MA_PLATE_VALID_RE.match(v):
        raise ValidationError(
            "license_plate_ma", value,
            "MA plate must be 1-6 alphanumeric characters (spaces and hyphens allowed in input)"
        )
    return v


# ---------------------------------------------------------------------------
# Policy number
# ---------------------------------------------------------------------------

_POLICY_RE = re.compile(r"^[A-Z0-9]{5,20}$")


def policy_number(value: str) -> str:
    """Generic policy number: 5-20 alphanumeric chars (carrier-agnostic)."""
    if not isinstance(value, str):
        raise ValidationError("policy_number", str(value), "must be a string")
    v = value.strip().upper()
    if not _POLICY_RE.match(v):
        raise ValidationError(
            "policy_number", value,
            "policy number must be 5-20 alphanumeric characters"
        )
    return v


# ---------------------------------------------------------------------------
# Registry + dispatch
# ---------------------------------------------------------------------------

VALIDATORS = {
    "vin": vin,
    "ma_zip": ma_zip,
    "us_zip": us_zip,
    "email": email,
    "phone_us": phone_us,
    "text": text,
    "date_iso": date_iso,
    "license_plate_ma": license_plate_ma,
    "policy_number": policy_number,
}


def validate(validator_name: str, field: str, value: str) -> str:
    """Dispatch through registry. Raises ValidationError on unknown validator."""
    fn = VALIDATORS.get(validator_name)
    if fn is None:
        raise ValidationError(
            field, str(value),
            f"unknown validator '{validator_name}' (known: {', '.join(sorted(VALIDATORS))})"
        )
    try:
        return fn(value)
    except ValidationError as e:
        # Re-raise with the caller's field name attached (validators use their own
        # internal name for the field; the caller's `field` is more useful upstream).
        raise ValidationError(field, e.value, e.reason) from None


def known_validators() -> list[str]:
    """Return sorted list of validator names (for Case spec validation)."""
    return sorted(VALIDATORS.keys())
