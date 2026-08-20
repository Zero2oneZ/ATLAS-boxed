# PLUGGABLE SVG — the profile-differential artifact
*2026-08-19 · extends GENESIS_CHAIN_PROTOCOL_2026-08-19.md + STATE_BB_OPEN_LEDGER_2026-08-19.md*
*Tom: "an SVG that has the hash unique to the device — plugged in and out, even posted places. The front side is a picture (svg app / picture / digital ticket); plugged in, it completes the hash. Plugged into the profile — that's the user-profile differential."*

---

## 0. The one idea

**An artifact is two halves that only become whole in the right profile.**

- **The face** — a real SVG: a picture, a ticket, a mini-app. Public. Postable.
  Screenshot it, share it, pin it. It leaks nothing.
- **The plug** — a hash commitment embedded in the SVG's metadata. Inert on its
  own. It only *completes* when the artifact is docked into the profile that
  owns it — the profile's chain tip is the missing half.

Posted anywhere → just a picture. Plugged into the rightful profile → the hash
completes, and the ledger (droplet) can verify it. **Plugged into anyone else's
profile → a different hash → doesn't match the ledger → it's dead.**

## 1. Anatomy of the artifact

```xml
<svg xmlns="http://www.w3.org/2000/svg" …>
  <!-- ◈ nixstring:artifact v1
       cid:      sha256 of the face (the picture itself — tamper-evident)
       commit:   sha256(payload ‖ salt)          ← the plug (one-way)
       genesis:  the issuing profile's genesis hash prefix (public)
       issued:   1787…
  -->
  <metadata>{ "nx": { "cid": "…", "commit": "…", "genesis": "…", "issued": … } }</metadata>
  …the actual picture/app/ticket…
</svg>
```

- `cid` — the face's own hash. Change one pixel, the cid breaks.
- `commit` — the payload commitment. The payload is whatever the artifact
  *carries*: a ticket's seat, a badge's rank, a mini-app's entrypoint, a
  product's license. Never stored raw — only the salted hash.
- `genesis` — which profile issued it (public prefix only — pointing at the
  lane, never exposing links).

## 2. The differential — how "plugging in" completes the hash

```
minted:    ledger_hash = sha256(commit ‖ L_owner)      ← stored on the droplet
                                                       at mint time (append-only)

plugged:   candidate   = sha256(commit ‖ L_this_profile_tip)
           match? candidate == ledger_hash
```

- `L_owner` is the issuing profile's chain link at mint time. `L_this_profile_tip`
  is whatever profile the artifact is currently docked into.
- **Only the owning profile's lane produces the matching hash.** The artifact is
  a key cut for one lock.
- The salt (the reveal key) stays in the owner's vault — same discipline as
  nix-security-box's `attest_exposure.py`: prove control without revealing.

## 3. What artifacts are

| kind | face | payload it carries |
|---|---|---|
| **ticket** | event/pass art | seat, event id, admit rule — completed hash = entry |
| **badge** | profile flair | rank/role/achievement — plugs into the profile it belongs to |
| **mini-app** | an SVG with `<script>` or atlas:// entry | app manifest cid — only *runs* when docked (the plug completes the launch permission) |
| **product** | store item art | license + lineage cid — ownership proof for the bazaar |
| **postcard** | a picture with a hidden note | encrypted caption — the recipient's profile is the lock |

## 4. The lifecycle

1. **Mint** — profile creates the artifact; the completed hash lands on the
   droplet ledger (append-only, chain-signed per the genesis protocol).
2. **Post** — the face travels: feed, socials, DM, printed. Public, inert.
3. **Plug** — drop it onto a profile (drag to the shelf, or `atlas://plug/<cid>`).
   The client recomputes the differential against its own lane tip.
4. **Verify** — match → the artifact opens (ticket valid, app runnable, badge
   worn). Miss → it's a picture and nothing more.
5. **Transfer** — sale/gift on the bazaar = the ledger appends a transfer link;
   the artifact's lock re-cuts to the new owner's lane. The old owner's plug
   stops completing.

## 5. Why this is the missing piece of the stack

- The **store** sells digital goods — artifacts are the goods, self-proving.
- The **bazaar** clips products onto profiles — the clip IS the plug.
- **STATE.bb** holds artifact cells: `artifacts.<cid> = { state: owned|posted|sold }`.
- The **droplet router** distributes the faces; it never holds the salt, so it
  can mirror tickets for a million users and couldn't redeem one.
- The **AI mouse** gets a verb: hover any SVG → "plug into profile" is a valid
  edge when the artifact's genesis matches a lane you hold.

## 6. Build order

1. `BACKEND/logic/artifacts/store.py` — mint/plug/verify/transfer (rides genesis_chain + secrets_vault for the salt)
2. SVG writer/reader — metadata block embed + extract (Python + JS)
3. ledger endpoints on the droplet mirror (append-only artifact links)
4. app.jsx: plug gesture (drag an SVG onto the shelf) + artifact cells in STATE.bb
5. ticket + badge as the first two kinds

*The face is for everyone. The plug is for one.*
