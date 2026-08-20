"""Prompt adapters — one per inference→design consumer."""
from __future__ import annotations

from . import gateway

_OVERVIEW_SYSTEM = ("You write tight project overviews for builds in the ATLAS "
                    "system. Markdown ## sections, no fluff.")


def overview_for_case(brief: str, *, tenant: str = "main") -> str | None:
    """The instantiate-handler overview. → markdown text or None (caller falls
    back to its deterministic prefab — the fallback is a feature, not a failure)."""
    r = gateway.generate(
        "Write a tight project overview (Vision, Goals, Plan, Dependencies, "
        "Frontend, Backend & Schema) for this build, markdown ## sections, "
        "no fluff:\n\n" + brief,
        caller="template_overview", intent="overview",
        system=_OVERVIEW_SYSTEM, timeout=30)
    return r["text"] if r.get("ok") and r.get("text") else None


def section_inference(label: str, body: str, instruction: str, context: str,
                      *, tenant: str = "main") -> str | None:
    """Research-editor section inference: given a section's draft + the human's
    instruction, produce the inference text (what the section argues/concludes)."""
    prompt = (f"Section: {label}\n"
              + (f"Draft:\n{body[:2000]}\n" if body else "")
              + (f"Instruction: {instruction}\n" if instruction else "")
              + (f"Context: {context[:1000]}\n" if context else "")
              + "\nWrite the inference for this section — what it argues or "
                "concludes — in 2-4 tight sentences.")
    r = gateway.generate(prompt, caller="research_infer", intent="section_inference",
                         timeout=30)
    return r["text"] if r.get("ok") and r.get("text") else None


_DECOMPOSE_SYSTEM = """You decompose a build brief into a node graph for the ATLAS sandbox.

Return STRICT JSON, no prose:
{
  "nodes": [{"id": "n1", "label": "short name", "kind": "source|transform|store|action|frontend|data",
             "notes": "what it does / what it needs", "depends_on": ["n2"], "cluster": "c1"}],
  "clusters": [{"id": "c1", "label": "segment name", "out_kind": "gui|api|schema|workflow|doc"}]
}

Rules:
- 4-14 nodes. Every node in exactly one cluster. 2-5 nodes per cluster.
- A cluster is a manageable segment of the build — multi-frontend builds get one
  cluster per frontend, multi-data-stream builds one per stream.
- depends_on lists node ids that must exist first (edges flow dependency → dependent).
- cluster ids referenced by nodes must exist in clusters. No prose outside the JSON."""


def decompose_brief(brief: str, *, tenant: str = "main") -> dict | None:
    """Brief → {nodes, clusters} node graph (edges derived from depends_on).
    None on model failure/unparseable — callers must not fabricate a graph."""
    r = gateway.generate_json(
        "Decompose this build brief into the node graph:\n\n" + brief[:3000],
        caller="sandbox_decompose", intent="decompose",
        system=_DECOMPOSE_SYSTEM, timeout=60, num_predict=1500)
    if not r.get("ok") or not isinstance(r.get("data"), dict):
        return None
    d = r["data"]
    nodes, clusters = d.get("nodes"), d.get("clusters")
    if not isinstance(nodes, list) or not isinstance(clusters, list) or not nodes or not clusters:
        return None
    # normalize: ids unique, cluster refs valid, edges from depends_on
    cl_ids = {str(c.get("id")) for c in clusters if isinstance(c, dict)}
    if not cl_ids:
        return None
    out_nodes, seen = [], set()
    for i, n in enumerate(nodes):
        if not isinstance(n, dict):
            continue
        nid = str(n.get("id") or f"n{i+1}")
        if nid in seen:
            nid = f"{nid}_{i}"
        seen.add(nid)
        cl = str(n.get("cluster") or "")
        out_nodes.append({
            "id": nid,
            "label": str(n.get("label") or nid)[:60],
            "kind": n.get("kind") if n.get("kind") in
                    ("source", "transform", "store", "action", "frontend", "data") else "transform",
            "notes": str(n.get("notes") or "")[:400],
            "depends_on": [str(x) for x in (n.get("depends_on") or []) if isinstance(x, (str, int))],
            "cluster": cl if cl in cl_ids else sorted(cl_ids)[0],
        })
    if not out_nodes:
        return None
    node_ids = {n["id"] for n in out_nodes}
    edges, eseen = [], set()
    for n in out_nodes:
        for dep in n["depends_on"]:
            if dep in node_ids and dep != n["id"] and (dep, n["id"]) not in eseen:
                eseen.add((dep, n["id"]))
                edges.append({"from": dep, "to": n["id"]})
    out_clusters = [{"id": str(c.get("id")), "label": str(c.get("label") or c.get("id"))[:60],
                     "out_kind": c.get("out_kind") if c.get("out_kind") in
                     ("gui", "api", "schema", "workflow", "doc") else "gui"}
                    for c in clusters if isinstance(c, dict) and c.get("id")]
    return {"nodes": out_nodes, "edges": edges, "clusters": out_clusters}


