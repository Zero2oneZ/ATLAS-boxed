"""docs_engine/emit.py — render the human-readable face from the .bb truth.

One flat HTML page per doc: dark theme, no framework, no external resources
(the public face must stand alone — every asset inline). Each page carries
its proof in a header comment:

    <!-- docs-engine v1 | slug: <slug> | bb-cid: <sha256> |
         source-hash: <sha256> | emitted: <iso> | proof: /docs/<slug>/proof -->

The bb-cid is sha256 of the canonical JSON content form (watch.bb_cid) —
same content, same cid, no swap. The proof endpoint (wired on the public
server, spec build-order step 3) returns the cid + chain link proving this
face came from that .bb.

Writes are atomic (tmp file + os.replace): the public face swaps whole or
not at all.

Stdlib only.
"""
from __future__ import annotations

import html
import os
import time
from pathlib import Path

VERSION = "docs-engine v1"

_CSS = """
:root { --bg:#0b0e14; --panel:#121722; --ink:#d7dee9; --dim:#7d8aa0;
        --line:#232c3d; --accent:#5eead4; --warn:#fbbf24; --bad:#f87171; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink);
       font:15px/1.55 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
main { max-width: 960px; margin: 0 auto; padding: 2.5rem 1.25rem 4rem; }
h1 { font-size:1.5rem; margin:0 0 .25rem; color:var(--accent); font-weight:600; }
h2 { font-size:1.05rem; margin:2rem 0 .6rem; color:var(--ink);
     border-bottom:1px solid var(--line); padding-bottom:.35rem; }
.sub { color:var(--dim); font-size:.85rem; margin-bottom:1.75rem; }
.panel { background:var(--panel); border:1px solid var(--line);
         border-radius:8px; padding:.9rem 1.1rem; margin:.8rem 0; }
.kv { display:grid; grid-template-columns:180px 1fr; gap:.2rem .9rem; }
.kv dt { color:var(--dim); } .kv dd { margin:0; word-break:break-all; }
table { width:100%; border-collapse:collapse; margin:.6rem 0; font-size:.86rem; }
th, td { text-align:left; padding:.4rem .6rem; border-bottom:1px solid var(--line); }
th { color:var(--dim); font-weight:600; }
td.num, th.num { text-align:right; }
.ok { color:var(--accent); } .warn { color:var(--warn); } .bad { color:var(--bad); }
.dim { color:var(--dim); }
.mono { word-break:break-all; font-size:.8rem; }
a { color:var(--accent); }
.proof { margin-top:2.5rem; font-size:.82rem; color:var(--dim);
         border-top:1px solid var(--line); padding-top:1rem; }
"""

_TITLES = {
    "fleet_manifest": "ATLAS Gateway Fleet",
    "genesis_chain": "Genesis Hash Chain",
    "nixflix_dags": "NIxFlix Workflow DAGs",
    "novelty_corpus": "Novelty Corpus",
}


def _esc(x) -> str:
    return html.escape("" if x is None else str(x))


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _short(h: str, n: int = 12) -> str:
    return h[:n] if h else "—"


# ── per-source bodies ────────────────────────────────────────────────────────

def _body_fleet_manifest(d: dict) -> str:
    tiers = d.get("tiers", {})
    tier_rows = "".join(
        f"<tr><td>Tier {_esc(t)}</td><td class='num'>{len(names)}</td>"
        f"<td class='dim'>{_esc(', '.join(names))}</td></tr>"
        for t, names in sorted(tiers.items()))
    svc_rows = "".join(
        f"<tr><td>{_esc(s.get('name'))}</td>"
        f"<td class='num'>{_esc(s.get('port') if s.get('port') is not None else '—')}</td>"
        f"<td class='num'>{_esc(s.get('tier'))}</td>"
        f"<td>{_esc(s.get('kind'))}</td>"
        f"<td class='dim'>{_esc(s.get('cwd'))}</td></tr>"
        for s in d.get("services", []))
    return f"""
<h2>Summary</h2>
<div class="panel"><dl class="kv">
  <dt>services</dt><dd>{_esc(d.get('service_count'))}</dd>
  <dt>manifest generated</dt><dd>{_esc(d.get('generated_at'))}</dd>
  <dt>source</dt><dd class="mono">{_esc(d.get('path'))}</dd>
</dl></div>
<h2>Tiers</h2>
<table><tr><th>tier</th><th class="num">services</th><th>members</th></tr>{tier_rows}</table>
<h2>Services</h2>
<table><tr><th>name</th><th class="num">port</th><th class="num">tier</th>
<th>kind</th><th>cwd</th></tr>{svc_rows}</table>"""


