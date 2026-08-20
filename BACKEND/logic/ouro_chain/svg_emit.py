# ouro_chain/svg_emit.py — Render ouro chain pieces as SVG·.bb typed-layer document
# Each piece becomes a card with data-z (depth) + data-color (OKLCH by kind).
# The browser loads the SVG, the client composites layers, filters, expands.
# Server only emits the structured SVG. Rendering = client-side.

import hashlib
from pathlib import Path
from datetime import datetime, timezone

SVGNS = "http://www.w3.org/2000/svg"
ATLASNS = "https://nixstring/atlas"

# Piece kind → OKLCH color (lightness, chroma, hue)
_KIND_COLORS = {
    "job_start":   (0.85, 0.08, 200),  # blue
    "stdout":      (0.82, 0.06, 220),  # cyan-blue
    "created":     (0.80, 0.10, 145),  # green
    "modified":    (0.78, 0.09,  95),  # yellow-green
    "deleted":     (0.75, 0.11,  30),  # red
    "job_end":     (0.88, 0.05, 250),  # purple
}

def _oklch(kind: str) -> str:
    l, c, h = _KIND_COLORS.get(kind, (0.80, 0.05, 200))
    return f"oklch({l:.2f} {c:.3f} {h:.0f})"

def _stroke_color(kind: str) -> str:
    l, c, h = _KIND_COLORS.get(kind, (0.80, 0.05, 200))
    return f"oklch({l-0.15:.2f} {c+0.02:.3f} {h:.0f})"

def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")

