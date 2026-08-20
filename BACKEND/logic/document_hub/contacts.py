"""contacts.py — Contact extraction + normalization + dedup for Document Intake Hub.

Extracts structured contacts from any document text:
  - Email, phone, address (US + international)
  - Named entity detection (Mr/Ms/Dr + Lastname patterns)
  - Table-row parsing when doc_class == 'contact_sheet' or 'csv'
  - Normalization: title case, E.164-ish phone, lower email
  - Dedup: UNIQUE(tenant, email) enforced in store.py

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import csv
import json
import re
from typing import Any

# ── Regex patterns ──────────────────────────────────────────────────────

_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"
)

_PHONE_RE = re.compile(
    r"(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}"
)

# US address pattern — loose, catches most common formats
_ADDRESS_RE = re.compile(
    r"(\d+\s+(?:[A-Za-z0-9]+\s*)+(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|"
    r"Drive|Dr|Lane|Ln|Way|Court|Ct|Place|Pl|Circle|Cir|Highway|Hwy|Parkway|Pkwy|"
    r"Suite|Ste|Unit|Apt|Apartment|#)\s*(?:\d+|[A-Za-z])?\s*,?\s*"
    r"(?:[A-Za-z\s]+,?\s*)?"
    r"(?:[A-Za-z]{2})?\s*"
    r"(?:\d{5}(?:-\d{4})?)?)",
    re.IGNORECASE,
)

# Name patterns
_NAME_RE = re.compile(
    r"(?:Mr\.?|Mrs\.?|Ms\.?|Dr\.?|Prof\.?)?\s*"
    r"([A-Z][a-z]+(?:[-'][A-Za-z]+)?\s+"
    r"[A-Z][a-z]+(?:[-'][A-Za-z]+)?)"
)

# Organization patterns
_ORG_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9\s&]+(?:LLC|Inc\.?|Corp\.?|Ltd\.?|Company|Co\.?|"
    r"Corporation|Partners|Associates|Group|Services|Agency|Insurance|"
    r"Brokerage|Agency))\b",
    re.IGNORECASE,
)

# State abbreviation list for normalization
_STATE_ABBREV = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY",
}


# ── Normalization helpers ───────────────────────────────────────────────

def _normalize_email(email_str: str) -> str | None:
    e = email_str.strip().lower()
    if "@" not in e or "." not in e.split("@")[-1]:
        return None
    return e


def _normalize_phone(phone_str: str) -> str | None:
    """Normalize to +1XXXXXXXXXX-ish. Returns None if unparseable."""
    digits = re.sub(r"\D", "", phone_str)
    if len(digits) == 10:
        return f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"
    if len(digits) == 12 and digits.startswith("+"):
        return digits
    # Don't store garbage
    if len(digits) < 10:
        return None
    return digits


def _normalize_name(name_str: str) -> str:
    """Title case with preservation of Mc/Mac/O'."""
    n = name_str.strip()
    if not n:
        return ""
    # Handle Mc/Mac/O' specially
    n = re.sub(r"\b(Mc|Mac)([a-z])", lambda m: m.group(1) + m.group(2).upper(), n, flags=re.IGNORECASE)
    n = re.sub(r"\bO'([a-z])", lambda m: "O'" + m.group(1).upper(), n, flags=re.IGNORECASE)
    return n.title()


def _normalize_state(state_str: str) -> str:
    s = state_str.strip().lower()
    if s in _STATE_ABBREV:
        return _STATE_ABBREV[s]
    # Already an abbreviation
    if re.match(r"^[A-Z]{2}$", state_str.strip(), re.IGNORECASE):
        return state_str.strip().upper()
    return state_str.strip().title()


# ── Extractors ────────────────────────────────────────────────────────────

