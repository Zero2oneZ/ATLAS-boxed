"""gui_behavior/spec.py · turn a behavior board into the artifacts code can consume.

Renderings of the same board:
  markdown_spec() — the handoff doc a developer (or Claude) reads
  card_svg()      — the standalone GUI card: nested squares + arrows
  contract()      — machine-readable nested JSON for codegen / runtime attach
"""

import html

from . import store


def _desc(b):
    """The one description that matters, with older field names folded in."""
    beh = b.get("behavior") or {}
    if beh.get("description"):
        return beh["description"]
    bits = []
    if beh.get("trigger"):
        bits.append(f"on {beh['trigger']}")
    if beh.get("action"):
        bits.append(f"→ {beh['action']}")
    if beh.get("state"):
        bits.append(f"[{beh['state']}]")
    return " ".join(bits)


def _label(b):
    return b.get("label") or b.get("block_id")


def _edge_lines(t):
    byid = {b["block_id"]: b for b in t["blocks"]}
    out = []
    for e in t.get("edges", []):
        a = byid.get(e["from_block"])
        z = byid.get(e["to_block"])
        if not a or not z:
            continue
        lbl = f" *{e['label']}*" if e.get("label") else ""
        out.append(f"- {_label(a)} → {_label(z)}{lbl}")
    return out


def markdown_spec(tid):
    t = store.get_template(tid)
    if not t:
        return None
    lines = [
        f"# {t['name']}",
        "",
        f"*{t['kind']} · v{t['version']} · {len(t['blocks'])} squares · "
        f"{len(t.get('edges', []))} arrows · `{t['template_id']}`*",
        "",
    ]
    if t.get("description"):
        lines += [t["description"], ""]

    lines += ["## Layout — what is inside what", "", "```"]

    def walk(nodes, depth=0):
        for n in nodes:
            d = _desc(n)
            lines.append("  " * depth + f"[{_label(n)}]" + (f"  — {d}" if d else ""))
            walk(n["children"], depth + 1)

    walk(t["tree"])
    lines += ["```", ""]

    edges = _edge_lines(t)
    if edges:
        lines += ["## Arrows — how it moves", ""] + edges + [""]

    refs = [b for b in t["blocks"] if b.get("ref_template")]
    if refs:
        lines += ["## References", ""]
        for b in refs:
            lines.append(f"- {_label(b)} composes template `{b['ref_template']}`")
        lines.append("")

    lines += ["## Geometry", "", "| square | inside | color | x,y | w×h |", "|---|---|---|---|---|"]
    byid = {b["block_id"]: b for b in t["blocks"]}
    for b in t["blocks"]:
        par = byid.get(b.get("parent_id") or "", {}).get("label") or "—"
        lines.append(
            f"| {_label(b)} | {par} | `{b['color']}` | {b['x']},{b['y']} | {b['w']}×{b['h']} |"
        )
    return "\n".join(lines) + "\n"


def contract(tid):
    """Nested JSON contract — what you attach runtime to."""
    t = store.get_template(tid)
    if not t:
        return None

    def node(n):
        return {
            "id": n["block_id"],
            "label": n["label"],
            "description": _desc(n),
            "role": n["role"],
            "color": n["color"],
            "box": {"x": n["x"], "y": n["y"], "w": n["w"], "h": n["h"]},
            "ref_template": n.get("ref_template"),
            "children": [node(c) for c in n["children"]],
        }

    return {
        "template_id": t["template_id"],
        "name": t["name"],
        "kind": t["kind"],
        "version": t["version"],
        "canvas": {"w": t["width"], "h": t["height"]},
        "description": t["description"],
        "tree": [node(n) for n in t["tree"]],
        "arrows": [
            {"from": e["from_block"], "to": e["to_block"], "label": e.get("label", "")}
            for e in t.get("edges", [])
        ],
    }


# ── arrow geometry ───────────────────────────────────────────────────
def _center(b):
    return (b["x"] + b["w"] / 2.0, b["y"] + b["h"] / 2.0)


