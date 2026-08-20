"""doc.bb record codec — pack/unpack the 136-byte GuiRecord with doc-domain meaning.

Mirrors `gently/docs/files/compile_bb.py` byte-for-byte so a doc.bb is a valid GBB1
file readable by the same tools. The ONLY difference is convention: for docs,
`x,y,w,h` carry bbox left/top/right/bottom (normalized [0,1000)), `depth` is the page
number, `variant` is the label, `state` is the temporal state, `flags` bits 8-15 hold
confidence, and `transitions` are L4→L3 projection edges.

Canonical hashing is BLAKE3 (matches calc.bb / DOOM crystal / compile_bb.py). If blake3
is not installed we fall back to hashlib.blake2b so this module imports anywhere — but
records emitted without blake3 are DEV-ONLY (same layout, non-canonical id/parent hashes).
Install `blake3>=0.4` for GBB1-canonical cross-system interop.

See SCHEMA_DOC_RECORD.md for the full field mapping and the L0–L4 law.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

RECORD_SIZE = 136
HEADER_SIZE = 16
MAGIC = b"GBB1"
VERSION = 1
ZERO16 = b"\x00" * 16

# gui.bb flag bits (low 5) — reused unchanged.
FLAG_BITS = {"V": 1 << 0, "I": 1 << 1, "F": 1 << 2, "H": 1 << 3, "R": 1 << 4}
CONF_SHIFT = 8          # confidence occupies bits 8-15 of flags
CONF_MASK = 0xFF

# doc-domain enums
KINDS = ("NODE", "ROWX", "ELEM")                       # page / block / field
STATES = ("BECM", "ISNT", "IS__")                      # awaiting / discarded / committed (Note 24)
# canonical label vocab (variant, 8 ASCII) — extensible
LABELS = ("pol_num", "named_in", "eff_date", "carrier", "limit", "endorse",
          "table", "formula", "para", "img_reg")

try:
    from blake3 import blake3 as _b3  # type: ignore
    _HAS_BLAKE3 = True
    def _h16(label: str) -> bytes:
        if not label or label == "ROOT":
            return ZERO16
        return _b3(label.encode("utf-8")).digest()[:16]
    def _crystal(blob: bytes) -> str:
        return _b3(blob).hexdigest()[:16]
except Exception:
    import hashlib
    _HAS_BLAKE3 = False
    def _h16(label: str) -> bytes:
        if not label or label == "ROOT":
            return ZERO16
        return hashlib.blake2b(label.encode("utf-8"), digest_size=16).digest()
    def _crystal(blob: bytes) -> str:
        return hashlib.blake2b(blob, digest_size=16).hexdigest()[:32]


def _h4(label: str) -> bytes:
    """4-byte BLAKE3 prefix — MUST be a prefix of _h16 (the schema defines
    transitions as a prefix of the 16-byte id hash). Deriving it from _h16 keeps
    id[:4] == transition consistent under both the blake3 canonical path and the
    blake2 dev fallback (blake2b parameterizes by digest_size, so a standalone
    digest_size=4 hash would NOT match _h16[:4])."""
    return _h16(label)[:4]


def _pad(s: str, n: int) -> bytes:
    b = s.encode("ascii", errors="replace")[:n]
    return b + b"\x00" * (n - len(b))


def _parse_flags(s: str, confidence: int = 0) -> int:
    flags = sum(FLAG_BITS.get(ch, 0) for ch in (s or ""))
    return flags | ((confidence & CONF_MASK) << CONF_SHIFT)


# ── pack ────────────────────────────────────────────────────────────────────
@dataclass
class DocRecord:
    id: str
    parent: str
    kind: str               # NODE / ROWX / ELEM
    variant: str            # label (pol_num, table, …)
    state: str = "BECM"      # BECM / ISNT / IS__
    depth: int = 0           # page number
    order: int = 0           # reading order
    x: int = 0               # bbox left   [0,1000)
    y: int = 0               # bbox top    [0,1000)
    w: int = 0               # bbox right  [0,1000)
    h: int = 0               # bbox bottom [0,1000)
    style: str = ""           # L1 crystal hash label (provenance)
    payload: str = ""          # content hash label
    flags: str = "V"           # low-5 bitfield chars
    confidence: int = 0        # 0-255, packed into flags bits 8-15
    transitions: list[str] = None  # up to 6 source-id labels (L4→L3 edges)

    def __post_init__(self):
        if self.transitions is None:
            self.transitions = []
        if self.kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, got {self.kind!r}")
        if self.state not in STATES:
            raise ValueError(f"state must be one of {STATES}, got {self.state!r}")

    def pack(self) -> bytes:
        trans = [self.transitions[i] if i < len(self.transitions) else "" for i in range(6)]
        body = b"".join([
            _h16(self.id), _h16(self.parent),
            _pad(self.kind, 4), _pad(self.variant, 8), _pad(self.state, 4),
            struct.pack("<HH", self.depth, self.order),
            struct.pack("<iiii", self.x, self.y, self.w, self.h),
            _h16(self.style), _h16(self.payload),
            struct.pack("<I", _parse_flags(self.flags, self.confidence)),
            b"".join(_h4(t) for t in trans),
        ])
        checksum = zlib.crc32(body) & 0xFFFFFFFF
        record = body + struct.pack("<I", checksum) + b"\x00" * 4
        assert len(record) == RECORD_SIZE, f"record {len(record)}B != {RECORD_SIZE}"
        return record


def compile_records(records: list[DocRecord]) -> tuple[bytes, str]:
    """Pack N records into a GBB1 blob + return (blob, crystal_hash)."""
    body = b"".join(r.pack() for r in records)
    header = MAGIC + struct.pack("<III", VERSION, len(records), 0)
    blob = header + body
    return blob, _crystal(blob)


# ── unpack (the renderer reads this) ────────────────────────────────────────
def unpack_record(buf: bytes, offset: int = 0) -> dict:
    """Decode one 136-byte record → dict with doc-domain field names + derived fields."""
    r = buf[offset:offset + RECORD_SIZE]
    if len(r) < RECORD_SIZE:
        raise ValueError("short record")
    (depth, order) = struct.unpack_from("<HH", r, 48)
    (x, y, w, h) = struct.unpack_from("<iiii", r, 52)
    flags, = struct.unpack_from("<I", r, 100)
    trans = [r[104 + i * 4: 104 + i * 4 + 4] for i in range(6)]
    return {
        "id": r[0:16], "parent": r[16:32],
        "kind": r[32:36].rstrip(b"\x00").decode("ascii", "replace"),
        "variant": r[36:44].rstrip(b"\x00").decode("ascii", "replace"),   # label
        "state": r[44:48].rstrip(b"\x00").decode("ascii", "replace"),     # temporal
        "depth": depth, "order": order,                                    # page / reading order
        "bbox": (x, y, w, h),                                              # left/top/right/bottom
        "page": depth,
        "style": r[68:84], "payload": r[84:100],                          # provenance / content
        "flags": flags & 0x1F,
        "confidence": (flags >> CONF_SHIFT) & CONF_MASK,
        "transitions": trans,                                             # L4→L3 source prefixes
        "checksum": struct.unpack_from("<I", r, 128)[0],
    }


def read_blob(blob: bytes) -> dict:
    """Parse a GBB1 file blob → {header, records, crystal}."""
    if blob[:4] != MAGIC:
        raise ValueError(f"not a GBB1 file: {blob[:4]!r}")
    version, count, _ = struct.unpack_from("<III", blob, 4)
    recs = [unpack_record(blob, HEADER_SIZE + i * RECORD_SIZE) for i in range(count)]
    return {"magic": MAGIC, "version": version, "count": count,
            "records": recs, "crystal": _crystal(blob)}


# ── doc authoring helpers ───────────────────────────────────────────────────
def page_node(page_id: str, page: int, crystal: str = "") -> DocRecord:
    return DocRecord(id=page_id, parent="ROOT", kind="NODE", variant="page",
                     state="IS__", depth=page, order=0, style=crystal)


def block_rowx(block_id: str, page_id: str, page: int, order: int, label: str,
               crystal: str = "") -> DocRecord:
    return DocRecord(id=block_id, parent=page_id, kind="ROWX", variant=label,
                     state="BECM", depth=page, order=order, style=crystal)


def field_elem(elem_id: str, block_id: str, page: int, order: int, label: str,
               bbox: tuple[int, int, int, int], confidence: int = 255,
               content: str = "", crystal: str = "") -> DocRecord:
    l, t, r, b = bbox
    return DocRecord(id=elem_id, parent=block_id, kind="ELEM", variant=label,
                     state="BECM", depth=page, order=order, x=l, y=t, w=r, h=b,
                     style=crystal, payload=content, confidence=confidence, flags="VIF")


def projection_elem(proj_id: str, page: int, order: int, label: str,
                    source_ids: list[str], content: str = "") -> DocRecord:
    """An L4 projection node: its transitions[] point to the L3 source bboxes it was
    pulled from. This is the Z2 audit surface — click it, lines light up to sources."""
    return DocRecord(id=proj_id, parent="ROOT", kind="ELEM", variant=label,
                     state="IS__", depth=page, order=order, payload=content,
                     flags="VIF", transitions=source_ids[:6])


HAS_BLAKE3 = _HAS_BLAKE3