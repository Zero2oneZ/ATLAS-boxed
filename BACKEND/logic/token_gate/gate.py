"""token_gate — turn model-emitted action tokens into real ATLAS verbs, behind a confirm gate.

The missing wire (2026-07-31): local models already emit an action grammar in
their replies —

    !node.add {"kind": "tool", "label": "EXIF renamer"}

— and the verbs those tokens name are fully implemented server-side
(POST /api/node/add, server.py:16441). Nothing ever read the tokens back out of
the reply, so every idea ended at "Would you like me to proceed?" with no way to
say yes.

This module is that reader. It is deliberately TWO steps:

    propose(chat_id)          → parse tokens, normalize, report what's missing
    execute(chat_id, payload) → re-verify against the transcript, then call

Nothing executes on parse. `execute` re-scans the source transcript and refuses
any payload that does not correspond to a token actually present in it, so a
stale or hand-edited proposal cannot be replayed. Model output is untrusted
input: it is data to be confirmed, never a command.

Scope note: reads `chats/<id>.jsonl` — the store the React GUI actually writes.
`chat_turns` and `threads` are separate stores; unifying them is not this
module's job.
"""

import json
import os
import re
import sys
import urllib.request

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
SERVER = os.environ.get("ATLAS_SERVER", "http://127.0.0.1:7000")

# ── lazy P1 system imports ─────────────────────────────────────────────────
_ATLAS_LOGIC = os.path.join(ATLAS, "BACKEND", "logic")
if _ATLAS_LOGIC not in sys.path:
    sys.path.insert(0, _ATLAS_LOGIC)
try:
    from risk_manager import manager as _risk_mgr
except Exception:
    _risk_mgr = None


def _log_action(rec):
    """Append-only gate history (streams/gate_log.jsonl) — the HITL audit
    trail NixStream renders. Best-effort, never breaks the gate."""
    try:
        import time
        os.makedirs(os.path.join(ATLAS, "streams"), exist_ok=True)
        rec = {"ts": time.time(), **rec}
        with open(os.path.join(ATLAS, "streams", "gate_log.jsonl"), "a") as f:
            f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
    except Exception:
        pass

# ── the grammar ────────────────────────────────────────────────────────────
# !verb.name {json}
#
# The DOT is load-bearing. ATLAS already teaches models `!<cmd>` to mean "run
# this shell command" (server.py:1567, gated by the cc-bash toggle). Requiring a
# dotted verb keeps the two grammars from colliding: `!hfsync --sync` stays a
# shell command and is none of this module's business, while `!node.add {...}`
# is a structured verb this gate can dispatch.
#
# Whitespace after `!` is tolerated because models fence these blocks and emit
# ```! \n node.add {...} — observed 2026-07-31 from qwen3.5.
VERB_RE = re.compile(r"!\s*([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)\s*")


def _json_blob(text, start):
    """Return the balanced {...} beginning at `start`, or None.

    A non-greedy regex cannot do this: real payloads nest (`data`, `schema`,
    `metadata`), and `\\{.*?\\}` truncates at the first inner brace, yielding
    invalid JSON and silently empty arguments. Brace-count instead, skipping
    braces that appear inside string literals.
    """
    if start >= len(text) or text[start] != "{":
        return None
    depth, i, in_str, esc = 0, start, False, False
    while i < len(text):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
        i += 1
    return None  # unterminated — treat as no payload


def _label_from(d):
    """Best-effort human label from whatever the model handed us."""
    for k in ("label", "name", "title", "id"):
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:60]
    for k in ("script", "cmd", "command", "text", "prompt"):
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            base = os.path.basename(v.strip().split()[-1]) if "/" in v else v.strip()
            return re.sub(r"\s+", " ", base)[:60]
    return ""


# ── verb registry ──────────────────────────────────────────────────────────
# Only verbs listed here can ever run. An unknown token is reported, never
# dispatched — the allowlist is the security boundary, not the parser.
def _norm_node_add(d):
    """Map loose model output onto the real /api/node/add contract.

    The endpoint 400s without kind+label; models routinely emit neither
    (observed: `!node.add {"script": "..."}`). We fill defensible defaults and
    surface them for confirmation rather than silently guessing.
    """
    out = {
        "parent_path": (d.get("parent_path") or d.get("parent") or "home").strip(),
        "kind": (d.get("kind") or "").strip(),
        "label": (d.get("label") or "").strip() or _label_from(d),
        "owner_party": (d.get("owner_party") or "party:tom").strip(),
    }
    if d.get("case_id"):
        out["case_id"] = str(d["case_id"]).strip()
    if d.get("bucket_id"):
        out["bucket_id"] = d["bucket_id"]

    # Anything not part of the contract rides in `data`. If the model already
    # supplied a `data` object, merge into it rather than nesting data-in-data.
    passthrough = {k: v for k, v in d.items()
                   if k not in ("parent_path", "parent", "kind", "label",
                                "owner_party", "case_id", "bucket_id", "data")}
    explicit = d.get("data")
    merged = dict(explicit) if isinstance(explicit, dict) else {}
    merged.update(passthrough)
    if merged:
        out["data"] = merged
    if not out["kind"]:
        # a script/command is a tool; anything else needs a human to say
        out["kind"] = "tool" if any(k in d for k in ("script", "cmd", "command")) else ""
    return out


