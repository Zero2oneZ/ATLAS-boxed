# nixi/SKILLS.md · THE LAW
*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-27*

> **For every ATLAS agent and every webapp:** Read this file before doing
> anything else. It is the law that binds the system. If you find yourself
> violating it, stop.

---

## LAW 0 — nixi is the governor

> nixi is the FIRST agent. Not a queryable index. Not an API. A daemon
> process that runs always, watches the graph/DAG that connects every
> webapp and every other agent, and reconciles tri-1 conflicts while
> maintaining working production order.

Every webapp emits a `kind=launch` claim to DCC at startup. nixi polls DCC
and maintains the live connection graph. When you (any agent, any webapp)
emit a claim that affects another webapp's claims, nixi runs the
reconcile loop.

## One sentence

**nixi is the bridge between every webapp — the one connected to every
pair, watching the hole between IO, maintaining the GRAPH DAG.**

## LAW 1 — append-only or it didn't happen

> Every byte that an ATLAS agent produces ends up in DCC
> (`claims`/`messages`) or in one of the `stores/*.sqlite` files.
> Nothing lives in ad-hoc JSON / `.txt` / agent-private caches.

If you find yourself writing JSON to a file outside `stores/`, you've
drifted. Stop and read the plan.

## LAW 2 — every webapp declares itself

> Every webapp's startup script emits a `kind=launch` claim to DCC with
> `{goal, requires, provides, pid, port, url, entry_point, owner_email,
> depends_on, launch_cmd}` body fields. nixi reads these.

This is the queryable surface. `bin/dcc query goal=X` returns the
webapp(s) that match. `bin/dcc launch goal=X` finds-or-spawns.

## LAW 3 — tri-1 conflicts go through nixi

> When two claims on the same scope/artifact contradict, it's a tri-1
> conflict. The losing claim is preserved (append-only) but marked
> 'pending rebase'. The winning claim takes effect immediately.
> Never block production.

The reconciliation protocol is logged in `reconciliations`:

```
read_claude_md  →  proposed  →  reviewed  →  applied  →  verified
```

nixi runs this loop. Agents don't negotiate tri-1 conflicts directly.

## LAW 4 — nixi is wuriabe

> nixi's prompt is editable while running. Every prompt change emits a
> `kind=prompt` claim with full diff. nixi reloads the active prompt if
> the version changed at next tick.

`POST /api/nixi/prompt/{name}` → save new version + emit claim.

## LAW 5 — every state transition emits a claim

> open / advance / done / approve / reject / submit / lock-in / rehydrate
> / sign / attach / describe / spawn / pin / share / follow / block /
> react / reply → all are claim kinds.

If you did something ATLAS-visible and didn't emit a claim, it didn't
happen.

## The nixi tick loop (5s interval)

```
1. read new launch claims (kind='launch', ts > last_seen)
   → upsert webapps registry + connection graph
2. read open conflicts (status IN ('open','reconciling'))
   → run reconcile loop
3. read new tri-1 claims (kind='tri-1', status='open')
   → mark as conflicts, start reconcile
4. emit kind=governance claim every 60s with current graph stats
5. graceful shutdown: SIGTERM → flush + emit kind=shutdown
```

## Connection graph

```
webapps         (name, pid, port, url, entry_point, goal, owner_email,
                 version, launched_at, last_seen_at, status)
provides        (webapp_name, capability)
requires        (webapp_name, capability)
connections     (src, dst, capability, weight, last_seen_at)
reconciliations  (id, conflict_scope, webapp_src, webapp_dst,
                  started_at, ended_at, outcome, steps_json)
```

A **connection** exists between A and B when
`A.requires ∩ B.provides ≠ ∅`. nixi opens a reconciliation channel
between every connected pair.

## Launch claim schema (v1)

```json
{
  "kind": "launch",
  "scope": "launch/<webapp_name>/<pid>",
  "body": {
    "goal":        "string — one sentence on what the webapp does",
    "requires":    ["string[]"],
    "provides":    ["string[]"],
    "pid":         "int",
    "port":        "int",
    "url":         "string",
    "entry_point": "string",
    "owner_email": "string",
    "depends_on":  ["string[]"],
    "launch_cmd":  "string",
    "stop_cmd":    "string",
    "status_cmd":  "string",
    "version":     "string",
    "tags":        ["string[]"]
  }
}
```

## How to read this file as an agent

If you're a Claude session starting work on ATLAS:

1. `bin/dcc query goal=<your task>` — find the webapp(s) that handle it.
2. If none exist, build one following the schema in §"Launch claim schema".
3. Emit `kind=launch` at startup.
4. Emit `kind=state` on every transition.
5. If you conflict with another webapp's claim, let nixi reconcile.

## How to read this file as a user

If you're Tom asking "what does my system look like right now":

```bash
bin/dcc query --all               # every launched webapp
bin/dcc query goal=insurance      # which app handles insurance?
bin/dcc launch goal=archviz       # find-or-spawn the right one
bin/dcc claims nixi_governor_builder  # nixi's governance stream
```

## Hash
- `SKILLS.md` sha: *(computed at render time)*
- Last review: when a new webapp_kind is added
- Next review: when nixi governor daemon ships (Task #19)