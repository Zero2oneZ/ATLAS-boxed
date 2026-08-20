# STATE.bb — the client as a hashed state machine on the open ledger
*2026-08-19 · extends GENESIS_CHAIN_PROTOCOL_2026-08-19.md · Tom: "even the boolean values of the settings get hashed — this is basically a state machine that gets booleans turned on and off and simply added to while the client is OPEN, and the space where it rests on the ledger in the droplet gets added to from genesis — so many devices can be open without upsetting their place in the open ledger portion."*

---

## 0. The one idea

**Every atom of client state is an addressable, hashed cell. The client "OPEN" is a live state machine flipping cells. The droplet keeps one append-only lane per device, rooted at genesis. Lanes never share a head, so a thousand open devices never collide.**

Settings booleans. History entries. The hardware map. nixstring mail state. Theme. Rail layout. All of it = cells. A cell flip is an event. Events chain. The lane head is the device's current truth.

## 1. State cells (.bb atoms)

```
cell = {
  path:  "settings.theme.dark_mode"        # the address — dotted, stable forever
  type:  bool | int | str | json | blob_ref
  value: true
  ts:    1787...
  prev:  sha256 of the previous event on THIS LANE
}
cid  = sha256(path ‖ value ‖ ts ‖ prev)    # the cell-flip's identity
```

- **Booleans are first-class** — `settings.panels.left_open = true` is a cell flip, hashed like everything else. The GUI's entire state becomes legible to the chain.
- `blob_ref` for big things (mail bodies, images): the cell holds the CID, the blob rides the bundle store.
- Everything is a `.bb` — the state machine itself is a .bb program; cell flips are its instructions. (gently doctrine: if it computes, it's a .bb.)

## 2. The OPEN state (client-side)

While the client is open, it runs the live fold:

```
OPEN_state = fold(lane)        # replay the lane = current state of everything
flip(path, value):
    append cell to local lane JSONL
    emit to droplet lane (when online)
```

- The fold IS the app state — React renders from it; the shell restores from it. Close the app, reopen: the fold rebuilds the exact desktop. **The state machine never loses its place because the lane never forgets.**
- Offline flips queue locally and merge when the lane reconnects — no conflict possible, because…

## 3. The open ledger (droplet-side) — lanes, not lines

```
genesis L0 (the device's)
  └─ lane: [e1][e2][e3]…[eN]   ← this device's append-only event chain
```

- **One lane per device.** The droplet stores `lanes/<device_id>.jsonl` — each rooted at that device's genesis link, each with its own head.
- **Novel changes reflect at the head of the lane** — appends only ever touch the lane's own tip, so N devices open at once touch N different files. *No device can upset another's place — there is no shared mutable surface to fight over.*
- The droplet is a mirror + a router (per DROPLET_COMPUTE_ROUTER): it cannot read encrypted cell values, it cannot inject events (each is chain-signed), it cannot reorder (prev_hash pins order).
- Sync proof rides the genesis ratchet: the droplet's "I have your lane through eN" is itself an HMAC'd claim the client can verify.

## 4. What becomes cells (the sweep)

| surface | cells |
|---|---|
| settings | every boolean/select/text — `settings.*` |
| hardware map | `hw.gpu0.vram_total`, `hw.cpu.cores` — written at genesis, updated on change |
| history | `history.<ts>` — every navigation a cell |
| nixstring mail | `mail.inbox.<cid>`, `mail.prefs.*` — bodies as blob_refs |
| tabs/shelf | `ui.tabs.open[]`, `ui.shelf.pinned[]` |
| workflows | automation DAG refs — `wf.<id>.enabled = true` |
| identity | `identity.display_name`, avatar blob_ref — chain-signed, portable across the user's devices |

## 5. Multi-device = the point

A user's laptop and desktop are **two lanes off the same identity genesis**. Both open at once. The droplet mirrors both. Shared state (mail) lives in a *shared lane* both devices hold proofs for; device-local state (window bounds) stays in the device lane. "Logged in everywhere, consistent nowhere broken" — the lanes make it structural instead of a sync nightmare.

## 6. Relation to what exists

| piece | role |
|---|---|
| BootChain (`beacon/chain.rs`) | the per-lane ratchet — port of record |
| face_chain.rs | continuity validation per lane |
| tau JSONL discipline | the lane file format (append-only, read-time migration) |
| DCC | the *coordination* ledger — STATE.bb lanes are the *state* ledger; DCC claims announce, lanes carry |
| token_gate | flips that DO things (settings that fire actions) go through the gate |
| .bb everywhere | the state machine is a .bb program; `gently-metabolism` OpKinds are the instruction vocabulary |

## 7. Build order

1. `BACKEND/logic/state_bb/store.py` — cell + lane append/fold/verify (BootChain port)
2. droplet lane mirror endpoint (append-only, chain-verified writes)
3. settings → cells migration (the first domain; every toggle a flip)
4. history + hardware map cells
5. mail state cells
6. multi-device lane registry (identity genesis → device lanes)

*"The client is the state machine; the droplet is where the state machine's proof rests. Neither trusts the other; the chain is the trust."*
