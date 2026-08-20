# doc.bb — document L3 nodes as fixed-width state-machine records

*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-27*

> **The law (name it once):** Crystallize once into addressable state → route, don't
> transform → project on demand. Operator holds the crystal, Tenant renders, Principal
> signs. This is the same law as the agent_tui target/expand/resolve loop — a document's
> L3 nodes are *pieces*, L4 projections are *swarms targeting those pieces*.

## The one rule that keeps the architecture from collapsing

> **L2 knows shape and position. L3 knows meaning. L2 never knows what an insurance
> policy is.** If business logic leaks down into L2, or raw parse artifacts leak up into
> L4, the pipeline degenerates back into brittle extraction. Enforce this at the boundary.

## L0–L4 → ATLAS artifacts (extend, don't rebuild)

| Layer | Holds | ATLAS artifact (verified to exist) |
|-------|-------|-----------------------------------|
| L0 Artifact | uploaded PDF/image, immutable, content-hashed | `MEDIA/import/` + `gently/src/content-address.js` |
| L1 Crystal | OvisOCR2 Markdown + per-page bbox manifest, paid once | `gently-crystal` crate + `gently/lib/bb/crystallize.bb` (BLAKE3 seal) |
| L2 Structure | Markdown lifted to a tree, each node carries `@bbox` `@page`; deterministic, reversible, no model | **doc.bb records** (this spec) — `kind=NODE/ROWX/ELEM` |
| L3 Categorization | nodes labeled (tag, don't move); multiple labels + confidence + contradictions allowed; nothing routed | **same doc.bb records**, `variant`=label, `state`=temporal, `flags`=confidence |
| L4 Projection | pulled, never pushed; a query over L3, not a stage in a chain | `transitions[]` edges (projection node → source bboxes); WASM projector (TBD) |

The GPU step (L1) is paid exactly once per document per model version. Everything
above L1 is milliseconds and free forever.

## The record IS the existing 136-byte GuiRecord — no new struct

`doc.bb` inherits the `gui.bb` record law verbatim (`gently/docs/files/SCHEMA_BB_RECORD.md`,
`compile_bb.py`). Same `#[repr(C, packed)]` struct, same `GBB1` header, same
`16 + N×136` file. **Zero new runtime code** — the renderer reads the same record it
already reads for UI; it just draws bbox quads instead of widgets. The interpreter is
Rust; `.bb` is data.

```rust
// UNCHANGED from gui.bb — only the field *conventions* differ for docs.
#[repr(C, packed)]
pub struct GuiRecord {                       // doc-domain meaning
    pub id:         [u8; 16],   // BLAKE3[0..16]  — node address
    pub parent:     [u8; 16],   // BLAKE3[0..16]  — parent node (page→root, field→block)
    pub kind:       [u8; 4],     // b"NODE"=page  b"ROWX"=block  b"ELEM"=field/bbox
    pub variant:    [u8; 8],     // LABEL: pol_num named_in eff_date carrier limit
                                 //         endor table formula para img_region
    pub state:      [u8; 4],     // TEMPORAL (Note 24): b"BECM"=awaiting/observed
                                 //   b"ISNT"=discarded  b"IS__"=committed/verified
    pub depth:      u16,         // PAGE NUMBER (0-indexed)
    pub order:      u16,         // READING ORDER on the page (0-indexed)
    pub x:          i32,         // bbox LEFT   (normalized [0,1000))
    pub y:          i32,         // bbox TOP    (normalized [0,1000))
    pub w:          i32,         // bbox RIGHT  (normalized [0,1000))  — overload of "width"
    pub h:          i32,         // bbox BOTTOM (normalized [0,1000))  — overload of "height"
    pub style:      [u8; 16],    // L1 CRYSTAL HASH — provenance (which parse made this)
    pub payload:    [u8; 16],    // CONTENT HASH — text/latex/table materialized content
    pub flags:      u32,         // bits 0-4: V|I|F|H|R ; bits 8-15: CONFIDENCE (0-255)
    pub transitions:[[u8; 4]; 6],// L4 PROJECTION EDGES — projection node → 6 source bbox ids
    pub checksum:   u32,         // CRC32 over the body
    pub _pad:       [u8; 4],     // align to 136
}
// 16+16+4+8+4+2+2+4+4+4+4+16+16+4+24+4+4 = 136 [EMOJI]
```

## Field conventions for the doc domain

**`kind`** — the document tree reuses the three gui kinds; no new kind:
- `NODE` = a **page** (parent = `ROOT`)
- `ROWX` = a **logical block** — paragraph, table, formula, form-group (parent = page)
- `ELEM` = a **field / bbox leaf** — a labeled value or visual region (parent = block)

**`variant`** (8 ASCII) — the **label**. L3 is "tag, don't move," so this is where meaning
enters, and only here: `pol_num`, `named_in`, `eff_date`, `carrier`, `limit`, `endorse`,
`table`, `formula`, `para`, `img_reg`. Multiple labels on one node = multiple records
sharing `id` with different `variant` (allowed; nothing coerced).

**`state`** (4 ASCII, Note 26 trinary) — the **temporal state** (Note 24):
- `BECM` = awaiting transformation / observed, not yet committed (the middle state)
- `ISNT` = discarded / contradicted
- `IS__` = committed / verified

**`depth`** u16 = page number. **`order`** u16 = reading order on the page.

**`x,y,w,h`** i32 = bbox in OvisOCR2's normalized `[0,1000)` space. `w`/`h` are
**right/bottom** (overload of the gui's width/height). Resolution-independent; the
renderer maps to clip space with one scale: `ndc = bbox/1000 * 2 - 1`.

**`style`** [16] = L1 crystal hash → **provenance**. "Here is the field, here is the parse
that produced it, here is its hash." This is the E&O defense for an insurance agency —
the extraction is always one dereference from the parse that made it.

**`payload`** [16] = content hash (text / LaTeX / table HTML). Materialized on demand;
the record itself never carries raw text.

**`flags`** — low 5 bits reuse the gui bitfield (`V` visible, `I` interactive, `F`
focusable, `H` hardedge, `R` rounded). **Bits 8–15 = confidence (0–255).** Confidence gets
a *redundant* render channel (dashed/thin for low, solid/thick for high) so it reads under
deuteranopia and in a screenshot — never color alone.

**`transitions`** — 6 slots × 4-byte BLAKE3 prefix. This is **the Z2 audit surface**: a
projection (L4) node's `transitions` point to its source bbox nodes. Click an ACORD
output field → lines light up to every source bbox across every page. Nobody selling
extraction pipelines can show this, because they threw the coordinates away at step two.

## File format (unchanged gui.bb container)

```
offset  size  field        value
  0      4    magic        b"GBB1"
  4      4    version u32  1
  8      4    record_count N
 12      4    reserved    0x00000000
```
`file_size == 16 + N × 136`. Crystal hash = `blake3(blob)[:16]` (L1 cache key).

**Canonical hashing is BLAKE3** (matches `calc.bb` / DOOM crystal / `compile_bb.py`).
`bb_record.py` prefers `blake3`; if unavailable it falls back to `hashlib.blake2b` so the
module imports anywhere — but records emitted without `blake3` are **dev-only** and not
GBB1-canonical for cross-system interop. Install `blake3>=0.4` for production.

## Renderer mapping (the vertex buffer is the record itself)

Because `x,y,w,h` are already normalized, the record IS a vertex buffer — `fetch →
ArrayBuffer → Float32Array` views at fixed offsets → `bufferData`. Zero parse, zero copy.

| Z-layer | Source | Draw |
|---------|--------|------|
| Z0 page raster | L0 (PyMuPDF `Matrix(2,2)`, tiled + mipmapped) | texture quad per page |
| Z1 bbox quads | `x,y,w,h` of every `ELEM` | **one instanced draw call** (10k instances = nothing) |
| Z2 projection graph | `transitions[]` of `L4` projection nodes | lines: projection → sources |
| Z3 selectable/editable text | `payload` content | **DOM overlay, never WebGL** |
| Z4 chrome | — | CSS glass |

**Z2 is the money shot.** It makes deferred transformation *auditable*, not just clever.

## What this unblocks

- The **renderer** reads `x,y,w,h,depth,transitions` — fields that exist in this record.
- The **WASM projector** (next step) is a pure function over L3 records emitting L4
  projection records whose `transitions` point back at sources.
- The **agent_tui roadmap** carries document pieces: an L3 node is a piece, an L4
  projection is a swarm targeting pieces. One canvas, one law.

See `bb_record.py` for the pack/unpack codec (mirrors `compile_bb.py`) and
`test_doc_record.py` for the round-trip + a synthetic 2-page-with-projection proof.