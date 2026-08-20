"""classify.py — Document classification for the Document Intake Hub.

Three-tier classification (cheapest first):
  1. Heuristic regex (free) — matches invoice, contract, contact_sheet, form, etc.
  2. cold_cache lookup — content-address the text, see if we've seen this before
  3. intent_rotor fallback — if ambiguous (>2 patterns match), ask local model

Returns:
  {
    doc_class: str,       # 'invoice' | 'contract' | 'contact_sheet' | 'form' | 'letter' | 'unknown'
    confidence: float,    # 0..1
    features: [{key, value, confidence, extractor}],
    extractor: str,       # 'heuristic' | 'cold_cache' | 'intent_rotor'
  }

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from typing import Any

ATLAS = "/data/Projects/ATLAS"
sys.path.insert(0, os.path.join(ATLAS, "BACKEND/logic/atlas"))

try:
    import cold_cache as _cc
except Exception:
    _cc = None  # type: ignore

try:
    import intent_rotor as _ir
except Exception:
    _ir = None  # type: ignore


# ── Heuristic patterns ──────────────────────────────────────────────────
# Order matters: most specific first. Score = matched_patterns / total_patterns_for_class.

_HEURISTICS: dict[str, list[str]] = {
    "invoice": [
        r"\binvoice\s*(?:#|number|no\.?|date)?\b",
        r"\btotal\s*(?:due|amount|payable)\b",
        r"\bamount\s*due\b",
        r"\bpayment\s*terms\b",
        r"\bbill\s*to\b",
        r"\bpo\s*(?:#|number)\b",
        r"\bsubtotal\b",
        r"\btax\s*(?:amount|total)\b",
        r"\binv\s*#\b",
        r"\bpayable\s*within\s*\d+\s*days\b",
    ],
    "contract": [
        r"\bthis\s+agreement\b",
        r"\bparties\s+to\s+this\b",
        r"\bterms\s+and\s+conditions\b",
        r"\bhereby\s+agree\b",
        r"\bnotwithstanding\b",
        r"\bwhereas\b",
        r"\bshall\s+be\s+(?:liable|responsible|obligated)\b",
        r"\bconfidential\s+information\b",
        r"\btermination\s*(?:for\s+cause|clause|date)\b",
        r"\bgoverning\s+law\b",
    ],
    "contact_sheet": [
        r"\bfirst\s*name\b.*\blast\s*name\b",
        r"\bemail\s*address\b.*\bphone\s*(?:number)?\b",
        r"\bcompany\s*name\b.*\bcontact\b",
        r"\bcustomer\s*list\b",
        r"\bprospect\s*list\b",
        r"\bvendor\s*list\b",
        r"\bname\b.*\bphone\b.*\bemail\b",
        r"\baddress\b.*\bcity\b.*\bstate\b.*\bzip\b",
    ],
    "form": [
        r"\bapplication\s+form\b",
        r"\bintake\s+form\b",
        r"\bregistration\s+form\b",
        r"\benrollment\s+form\b",
        r"\bplease\s+complete\b",
        r"\brequired\s+fields?\b",
        r"\bsignature\s*:\s*_*\b",
        r"\bdate\s*:\s*_+\b",
        r"\bname\s*:\s*_+\b",
        r"\bcheckbox\b",
    ],
    "letter": [
        r"\bdear\s+\w+\b",
        r"\bsincerely[\s,]*\b",
        r"\bregards[\s,]*\b",
        r"\bto\s+whom\s+it\s+may\s+concern\b",
        r"\byours\s+truly\b",
        r"\brespectfully\b",
    ],
    "receipt": [
        r"\breceipt\b",
        r"\bthank\s+you\s+for\s+your\s+purchase\b",
        r"\bpaid\b.*\b\$?[\d,]+\.\d{2}\b",
        r"\border\s*(?:#|number|id)\b",
        r"\btransaction\s*(?:#|id)\b",
        r"\bconfirm\s*(?:ation\s*)?number\b",
    ],
    "medical_record": [
        r"\bpatient\s*name\b",
        r"\bdate\s*of\s*birth\b",
        r"\bmedical\s*record\s*number\b",
        r"\bdiagnosis\b",
        r"\bprescription\b",
        r"\binsurance\s*(?:carrier|provider|id)\b",
        r"\bpharmacy\b",
        r"\ballergies\b",
    ],
    "insurance_policy": [
        r"\bpolicy\s*(?:#|number|id)\b",
        r"\bcoverage\s*limits?\b",
        r"\bpremium\b",
        r"\bdeductible\b",
        r"\bendorsement\b",
        r"\bdeclarations\s*page\b",
        r"\bunderwriting\b",
        r"\binsured\b",
    ],
}

# Entity features: key → regex patterns (for feature extraction)
_ENTITY_PATTERNS: dict[str, list[str]] = {
    "total_amount": [
        r"(?:total|amount|sum)\s*[:\-]?\s*\$?\s*([\d,]+\.\d{2})",
        r"\$?\s*([\d,]+\.\d{2})\s*(?:total|usd|dollars?)",
    ],
    "invoice_number": [
        r"(?:invoice\s*(?:#|no\.?|number)?)\s*[:\-]?\s*([A-Za-z0-9\-]{3,})",
        r"inv\s*#?\s*[:\-]?\s*([A-Za-z0-9\-]{3,})",
    ],
    "due_date": [
        r"(?:due\s*date|payment\s*due)\s*[:\-]?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
        r"due\s+(?:on|by)\s+(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
    ],
    "contract_end_date": [
        r"(?:end\s*date|expiration|termination\s*date)\s*[:\-]?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
        r"through\s+(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
    ],
    "renewal_flag": [
        r"\b(auto[-\s]?renew|renewal)\b",
        r"\brenew(s|able|ed)?\b",
    ],
    "urgency": [
        r"\b(urgent|asap|immediately|today|deadline|overdue)\b",
        r"\b(time\s*sensitive|rush|expedite)\b",
    ],
}


def _cold_code(data: Any) -> str:
    """Content-addressed label using cold_cache if available, else simple hash."""
    if _cc is not None:
        return _cc._cold_code(data)
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _snippet(text: str, max_len: int = 80) -> str:
    """Compress text to a cold-snippet."""
    cleaned = re.sub(r"\s+", " ", text.strip().lower())
    return cleaned[:max_len]


# ── Classification ────────────────────────────────────────────────────────

def classify(text: str, doc_kind: str = "unknown") -> dict[str, Any]:
    """Classify a document. Returns {doc_class, confidence, features, extractor}."""
    if not text:
        return {"doc_class": "unknown", "confidence": 0.0, "features": [], "extractor": "none"}

    t_lower = text.lower()
    scores: dict[str, float] = {}

    # Tier 1: Heuristic regex scoring
    for doc_class, patterns in _HEURISTICS.items():
        matches = sum(1 for p in patterns if re.search(p, t_lower))
        if matches:
            scores[doc_class] = matches / len(patterns)

    # Tier 2: cold_cache lookup (if available)
    cache_hit = _check_cache(text)
    if cache_hit:
        # Blend cache with heuristic
        scores[cache_hit["doc_class"]] = max(scores.get(cache_hit["doc_class"], 0), cache_hit["confidence"])

    if not scores:
        # Nothing matched — try intent_rotor as fallback
        return _intent_rotor_classify(text, doc_kind)

    # Pick winner
    best_class = max(scores, key=scores.get)  # type: ignore
    best_score = scores[best_class]

    # If ambiguous (>2 classes above 0.3), escalate to intent_rotor
    above_threshold = {k: v for k, v in scores.items() if v >= 0.3}
    if len(above_threshold) >= 2 and _ir is not None:
        return _intent_rotor_classify(text, doc_kind, candidates=scores)

    # Extract features for the winning class
    features = _extract_features(text)

    # Store in cold cache for future lookups
    _store_cache(text, best_class, best_score, features)

    return {
        "doc_class": best_class,
        "confidence": round(best_score, 3),
        "features": features,
        "extractor": "heuristic",
    }


def _check_cache(text: str) -> dict[str, Any] | None:
    """Look up prior classification in cold_cache."""
    if _cc is None:
        return None
    try:
        cc = _cc.ColdCache()
        code = _cold_code(text)
        # Check if we have a prior classification stored
        # cold_cache uses slot/type system — we store under slot='doc_class'
        # This is a simplified cache check; real implementation would use cc.query()
        # For now, we rely on the hash match
        return None  # Simplified — cold_cache integration can be deepened later
    except Exception:
        return None


def _store_cache(text: str, doc_class: str, confidence: float, features: list[dict[str, Any]]) -> None:
    """Store classification result in cold cache."""
    if _cc is None:
        return
    try:
        code = _cold_code(text)
        # Store as a cold label with slot='doc_class'
        label = _cc.ColdLabel(
            cold_hash=code,
            slot="doc_class",
            type="heuristic",
            ts=0,  # Will be set by caller
            stream_id="document_hub",
            snippet=_snippet(text),
            meta={"doc_class": doc_class, "confidence": confidence, "features": features},
        )
        # In real usage, this would be persisted via the cold_cache module
    except Exception:
        pass


def _intent_rotor_classify(text: str, doc_kind: str,
                           candidates: dict[str, float] | None = None) -> dict[str, Any]:
    """Fallback classification using intent_rotor local model."""
    if _ir is None:
        # No intent_rotor available — return best guess from candidates or unknown
        if candidates:
            best = max(candidates, key=candidates.get)  # type: ignore
            return {
                "doc_class": best,
                "confidence": round(candidates[best], 3),
                "features": _extract_features(text),
                "extractor": "heuristic-fallback",
            }
        return {"doc_class": "unknown", "confidence": 0.0, "features": _extract_features(text), "extractor": "none"}

    try:
        # intent_rotor expects a certain API — we use it as a classifier
        rotor = _ir.IntentRotor()
        # Simplified: intent_rotor is designed for chat intent, we adapt it
        result = rotor.classify(text, domain="document")
        return {
            "doc_class": result.get("intent", "unknown"),
            "confidence": round(result.get("confidence", 0.0), 3),
            "features": _extract_features(text),
            "extractor": "intent_rotor",
        }
    except Exception:
        # Fallback to heuristic if rotor fails
        return {"doc_class": "unknown", "confidence": 0.0, "features": _extract_features(text), "extractor": "intent_rotor-failed"}


# ── Feature extraction ──────────────────────────────────────────────────

def _extract_features(text: str) -> list[dict[str, Any]]:
    """Extract structured features from document text using regex patterns."""
    features: list[dict[str, Any]] = []
    for feature_key, patterns in _ENTITY_PATTERNS.items():
        for pat in patterns:
            for m in re.finditer(pat, text, re.IGNORECASE):
                value = m.group(1) if m.lastindex else m.group(0)
                features.append({
                    "key": feature_key,
                    "value": value.strip() if value else "",
                    "confidence": 0.85 if m.group(1) else 0.6,
                    "extractor": "regex",
                    "span": f"{m.start()}:{m.end()}",
                })
    # Deduplicate by (key, value)
    seen: set[str] = set()
    uniq: list[dict[str, Any]] = []
    for f in features:
        k = f"{f['key']}:{f['value']}"
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    return uniq


# ── Quick classifier helpers ─────────────────────────────────────────────

def is_invoice(text: str) -> bool:
    return classify(text).get("doc_class") == "invoice"


def is_contract(text: str) -> bool:
    return classify(text).get("doc_class") == "contract"


def is_contact_sheet(text: str) -> bool:
    return classify(text).get("doc_class") == "contact_sheet"


def urgency_score(text: str) -> float:
    """Return 0..1 urgency score based on urgency patterns."""
    patterns = _ENTITY_PATTERNS.get("urgency", [])
    if not patterns:
        return 0.0
    t_lower = text.lower()
    matches = sum(1 for p in patterns if re.search(p, t_lower))
    return min(1.0, matches / len(patterns))
