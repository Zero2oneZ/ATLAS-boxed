#!/usr/bin/env python3
"""codie_codec.py — CODIE symbol compression for ATLAS IO.

Deterministic encode/decode using the 15-symbol cluster map from
passes/codie_symbols_v0.json. Symbols survive hebrew_abjad because
they are token-unique and have no lowercase letters.

Usage:
    from codie_codec import encode, decode
    compressed = encode("The user requested to create a new image file")
    # → "The ① ⑬ to ② a ⑥ ⑧"
"""
import json
import os
import re

_ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
_SYMBOLS_PATH = f"{_ATLAS}/passes/codie_symbols_v0.json"

# Load symbol table once at import
_SYMBOLS = []
_ENC_MAP = {}      # word_lower → glyph
_DEC_MAP = {}      # glyph → name
_MAX_WORD_LEN = 0

def _load_symbols():
    global _SYMBOLS, _ENC_MAP, _DEC_MAP, _MAX_WORD_LEN
    try:
        with open(_SYMBOLS_PATH) as fh:
            data = json.load(fh)
        _SYMBOLS = data.get("symbols", [])
    except Exception:
        _SYMBOLS = []
    for sym in _SYMBOLS:
        glyph = sym.get("glyph", "")
        name = sym.get("name", "")
        cluster = sym.get("cluster", [])
        _DEC_MAP[glyph] = name
        for word in cluster:
            w = word.lower().strip()
            if w:
                _ENC_MAP[w] = glyph
                if len(w) > _MAX_WORD_LEN:
                    _MAX_WORD_LEN = len(w)

_load_symbols()

# Regex for word tokens
_WORD_RE = re.compile(r"[a-zA-Z_]+(?:-[a-zA-Z_]+)*")


def encode(text: str) -> str:
    """Replace whole-word cluster matches with CODIE glyphs. Deterministic."""
    if not _ENC_MAP or not text:
        return text
    result = []
    i = 0
    while i < len(text):
        m = _WORD_RE.match(text, i)
        if m:
            word = m.group(0).lower()
            if word in _ENC_MAP:
                result.append(_ENC_MAP[word])
            else:
                result.append(m.group(0))
            i = m.end()
        else:
            result.append(text[i])
            i += 1
    return "".join(result)


def decode(text: str) -> str:
    """Restore CODIE glyphs to their canonical names."""
    if not _DEC_MAP or not text:
        return text
    out = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in _DEC_MAP:
            out.append(_DEC_MAP[ch])
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def stats(original: str, compressed: str) -> dict:
    """Return compression metrics."""
    orig_tokens = len(original.split())
    comp_tokens = len(compressed.split())
    char_savings = len(original) - len(compressed)
    return {
        "original_chars": len(original),
        "compressed_chars": len(compressed),
        "char_savings": char_savings,
        "char_ratio": round(len(compressed) / max(len(original), 1), 3),
        "original_tokens": orig_tokens,
        "compressed_tokens": comp_tokens,
        "token_savings": orig_tokens - comp_tokens,
    }


if __name__ == "__main__":
    # Smoke test
    sample = "The user requested to create a new image file and delete the old folder. Success!"
    comp = encode(sample)
    back = decode(comp)
    print("ORIG:", sample)
    print("CODIE:", comp)
    print("BACK:", back)
    print(json.dumps(stats(sample, comp), indent=2))