def expand_notes(notes: str, instruction: str = "", *, tenant: str = "main") -> str | None:
    """Scratchpad upgrade: terse scratch notes → flowing paragraphs.

    Keeps every fact the notes state, invents none — the rewrite changes
    density, not content. Returns markdown paragraphs or None (caller keeps
    the original text; a failed upgrade must never eat the notes)."""
    prompt = ("Rewrite these scratch notes as clear, connected paragraphs. "
              "Keep every fact and term they state; add nothing new; no "
              "headings, no bullets — just prose paragraphs.\n\n"
              + (f"Focus: {instruction}\n\n" if instruction else "")
              + "Notes:\n" + notes[:3000])
    r = gateway.generate(prompt, caller="research_expand", intent="expand_notes",
                         timeout=45)
    return r["text"] if r.get("ok") and r.get("text") else None


_BROWSE_SYSTEM = """You are the NixBrowser copilot — you see what the user is browsing and you can act on it.

You answer questions about the open tabs, the ingested page digests, and the user's bucket (nodes they grabbed off pages). When the user asks you to DO something in the browser, propose actions by appending fenced action blocks:

```action
{"verb": "goto", "url": "https://example.com"}
```

Verbs: goto {url} · scrape {selector?} (read the page into the bucket) · click {selector} · type {selector, text} · scroll {direction} · collect {label, text} (save a node to the bucket).

Rules:
- Plain prose first, action blocks last. Propose actions ONLY when the user asked for a browser operation.
- Never invent page content — answer from the digests and bucket you were given; say when you don't have it.
- Selectors: prefer simple ones (#id, tag.class). One action per block."""


def browse_copilot(message: str, tabs: list, bucket: list, browse_digest: str,
                   *, auto: bool = False, tenant: str = "main") -> dict | None:
    """The NixBrowser chat: cross-tab context + bucket → reply + action proposals.

    tabs: [{url, title}] — every open tab, not just the active one.
    bucket: [{kind, label, text, url}] — nodes the user grabbed; the
    context builder leg (what they collected IS the context).
    browse_digest: the case's browse.jsonl tail, pre-rendered by the caller.
    Returns {reply, actions} or None on model failure."""
    tab_lines = "\n".join(f"- {t.get('title') or t.get('url')} ({t.get('url')})"
                          for t in (tabs or [])[:8]) or "(none)"
    bucket_lines = "\n".join(f"- [{b.get('kind')}] {b.get('label')}: {(b.get('text') or '')[:200]}"
                             for b in (bucket or [])[:10]) or "(empty)"
    prompt = (f"# Open tabs\n{tab_lines}\n\n"
              f"# Bucket (user-grabbed nodes)\n{bucket_lines}\n\n"
              f"# Ingested page digests\n{browse_digest or '(none yet)'}\n\n"
              + ("Automation is ON — when the user asks for an operation, emit the action blocks.\n\n"
                 if auto else
                 "Automation is OFF — describe what you WOULD do; emit action blocks only if the user explicitly asks.\n\n")
              + f"User: {message[:1500]}")
    r = gateway.generate(prompt, caller="browse_copilot", intent="browse_chat",
                         system=_BROWSE_SYSTEM, timeout=45)
    if not r.get("ok") or not r.get("text"):
        return None
    import json as _json
    import re as _re
    text = r["text"]
    actions = []
    def _collect(m):
        try:
            a = _json.loads(m.group(1))
            if isinstance(a, dict) and a.get("verb"):
                actions.append(a)
        except Exception:
            pass
        return ""
    reply = _re.sub(r"```action\s*(\{.*?\})\s*```", _collect, text, flags=_re.S).strip()
    return {"reply": reply, "actions": actions}