def extract_contacts_from_text(text: str, doc_kind: str = "unknown",
                                doc_class: str = "unknown") -> list[dict[str, Any]]:
    """Extract contacts from free-form text.

    Returns list of contact dicts ready for store.insert_contact().
    """
    contacts: list[dict[str, Any]] = []

    # Extract emails first — every email implies a person
    emails = set(_EMAIL_RE.findall(text))
    for email in emails:
        ne = _normalize_email(email)
        if not ne:
            continue
        # Look for a nearby name
        name = _find_name_near(text, email) or ""
        phone = _find_phone_near(text, email)
        contacts.append({
            "contact_type": "person",
            "name": name,
            "email": ne,
            "phone": phone,
            "address": "",
            "city": "",
            "state": "",
            "zip": "",
            "role": "customer",
            "confidence": 0.8 if name else 0.6,
            "extracted_json": {"source": "email_regex", "context": _context_snippet(text, email)},
        })

    # Extract organizations
    for org_match in _ORG_RE.finditer(text):
        org = org_match.group(1).strip()
        if len(org) < 4:
            continue
        # Don't add if it's already someone's name
        if any(c.get("name") == org for c in contacts):
            continue
        contacts.append({
            "contact_type": "org",
            "name": org,
            "email": "",
            "phone": "",
            "address": "",
            "city": "",
            "state": "",
            "zip": "",
            "role": "vendor",
            "confidence": 0.5,
            "extracted_json": {"source": "org_regex", "context": _context_snippet(text, org)},
        })

    # If contact_sheet, try table-row parsing
    if doc_class in ("contact_sheet", "csv"):
        table_contacts = _extract_from_table(text)
        for tc in table_contacts:
            contacts.append(tc)

    return contacts


def _find_name_near(text: str, anchor: str, window: int = 200) -> str:
    """Look for a name pattern within `window` chars of the anchor."""
    idx = text.find(anchor)
    if idx == -1:
        return ""
    start = max(0, idx - window)
    end = min(len(text), idx + window)
    snippet = text[start:end]
    names = _NAME_RE.findall(snippet)
    if names:
        return _normalize_name(names[0])
    return ""


def _find_phone_near(text: str, anchor: str, window: int = 200) -> str | None:
    """Look for a phone pattern within `window` chars of the anchor."""
    idx = text.find(anchor)
    if idx == -1:
        return None
    start = max(0, idx - window)
    end = min(len(text), idx + window)
    snippet = text[start:end]
    phones = _PHONE_RE.findall(snippet)
    if phones:
        return _normalize_phone(phones[0])
    return None


def _context_snippet(text: str, anchor: str, radius: int = 80) -> str:
    """Extract a short snippet around an anchor for provenance."""
    idx = text.find(anchor)
    if idx == -1:
        return ""
    start = max(0, idx - radius)
    end = min(len(text), idx + len(anchor) + radius)
    return text[start:end].replace("\n", " ")


def _extract_from_table(text: str) -> list[dict[str, Any]]:
    """Try to parse markdown table or CSV-like text into contacts.

    Looks for header rows with 'name', 'email', 'phone' etc.
    """
    contacts: list[dict[str, Any]] = []
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    if not lines:
        return contacts

    # Try to detect markdown table
    if any("|" in l for l in lines[:5]):
        rows = _parse_markdown_table(lines)
    else:
        # Try CSV
        try:
            reader = csv.DictReader(lines)
            rows = list(reader)
        except Exception:
            return contacts

    if not rows:
        return contacts

    # Map common header variations
    field_map: dict[str, str] = {}
    first_row = rows[0] if rows else {}
    for key in (first_row.keys() if isinstance(first_row, dict) else []):
        k_lower = str(key).lower().strip()
        if any(w in k_lower for w in ("first", "last", "full", "name")):
            field_map["name"] = key
        if any(w in k_lower for w in ("email", "e-mail", "mail")):
            field_map["email"] = key
        if any(w in k_lower for w in ("phone", "tel", "mobile", "cell", "fax")):
            field_map["phone"] = key
        if any(w in k_lower for w in ("address", "addr", "street")):
            field_map["address"] = key
        if any(w in k_lower for w in ("city", "town")):
            field_map["city"] = key
        if any(w in k_lower for w in ("state", "province", "st")):
            field_map["state"] = key
        if any(w in k_lower for w in ("zip", "postal", "postcode")):
            field_map["zip"] = key
        if any(w in k_lower for w in ("company", "org", "organization", "business")):
            field_map["company"] = key
        if any(w in k_lower for w in ("role", "title", "position", "type")):
            field_map["role"] = key

    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get(field_map.get("name", "name"), "")).strip()
        email = str(row.get(field_map.get("email", "email"), "")).strip()
        phone = str(row.get(field_map.get("phone", "phone"), "")).strip()
        address = str(row.get(field_map.get("address", "address"), "")).strip()
        city = str(row.get(field_map.get("city", "city"), "")).strip()
        state = str(row.get(field_map.get("state", "state"), "")).strip()
        zipcode = str(row.get(field_map.get("zip", "zip"), "")).strip()
        company = str(row.get(field_map.get("company", "company"), "")).strip()
        role = str(row.get(field_map.get("role", "role"), "")).strip()

        if not name and not email and not phone:
            continue

        contact_type = "person"
        if company and not name:
            contact_type = "org"
            name = company

        contacts.append({
            "contact_type": contact_type,
            "name": _normalize_name(name),
            "email": _normalize_email(email) or "",
            "phone": _normalize_phone(phone) or "",
            "address": address,
            "city": city.title() if city else "",
            "state": _normalize_state(state) if state else "",
            "zip": zipcode,
            "role": role.lower() if role else "customer",
            "confidence": 0.9,
            "extracted_json": {"source": "table_parse", "mapped_fields": list(field_map.keys())},
        })

    return contacts