def _edge_point(b, tx, ty):
    """Where the line from this box's center toward (tx,ty) exits the box."""
    cx, cy = _center(b)
    dx, dy = tx - cx, ty - cy
    if dx == 0 and dy == 0:
        return cx, cy
    hw, hh = b["w"] / 2.0, b["h"] / 2.0
    sx = hw / abs(dx) if dx else float("inf")
    sy = hh / abs(dy) if dy else float("inf")
    s = min(sx, sy)
    return cx + dx * s, cy + dy * s


def card_svg(tid, with_labels=True):
    """Standalone GUI card: nested colored squares + arrows, portable SVG."""
    t = store.get_template(tid)
    if not t:
        return None
    W, H = t["width"], t["height"]
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">',
        '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
        'markerHeight="7" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z" fill="#c9d3e0"/></marker></defs>',
        f'<rect width="{W}" height="{H}" fill="#0d1117"/>',
    ]

    def draw(nodes, depth=0):
        for n in nodes:
            parts.append(
                f'<rect x="{n["x"]}" y="{n["y"]}" width="{n["w"]}" height="{n["h"]}" rx="6" '
                f'fill="{html.escape(n["color"])}" fill-opacity="{max(0.10, 0.40 - depth * 0.08):.2f}" '
                f'stroke="{html.escape(n["color"])}" stroke-width="2"/>'
            )
            if with_labels and n["label"]:
                parts.append(
                    f'<text x="{n["x"] + 8}" y="{n["y"] + 18}" font-family="monospace" '
                    f'font-size="12" fill="{html.escape(n["color"])}">'
                    f"{html.escape(n['label'])}</text>"
                )
            d = _desc(n)
            if with_labels and d:
                # wrap the description into the square
                chars = max(8, int((n["w"] - 16) / 6))
                words, line, out = d.split(), "", []
                for w in words:
                    if len(line) + len(w) + 1 > chars:
                        out.append(line)
                        line = w
                    else:
                        line = (line + " " + w).strip()
                    if len(out) >= 4:
                        break
                if line and len(out) < 5:
                    out.append(line)
                for i, ln in enumerate(out):
                    parts.append(
                        f'<text x="{n["x"] + 8}" y="{n["y"] + 33 + i * 12}" font-family="monospace" '
                        f'font-size="10" fill="#9aa4b2">{html.escape(ln)}</text>'
                    )
            draw(n["children"], depth + 1)

    draw(t["tree"])

    byid = {b["block_id"]: b for b in t["blocks"]}
    for e in t.get("edges", []):
        a, z = byid.get(e["from_block"]), byid.get(e["to_block"])
        if not a or not z:
            continue
        acx, acy = _center(a)
        zcx, zcy = _center(z)
        x1, y1 = _edge_point(a, zcx, zcy)
        x2, y2 = _edge_point(z, acx, acy)
        col = html.escape(e.get("color") or "#c9d3e0")
        parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="{col}" stroke-width="2" marker-end="url(#ah)"/>'
        )
        if e.get("label"):
            parts.append(
                f'<text x="{(x1 + x2) / 2:.1f}" y="{(y1 + y2) / 2 - 4:.1f}" '
                f'font-family="monospace" font-size="10" fill="{col}" '
                f'text-anchor="middle">{html.escape(e["label"])}</text>'
            )

    parts.append("</svg>")
    return "\n".join(parts)


def series_spec(sid):
    s = store.get_series(sid)
    if not s:
        return None
    lines = [f"# {s['name']}", "", s.get("description", ""), ""]
    for i, f in enumerate(s["frames"], 1):
        t = f.get("template")
        if not t:
            continue
        lines.append(f"## Step {i} · {t['name']}")
        if f.get("caption"):
            lines.append(f"> {f['caption']}")
        lines.append("")
        body = markdown_spec(t["template_id"]) or ""
        lines.append("\n".join(body.split("\n")[2:]))
        lines.append("")
    return "\n".join(lines)