VERBS = {
    "node.add": {
        "endpoint": "/api/node/add",
        "method": "POST",
        "required": ["kind", "label"],
        "normalize": _norm_node_add,
        "describe": lambda p: f"mint a '{p.get('kind') or '?'}' node "
                              f"'{p.get('label') or '?'}' under {p.get('parent_path')}",
    },
    # ── Media verbs (2026-08-17) — the AI mouse's media suggestions. Each maps
    # to a workflow DAG in WORKFLOWS/nixflix/dag via dag_runner; the gate's
    # confirm flow applies here exactly like everywhere else.
    "media.rerender": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["prompt"],
        "normalize": lambda d: {"verb": "media.rerender", "prompt": (d.get("prompt") or "").strip(),
                                "negative": d.get("negative") or "", "seed": d.get("seed")},
        "describe": lambda p: f"re-render '{(p.get('prompt') or '')[:40]}' (FLUX-dev HQ)",
    },
    "media.variations": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image"],
        "normalize": lambda d: {"verb": "media.variations", "input_image": d.get("input_image"),
                                "prompt": d.get("prompt") or "", "seed": d.get("seed")},
        "describe": lambda p: f"seed/grid variations of {str(p.get('input_image'))[-30:]}",
    },
    "media.upscale": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image"],
        "normalize": lambda d: {"verb": "media.upscale", "input_image": d.get("input_image")},
        "describe": lambda p: f"4x upscale {str(p.get('input_image'))[-30:]}",
    },
    "media.img2img": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image", "prompt"],
        "normalize": lambda d: {"verb": "media.img2img", "input_image": d.get("input_image"),
                                "prompt": (d.get("prompt") or "").strip(),
                                "denoise": d.get("denoise")},
        "describe": lambda p: f"restyle {str(p.get('input_image'))[-24:]} — '{(p.get('prompt') or '')[:30]}'",
    },
    "media.make_sheet": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image"],
        "normalize": lambda d: {"verb": "media.make_sheet", "input_image": d.get("input_image")},
        "describe": lambda p: f"character sheet from {str(p.get('input_image'))[-30:]}",
    },
    "media.background_remove": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image"],
        "normalize": lambda d: {"verb": "media.background_remove", "input_image": d.get("input_image")},
        "describe": lambda p: f"cut out subject from {str(p.get('input_image'))[-30:]}",
    },
    "media.img2video": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image"],
        "normalize": lambda d: {"verb": "media.img2video", "input_image": d.get("input_image"),
                                "prompt": d.get("prompt") or ""},
        "describe": lambda p: f"animate {str(p.get('input_image'))[-30:]} (LTX video)",
    },
    "media.txt2video": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["prompt"],
        "normalize": lambda d: {"verb": "media.txt2video", "prompt": (d.get("prompt") or "").strip(),
                                "negative": d.get("negative") or "", "seed": d.get("seed")},
        "describe": lambda p: f"video scene '{(p.get('prompt') or '')[:40]}' (LTX-2.3, generated audio)",
    },
    "media.lipsync": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image"],
        "normalize": lambda d: {"verb": "media.lipsync", "input_image": d.get("input_image")},
        "describe": lambda p: f"lipsync map for {str(p.get('input_image'))[-30:]}",
    },
    "media.inpaint": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image"],
        "normalize": lambda d: {"verb": "media.inpaint", "input_image": d.get("input_image"),
                                "prompt": d.get("prompt") or ""},
        "describe": lambda p: f"inpaint region of {str(p.get('input_image'))[-30:]}",
    },
    # ── Commerce shelf (last-19 expedition, 2026-08-18) — Store-tab material ──
    "media.thumbnail": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["prompt"],
        "normalize": lambda d: {"verb": "media.thumbnail", "prompt": (d.get("prompt") or "").strip(),
                                "negative": d.get("negative") or "", "seed": d.get("seed")},
        "describe": lambda p: f"store thumbnail '{(p.get('prompt') or '')[:40]}' (1280x720)",
    },
    "media.banner": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["prompt"],
        "normalize": lambda d: {"verb": "media.banner", "prompt": (d.get("prompt") or "").strip(),
                                "negative": d.get("negative") or "", "seed": d.get("seed")},
        "describe": lambda p: f"banner set '{(p.get('prompt') or '')[:40]}'",
    },
    "media.logo": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["prompt"],
        "normalize": lambda d: {"verb": "media.logo", "prompt": (d.get("prompt") or "").strip(),
                                "negative": d.get("negative") or "", "seed": d.get("seed")},
        "describe": lambda p: f"logo '{(p.get('prompt') or '')[:40]}'",
    },
    "media.meme": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["prompt"],
        "normalize": lambda d: {"verb": "media.meme", "prompt": (d.get("prompt") or "").strip(),
                                "negative": d.get("negative") or "", "seed": d.get("seed")},
        "describe": lambda p: f"meme variant '{(p.get('prompt') or '')[:40]}'",
    },
    "media.mockup": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["prompt"],
        "normalize": lambda d: {"verb": "media.mockup", "prompt": (d.get("prompt") or "").strip(),
                                "negative": d.get("negative") or "", "seed": d.get("seed"),
                                "denoise": d.get("denoise")},
        "describe": lambda p: f"GUI mockup '{(p.get('prompt') or '')[:40]}'",
    },
    "media.social_pack": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["prompt"],
        "normalize": lambda d: {"verb": "media.social_pack", "prompt": (d.get("prompt") or "").strip(),
                                "negative": d.get("negative") or "", "seed": d.get("seed")},
        "describe": lambda p: f"social pack '{(p.get('prompt') or '')[:40]}' (per-platform sizes)",
    },
    "media.stage_room": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image", "prompt"],
        "normalize": lambda d: {"verb": "media.stage_room", "input_image": d.get("input_image"),
                                "prompt": (d.get("prompt") or "").strip(), "denoise": d.get("denoise")},
        "describe": lambda p: f"virtually stage {str(p.get('input_image'))[-24:]} — '{(p.get('prompt') or '')[:30]}'",
    },
    "media.extend": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image"],
        "normalize": lambda d: {"verb": "media.extend", "input_image": d.get("input_image"),
                                "prompt": d.get("prompt") or "", "seed": d.get("seed")},
        "describe": lambda p: f"extend scene of {str(p.get('input_image'))[-30:]} (outpaint chain)",
    },
    "media.to_3d": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image"],
        "normalize": lambda d: {"verb": "media.to_3d", "input_image": d.get("input_image"),
                                "prompt": d.get("prompt") or "", "denoise": d.get("denoise")},
        "describe": lambda p: f"3D turn of {str(p.get('input_image'))[-30:]}",
    },
    "media.pfp": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["prompt"],
        "normalize": lambda d: {"verb": "media.pfp", "prompt": (d.get("prompt") or "").strip(),
                                "input_image": d.get("input_image"),
                                "negative": d.get("negative") or "", "seed": d.get("seed")},
        "describe": lambda p: f"avatar/pfp '{(p.get('prompt') or '')[:40]}'"
                              + (f" from {str(p.get('input_image'))[-20:]}" if p.get("input_image") else ""),
    },
    "media.floorplan": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image"],
        "normalize": lambda d: {"verb": "media.floorplan", "input_image": d.get("input_image"),
                                "prompt": d.get("prompt") or "", "denoise": d.get("denoise")},
        "describe": lambda p: f"floorplan render of {str(p.get('input_image'))[-30:]}",
    },
    "media.detail": {
        "endpoint": "/api/nixflix/run",
        "method": "POST",
        "required": ["input_image"],
        "normalize": lambda d: {"verb": "media.detail", "input_image": d.get("input_image"),
                                "prompt": d.get("prompt") or "", "denoise": d.get("denoise")},
        "describe": lambda p: f"face-detail pass on {str(p.get('input_image'))[-30:]}",
    },

    "tree.inject": {
        "endpoint": "/api/nix/tree/inject",
        "method": "POST",
        "required": ["target_path"],
        "normalize": lambda d: {
            "target_path": (d.get("target_path") or d.get("path") or "").strip(),
            "case_id": (d.get("case_id") or "").strip() or None,
            "node": d.get("node") or d.get("data") or {},
        },
        "describe": lambda p: f"inject a node into the tree at {p.get('target_path')}"
                              + (f" (case {p.get('case_id')})" if p.get("case_id") else ""),
    },
    "docs.update": {
        "endpoint": "/api/nix/{case_id}/docs/update",
        "method": "POST",
        "required": ["case_id", "doc", "content"],
        "normalize": lambda d: {
            "case_id": (d.get("case_id") or "").strip(),
            "doc": (d.get("doc") or "").strip(),
            "content": d.get("content") or "",
            "mode": (d.get("mode") or "append").strip(),
        },
        "describe": lambda p: f"rewrite/append {p.get('doc')} in case {p.get('case_id')} ({p.get('mode')})",
    },
    "vault.table.create": {
        "endpoint": "/api/vault/table/create",
        "method": "POST",
        "required": ["table_name", "schema"],
        "normalize": lambda d: {
            "table_name": (d.get("table_name") or d.get("name") or "").strip(),
            "schema": d.get("schema") or {},
            "owner_party": (d.get("owner_party") or "party:tom").strip(),
        },
        "describe": lambda p: f"create vault table '{p.get('table_name')}'",
    },
    "swarm.mint": {
        "endpoint": "/api/swarm/mint",
        "method": "POST",
        "required": ["template", "variants"],
        "normalize": lambda d: {
            "template": (d.get("template") or "").strip(),
            "variants": min(int(d.get("variants") or 1), 50),
            "brand_kit": d.get("brand_kit") or {},
            "owner_party": (d.get("owner_party") or "party:tom").strip(),
        },
        "describe": lambda p: f"mint {p.get('variants')} variant nixes from template '{p.get('template')}'",
    },
    "group.promote": {
        "endpoint": "/api/group/promote",
        "method": "POST",
        "required": ["group_slug"],
        "normalize": lambda d: {
            "group_slug": (d.get("group_slug") or d.get("slug") or "").strip(),
            "tier": (d.get("tier") or "").strip(),
        },
        "describe": lambda p: f"promote group {p.get('group_slug')}" + (f" to {p.get('tier')}" if p.get("tier") else ""),
    },
    "bot.registry.update": {
        "endpoint": "/api/bot/registry/update",
        "method": "POST",
        "required": ["bot_name", "system_prompt"],
        "normalize": lambda d: {
            "bot_name": (d.get("bot_name") or d.get("name") or "").strip(),
            "system_prompt": d.get("system_prompt") or "",
            "suggested_prompts": d.get("suggested_prompts") or [],
        },
        "describe": lambda p: f"REWRITE the persona of {p.get('bot_name')} — this changes what the bot IS",
    },
    "stream.patch": {
        "endpoint": "/api/stream/patch",
        "method": "POST",
        "required": ["stream_id", "system_prompt"],
        "normalize": lambda d: {
            "stream_id": (d.get("stream_id") or d.get("id") or "").strip(),
            "system_prompt": d.get("system_prompt") or "",
            "bot_name": (d.get("bot_name") or "").strip(),
        },
        "describe": lambda p: f"REWRITE the system prompt of stream {p.get('stream_id')} — live prompt surgery",
    },
    "bot.mint": {
        "endpoint": "/api/bot/mint",
        "method": "POST",
        "required": ["bot_name"],
        "normalize": lambda d: {
            "bot_name": (d.get("bot_name") or d.get("name") or "").strip(),
            "persona": d.get("persona") or "",
            "icon": (d.get("icon") or "🤖").strip(),
        },
        "describe": lambda p: f"mint a new bot persona '{p.get('bot_name')}'",
    },
    "agent.dispatch": {
        "endpoint": "/api/agent/dispatch",
        "method": "POST",
        "required": ["agent_id", "task"],
        "normalize": lambda d: {
            "agent_id": (d.get("agent_id") or d.get("agent") or "").strip(),
            "task": d.get("task") or {},
        },
        "describe": lambda p: f"dispatch a task into agent {p.get('agent_id')}'s inbox",
    },
    # The safe spawn: AgentBot's "meta-agent that spawns other agents" finally
    # has a real tool, and it's the only spawn that is safe by construction —
    # bounded session (writeset + evidence-close), prepare returns the command,
    # nothing auto-forks. The gate's confirm is the human's hand on the switch.
    "agent.spawn": {
        "endpoint": "/api/session/prepare",
        "method": "POST",
        "required": ["task"],
        "normalize": lambda d: {
            "task": (d.get("task") or "").strip(),
            "case_id": (d.get("case_id") or "").strip(),
            "layer_id": (d.get("layer_id") or "").strip(),
            "path": (d.get("path") or "").strip(),
        },
        "describe": lambda p: f"spawn a bounded session for '{(p.get('task') or '')[:40]}'"
                              + (f" on layer {p.get('layer_id')}" if p.get("layer_id") else "")
                              + " — returns the command, forks nothing",
    },
    # ── zNIxControl verbs (2026-08-02) — the GUI's control surface. These run
    # through execute_direct (no transcript); the confirm step is the human
    # clicking Confirm on the proposal card.
    "agent.message": {
        "endpoint": "/api/control/message",
        "method": "POST",
        "required": ["text"],
        "normalize": lambda d: {
            "to": (d.get("to") or "").strip() or None,   # None = broadcast
            "text": (d.get("text") or d.get("body") or "").strip(),
        },
        "describe": lambda p: f"post a DCC message to {p.get('to') or 'ALL agents'}: "
                              f"'{(p.get('text') or '')[:60]}'",
    },
    "agent.claim": {
        "endpoint": "/api/control/claim",
        "method": "POST",
        "required": ["kind", "scope"],
        "normalize": lambda d: {
            "kind": (d.get("kind") or "").strip(),
            "scope": (d.get("scope") or "").strip(),
            "data": d.get("data") if isinstance(d.get("data"), dict) else {"note": str(d.get("data") or "")},
        },
        "describe": lambda p: f"post a DCC '{p.get('kind')}' claim on scope {p.get('scope')}",
    },
    "conflict.resolve": {
        "endpoint": "/api/control/resolve",
        "method": "POST",
        "required": ["conflict_id", "resolution"],
        "normalize": lambda d: {
            "conflict_id": int(d.get("conflict_id") or d.get("id") or 0),
            "resolution": d.get("resolution") if isinstance(d.get("resolution"), dict)
                          else {"note": str(d.get("resolution") or "")},
        },
        "describe": lambda p: f"mark tri-1 conflict #{p.get('conflict_id')} reconciled",
    },
    "service.ping": {
        "endpoint": "/api/control/ping",
        "method": "POST",
        "required": ["port"],
        "normalize": lambda d: {
            "host": (d.get("host") or "127.0.0.1").strip(),
            "port": int(d.get("port") or 0),
        },
        "describe": lambda p: f"TCP-probe {p.get('host')}:{p.get('port')}",
    },
    # cursor_lens mouse verbs (2026-08-02) — the AI mouse's ingest + command
    # actions. They proxy to the same backend endpoints the overlay calls directly;
    # being in VERBS means a model can emit them and they still hit the confirm gate.
    "mouse.ingest": {
        "endpoint": "/api/cursor/lens/ingest",
        "method": "POST",
        "required": ["mode", "box"],
        "normalize": lambda d: {
            "mode": (d.get("mode") or "see").strip(),
            "box": d.get("box") or {},
            "page": (d.get("page") or d.get("url") or "").strip(),
            "text": d.get("text") or "",
            "selector": d.get("selector") or "",
            "html_snippet": d.get("html_snippet") or "",
            "styles": d.get("styles") or {},
            "screenshot": d.get("screenshot") or "",
        },
        "describe": lambda p: f"ingest a '{p.get('mode')}' capture from screen region",
    },
    "mouse.command": {
        "endpoint": "/api/cursor/lens/command",
        "method": "POST",
        "required": ["command", "box"],
        "normalize": lambda d: {
            "command": (d.get("command") or "markdown").strip(),
            "box": d.get("box") or {},
            "page": (d.get("page") or d.get("url") or "").strip(),
            "text": d.get("text") or "",
            "target": d.get("target") or {},
            "url": d.get("url") or "",
        },
        "describe": lambda p: f"run cursor command '{p.get('command')}' on a region",
    },
    "mouse.search": {
        "endpoint": "/api/cursor/lens/search",
        "method": "POST",
        "required": ["query"],
        "normalize": lambda d: {
            "query": (d.get("query") or "").strip(),
            "kind": (d.get("kind") or "all").strip(),
            "limit": min(int(d.get("limit") or 12), 50),
            "text": d.get("text") or "",
            "target": d.get("target") or {},
        },
        "describe": lambda p: f"search {p.get('kind')} for '{p.get('query')}'",
    },
    "mouse.primitive": {
        "endpoint": "/api/cursor/lens/primitives",
        "method": "POST",
        "required": ["selection"],
        "normalize": lambda d: {
            "selection": d.get("selection") or [],
        },
        "describe": lambda p: f"build CSS/HTMX dict from {len(p.get('selection') or [])} selected primitives",
    },
    # NIxAssist research verbs (2026-08-03) — push a mouse capture into the active
    # research project.  Each verb writes to the same bot_memory.sqlite tables the
    # NIxAssist GUI uses, so captures appear immediately in the research studio.
    "mouse.research_source": {
        "endpoint": "/api/research/source-from-capture",
        "method": "POST",
        "required": ["url"],
        "normalize": lambda d: {
            "tenant": (d.get("tenant") or "main").strip(),
            "project_id": (d.get("project_id") or "").strip(),
            "text": d.get("text") or "",
            "url": (d.get("url") or "").strip(),
            "title": (d.get("title") or d.get("text") or "").strip()[:200],
        },
        "describe": lambda p: f"add source '{p.get('title') or p.get('url')}' to NIxAssist bibliography",
    },
    "mouse.research_note": {
        "endpoint": "/api/research/note-from-capture",
        "method": "POST",
        "required": ["text"],
        "normalize": lambda d: {
            "tenant": (d.get("tenant") or "main").strip(),
            "project_id": (d.get("project_id") or "").strip(),
            "topic": (d.get("topic") or "").strip(),
            "text": d.get("text") or "",
        },
        "describe": lambda p: f"save note ({len(p.get('text') or '')} chars) to NIxAssist",
    },
    "mouse.research_section": {
        "endpoint": "/api/research/section-from-capture",
        "method": "POST",
        "required": ["text"],
        "normalize": lambda d: {
            "tenant": (d.get("tenant") or "main").strip(),
            "project_id": (d.get("project_id") or "").strip(),
            "label": (d.get("label") or "Captured section").strip(),
            "text": d.get("text") or "",
        },
        "describe": lambda p: f"create section '{p.get('label')}' in active project",
    },
    "mouse.research_snippet": {
        "endpoint": "/api/research/snippet-from-capture",
        "method": "POST",
        "required": ["text"],
        "normalize": lambda d: {
            "tenant": (d.get("tenant") or "main").strip(),
            "project_id": (d.get("project_id") or "").strip(),
            "label": (d.get("label") or "captured").strip(),
            "lang": (d.get("lang") or "").strip(),
            "code": d.get("text") or "",
        },
        "describe": lambda p: f"save snippet '{p.get('label')}' to active project",
    },
    "mouse.research_todo": {
        "endpoint": "/api/research/todo-from-capture",
        "method": "POST",
        "required": ["text"],
        "normalize": lambda d: {
            "tenant": (d.get("tenant") or "main").strip(),
            "project_id": (d.get("project_id") or "").strip(),
            "topic": (d.get("topic") or "").strip(),
            "text": d.get("text") or "",
        },
        "describe": lambda p: f"make todo from captured text",
    },
    "mouse.research_graph": {
        "endpoint": "/api/research/section-from-capture",
        "method": "POST",
        "required": ["text"],
        "normalize": lambda d: {
            "tenant": (d.get("tenant") or "main").strip(),
            "project_id": (d.get("project_id") or "").strip(),
            "label": (d.get("label") or "Graph").strip(),
            "text": d.get("text") or "",
            "kind": "graph",
        },
        "describe": lambda p: f"convert captured text to mermaid section",
    },
    "mouse.research_infer": {
        "endpoint": "/api/research/infer-from-capture",
        "method": "POST",
        "required": ["text"],
        "normalize": lambda d: {
            "tenant": (d.get("tenant") or "main").strip(),
            "project_id": (d.get("project_id") or "").strip(),
            "label": (d.get("label") or "Inference").strip(),
            "text": d.get("text") or "",
        },
        "describe": lambda p: f"run inference on captured text and store result",
    },
    # socials_hub verbs (2026-08-03) — social automation behind the same gate.
    # Endpoints point directly at the socials_hub server; gate.py now supports
    # absolute URLs so services on their own ports can be allowlisted.
    "social.post": {
        "endpoint": "http://127.0.0.1:7828/api/socials/rules",
        "method": "POST",
        "required": ["platform", "subject"],
        "normalize": lambda d: {
            "user_id": (d.get("user_id") or "anonymous").strip(),
            "platform": (d.get("platform") or "").strip(),
            "subject": (d.get("subject") or "").strip(),
            "name": (d.get("name") or f"post to {d.get('platform', '')}").strip()[:120],
            "action": "post",
            "template": {
                "subject": d.get("subject") or "",
                "body": d.get("body") or d.get("text") or "",
                "media_urls": d.get("media_urls") or [],
            },
            "schedule": {"type": (d.get("when") or "now")},
        },
        "describe": lambda p: f"schedule a {p.get('platform')} post: '{(p.get('subject') or p.get('name') or '')[:40]}'",
    },
    "social.dm": {
        "endpoint": "http://127.0.0.1:7828/api/socials/rules",
        "method": "POST",
        "required": ["platform", "to", "body"],
        "normalize": lambda d: {
            "user_id": (d.get("user_id") or "anonymous").strip(),
            "platform": (d.get("platform") or "").strip(),
            "name": (d.get("name") or f"DM on {d.get('platform', '')}").strip()[:120],
            "action": "dm",
            "template": {
                "to": d.get("to") or "",
                "body": d.get("body") or d.get("text") or "",
            },
        },
        "describe": lambda p: f"send a {p.get('platform')} DM to {p.get('to')}",
    },
    "social.monitor": {
        "endpoint": "http://127.0.0.1:7828/api/socials/rules",
        "method": "POST",
        "required": ["platform", "keyword"],
        "normalize": lambda d: {
            "user_id": (d.get("user_id") or "anonymous").strip(),
            "platform": (d.get("platform") or "").strip(),
            "name": (d.get("name") or f"monitor {d.get('platform')}:{d.get('keyword', '')}").strip()[:120],
            "action": "monitor",
            "condition": {
                "keyword": d.get("keyword") or "",
                "hashtag": d.get("hashtag") or "",
                "account": d.get("account") or "",
            },
            "schedule": {"type": "interval", "spec": str(d.get("interval") or 900)},
        },
        "describe": lambda p: f"monitor {p.get('platform')} for keyword '{p.get('keyword')}'",
    },
    "social.like": {
        "endpoint": "http://127.0.0.1:7828/api/socials/rules",
        "method": "POST",
        "required": ["platform", "post_id"],
        "normalize": lambda d: {
            "user_id": (d.get("user_id") or "anonymous").strip(),
            "platform": (d.get("platform") or "").strip(),
            "name": (d.get("name") or f"like {d.get('platform')} post").strip()[:120],
            "action": "like",
            "template": {"post_id": d.get("post_id") or ""},
        },
        "describe": lambda p: f"like a {p.get('platform')} post ({p.get('post_id')})",
    },
    "social.comment": {
        "endpoint": "http://127.0.0.1:7828/api/socials/rules",
        "method": "POST",
        "required": ["platform", "post_id", "body"],
        "normalize": lambda d: {
            "user_id": (d.get("user_id") or "anonymous").strip(),
            "platform": (d.get("platform") or "").strip(),
            "name": (d.get("name") or f"comment on {d.get('platform')} post").strip()[:120],
            "action": "comment",
            "template": {
                "post_id": d.get("post_id") or "",
                "body": d.get("body") or d.get("text") or "",
            },
        },
        "describe": lambda p: f"comment on a {p.get('platform')} post",
    },
    "social.clan.invite": {
        "endpoint": "http://127.0.0.1:7816/api/clans/invite",
        "method": "POST",
        "required": ["clan_id", "handle"],
        "normalize": lambda d: {
            "clan_id": (d.get("clan_id") or "").strip(),
            "handle": (d.get("handle") or d.get("user") or "").strip(),
            "platform": (d.get("platform") or "").strip(),
            "message": d.get("message") or "",
        },
        "describe": lambda p: f"invite {p.get('handle')} to clan {p.get('clan_id')}",
    },
    # sandbox materialize (2026-08-02) — a decomposed node graph becomes a real
    # case: one cascade segment per cluster, requires/produces contracts,
    # plan_steps chain, OVERVIEW. The confirm IS the human approving the build.
    "sandbox.materialize": {
        "endpoint": "/api/sandbox/materialize",
        "method": "POST",
        "required": ["graph_id"],
        "normalize": lambda d: {
            "graph_id": (d.get("graph_id") or "").strip(),
            "name": (d.get("name") or "").strip(),
        },
        "describe": lambda p: f"mint a case from sandbox graph {p.get('graph_id')}"
                              + (f" as '{p.get('name')}'" if p.get("name") else "")
                              + " — one segment per cluster",
    },
}