def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def emit_ouro_svg(pieces: list[dict], chain_id: str = "ouro", view_w: int = 800, view_h: int = 1200) -> str:
    """
    Emit an ouro chain as a stacked SVG·.bb document.
    Each piece is a card at increasing z-depth.
    The browser composites client-side.
    """
    card_w = 720
    card_h = 160
    gap = 20
    start_y = 40

    parts = [
        f'<svg xmlns="{SVGNS}" xmlns:atlas="{ATLASNS}" '
        f'viewBox="0 0 {view_w} {view_h}" data-type="ouro-chain-svg" data-chain="{_esc(chain_id)}">',
        f'  <defs>',
        f'    <style>',
        f'      .ouro-card {{ font-family: "SF Mono", monospace; font-size: 12px; }}',
        f'      .ouro-title {{ font-size: 13px; font-weight: bold; fill: #c0d6e4; }}',
        f'      .ouro-meta {{ font-size: 10px; fill: #6b8fa3; }}',
        f'      .ouro-body {{ font-size: 11px; fill: #8cebf8; }}',
        f'      .ouro-diff {{ font-size: 9px; fill: #c0d6e4; }}',
        f'    </style>',
        f'  </defs>',
        f'  <rect x="0" y="0" width="{view_w}" height="{view_h}" fill="#0b0f14"/>',
    ]

    # Background title
    parts.append(f'  <text x="20" y="24" class="ouro-title" fill="#8cebf8">'
                 f'Ouro Chain: {_esc(chain_id)}</text>')

    for i, piece in enumerate(pieces):
        z = i * 10
        y = start_y + i * (card_h + gap)
        kind = piece.get("kind", "unknown")
        color = _oklch(kind)
        stroke = _stroke_color(kind)
        pid = f"piece-{i}"

        # Card background rect (depth layer)
        parts.append(
            f'  <g class="depth" data-z="{z}" data-color="{color}" data-kind="{kind}" '
            f'       data-piece="{pid}" transform="translate(40, {y})">'
        )

        # Card body
        parts.append(
            f'    <rect x="0" y="0" width="{card_w}" height="{card_h}" '
            f'rx="8" fill="rgba(11,15,20,0.9)" stroke="{stroke}" stroke-width="1.5" '
            f'data-z="{z}" data-color="{color}"/>'
        )

        # Left color bar
        parts.append(
            f'    <rect x="0" y="0" width="6" height="{card_h}" rx="3" '
            f'fill="{color}" data-z="{z+1}" data-color="{color}"/>'
        )

        # Piece number badge
        parts.append(
            f'    <rect x="10" y="8" width="50" height="16" rx="4" '
            f'fill="rgba(107,143,163,0.2)" data-z="{z+1}"/>'
        )
        parts.append(
            f'    <text x="15" y="20" class="ouro-meta" data-z="{z+2}">'
            f'#{i+1} {kind.upper()}</text>'
        )

        # Content based on kind
        if kind == "job_start":
            parts.append(f'    <text x="70" y="20" class="ouro-title" data-z="{z+2}">'
                        f'Agent: {_esc(piece.get("agent_id", "?"))}</text>')
            parts.append(f'    <text x="70" y="38" class="ouro-meta" data-z="{z+2}">'
                        f'Jurisdiction: {_esc(piece.get("jurisdiction", "?"))}</text>')
            parts.append(f'    <text x="70" y="54" class="ouro-body" data-z="{z+2}">'
                        f'Task: {_esc(piece.get("task", "?"))[:60]}</text>')
            parts.append(f'    <text x="70" y="70" class="ouro-meta" data-z="{z+2}">'
                        f'Model: {_esc(piece.get("model", "?"))}</text>')

        elif kind == "stdout":
            output = piece.get("output", "")
            lines = output.splitlines()[:6]
            for li, line in enumerate(lines):
                parts.append(f'    <text x="15" y="{30 + li*14}" class="ouro-body" data-z="{z+2}">'
                            f'{_esc(line[:90])}</text>')
            if len(output.splitlines()) > 6:
                parts.append(f'    <text x="15" y="{30 + 6*14}" class="ouro-meta" data-z="{z+2}">'
                            f'... ({len(output.splitlines())} lines total)</text>')
            parts.append(f'    <text x="15" y="{card_h-10}" class="ouro-meta" data-z="{z+2}">'
                        f'Exit: {piece.get("exit_code", "?")} | Elapsed: {piece.get("elapsed_seconds", "?")}s</text>')

        elif kind == "created":
            parts.append(f'    <text x="15" y="28" class="ouro-title" fill="#4ade80" data-z="{z+2}">'
                        f'+ CREATED</text>')
            parts.append(f'    <text x="15" y="46" class="ouro-body" data-z="{z+2}">'
                        f'{_esc(piece.get("file", "?"))}</text>')
            parts.append(f'    <text x="15" y="62" class="ouro-meta" data-z="{z+2}">'
                        f'{piece.get("lines", "?")} lines | hash: {_esc(piece.get("sha256", "?")[:16])}</text>')
            ctx = piece.get("context", "")
            lines = ctx.splitlines()[:4]
            for li, line in enumerate(lines):
                parts.append(f'    <text x="15" y="{80 + li*12}" class="ouro-diff" data-z="{z+2}">'
                            f'{_esc(line[:90])}</text>')

        elif kind == "modified":
            parts.append(f'    <text x="15" y="28" class="ouro-title" fill="#ffd93d" data-z="{z+2}">'
                        f'~ MODIFIED</text>')
            parts.append(f'    <text x="15" y="46" class="ouro-body" data-z="{z+2}">'
                        f'{_esc(piece.get("file", "?"))}</text>')
            parts.append(f'    <text x="15" y="62" class="ouro-meta" data-z="{z+2}">'
                        f'+{piece.get("lines_added", "?")} / -{piece.get("lines_removed", "?")} | '
                        f'{_esc(piece.get("sha256_before", "?")[:8])}→{_esc(piece.get("sha256_after", "?")[:8])}</text>')
            diff = piece.get("diff", "")
            lines = diff.splitlines()[:3]
            for li, line in enumerate(lines):
                col = "#4ade80" if line.startswith("+") else "#ff6b6b" if line.startswith("-") else "#6b8fa3"
                parts.append(f'    <text x="15" y="{80 + li*12}" class="ouro-diff" fill="{col}" data-z="{z+2}">'
                            f'{_esc(line[:85])}</text>')

        elif kind == "deleted":
            parts.append(f'    <text x="15" y="28" class="ouro-title" fill="#ff6b6b" data-z="{z+2}">'
                        f'− DELETED</text>')
            parts.append(f'    <text x="15" y="46" class="ouro-body" data-z="{z+2}">'
                        f'{_esc(piece.get("file", "?"))}</text>')
            parts.append(f'    <text x="15" y="62" class="ouro-meta" data-z="{z+2}">'
                        f'Was {piece.get("lines_before", "?")} lines | hash: {_esc(piece.get("sha256_before", "?")[:16])}</text>')

        elif kind == "job_end":
            parts.append(f'    <text x="15" y="28" class="ouro-title" fill="#c9a227" data-z="{z+2}">'
                        f'✦ JOB COMPLETE</text>')
            parts.append(f'    <text x="15" y="46" class="ouro-meta" data-z="{z+2}">'
                        f'Files changed: {piece.get("files_changed", "?")} | '
                        f'Exit: {piece.get("exit_code", "?")}</text>')
            if piece.get("ended_at"):
                parts.append(f'    <text x="15" y="62" class="ouro-meta" data-z="{z+2}">'
                            f'Ended: {_esc(piece["ended_at"][:19])}</text>')

        # Close card group
        parts.append(f'  </g>')

    # Close SVG
    parts.append(f'</svg>')
    return "\n".join(parts)


