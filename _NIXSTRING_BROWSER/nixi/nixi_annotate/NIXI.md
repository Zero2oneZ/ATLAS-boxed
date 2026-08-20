# NIXI · Annotation Lock-in (ATH-MaaS)
*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-27*

## Purpose

Cache **annotation bindings** between a document (LaTeX/notes) and a targeted web
element. When the user writes a note in their doc about a button on a web page,
the note **locks into the element** — survives page refreshes, redesigns, and
DOM drift — and re-attaches itself when the same element reappears anywhere
the browser is pointed at it.

The lock-in is the **ATH-MaaS** (Annotation-Threaded-Hash / Memory-as-a-Service)
layer: every element gets a `{text, bbox, visual_hash, src_hash}` signature
extracted via local Ollama VLM (`qwen3-vl:2b`) or OCR (`glm-ocr:latest`). Notes
bind to the signature, not to the live DOM, so the note re-resolves when
`nixi_div` detects drift.

## Instruction set

### 1. Sign an element
```
SIGN(iframe_snapshot, selector) → {
  ocr_text: string,
  bbox: {x, y, w, h},
  visual_hash: blake2b16(ocr_text + bbox),
  src_hash: blake2b16(page_textContent),
  captured_at: iso8601
}
```
- Called when the user clicks an element inside the Browse pane.
- Captures the element via `iframe.contentDocument.querySelector(selector)` if
  same-origin, otherwise via a CDP screenshot + `qwen3-vl:2b` element-level OCR.
- Persisted to `page_signatures` table in `stores/nixi_annotate.sqlite`.
- DCC: emits `kind=page_signature` claim with `{url, selector, visual_hash, who, what, why, where_loc, when_iso}`.

### 2. Attach a note to a signature
```
ATTACH(doc_id, block_id, target_url, signature_id, who, what, why) → annotation_id
```
- Inserts a row into `annotations` with `kind='annotation'`, `state='IS__'`
  (per doc_pipeline `GuiRecord.state` vocabulary — "IS true", as opposed to
  `BECM` becoming / `ISNT` not-yet-true).
- Inserts a `\begin{annotate}{url=..., selector=..., signature=...} ... \end{annotate}`
  block into the Monaco editor at the cursor position.
- DCC: emits `kind=annotation` claim with full 5W body.

### 3. Navigate + rehydrate
```
NAVIGATE(doc_id, target_url) → {
  matching_signature: signature_row,
  rehydrated: bool,
  drift_score: float
}
```
- Loads the target URL into the Browse iframe (allowlist-gated — see §5).
- Calls `nixi_div` to capture a fresh `SNAPSHOT_SIG` and compare against the
  cached one. If `drift_score > 0.3`, triggers `REHYDRATE`.
- `REHYDRATE(url, old_signature)` → OCR+VLM scan of the new page, returns the
  candidate element whose `visual_hash` matches OR whose `ocr_text` similarity
  > 0.85. The matching element is scrolled into view + highlighted with a
  purple outline (the same `#bb-focus` style `nixi_focus` uses).
- DCC: emits `kind=lock_in_rehydrated` claim with `{old_signature_id, new_signature_id, drift_score, when_iso}`.

### 4. PDF form-line extraction
```
PDF_EXTRACT(pdf_path) → [
  { page, field_name, field_value, bbox }
]
```
- Uses `fitz.Page.widgets()` for AcroForm fields + `page.get_text("dict")["blocks"]`
  for line geometry.
- DCC: emits `kind=pdf_form_extracted` claim with `{pdf_path, field_count, page_count}`.

### 5. Domain allowlist
```
DOMAIN_ADD(domain, added_by, dcc_claim_id) → { status: 'pending' }
```
- User-added domains are NOT immediately accepted. They emit a DCC
  `kind=domain_add_request` claim with `{domain, added_by, when_iso}`.
- A second process (or human via DCC review) sets `status='approved'` on the
  claim, which causes the nixi_annotate page to fetch the new allowlist and
  add the regex.

The built-in allowlist is hardcoded in `FRONTEND/web/nixi_annotate.html`:
```
ALLOWED = [
  /^https?:\/\/([\w-]+\.)?nixstring\.com/,
  /^https?:\/\/([\w-]+\.)?3xonnel\.com/,
  /^https?:\/\/([\w-]+\.)?lennoxrisk\.com/,
  /^https?:\/\/([\w-]+\.)?homerender3d\.com/,
  /^https?:\/\/([\w-]+\.)?github\.io/,
  /^https?:\/\/localhost(:\d+)?\//,
  /^https?:\/\/127\.0\.0\.1(:\d+)?\//,
]
```

## Annotation block grammar

In the LaTeX doc (Monaco pane), annotation blocks are first-class:
```latex
\begin{annotate}{url="https://nixstring.com/intake", selector="#submit-btn", signature="abc123", state="IS__"}
This button triggers the intake submit. The carrier portal here routes to EZLynx.
\end{annotate}
```

The parser (in `BACKEND/logic/nixi_annotate/parser.py`, future work) walks the
doc, indexes every `\begin{annotate}` block, and emits:
- a row in `annotations` keyed by `block_id = hash(url+selector+line_no)`
- a DCC `kind=annotation` claim if the block is new or `kind=state` if it's
  been edited (state transition: `ISNT → BECM → IS__`)

## Automation hooks

| Trigger | Action |
|---------|--------|
| User clicks element in Browse pane | `SIGN` → emit `kind=page_signature` claim |
| User types `\begin{annotate}{...}` block | `ATTACH` → emit `kind=annotation` claim |
| User navigates Browse to a new URL | `NAVIGATE` → if drift > 0.3, `REHYDRATE` → emit `kind=lock_in_rehydrated` claim |
| User opens a PDF in PDF pane | `PDF_EXTRACT` → emit `kind=pdf_form_extracted` claim |
| User clicks a PDF form field | `SPAWN_INTAKE` → POST to `nixstring_intake :7831` (or stub if not built) → emit `kind=state` claim |
| User types a domain not in allowlist | `DOMAIN_ADD` → emit `kind=domain_add_request` claim (status='pending') |
| DCC claim `domain_add_request` → status='approved' | Page polls, fetches new allowlist, adds regex |

## Cross-links
- [[nixi_focus]] — every annotation is an anchor on a target element.
- [[nixi_instructions]] — the navigation sequence (sign → attach → navigate → rehydrate) is a replayable graph.
- [[nixi_div]] — detects when the target page mutates; triggers REHYDRATE.
- [[nixi_mix]] — cross-tab synthesis: if the user has the same doc open in two tabs targeting the same site, mix the annotations.
- [[doc_pipeline]] — `GuiRecord.variant` + `GuiRecord.state` (BECM/ISNT/IS__) is the labeling vocabulary we adopt.

## Hash
- `NIXI.md` sha: *(computed at render time)*
- Render target: `BACKEND/db/nixstring/nixi_annotate_graph.json`