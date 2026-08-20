#!/data/Projects/ATLAS/.venv/bin/python3
"""emit_nixi_governor_roadmap.py — push the nixi governor architecture to DCC.

Per the latest spec:
  - nixi is the GOVERNOR AGENT, not a queryable index
  - It is a daemon process that runs always
  - When a new API is created or a new agent makes an edit, nixi is already
    connected to both endpoints and reconciles them
  - When there's a tri-1 conflict, nixi figures it out while maintaining
    working production order
  - nixi maintains the GRAPH DAG that connects every webapp + every agent
  - "the one that is being connected to 2 places" — nixi is the bridge between
    apps, the hole between IO

One claim per architectural primitive. Idempotent.

USAGE:
  BACKEND/logic/nixi_governor/scripts/emit_nixi_governor_roadmap.py

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations
import json, os, subprocess, sys
from datetime import datetime, timezone

DCC = "/data/Projects/ATLAS/bin/dcc"
ENV = {**os.environ, "DCC_AGENT": "nixi_governor_builder"}
NOW = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ─────────────────────────────────────────────────────────────────────
# nixi governor architecture — every primitive as an intent claim
# ─────────────────────────────────────────────────────────────────────
ITEMS = [
    # ──── A. nixi role + doctrine ────
    ("checkpoint", "nixi/role_defined", {
        "status": "done", "who": "nixi_governor_builder",
        "what": "nixi role defined — governor daemon, not a queryable index",
        "why": "per spec: 'nixi is connected from webapp and every other app and maintaining the GRAPH DAG that being created watching the hole between io'",
        "where_loc": "_NIXSTRING_BROWSER/nixi/CLAUDE.md + SKILLS.md (new)",
        "when_iso": NOW,
        "doctrine": (
            "nixi is not an API a developer queries. nixi is the governor agent — "
            "a daemon process that runs always. Every webapp emits a launch claim "
            "to DCC at startup; nixi polls DCC, maintains a connection graph of "
            "every webapp + every agent, and reconciles tri-1 conflicts while "
            "maintaining working production order."
        ),
    }),

    # ──── B. launch claim schema (the standard every webapp emits) ────
    ("intent", "launch_claim_schema/v1", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "Launch claim schema — standard body every webapp emits at startup",
        "why": "nixi reads these to populate its webapp registry + connection graph",
        "where_loc": "bin/dcc (existing) + DCC schema comment",
        "when_iso": NOW,
        "schema": {
            "kind": "launch",
            "scope": "launch/<webapp_name>/<pid>",
            "body": {
                "goal": "string — what the webapp does (the canonical 1-sentence)",
                "requires": "string[] — capabilities/data the webapp needs",
                "provides": "string[] — capabilities/data the webapp offers",
                "pid": "int — process id",
                "port": "int — TCP port (0 if none)",
                "url": "string — base URL (e.g. http://127.0.0.1:7840)",
                "entry_point": "string — first path to hit (e.g. /api/annotate/sign)",
                "owner_email": "string — who maintains it",
                "depends_on": "string[] — other webapps it needs running",
                "launch_cmd": "string — how to start it (e.g. 'bin/nixi_annotate start')",
                "stop_cmd": "string — how to stop it (e.g. 'bin/nixi_annotate stop')",
                "status_cmd": "string — how to check health (e.g. 'bin/nixi_annotate status')",
                "version": "string — semver of the webapp",
                "tags": "string[] — searchable tags",
            },
        },
    }),

    # ──── C. nixi daemon — long-running governor process ────
    ("intent", "nixi_governor/daemon", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "nixi governor daemon — long-running process that watches DCC + maintains graph + reconciles conflicts",
        "why": "per spec: 'we launch nixi as a demon process anyway we creat a new web app nixi get called to coordinate and govern block and maintain a coordinated looping structure throughout database and web app'",
        "where_loc": "BACKEND/logic/nixi_governor/server.py + stores/nixi.sqlite",
        "when_iso": NOW,
        "design": {
            "process_model": "daemon — started at boot, runs forever, supervised by systemd or `while true; do ...`",
            "port": 7860,
            "note": "port 7860 reserved for nixi governor",
            "tick_interval": 5,
            "tick_loop": [
                "1. SELECT * FROM dcc.claims WHERE kind='launch' AND ts > last_seen_ts ORDER BY ts ASC",
                "2. for each new launch claim → upsert webapps registry in stores/nixi.sqlite",
                "3. for each webapp's provides ∩ other webapps' requires → upsert connection in graph",
                "4. SELECT * FROM dcc.conflicts WHERE status IN ('open','reconciling')",
                "5. for each open conflict → run reconciliation loop (see reconcile.py)",
                "6. SELECT * FROM dcc.claims WHERE kind='tri-1' AND status='open' (newly raised)",
                "7. emit DCC kind=governance claim with current graph stats every 60s",
            ],
            "graceful_shutdown": "SIGTERM → flush + emit DCC kind=shutdown claim",
        },
    }),

    # ──── D. nixi connection graph ────
    ("intent", "nixi_governor/graph", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "nixi connection graph — adjacency list of webapps + their provides/requires",
        "why": "per spec: 'maintaining the GRAPH DAG' — nixi needs to know which apps touch which",
        "where_loc": "BACKEND/logic/nixi_governor/graph.py + stores/nixi.sqlite",
        "when_iso": NOW,
        "schema": {
            "webapps": "(name TEXT PRIMARY KEY, pid INT, port INT, url TEXT, entry_point TEXT, goal TEXT, owner_email TEXT, version TEXT, launched_at TEXT, last_seen_at TEXT, status TEXT DEFAULT 'live')",
            "provides": "(webapp_name TEXT, capability TEXT, PRIMARY KEY(webapp_name, capability))",
            "requires": "(webapp_name TEXT, capability TEXT, PRIMARY KEY(webapp_name, capability))",
            "connections": "(src TEXT, dst TEXT, capability TEXT, weight INT DEFAULT 1, last_seen_at TEXT, PRIMARY KEY(src, dst, capability))",
            "reconciliations": "(id INTEGER PRIMARY KEY AUTOINCREMENT, conflict_scope TEXT, webapp_src TEXT, webapp_dst TEXT, started_at TEXT, ended_at TEXT, outcome TEXT, steps_json TEXT)",
        },
    }),

    # ──── E. nixi reconciliation loop ────
    ("intent", "nixi_governor/reconcile", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "nixi reconciliation loop — figure-it-out logic for tri-1 conflicts",
        "why": "per spec: 'if the governer that task arent conflicts and notifies agents the there is a conflict go figure it out while maintaining working production order'",
        "where_loc": "BACKEND/logic/nixi_governor/reconcile.py",
        "when_iso": NOW,
        "algorithm": [
            "1. on conflict(scope=…, kind=tri-1) → fetch both claims' bodies + the contested artifact",
            "2. compute 'production priority' — whichever is referenced by more webapps' `requires` wins",
            "3. propose resolution: 'webapp A wins, webapp B should rebase on A's claim'",
            "4. write DCC kind=propose with the resolution (state in workflow)",
            "5. wait for owner_email of losing webapp to ack (timeout 24h)",
            "6. on ack → apply resolution (state in workflow), update both webapps' claims, mark conflict reconciled",
            "7. on timeout → escalate to kind=escalate + broadcast DCC message to all webapps' owner_email",
            "8. throughout — emit kind=governance claims so the live state is queryable",
        ],
        "principles": [
            "never block production — the winning claim takes effect immediately",
            "the losing claim is preserved (append-only) but marked 'pending rebase'",
            "every step emits a DCC claim so the audit log is complete",
            "if the winning claim would break a dependent webapp, fall back to 'split' — keep both, route differently",
        ],
    }),

    # ──── F. bin/dcc query + bin/dcc launch ────
    ("intent", "bin_dcc/query_command", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "`bin/dcc query goal=...` — semantic query for which webapp matches a goal",
        "why": "developers + nixi governor both need to find the right webapp without grep",
        "where_loc": "bin/dcc (extend) — add `query` subcommand + `--goal --provides --tag` filters",
        "when_iso": NOW,
        "examples": [
            "bin/dcc query goal=insurance-intake          → nixstring_intake, lennox_hub",
            "bin/dcc query goal=annotation-lockin        → nixi_annotate",
            "bin/dcc query provides=mailbox              → nixstring_webmail",
            "bin/dcc query tag=intake,quote               → lennox_hub, nixstring_intake",
            "bin/dcc query --all                          → every launched webapp with status",
        ],
    }),
    ("intent", "bin_dcc/launch_command", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "`bin/dcc launch goal=...` — query + spawn (if not already running)",
        "why": "every other launch script (`./launch hub foo`) becomes a thin wrapper over this",
        "where_loc": "bin/dcc (extend) — add `launch` subcommand",
        "when_iso": NOW,
        "behavior": [
            "1. run `bin/dcc query goal=X` → if a webapp matches AND status='live', return its URL",
            "2. else if a webapp matches AND status='down' or absent → run its `launch_cmd` from the claim body",
            "3. wait for `status_cmd` to return ok (poll up to 30s)",
            "4. emit kind=launch claim for the freshly-spawned webapp",
            "5. return `{name, url, port, pid}` to caller",
        ],
        "use_case": "the nixi governor calls this when it detects a new webapp referenced by an existing one",
    }),

    # ──── G. webapp emit-on-startup migration (11 webapps) ────
    ("intent", "webapp_emit/furniture_pipeline", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "bin/furniture_pipeline emits kind=launch claim at startup",
        "why": "per spec: every webapp declares itself to nixi governor via DCC",
        "where_loc": "bin/furniture_pipeline — append 'dcc_claim launch' after init",
        "when_iso": NOW,
        "goal": "furniture.com cleaning pipeline — JSON → SQLite → multi-sheet XLSX → DCC publish",
        "provides": ["furniture_products_db", "furniture_xlsx_export"],
        "requires": ["dcc"],
        "port": 0,
        "launch_cmd": "bin/furniture_pipeline all",
    }),
    ("intent", "webapp_emit/nixstring_intake", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "BACKEND/api/nixstring_intake/server.py emits kind=launch claim (deferred — service not yet built)",
        "why": "MEGA-PLAN §4 Checkpoint 2",
        "where_loc": "BACKEND/api/nixstring_intake/server.py",
        "when_iso": NOW,
        "blocked_by": "MEGA-PLAN c2 not yet built",
    }),
    ("intent", "webapp_emit/nixi_annotate", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "bin/nixi_annotate start emits kind=launch claim (port 7840, ATH-MaaS lock-in)",
        "why": "migrate the existing webapp to the new standard",
        "where_loc": "bin/nixi_annotate",
        "when_iso": NOW,
        "goal": "annotation lock-in (ATH-MaaS) — notes bind to web element signatures, survive DOM drift",
        "provides": ["annotations", "page_signatures", "pdf_form_extracts"],
        "requires": ["dcc", "ollama_vlm"],
        "port": 7840,
        "launch_cmd": "bin/nixi_annotate start",
    }),
    ("intent", "webapp_emit/nixstream", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "BACKEND/api/nixstream/server.py emits kind=launch claim (port 7850, full social graph)",
        "why": "MEGA-PLAN nixstream — full social primitive",
        "where_loc": "BACKEND/api/nixstream/server.py",
        "when_iso": NOW,
        "blocked_by": "MEGA-PLAN nixstream not yet built",
    }),
    ("intent", "webapp_emit/lyv_hub", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "BACKEND/api/lyv_server emits kind=launch claim (port 7812, realty)",
        "why": "migrate existing hub",
        "where_loc": "BACKEND/api/lyv_server/server.py",
        "when_iso": NOW,
        "goal": "lyv realty hub — listings, property search, ArchViz",
        "provides": ["lyv_listings", "property_search", "archviz"],
        "requires": ["dcc", "proxy_matrix"],
        "port": 7812,
        "launch_cmd": "bin/lyv_server start",
    }),
    ("intent", "webapp_emit/lennox_hub", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "BACKEND/api/lennox (existing) emits kind=launch claim (port 7813, insurance)",
        "why": "migrate existing hub",
        "where_loc": "BACKEND/logic/lennox/server.py",
        "when_iso": NOW,
        "goal": "lennox insurance hub — quote intake, carrier panel, EZLynx routing",
        "provides": ["insurance_quotes", "carrier_panel", "epic_sync"],
        "requires": ["dcc", "ezlynx_api"],
        "port": 7813,
        "launch_cmd": "bin/lennox_server start",
    }),
    ("intent", "webapp_emit/xonnel_hub", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "BACKEND/api/xonnel (existing) emits kind=launch claim (port 7814, decision graph)",
        "why": "migrate existing hub",
        "where_loc": "BACKEND/api/xonnel_hub/server.py",
        "when_iso": NOW,
        "goal": "3xonnel decision graph hub — team workspaces, categorized data, improvised reasoning",
        "provides": ["decision_graphs", "agent_sessions"],
        "requires": ["dcc"],
        "port": 7814,
        "launch_cmd": "bin/xonnel_server start",
    }),
    ("intent", "webapp_emit/homerender3d_hub", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "BACKEND/api/homerender3d (existing) emits kind=launch claim (port 7815)",
        "why": "migrate existing hub",
        "where_loc": "BACKEND/api/homerender3d_hub/server.py",
        "when_iso": NOW,
        "goal": "homerender3d ArchViz hub — render_frames.py, walkthrough, realtor listings",
        "provides": ["renders", "properties", "leads", "room_designs"],
        "requires": ["dcc", "blender_dispatch", "comfyui"],
        "port": 7815,
        "launch_cmd": "bin/homerender3d_server start",
    }),
    ("intent", "webapp_emit/nixstring_webmail", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "BACKEND/api/nixstring_webmail (existing) emits kind=launch claim (port 7820)",
        "why": "migrate existing webmail",
        "where_loc": "BACKEND/api/nixstring_webmail/server.py",
        "when_iso": NOW,
        "goal": "nixstring webmail — IMAP-like folders, Postmark send, per-tenant mailboxes",
        "provides": ["mailbox", "send_email", "receive_email"],
        "requires": ["dcc", "postmark_token"],
        "port": 7820,
        "launch_cmd": "bin/nixstring_webmail start",
    }),
    ("intent", "webapp_emit/swarm", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "BACKEND/api/swarm_server emits kind=launch claim (port 7803)",
        "why": "migrate existing",
        "where_loc": "BACKEND/api/swarm_server/server.py",
        "when_iso": NOW,
        "goal": "swarm server — multi-agent orchestration, cache, query, intel",
        "provides": ["agent_swarm", "cache", "query", "intel", "events", "alerts"],
        "requires": ["dcc"],
        "port": 7803,
        "launch_cmd": "bin/swarm_server start",
    }),
    ("intent", "webapp_emit/proxy_matrix", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "BACKEND/api/proxy_matrix emits kind=launch claim (port 7800)",
        "why": "migrate existing — the recursive entrypoint",
        "where_loc": "BACKEND/api/proxy_matrix/server.py",
        "when_iso": NOW,
        "goal": "recursive proxy_matrix — routes by host + path to backends",
        "provides": ["route_registry", "health", "route_reflection"],
        "requires": ["dcc", "every_webapp"],
        "port": 7800,
        "launch_cmd": "bin/proxy_matrix start",
        "critical": True,
    }),
    ("intent", "webapp_emit/legacy_7000", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "BACKEND/api/legacy or :7000 server emits kind=launch claim",
        "why": "migrate existing",
        "where_loc": "BACKEND/api/legacy/server.py (find actual path)",
        "when_iso": NOW,
        "goal": "legacy :7000 server — id/invite/admin routes from old platform",
        "provides": ["legacy_id", "legacy_invite", "legacy_admin"],
        "requires": ["dcc"],
        "port": 7000,
        "launch_cmd": "bin/legacy_server start",
    }),

    # ──── H. the bridge — nixi connects every webapp to every other webapp ────
    ("checkpoint", "nixi/the_bridge", {
        "status": "done", "who": "nixi_governor_builder",
        "what": "nixi is the bridge between every webapp — the one connected to every pair",
        "why": "per spec: 'the one that is being connected to 2 place when a new apis created or new agent makes a edit its connect the to the web app nixi is connected from webapp and every other app'",
        "where_loc": "_NIXSTRING_BROWSER/nixi/SKILLS.md (the LAW for the governor)",
        "when_iso": NOW,
        "doctrine": (
            "Every webapp emits kind=launch. nixi maintains a connection graph: "
            "for every pair (A, B) where A.requires ∩ B.provides ≠ ∅, nixi opens "
            "a reconciliation channel. When A or B emits a kind=state claim that "
            "breaks the other, nixi runs the reconcile loop. When a new webapp "
            "is added, nixi diffs its provides/requires against every existing "
            "webapp and opens new channels."
        ),
    }),

    # ──── I. architecture principles ────
    ("intent", "architecture/wuriable_prompt", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "nixi is a wuriabe prompt engine — its prompt is editable while running",
        "why": "per spec: 'the app as whole as a wuriable prompt engineering is nixi she is the most aligned and will be built as the first agent to be scoped by architecture'",
        "where_loc": "BACKEND/logic/nixi_governor/prompt.py + stores/nixi.sqlite (prompts table)",
        "when_iso": NOW,
        "plan_steps": [
            "prompts table: (name, version, body, author, created_at)",
            "POST /api/nixi/prompt/{name} → save new version, emit kind=prompt claim",
            "on daemon tick → reload active prompt if version changed",
            "audit: every prompt change is a DCC kind=prompt claim with full diff",
        ],
    }),
    ("intent", "architecture/first_agent", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "nixi is the FIRST agent scoped by the architecture — it sets the precedent",
        "why": "per spec: 'will be build as the first agent to be scoped by architecture'",
        "where_loc": "_NIXSTRING_BROWSER/nixi/SKILLS.md (LAW 0: governor precedes all)",
        "when_iso": NOW,
    }),

    # ──── J. operational ────
    ("intent", "ops/nixi_supervisor", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "bin/nixi_governor launcher — start/stop/status/tail with PID supervision",
        "why": "every long-running daemon needs a launcher; mirrors bin/nixi_annotate",
        "where_loc": "bin/nixi_governor",
        "when_iso": NOW,
        "subcommands": [
            "start — nohup daemon, write PID file at /tmp/nixi_governor.pid",
            "stop — SIGTERM, wait for clean exit",
            "status — curl localhost:7860/health + tail last tick log",
            "tail — follow /tmp/nixi_governor.log",
            "graph — dump current connection graph as ASCII tree",
        ],
    }),
    ("intent", "obs/agent_snake_integration", {
        "status": "pending", "who": "nixi_governor_builder",
        "what": "agent_snake TUI shows live nixi graph + governance claims",
        "why": "operators see the whole system through agent_snake; nixi feeds it",
        "where_loc": "BACKEND/logic/agent_snake/store.py — add /api/nixi/graph + /api/nixi/conflicts",
        "when_iso": NOW,
    }),
]


def emit(kind, scope, body):
    r = subprocess.run(
        [DCC, "claim", kind, scope, json.dumps(body)],
        capture_output=True, text=True, env=ENV, timeout=30,
    )
    ok = r.returncode == 0
    last = (r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "") or r.stderr.strip()
    return ok, last[:90]


def main():
    done = 0
    fail = 0
    for kind, scope, body in ITEMS:
        ok, last = emit(kind, scope, body)
        print(f"  {'OK' if ok else 'XX'}  {kind:11s} {scope:50s} {last}")
        if ok:
            done += 1
        else:
            fail += 1
    print(f"\n{'-' * 78}\n{ITEMS[0][0]} claims: {done} ok, {fail} failed (of {len(ITEMS)} items)")
    print(f"viewable via: bin/dcc claims nixi_governor_builder")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())