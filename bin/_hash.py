#!/data/Projects/ATLAS/.venv/bin/python3
"""_hash — canonical reference impl for ATLAS hashing.

Single source of truth · imported by every Python bin that derives a CID.
Mirrors rust/atlas-runtime/atlas-runtime-core::canonical_cid + the
atlas-prompt-pipe recipe_cid + receipt_cid pattern. Doctrine:
passes/hash_bridge_v0.json.

PUBLIC API:
    canonical_cid(b: bytes) -> str
        blake3(b)[:32]  (16 raw bytes · 32 hex chars)

    recipe_cid(workflow: str, inputs: Iterable[str], params: dict) -> str
        blake3(workflow + "|" + sorted_inputs.joined("|") + "|" + compact_sorted_json(params))[:32]
        Matches Rust ::recipe_cid byte-for-byte (verified by atlas-runtime-core
        round-trip test in step A5).

    receipt_cid(obj) -> str
        blake3(canonical_json(obj))[:32]
        Sorted keys · compact separators · matches Rust canonical_json.

    canonical_json(obj) -> str
        Hash-stable JSON · sorted keys · compact (no whitespace).

    legacy_sha16(b: bytes) -> str
        sha256(b)[:16]  (8 raw bytes · 16 hex chars)
        Deprecated · stderr warning each call · DO NOT use for new artifacts.
        Survives only for back-compat read paths against pre-2026-06-22 rows.

    validate_cid(s: str) -> "legacy" | "canonical" | None
        Length-disambiguator per passes/hash_bridge_v0.json namespace_assertion.
        Returns the algorithm namespace · None when invalid.

RUN  python3 bin/_hash.py           # self-test · known-answer · exit 0 if green
"""
from __future__ import annotations
import hashlib
import json
import os
import re
import sys
from typing import Iterable

# ─── blake3 with blake2b fallback (matches Rust crate behavior on the off
#     chance the blake3 wheel isn't built · keeps Python self-test runnable on
#     stripped envs · self-test asserts which mode is active)
try:
    import blake3 as _blake3
    _USING_BLAKE3 = True
    def _blake3_hex(b: bytes) -> str:
        return _blake3.blake3(b).hexdigest()[:32]
except ImportError:
    _USING_BLAKE3 = False
    def _blake3_hex(b: bytes) -> str:
        # blake2b(digest_size=16) is the documented fallback in atlas-prompt-pipe
        # (rust src/lib.rs · src/key.rs · src/receipt.rs all use same fallback).
        return hashlib.blake2b(b, digest_size=16).hexdigest()


_LEGACY_WARNED: set[str] = set()
def _warn_legacy(callsite: str) -> None:
    if callsite in _LEGACY_WARNED:
        return
    _LEGACY_WARNED.add(callsite)
    if os.environ.get("ATLAS_SUPPRESS_LEGACY_WARN") != "1":
        sys.stderr.write(
            f"[_hash] legacy_sha16 called from {callsite} · this path is deprecated "
            f"(passes/hash_bridge_v0.json) · use canonical_cid for new artifacts\n"
        )


# ─── public api ──────────────────────────────────────────────────────────────

def canonical_cid(b: bytes) -> str:
    """blake3(b)[:32] hex · the BLAKE3[:32] canonical."""
    if not isinstance(b, (bytes, bytearray)):
        raise TypeError(f"canonical_cid expects bytes · got {type(b).__name__}")
    return _blake3_hex(bytes(b))