def emit_interactive_svg(pieces: list[dict], chain_id: str = "ouro") -> str:
    """
    Emit an SVG with embedded client-side JavaScript for interactive filtering,
    expansion, and "training" (re-sorting by agent, kind, or time).
    """
    base_svg = emit_ouro_svg(pieces, chain_id)

    # Inject a script block before </svg>
    script = f'''
  <script type="text/javascript">
  <![CDATA[
  // Ouro Chain client-side renderer & trainer
  (function() {{
    const svg = document.querySelector('svg[data-type="ouro-chain-svg"]');
    if (!svg) return;
    const cards = Array.from(svg.querySelectorAll('g[data-piece]'));
    const state = {{ filter: 'all', sort: 'depth', expanded: new Set() }};

    function render() {{
      cards.forEach((card, i) => {{
        const kind = card.getAttribute('data-kind');
        const visible = state.filter === 'all' || state.filter === kind;
        card.style.display = visible ? 'block' : 'none';
        // Re-stack based on sort
        if (state.sort === 'depth') {{
          card.setAttribute('transform', card.getAttribute('transform').replace(/translate\\([^\\)]+\\)/, `translate(40, ${{40 + i * 180}})`));
        }}
      }});
    }}

    // Click to expand/collapse
    cards.forEach(card => {{
      card.style.cursor = 'pointer';
      card.addEventListener('click', () => {{
        const pid = card.getAttribute('data-piece');
        if (state.expanded.has(pid)) {{
          state.expanded.delete(pid);
          card.querySelector('rect').setAttribute('height', '160');
        }} else {{
          state.expanded.add(pid);
          card.querySelector('rect').setAttribute('height', '240');
        }}
      }});
    }});

    // Expose controls to window for console use
    window.ouroChain = {{
      filter: (k) => {{ state.filter = k; render(); }},
      sortBy: (s) => {{ state.sort = s; render(); }},
      expandAll: () => {{ cards.forEach(c => state.expanded.add(c.getAttribute('data-piece'))); }},
      collapseAll: () => {{ state.expanded.clear(); }},
      state: () => state,
    }};

    console.log('[ouro-chain] Loaded. Use ouroChain.filter("created") / ouroChain.sortBy("depth")');
  }})();
  ]]>
  </script>
'''
    return base_svg.replace('</svg>', script + '\n</svg>')