def scan(text):
    """Extract action tokens from one block of text. Pure — no side effects."""
    found = []
    for i, m in enumerate(VERB_RE.finditer(text or "")):
        verb = m.group(1)
        raw = _json_blob(text, m.end())
        rec = {"index": i, "verb": verb, "raw_json": raw, "args": {}, "parse_error": None}
        if raw:
            try:
                parsed = json.loads(raw)
                rec["args"] = parsed if isinstance(parsed, dict) else {"value": parsed}
            except Exception as e:
                rec["parse_error"] = f"{type(e).__name__}: {e}"
        found.append(rec)
    return found


def _chat_file(chat_id):
    safe = "".join(ch for ch in (chat_id or "") if ch.isalnum() or ch in "-_") or "studio"
    return os.path.join(ATLAS, "chats", safe + ".jsonl")


def _last_assistant(chat_id):
    """Most recent assistant message in a chat, or None."""
    path = _chat_file(chat_id)
    if not os.path.isfile(path):
        return None
    last = None
    with open(path, "r", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            if row.get("role") in ("assistant", "bot"):
                last = row
    return last


def propose(chat_id):
    """Parse the last assistant turn into confirmable proposals. Executes NOTHING."""
    msg = _last_assistant(chat_id)
    if not msg:
        return {"ok": True, "chat_id": chat_id, "proposals": [],
                "note": "no assistant message in this chat"}

    proposals = []
    for tok in scan(msg.get("content") or msg.get("text") or ""):
        spec = VERBS.get(tok["verb"])
        p = {
            "index": tok["index"],
            "verb": tok["verb"],
            "known": bool(spec),
            "parse_error": tok["parse_error"],
            "raw_args": tok["args"],
        }
        if not spec:
            p["blocked"] = f"unknown verb '{tok['verb']}' — not in the allowlist"
        elif tok["parse_error"]:
            p["blocked"] = "arguments are not valid JSON"
        else:
            payload = spec["normalize"](tok["args"])
            missing = [f for f in spec["required"] if not payload.get(f)]
            p["payload"] = payload
            p["endpoint"] = spec["endpoint"]
            p["describe"] = spec["describe"](payload)
            p["missing"] = missing
            p["ready"] = not missing
            if missing:
                p["blocked"] = "missing required: " + ", ".join(missing)
        proposals.append(p)

    return {"ok": True, "chat_id": chat_id, "proposals": proposals,
            "count": len(proposals),
            "ready": sum(1 for p in proposals if p.get("ready"))}


def execute(chat_id, index, payload, confirm=False):
    """Run one proposal. Requires confirm=True AND a token still in the transcript."""
    if not confirm:
        return {"ok": False, "error": "confirm=true required — this gate never auto-runs"}

    current = propose(chat_id)
    match = next((p for p in current["proposals"] if p["index"] == index), None)
    if not match:
        return {"ok": False, "error": f"no token at index {index} in {chat_id} — transcript changed"}
    if not match.get("ready"):
        return {"ok": False, "error": match.get("blocked", "proposal not ready"),
                "missing": match.get("missing", [])}

    spec = VERBS[match["verb"]]
    # Caller may correct fields the model got wrong (that is the point of the
    # gate), but may not swap in a different verb.
    body = dict(match["payload"])
    body.update(payload or {})

    # ── P1: risk gate ───────────────────────────────────────────────────────
    if _risk_mgr:
        try:
            budget = _risk_mgr.check_budget(scope="global", target="_", verb=match["verb"], payload=json.dumps(body))
            if not budget.get("ok"):
                _log_action({"actor": f"chat:{chat_id}", "verb": match["verb"],
                             "payload": body, "confirmed": True, "ok": False,
                             "describe": f"RISK GATE: {budget.get('reason', 'budget exceeded')}"})
                return {"ok": False, "error": budget.get("reason", "budget exceeded"),
                        "gate": "risk", "circuit_id": budget.get("circuit_id")}
        except Exception:
            pass  # risk gate is best-effort; never break the token gate

    # Case-scoped endpoints carry the case in the path (/api/nix/{case_id}/…).
    # Substitute from the payload so one spec covers every case.
    endpoint = spec["endpoint"]
    if "{case_id}" in endpoint:
        endpoint = endpoint.replace("{case_id}", str(body.get("case_id") or ""))

    url = endpoint if endpoint.startswith(("http://", "https://")) else SERVER + endpoint
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method=spec["method"],
    )
    ok = False
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            result = json.loads(r.read().decode() or "{}")
            ok = bool(result.get("ok", False))
    except Exception as e:
        _log_action({"actor": f"chat:{chat_id}", "verb": match["verb"],
                     "payload": body, "confirmed": True, "ok": False,
                     "describe": f"HTTP error: {type(e).__name__}: {e}"})
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "sent": body}

    _log_action({"actor": f"chat:{chat_id}", "verb": match["verb"],
                 "payload": body, "confirmed": True, "ok": ok,
                 "describe": spec["describe"](body)})
    return {"ok": ok, "verb": match["verb"],
            "sent": body, "result": result}


