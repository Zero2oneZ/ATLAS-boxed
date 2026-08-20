# GENESIS CHAIN — the sovereign client protocol
*2026-08-19 · Tom's design: own the stack. Sessions frozen client-side, droplet is a mirror that must PROVE continuity to touch the client, and the chain starts at installation genesis.*

> **One sentence:** the client device holds the keys and the sessions; the droplet holds a mirror and a *chain link*; neither half alone can decrypt, push, or mutate — continuity from genesis IS the authentication.

---

## 0. What this kills

- **Platform lockout power.** Social sessions (Discord, TikTok, X, Gmail) live FROZEN in the client's browser profile, encrypted at rest. Posting happens from the device the platform already trusts — the user's own. Rate limits and ToS still exist, but there is no server of ours to subpoena, ban, or breach that holds anyone's session. *There is no honeypot.*
- **Server-side breach = nothing.** The droplet holds ciphertext mirrors and chain links. Not keys.
- **Gmail becomes a dumb pipe.** nixstring mail encrypts BEFORE the Gmail API sees it. Google stores gibberish. The recipient's client decrypts. Their scanning AI gets noise.
- **Physical-touch requirement.** Decryption requires a local factor — the device must be physically present and unlocked. Remote attackers get a vault they cannot open.

---

## 1. Genesis — installation day

At first boot, the client:

```
hw = SHA256(machine-id || CPU-info || TPM-or-disk-serial || install-nonce)
identity = Ed25519 keypair (generated on-device, private key NEVER leaves)
K_master = random 32 bytes
K_master = K_local XOR K_chain          ← the split: two halves, XOR-joined
G0 = { hw, identity_pubkey, created_at, prev: "0"*64 }   ← the genesis link
L0 = SHA256(G0)                         ← the first chain link
K_chain := HKDF(L0, "chain-half")       ← chain half DERIVES from the link
```

- `K_local` → client vault file, 0400 (→ keyring at Fork-4-B, TPM at 4-D).
- `L0` + `identity_pubkey` + `hw` → registered with the droplet. The droplet stores ONLY the link and the pubkey. It never sees K_local, never sees K_master.
- Optional external anchor (the Instruction-Bucket move): `L0` gets written into a BTC-anchored proof, so genesis time is unforgeable even by us.

**Genesis is the root of all trust. Everything after must chain to it.**

## 2. The chain — every session is a link

The client's secrets vault (the JSONL design from the tau scan) gains one field per entry: `prev_hash`. The file becomes a hash chain:

```
E_n = { id, parent_id, ts, type: set|revoke|rotate, slot, blob, prev_hash: SHA256(E_{n-1}) }
```

Same for sessions: when a browser session is frozen/stored/updated:

```
S_n = { session_id, site, frozen_at, cookie_blob_enc, prev_session: L_{n-1} }
L_n = SHA256(S_n)        ← the link ratchets forward
```

Both sides keep the current `L_n`. The chain is the shared secret that *proves shared history* without revealing content.

## 3. The droplet must prove continuity to touch the client

Any droplet→client write (config change, network settings CRUD, automation push, frontend update manifest) carries:

```
proof = HMAC(key = HKDF(L_n, "droplet->client"), payload_hash || nonce || ts)
```

The client verifies against **its own** current link, executes, then both sides ratchet: `L_{n+1} = SHA256(L_n || payload_hash)`. Replayed proofs die (old link). Forked chains die (hash mismatch). A droplet that got popped *yesterday* can't prove *today's* link — the ratchet moved without it.

Client→droplet is the mirror: same construction, opposite direction key.

**Changes stay local to the device because the droplet can only ever *propose* — the client verifies continuity and applies.**

## 4. Frozen sessions — the social stack

- Cookies/tokens captured from the client's own logged-in tabs (the shell already has `session.cookies` primitives) are encrypted with K_master and frozen into the vault as `S_n` entries.
- The automation runner (headless or GUI, client-side) thaws a session INTO the browser process at run time, in memory, and never writes it anywhere else.
- **Blast shelf posts through the thawed session from the device.** The platform sees the user's real browser, real device, real IP. That's the whole point: *they can't do shit about it* because there is no bot fingerprint to ban — it's the user's own browser, driven.
- The droplet's role: queue + scheduling + results mirror. "Post this at 6pm" lives on the droplet; the *session* that posts it never leaves the client.

## 5. nixstring mail through Gmail — google gets gibberish

```
plaintext → AES-256-GCM(K_recipient-shared or per-thread key) → base64 → gmail body
```

- Gmail transports and stores ciphertext. Google's AI training, scanning, subpoena response: gibberish.
- Key exchange rides the identity layer: each user's genesis pubkey is on the droplet (public); ECDH between the two pubkeys derives the thread key. The droplet brokers pubkeys, never derives keys.
- nixstring mail client decrypts locally. A Gmail UI screenshot shows noise; the nixstring client shows the letter.

## 6. Physical-touch enforcement

- Thaw/freeze/post operations require the local unlock factor (keyring unlock = login session, later TPM attestation).
- Headless client (always-on node): unlock cached with a TTL; expiry re-locks. The TTL window is the explicit tradeoff the user accepts per device.
- **A physically seized, locked device yields ciphertext + half a key that needs a chain link that has already ratcheted away.**

## 7. The failure table (honest)

| event | consequence | recovery |
|---|---|---|
| droplet breached | attacker gets ciphertext mirrors + stale link | links ratchet forward; client rejects; rotate |
| client stolen (locked) | ciphertext + K_local only — no chain half | user revokes from a new device via recovery kit |
| client dies | chain tip lost | **recovery kit needed**: at genesis, export L0 + K_chain recovery share (paper/second device). No kit = the vault is bricked BY DESIGN. This must be a forced step at install. |
| user forgets to re-lock | TTL window exposure | short TTLs on the signing tier |
| platform ban wave | account-level, not infrastructure-level | the infrastructure is unbannable; accounts are the user's to risk |

## 8. What we already have vs what's new

| piece | status |
|---|---|
| AES-GCM + HKDF + AAD vault crypto | **built** (`bin/secrets_store.py`) |
| append-only JSONL with parent_id | **spec'd** (tau redesign doc) — add `prev_hash` per entry |
| session cookie capture primitive | **exists** in shell (`session.cookies`) — needs the freeze path into vault |
| chain ratchet + HMAC proofs | **new** — `BACKEND/logic/genesis_chain/` |
| BTC anchor at genesis | optional, Instruction-Bucket precedent |
| Gmail ciphertext transport | nixstring mail exists (:7829) — add the encrypt-before-send leg |
| droplet update-verify middleware | **new** — pairs with the X-Atlas-Edge verifier (Fork 3-A) |
| recovery kit flow at install | **new** — onboarding hub |

## 9. Build order

1. `genesis_chain/store.py` — link table, ratchet, HMAC prove/verify (pure module + tests)
2. vault `prev_hash` chaining (folds into the secrets.jsonl brick)
3. session freeze/thaw into vault (shell → vault → runner)
4. droplet update-verify middleware (the client side of Fork 3-A)
5. genesis onboarding flow + recovery kit (HUBS onboarding)
6. gmail ciphertext leg in nixstring mail

*This is the architecture where "physically touched to hack" stops being a slogan and becomes a property.*