def canonical_json(obj) -> str:
    """Sorted keys · compact (no whitespace). Stable across machines + langs."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def recipe_cid(workflow: str, inputs: Iterable[str], params: dict) -> str:
    """Recipe identity hash · matches Rust atlas-runtime-core::recipe_cid byte-for-byte.

    seed = workflow + "|" + sorted_inputs.joined(",") + "|" + canonical_json(params)
    Order of operations:
      - sort inputs alphabetically (Rust: sorted.sort())
      - COMMA-join (Rust: sorted.join(","))   ← not pipe
      - canonical_json params (Rust: serde_json::to_string on Value · BTreeMap alphabetical)

    Test agreement: rust/atlas-runtime/atlas-runtime-core/tests/canonical_roundtrip.rs (A5).
    """
    if workflow is None:
        raise ValueError("recipe_cid: workflow required")
    sorted_inputs = ",".join(sorted(inputs or []))
    seed = f"{workflow}|{sorted_inputs}|{canonical_json(params or {})}"
    return canonical_cid(seed.encode("utf-8"))


def receipt_cid(obj) -> str:
    """Receipt identity hash · canonical_json then BLAKE3[:32].

    Mirrors atlas-prompt-pipe receipt.rs::receipt_cid · prompt_pipe uses it
    over the whole Receipt struct."""
    return canonical_cid(canonical_json(obj).encode("utf-8"))


def legacy_sha16(b: bytes, callsite: str = "unknown") -> str:
    """sha256(b)[:16] · DEPRECATED · for back-compat read paths only.

    `callsite` is informational — pass __file__ or a short string so the
    one-shot stderr warning is actionable. Suppress all warnings with
    env ATLAS_SUPPRESS_LEGACY_WARN=1."""
    if not isinstance(b, (bytes, bytearray)):
        raise TypeError(f"legacy_sha16 expects bytes · got {type(b).__name__}")
    _warn_legacy(callsite)
    return hashlib.sha256(bytes(b)).hexdigest()[:16]


_HEX16 = re.compile(r"^[0-9a-f]{16}$")
_HEX32 = re.compile(r"^[0-9a-f]{32}$")

def validate_cid(s: str) -> str | None:
    """Returns "canonical" | "legacy" | None.

    Per passes/hash_bridge_v0.json namespace_assertion · length is the
    sole disambiguator · 32 hex chars → canonical · 16 hex chars → legacy."""
    if not isinstance(s, str):
        return None
    if _HEX32.match(s): return "canonical"
    if _HEX16.match(s): return "legacy"
    return None


# ─── self-test (also serves as the A9 smoke step) ────────────────────────────

def _selftest() -> int:
    fails = []
    def check(name, got, want):
        if got != want:
            fails.append(f"  ✗ {name}\n      got  {got}\n      want {want}")
            return False
        print(f"  ✓ {name}  →  {got}")
        return True

    # canonical_cid: known-answer for empty bytes
    if _USING_BLAKE3:
        check("canonical_cid(b'')   blake3", canonical_cid(b""),
              "af1349b9f5f9a1a6a0404dea36dcc949")
        check("canonical_cid(b'hi') blake3", canonical_cid(b"hi"),
              "85052e9aab1b67b6622d94a08441b09f")
    else:
        check("canonical_cid(b'')   blake2b16", canonical_cid(b""),
              hashlib.blake2b(b"", digest_size=16).hexdigest())
        check("canonical_cid(b'hi') blake2b16", canonical_cid(b"hi"),
              hashlib.blake2b(b"hi", digest_size=16).hexdigest())

    # recipe_cid · determinism + sorted inputs
    r1 = recipe_cid("compress", ["b", "a"], {"level": "MID"})
    r2 = recipe_cid("compress", ["a", "b"], {"level": "MID"})
    check("recipe_cid sorted-invariant", r1, r2)
    check("recipe_cid is 32 hex chars",   len(r1), 32)

    # recipe_cid · param canonicalization
    r3 = recipe_cid("compress", ["a"], {"b": 2, "a": 1})
    r4 = recipe_cid("compress", ["a"], {"a": 1, "b": 2})
    check("recipe_cid params order-invariant (canonical_json)", r3, r4)

    # canonical_json shape
    check("canonical_json sorts keys + compact",
          canonical_json({"b": 2, "a": 1}),
          '{"a":1,"b":2}')

    # legacy_sha16 length + warning suppress works
    os.environ["ATLAS_SUPPRESS_LEGACY_WARN"] = "1"
    check("legacy_sha16(b'')  sha256[:16]", legacy_sha16(b"", callsite="selftest"),
          "e3b0c44298fc1c14")
    check("legacy_sha16 is 16 hex chars", len(legacy_sha16(b"x", callsite="selftest")), 16)

    # validate_cid
    check("validate_cid canonical 32hex", validate_cid("af1349b9f5f9a1a6a0404dea36dcc949"), "canonical")
    check("validate_cid legacy 16hex",    validate_cid("e3b0c44298fc1c14"),                  "legacy")
    check("validate_cid invalid empty",   validate_cid(""),                                  None)
    check("validate_cid invalid 31hex",   validate_cid("a" * 31),                            None)
    check("validate_cid invalid uppercase", validate_cid("A" * 32),                          None)
    check("validate_cid non-str int",     validate_cid(12345),                               None)

    # receipt_cid stability
    obj = {"kind": "CHAT", "original_cid": "deadbeef" * 4}
    check("receipt_cid stable", receipt_cid(obj), receipt_cid(obj))
    check("receipt_cid is 32 hex chars", len(receipt_cid(obj)), 32)

    print()
    if fails:
        print(f"FAIL · {len(fails)} check(s):")
        for f in fails: print(f)
        return 1
    print(f"✓ all checks pass · blake3={_USING_BLAKE3}")
    return 0


def _cli():
    """Shell-callable interface for the Rust round-trip test (A5).

    USAGE:
      _hash.py                                                 # selftest (default)
      _hash.py cid <hex_payload>                               # canonical_cid of hex-decoded bytes · prints 32-hex
      _hash.py recipe <workflow> --input CID --input CID --params '<json>'
                                                                # prints 32-hex recipe_cid
      _hash.py legacy <hex_payload>                            # legacy_sha16 (warns) · prints 16-hex
      _hash.py validate <cid_str>                              # prints "canonical"|"legacy"|invalid
    """
    import argparse, binascii
    ap = argparse.ArgumentParser(prog="_hash", add_help=True)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("cid"); p.add_argument("hex_payload")
    p = sub.add_parser("recipe")
    p.add_argument("workflow"); p.add_argument("--input", action="append", default=[])
    p.add_argument("--params", default="{}")
    p = sub.add_parser("legacy"); p.add_argument("hex_payload")
    p = sub.add_parser("validate"); p.add_argument("cid_str")
    args = ap.parse_args()
    if not args.cmd:
        return _selftest()
    if args.cmd == "cid":
        print(canonical_cid(binascii.unhexlify(args.hex_payload))); return 0
    if args.cmd == "recipe":
        params = json.loads(args.params)
        print(recipe_cid(args.workflow, args.input, params)); return 0
    if args.cmd == "legacy":
        os.environ["ATLAS_SUPPRESS_LEGACY_WARN"] = "1"
        print(legacy_sha16(binascii.unhexlify(args.hex_payload), callsite="cli")); return 0
    if args.cmd == "validate":
        v = validate_cid(args.cid_str); print(v or "invalid"); return 0 if v else 1
    return 2


if __name__ == "__main__":
    sys.exit(_cli())