def execute_direct(verb, payload, *, confirm=False, actor="gui"):
    """GUI-bound sibling of execute(): same VERBS allowlist + mandatory confirm,
    but NO transcript rescan — a button click has no transcript to rescan.

    Two steps, same as the transcript path:
      confirm=False → normalize + describe + missing report. Executes NOTHING.
      confirm=True  → re-normalize, verify required fields, then call.
    """
    spec = VERBS.get(verb)
    if not spec:
        return {"ok": False, "error": f"unknown verb '{verb}' — not in the allowlist"}
    body = spec["normalize"](payload or {})

    # ── P1: risk gate ───────────────────────────────────────────────────────
    if _risk_mgr:
        try:
            budget = _risk_mgr.check_budget(scope="global", target="_", verb=verb, payload=json.dumps(body))
            if not budget.get("ok"):
                _log_action({"actor": actor, "verb": verb, "payload": body,
                             "confirmed": True, "ok": False,
                             "describe": f"RISK GATE: {budget.get('reason', 'budget exceeded')}"})
                return {"ok": False, "error": budget.get("reason", "budget exceeded"),
                        "gate": "risk", "circuit_id": budget.get("circuit_id")}
        except Exception:
            pass

    missing = [f for f in spec["required"] if not body.get(f)]
    if not confirm:
        _log_action({"actor": actor, "verb": verb, "payload": body,
                     "confirmed": False, "ok": True,
                     "describe": f"proposed: {spec['describe'](body)}"})
        return {"ok": True, "proposal": True, "verb": verb, "payload": body,
                "endpoint": spec["endpoint"], "describe": spec["describe"](body),
                "missing": missing, "ready": not missing}
    if missing:
        return {"ok": False, "error": "missing required: " + ", ".join(missing),
                "missing": missing}
    endpoint = spec["endpoint"]
    if "{case_id}" in endpoint:
        endpoint = endpoint.replace("{case_id}", str(body.get("case_id") or ""))
    url = endpoint if endpoint.startswith(("http://", "https://")) else SERVER + endpoint
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method=spec["method"],
    )
    ok = False
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            result = json.loads(r.read().decode() or "{}")
            ok = bool(result.get("ok", True))
    except Exception as e:
        _log_action({"actor": actor, "verb": verb, "payload": body,
                     "confirmed": bool(confirm), "ok": False,
                     "describe": f"HTTP error: {type(e).__name__}: {e}"})
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "sent": body}
    _log_action({"actor": actor, "verb": verb, "payload": body,
                 "confirmed": bool(confirm), "ok": ok,
                 "describe": spec["describe"](body)})
    return {"ok": ok, "verb": verb,
            "sent": body, "result": result, "actor": actor}


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "propose"
    chat = sys.argv[2] if len(sys.argv) > 2 else "studio"
    if cmd == "propose":
        print(json.dumps(propose(chat), indent=2))
    elif cmd == "execute":
        idx = int(sys.argv[3])
        extra = json.loads(sys.argv[4]) if len(sys.argv) > 4 else {}
        print(json.dumps(execute(chat, idx, extra, confirm=True), indent=2))
    elif cmd == "scan":
        print(json.dumps(scan(sys.stdin.read()), indent=2))