def _body_genesis_chain(d: dict) -> str:
    if not d.get("present"):
        return ("<div class='panel'><span class='warn'>chain database not "
                "present</span> — <span class='mono'>"
                + _esc(d.get("path")) + "</span></div>")
    root_rows = "".join(
        "<tr>"
        f"<td class='mono'>{_esc(_short(r.get('genesis_hash') or ''))}…</td>"
        f"<td class='num'>{_esc(r.get('links'))}</td>"
        f"<td class='mono'>{_esc(_short(r.get('tip') or ''))}…</td>"
        f"<td>{_verdict(r.get('verify'))}</td>"
        f"<td class='dim'>{_esc(_iso(r['last_at'])) if r.get('last_at') else '—'}</td>"
        "</tr>"
        for r in d.get("roots", []))
    return f"""
<h2>Summary</h2>
<div class="panel"><dl class="kv">
  <dt>chain links</dt><dd>{_esc(d.get('total_links'))}</dd>
  <dt>genesis roots</dt><dd>{len(d.get('roots', []))}</dd>
  <dt>checkpoints</dt><dd>{_esc(d.get('checkpoints'))}</dd>
  <dt>proofs</dt><dd>{_esc(d.get('proofs'))}</dd>
  <dt>source</dt><dd class="mono">{_esc(d.get('path'))}</dd>
</dl></div>
<h2>Chains</h2>
<table><tr><th>genesis</th><th class="num">links</th><th>tip</th>
<th>verify</th><th>last link</th></tr>{root_rows}</table>"""


def _verdict(v) -> str:
    if not v:
        return "<span class='dim'>—</span>"
    if v.get("ok"):
        return f"<span class='ok'>ok</span> <span class='dim'>({_esc(v.get('links_verified'))} links)</span>"
    return f"<span class='bad'>FAIL</span> <span class='dim'>{_esc(v.get('error'))}</span>"


def _body_nixflix_dags(d: dict) -> str:
    if not d.get("present"):
        return ("<div class='panel'><span class='warn'>DAG directory not "
                "present</span> — <span class='mono'>"
                + _esc(d.get("dir")) + "</span></div>")
    rows = "".join(
        f"<tr><td>{_esc(g.get('id'))}</td><td>{_esc(g.get('name', '—'))}</td>"
        f"<td>{_esc(g.get('kind', '—'))}</td><td>{_esc(g.get('stage', '—'))}</td>"
        f"<td class='dim'>{_esc(g.get('version', '—'))}</td></tr>"
        for g in d.get("dags", []))
    return f"""
<h2>Summary</h2>
<div class="panel"><dl class="kv">
  <dt>workflow DAGs</dt><dd>{_esc(d.get('count'))}</dd>
  <dt>source</dt><dd class="mono">{_esc(d.get('dir'))}</dd>
</dl></div>
<h2>DAGs</h2>
<table><tr><th>id</th><th>name</th><th>kind</th><th>stage</th>
<th>version</th></tr>{rows}</table>"""


