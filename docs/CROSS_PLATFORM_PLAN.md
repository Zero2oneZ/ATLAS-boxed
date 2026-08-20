# CROSS-PLATFORM CLIENT — the download-and-install plan
*2026-08-19 · Tom: "it needs to be processed from the download and install — plan android ios windows macos linux versions and install our needs"*

> The artifact architecture (pluggable SVGs, frozen sessions, the vault, the
> genesis chain) only works if **the client is an installable thing** a normie
> downloads. This is that plan: what ships per platform, what the core is, and
> what tooling gets installed today.

---

## 0. What "the client" is (the thing being installed)

```
┌─────────────────────────────────────────────┐
│  the shell (browser GUI — Electron/WebView) │
├─────────────────────────────────────────────┤
│  the CORE (vault · genesis chain · state.bb │
│            artifacts · session freeze/thaw) │
├─────────────────────────────────────────────┤
│  the fleet (local services :7805/:7831/…)   │
└─────────────────────────────────────────────┘
```

Desktop ships all three layers. Mobile ships shell + core; the fleet stays
behind (the droplet router covers heavy compute anyway).

## 1. The core question: what language is the core?

The core (vault, genesis ratchet, artifacts, freeze/thaw) is small crypto:
SHA-256, HKDF, AES-256-GCM, Ed25519. Today it's Python (fresh, tested:
`secrets_vault/store.py`, `genesis_chain/store.py`).

**The decision: one Rust core.** Not because Rust is fashionable — because:

1. **It already exists in the legacy.** `beacon/chain.rs` is the ratchet, in
   Rust, tested in production. `telos-blind-vault` is the vault crypto, in Rust.
2. **One core compiles to every target**: native (desktop sidecar), WASM
   (web), UniFFI → Swift/Kotlin (mobile).
3. Mobile can't ship a Python interpreter sensibly; desktop can but shouldn't
   have to for the trust-critical path.

**Plan:** `nixstring-core` Rust crate with three bindings. Python stores stay
as the reference implementation and the desktop fleet's local version; the Rust
core is the portable one. Both validate the same journal format (the JSONL is
the contract — language-agnostic).

## 2. Per platform

### Linux / Windows / macOS (desktop) — the full stack
- **Shell:** Electron (already works — Electron 31, real WebContentsView browsing).
- **Installer:** **electron-builder** → AppImage/deb (Linux), NSIS (Windows), dmg (macOS).
- **Core/fleet:** Python sidecar for now (the fleet is 33 services — they're
  Python; they ship as a bundled runtime or a first-run bootstrapper that
  installs them), Rust core for the vault/chain path.
- **Auto-update:** electron-updater from the droplet — updates carry genesis
  chain proofs (the droplet proposes, the client verifies continuity before
  applying — the ratchet gates updates too).

### Android
- **Shell:** Capacitor (wraps the web app) or a native WebView shell. The
  "browser with logged-in socials" = Android WebView tabs with a persistent
  cookie jar per profile.
- **Core:** Rust → UniFFI → Kotlin bindings. Vault on-device (Android Keystore
  can hold the master key — hardware-backed where available).
- **Fleet:** none local; heavy compute routes through the droplet to workers.
- **Store:** Play Store, or direct APK for the dogfood ring.

### iOS
- **Shell:** WKWebView shell (Apple mandates WebKit — every iOS "browser" is
  this; ours is too). Capacitor again.
- **Core:** Rust → UniFFI → Swift. Master key in the iOS Keychain
  (Secure Enclave where present — the "physically touched to hack" property
  gets a hardware enforcer).
- **Note:** iOS background limits mean automations need the droplet to queue
  and the device to drain on open — the claim-based pull model already assumes
  this.
- **Store:** App Store (review notes: encryption export compliance — standard
  exemption for user-data crypto).

### The web context (no install)
A degraded tier: droplet-served frontend, no local vault (or an in-browser
WASM vault with device-local keys). Read-mostly. The store and feeds work;
sessions and automation require the install. The download page IS the upgrade
path — artifacts posted in feeds render locked and say "open in the app."

## 3. Install our needs (today)

| tool | for | status |
|---|---|---|
| electron-builder | desktop installers | install now |
| electron-updater | chain-verified auto-update | install now |
| @capacitor/core+cli, android, ios | mobile shells | install now |
| Rust toolchain + wasm-pack + uniffi | the core crate | check nix shell (already in /home/tom/Projects flake) |

Signing/identities needed from Tom (not installable by me):
- Apple Developer account ($99/yr) — iOS + macOS notarization
- Google Play account ($25 once) — Android
- Windows code-signing cert (or ship unsigned-with-warnings initially)

## 4. Build order

1. **electron-builder on the existing shell** → a Linux AppImage today
   (dogfood: the shell installs itself).
2. **nixstring-core Rust crate** — port `genesis_chain/store.py` semantics +
   `secrets_vault` crypto (the legacy `beacon/chain.rs` is the head start);
   the JSONL journal format is the compat contract, tests must round-trip
   journals between Python and Rust.
3. electron-updater with chain-verified update manifests.
4. Capacitor shells (Android first — Play is easier than App Store).
5. UniFFI bindings; Android Keystore / iOS Keychain master-key backends.
6. Windows/macOS installers once the core settles.