def _parse_markdown_table(lines: list[str]) -> list[dict[str, str]]:
    """Parse markdown table into list of dicts."""
    rows: list[dict[str, str]] = []
    header_line = None
    data_lines = []
    for line in lines:
        if "|" not in line:
            continue
        parts = [p.strip() for p in line.split("|")]
        parts = [p for p in parts if p]  # drop empty edges
        if not parts:
            continue
        # Skip separator lines (---)
        if all(re.match(r"^-+$", p) or re.match(r"^:?-+:?$", p) for p in parts):
            continue
        if header_line is None:
            header_line = parts
        else:
            data_lines.append(parts)
    if not header_line:
        return rows
    for parts in data_lines:
        if len(parts) < len(header_line):
            parts += [""] * (len(header_line) - len(parts))
        row = {header_line[i]: parts[i] for i in range(len(header_line))}
        rows.append(row)
    return rows


# ── CSV contact extraction (direct) ─────────────────────────────────────

def extract_contacts_from_csv(path: str) -> list[dict[str, Any]]:
    """Extract contacts from a CSV file directly (more reliable than text parsing)."""
    contacts: list[dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore", newline="") as fh:
            reader = csv.DictReader(fh)
            fieldnames = reader.fieldnames or []
            field_map: dict[str, str] = {}
            for key in fieldnames:
                k_lower = key.lower().strip()
                if any(w in k_lower for w in ("first", "last", "full", "name")):
                    field_map["name"] = key
                if any(w in k_lower for w in ("email", "e-mail", "mail")):
                    field_map["email"] = key
                if any(w in k_lower for w in ("phone", "tel", "mobile", "cell")):
                    field_map["phone"] = key
                if any(w in k_lower for w in ("address", "addr", "street")):
                    field_map["address"] = key
                if any(w in k_lower for w in ("city", "town")):
                    field_map["city"] = key
                if any(w in k_lower for w in ("state", "province", "st")):
                    field_map["state"] = key
                if any(w in k_lower for w in ("zip", "postal", "postcode")):
                    field_map["zip"] = key
                if any(w in k_lower for w in ("company", "org", "organization", "business")):
                    field_map["company"] = key
                if any(w in k_lower for w in ("role", "title", "position", "type")):
                    field_map["role"] = key

            for row in reader:
                name = str(row.get(field_map.get("name", "name"), "")).strip()
                email = str(row.get(field_map.get("email", "email"), "")).strip()
                phone = str(row.get(field_map.get("phone", "phone"), "")).strip()
                address = str(row.get(field_map.get("address", "address"), "")).strip()
                city = str(row.get(field_map.get("city", "city"), "")).strip()
                state = str(row.get(field_map.get("state", "state"), "")).strip()
                zipcode = str(row.get(field_map.get("zip", "zip"), "")).strip()
                company = str(row.get(field_map.get("company", "company"), "")).strip()
                role = str(row.get(field_map.get("role", "role"), "")).strip()

                if not name and not email and not phone:
                    continue

                contact_type = "person"
                if company and not name:
                    contact_type = "org"
                    name = company

                contacts.append({
                    "contact_type": contact_type,
                    "name": _normalize_name(name),
                    "email": _normalize_email(email) or "",
                    "phone": _normalize_phone(phone) or "",
                    "address": address,
                    "city": city.title() if city else "",
                    "state": _normalize_state(state) if state else "",
                    "zip": zipcode,
                    "role": role.lower() if role else "customer",
                    "confidence": 0.95,
                    "extracted_json": {"source": "csv_direct", "mapped_fields": list(field_map.keys())},
                })
    except Exception:
        pass
    return contacts