def _body_novelty_corpus(d: dict) -> str:
    if not d.get("present"):
        return ("<div class='panel'><span class='warn'>corpus not initialized</span>"
                " — <span class='mono'>" + _esc(d.get("path")) + "</span>"
                "<div class='dim'>the corpus fills as works enter through "
                "novelty/score.py; this face swaps the moment it does.</div></div>")
    kinds = "".join(
        f"<tr><td>{_esc(k)}</td><td class='num'>{n}</td></tr>"
        for k, n in sorted(d.get("by_kind", {}).items()))
    recent = "".join(
        f"<tr><td class='mono'>{_esc(_short(r.get('work_id') or '', 8))}…</td>"
        f"<td>{_esc(r.get('kind'))}</td>"
        f"<td class='num'>{_esc(round(r['novelty'], 4) if isinstance(r.get('novelty'), (int, float)) else '—')}</td>"
        f"<td class='dim'>{_esc(_iso(r['created_at'])) if r.get('created_at') else '—'}</td></tr>"
        for r in d.get("recent", []))
    avg = d.get("avg_novelty")
    return f"""
<h2>Summary</h2>
<div class="panel"><dl class="kv">
  <dt>works</dt><dd>{_esc(d.get('works'))}</dd>
  <dt>avg novelty</dt><dd>{_esc(round(avg, 4) if isinstance(avg, (int, float)) else '—')}</dd>
  <dt>source</dt><dd class="mono">{_esc(d.get('path'))}</dd>
</dl></div>
<h2>By kind</h2>
<table><tr><th>kind</th><th class="num">works</th></tr>{kinds}</table>
<h2>Recent works</h2>
<table><tr><th>work</th><th>kind</th><th class="num">novelty</th>
<th>entered</th></tr>{recent}</table>"""


_BODIES = {
    "fleet_manifest": _body_fleet_manifest,
    "genesis_chain": _body_genesis_chain,
    "nixflix_dags": _body_nixflix_dags,
    "novelty_corpus": _body_novelty_corpus,
}


# ── the page ─────────────────────────────────────────────────────────────────

def render_doc(slug: str, snapshot, emitted_at: float = None) -> str:
    """Render one doc's face. `snapshot` is a watch.Snapshot (anything with
    .slug/.source_hash/.cid/.data/.error works)."""
    ts = emitted_at if emitted_at is not None else time.time()
    title = _TITLES.get(slug, slug.replace("_", " ").title())
    body_fn = _BODIES.get(slug)
    body = body_fn(snapshot.data) if body_fn else (
        f"<div class='panel dim'>no renderer for {_esc(slug)}</div>")
    if snapshot.error:
        body = (f"<div class='panel bad'>source read error: {_esc(snapshot.error)}</div>"
                + body)
    comment = (f"{VERSION} | slug: {slug} | bb-cid: {snapshot.cid} | "
               f"source-hash: {snapshot.source_hash} | emitted: {_iso(ts)} | "
               f"proof: /docs/{slug}/proof")
    return f"""<!DOCTYPE html>
<!-- {comment} -->
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(title)} · ATLAS docs</title>
<style>{_CSS}</style>
</head>
<body>
<main>
<h1>{_esc(title)}</h1>
<div class="sub">rendered from live system state · {_esc(_iso(ts))} ·
bb-cid <span class="mono">{_esc(_short(snapshot.cid))}…</span></div>
{body}
<div class="proof">
This page is the human-readable face of a .bb content-addressed truth.<br>
bb-cid <span class="mono">{_esc(snapshot.cid)}</span><br>
source-hash <span class="mono">{_esc(snapshot.source_hash)}</span><br>
proof endpoint <a href="/docs/{_esc(slug)}/proof">/docs/{_esc(slug)}/proof</a>
 · regenerated automatically when the source drifts — never hand-edited.
</div>
</main>
</body>
</html>
"""


def write_doc(out_dir: Path, slug: str, html_text: str) -> Path:
    """Atomic swap: write tmp, os.replace over the old face. Whole or not at all."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{slug}.html"
    tmp = out_dir / f".{slug}.html.tmp"
    tmp.write_text(html_text)
    os.replace(tmp, dest)
    return dest
