# CLIENT_SECRETS_JSONL — the tau-informed redesign
*2026-08-19 · source scan: github.com/huggingface/tau @ /tmp/tau-scan (97 files, 3-agent deep scan)*

> **One sentence:** secrets stop being a rewritten JSON file and become an **append-only JSONL journal** — every set/rotate/revoke is an entry with `id` / `parent_id` / `timestamp`, the current value is a *fold* over the stream, and the file lives **client-side** (browser profile / client machine), encrypted with the AES-GCM/HKDF pattern ATLAS already runs in `bin/secrets_store.py`.

---

## 1. Why tau, and what the scan found

Tau (HF's teaching coding agent) does two things brilliantly: **sessions as append-only JSONL trees** and **credentials as a tiny validated file with atomic writes**. Three agents scanned it: session layer, harness/events, credentials/auth. The full findings per area:

### 1a. Session layer (the discipline we adopt for secrets)

- One JSONL per session under `~/.tau/sessions/<slug>-<sha256(cwd)[:6]>/`.
- Every line: pydantic-validated discriminated union on `"type"`, all sharing `BaseSessionEntry{id, parent_id, timestamp}`. Nine types: `message`, `model_change`, `thinking_level_change`, `compaction`, `branch_summary`, `label`, `leaf`, `session_info`, `custom`.
- **Branching = appending a `leaf` pointer entry.** No copies, no deletes, no branch tables. `path_to_entry()` walks parent_id backlinks root→leaf with cycle detection.
- **Compaction is replay-time only.** A `compaction` entry records `replaces_entry_ids`; the fold drops them and injects the summary. The file is never rewritten. *"The extension API may break in lockstep, but user session history must not."*
- **Migration is read-time only** (`_migrate_session_entry`) — legacy shapes are translated on load, never on write.
- **Crash-healing**: a message write is two lines (message + leaf). On retry, durable lines are detected and skipped. A reconcile pass in `finally` re-persists anything that emitted `message_end` but never landed.
- Read with `split("\n")`, **never** `splitlines()` — U+2028/U+2029/U+0085 can live unescaped inside JSON strings.
- **Persistence is a push-subscriber on the event stream**, not the consumer — UI teardown can't lose writes.

### 1b. Credentials (what to keep, what to fix)

- One file `~/.tau/credentials.json`, mode **0600**, written **atomic temp+replace** (`NamedTemporaryFile` → chmod 0600 → `os.replace` → chmod again), temp always unlinked.
- Three value shapes: bare string (legacy), `{"type":"api_key","key"}`, `{"type":"oauth","access","refresh","expires","account_id"?,"metadata"?}`.
- Strict validation both directions (`extra="forbid"`, bool-rejection on ints, JSON-value checks on metadata).
- **Read precedence**: stored API key → stored OAuth access → env var. Stored shadows env.
- **Refresh with race safety**: per-credential `asyncio.Lock` cached in a `WeakKeyDictionary` per event loop; store re-read *inside* the lock; written back only if changed. This kills the refresh-token-rotation race.
- Refresh skew: 60s default, 300s Anthropic; Copilot keeps the long-lived token in `refresh` and re-exchanges.
- OAuth flows: browser+PKCE with a localhost callback server (silenced request logging — the request line carries `?code=…`), raced against manual paste (4 accepted paste shapes), and RFC 8628 device code.
- **Weaknesses (our edge)**: no encryption at all (plaintext + 0600); no multi-account (one slot per provider, second login overwrites); redaction is partial (only the Anthropic path scrubs echoed secrets from errors; Codex raises with the raw token response body); no output scrubber for `sk-*` shapes in logs; the containing dir gets default umask unless the trust store ran first.

### 1c. Harness/events (the wiring model)

- One typed event stream is the contract between provider adapters, the loop, the TUI, RPC, extensions, **and persistence**.
- Repair-on-read: `repair_tool_history` runs before every model call; the durable record keeps the failures, the consumer sees the repaired view.
- `AgentSettledEvent` vs `AgentEndEvent` — orchestration happens between them.

---

## 2. The redesign: `secrets.jsonl` (client-side vault)

### File & location

```
~/.nixstring/secrets.jsonl        # client machine, mode 0600, dir 0700
~/.nixstring/secrets.jsonl.lock   # flock around every append (tau lacks locking — we add it)
```

Client-side means: the browser shell's machine. The droplet never holds these. Browser socials logins, API keys a user pastes, OAuth tokens from hub connectors — all live here.

### Entry format (tau's BaseSessionEntry, adapted)

```json
{"id":"sec-<hex>","parent_id":"sec-<prev-tip>","timestamp":1787...,"type":"set",
 "service":"twitter","account":"@handle","kind":"oauth",
 "blob":{"ciphertext":"<b64>","nonce":"<b64>"},"meta":{"expires":...}}
```

Entry types (discriminated union, `extra="forbid"`):

| type | fields | meaning |
|---|---|---|
| `set` | service, account, kind, blob | create or rotate a secret (new tip for that slot) |
| `revoke` | service, account, reason? | tombstone — fold treats slot as absent; the old ciphertext stays in history (already encrypted, harmless) |
| `label` | service, account, label | human name for the picker ("work twitter") |
| `checkpoint` | hash | SHA-256 of the stream so far — integrity anchor tau lacks |
| `info` | version, created_at | first line of a fresh file |

Rules stolen wholesale:
- **Append-only, never rewritten.** Rotation = a new `set`. History is permanent.
- **`parent_id` chains** entries; the fold is: latest non-revoked `set` per `(service, account)` wins.
- **Multi-account is free** — the slot key is `(service, account)`, not just service. Tau can't hold two twitters; we can. This matters for the socials hub.
- **Read-time migration only**, `split("\n")`, crash-healing: every append is fsync'd; a torn last line is detected by hash/parent mismatch and quarantined, not fatal (tau: one bad line kills the load — we fix that).

### Crypto (we already have it — do NOT adopt tau's plaintext)

Reuse `bin/secrets_store.py`'s pattern exactly: master key at `~/.nixstring/master.key` (0400), HKDF-SHA256(master, salt=per-client salt, info=`b"nixstring-secrets-v1"`), AES-256-GCM with **AAD = `service:account`** (binds ciphertext to its slot, prevents swap). Only `blob` is encrypted — service/account/kind stay cleartext so the fold and the picker work without the key.

### Read path (kills localStorage auth)

A tiny localhost endpoint in the browser backend (:7805):

```
GET  /api/secrets/list                 → slots only (service, account, kind, label) — NO VALUES
POST /api/secrets/get  {service, account} → the decrypted value, over loopback only
POST /api/secrets/set  {...}           → encrypt + append
POST /api/secrets/revoke {...}
```

- `get` refuses non-loopback callers (same rule as pool node keys).
- `app.jsx` migrates: `atlas_session` / `atlas_wallet` move from `localStorage` into the vault; the app asks `/api/secrets/get`, never stores.
- Resolver precedence (tau's order, extended): **vault → env var → identity server**. Cache in-memory with the tau pattern: per-slot async lock, refresh inside the lock, write back only if changed.

### Redaction (tau's gap, our rule)

- Any error path that echoes a request/response body passes through one `scrub(text)` that replaces every known vault value ≥8 chars with `<redacted>` — kept as a live set, cheap because the vault is small.
- The recorder already redacts passwords at capture; the vault adds: when a recording's LOCAL slot names a vault key, replays pull the value from the vault at runtime — the recording never stores it.

---

## 3. The session-tree model, applied

Tau's session tree maps directly onto the automation recorder's lifecycle:

```
recording session (raw events JSONL — ALREADY append-only)
  ├─ leaf: analyzed        (LLM separation pass output = an entry)
  ├─ leaf: promoted        (workflow_id = an entry)
  └─ branch: re-recorded from step N  (parent_id = that event's id)
```

`recorder.py` gains a `parent_id` on events (today it's flat `seq`) and a `leaf` pointer row — then "re-record from step 3" is tau's branch: append a leaf pointer, keep recording, old tail stays forever. The analysis fold reads root→leaf only. Same trick, same code shape as tau's `path_to_entry`.

And agent sessions generally (branch_ledger, cascade steps) get the same treatment when they move to JSONL: id/parent_id/timestamp, leaf pointers, replay-time compaction.

---

## 4. What we deliberately do NOT take

| tau choice | why not |
|---|---|
| plaintext credentials.json | we have AES-GCM + HKDF already |
| one slot per provider | socials hub needs multi-account |
| implicit versioning | we add `info` entry + `checkpoint` hashes |
| no locking | flock around appends (DCC is Postgres; this file is local — flock suffices) |
| `splitlines()`-class bugs | `split("\n")` + quarantine bad lines |
| no revocation call on /logout | fine for them (API keys); our revoke entry + (later) provider revoke hook |

---

## 5. Build order (DCC tasks)

1. **secrets_jsonl store** — `BACKEND/logic/secrets_vault/store.py`: append/fold/list/get/set/revoke, AES-GCM via existing helpers, flock, checkpoint entries, quarantine. Tests first (round-trip, rotation, revoke, torn line).
2. **:7805 endpoints** — `/api/secrets/*`, loopback-only on `get`.
3. **app.jsx migration** — `atlas_session`/`atlas_wallet` out of localStorage into vault reads; LAW_8 honored.
4. **recorder parent_id + leaf** — branch-from-step-N.
5. **scrub pass** — vault values redacted from error/log paths.

*Precedent: this doc's claims come from the scan, not memory — tau source at /tmp/tau-scan (re-clone if gone).*
