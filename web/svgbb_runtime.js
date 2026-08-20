// svgbb_runtime — the client loader for typed-layer SVG·.bb documents.
// Mounts a doc, pulls the op-layer store from the cold engine (/api/svgbb/run),
// resolves {op.NAME} bindings, walks the typed layer stack in z-order, and paints.
// The KEY never touches this layer; encrypted layers (spec §3) are handled by the
// unlock step before mount — this runtime only paints what it's permitted to see.
(function () {
  const NS = 'https://nixstring/atlas', SVGNS = 'http://www.w3.org/2000/svg';
  const post = async (u, b) => (await fetch(u, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b)
  })).json();

  // Resolve {expr} bindings — safe arithmetic over the op.* store only ({op.o/100} etc).
  function resolveBindings(text, store) {
    return text.replace(/\{([^{}]+)\}/g, (m, expr) => {
      const e = expr.replace(/op\.([A-Za-z_]\w*)/g, (_mm, n) => (n in store ? store[n] : 0));
      if (!/^[-0-9+*/(). ]+$/.test(e)) return m;         // anything non-arithmetic is left as-is
      try { return String(Math.round(Function('return (' + e + ')')() * 1000) / 1000); }
      catch (_) { return m; }
    });
  }

  // Assemble a clean, painted <svg> from the typed layer stack + the computed store.
  function assemble(docText, store) {
    const doc = new DOMParser().parseFromString(docText, 'image/svg+xml');
    const root = doc.documentElement;
    const layers = [...root.getElementsByTagNameNS(NS, 'layer')]
      .sort((a, b) => (+(a.getAttribute('z') || 0)) - (+(b.getAttribute('z') || 0)));
    const out = document.createElementNS(SVGNS, 'svg');
    for (const a of ['viewBox', 'width', 'height'])
      if (root.getAttribute(a)) out.setAttribute(a, root.getAttribute(a));
    let css = '';
    const paint = [];
    for (const L of layers) {
      const type = L.getAttribute('type');
      if (type === 'style') css += L.textContent;
      else if (type === 'render') paint.push(resolveBindings(L.innerHTML, store));
      // op = compute-only (already folded into store) · state = deferred (after-state markup)
    }
    if (css) { const st = document.createElementNS(SVGNS, 'style'); st.textContent = css; out.appendChild(st); }
    const g = document.createElementNS(SVGNS, 'g');
    g.innerHTML = paint.join('\n');                       // parsed in the SVG namespace
    while (g.firstChild) out.appendChild(g.firstChild);
    return out;
  }

  // Interaction verbs — the frontend layer. An element carries data-do="<verb> <args>":
  //   bump N D · set N V   → mutate client state, repaint (reactive UI)
  //   nav URL              → navigate (browser-automation primitive)
  //   post ENDPOINT        → POST the state to an endpoint, merge the returned store, repaint
  //   rerun                → re-run the .bb (fresh compute / live data)
  // This is how SVG·.bb "mocks the DOM": the SVG IS the interactive surface, the store IS the state.
  async function dispatch(cmd, S, base, docText) {
    const [verb, ...rest] = String(cmd).trim().split(/\s+/);
    if (verb === 'bump') { S[rest[0]] = (Number(S[rest[0]]) || 0) + Number(rest[1] || 0); return true; }
    if (verb === 'set') { const v = rest.slice(1).join(' '); S[rest[0]] = isNaN(+v) ? v : +v; return true; }
    if (verb === 'nav') { location.href = rest.join(' '); return false; }
    if (verb === 'post') { const r = await post((base || '') + rest[0], S); if (r && r.store) Object.assign(S, r.store); return true; }
    if (verb === 'rerun') { const r = await post(base + '/api/svgbb/run', { doc: docText }); Object.assign(S, (r && r.store) || {}); return true; }
    if (verb === 'select') {
      S.selected = Number(rest[0] || 0);
      const urls = ['/api/workflows','/api/dag_tools','/api/server_flows','/api/domains','/api/agents/registry'];
      if (window.__atlasClaudeDetail && urls[S.selected]) {
        window.__atlasClaudeDetail(S.selected, urls[S.selected]);
      }
      return true;
    }
    if (verb === 'fetchJson') {                            // fetch a JSON endpoint and merge it into the store
      const r = await post((base || '') + rest[0], {});
      if (r && r.store) Object.assign(S, r.store);
      S.__fetched = (r && r.ok) ? 1 : 0;
      return true;
    }
    if (verb === 'getJson') {                               // GET a JSON endpoint and merge it into the store
      const url = (base || '') + rest.join(' ');
      try {
        const r = await (await fetch(url, { cache: 'no-store' })).json();
        Object.assign(S, r.store || r);
        S.__getJson = (r && r.ok !== false) ? 1 : 0;
      } catch (e) { S.__getJson_err = String(e.message || e); }
      return true;
    }
    if (verb === 'call') {                                 // SUPER-FILE → drive ANY legacy :7000 capability
      let parts = rest, method = 'GET';                     // data-do="call [GET|POST] <path>" — GET default
      if (parts[0] === 'GET' || parts[0] === 'POST') { method = parts[0]; parts = parts.slice(1); }
      const payload = { path: parts.join(' '), method };
      if (method === 'POST') payload.body = S;              // only POST carries the store as the body
      const r = await post((base || '') + '/api/legacy', payload);
      if (r && r.store) Object.assign(S, r.store);
      S.__call = (r && r.ok) ? 'ok' : ((r && r.error) || 'err');
      return true;
    }
    if (verb === 'jsonCall') {                              // generic JSON endpoint call: jsonCall GET|POST /path key1 key2...
      let parts = rest, method = 'GET';
      if (parts[0] === 'GET' || parts[0] === 'POST') { method = parts[0]; parts = parts.slice(1); }
      const endpoint = parts[0] || '/';
      const keys = parts.slice(1);                          // which store keys to include in POST body
      const payload = {};
      for (const k of keys) payload[k] = S[k];
      const url = (base || '') + endpoint;
      let r;
      try {
        if (method === 'GET') {
          r = await (await fetch(url, { cache: 'no-store' })).json();
        } else {
          r = await (await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })).json();
        }
      } catch (e) { r = { ok: false, error: String(e.message || e) }; }
      Object.assign(S, r.store || r);
      S.__jsonCall = (r && r.ok !== false) ? 1 : 0;
      return true;
    }
    if (verb === 'drive') {                                // BROWSER AUTOMATION: a definitive action on an addressed tab
      let parts = rest, target = '';                       // data-do="drive target=<id|url> <op> <args>"
      if (parts[0] && parts[0].indexOf('target=') === 0) { target = parts[0].slice(7); parts = parts.slice(1); }
      const r = await post((base || '') + '/api/drive', { op: parts[0], arg: parts.slice(1).join(' '), target });
      S.__drive = r ? (r.result !== undefined ? r.result : (r.op || 'driven')) : 'driven'; return true;
    }
    return false;
  }

  // ── CRYPTO · the paid/secure tier (capability-protocol §3) ────────────────────
  // Hybrid, per layer: a random AES-GCM key encrypts the layer content; that AES key is
  // WRAPPED to each recipient via ECIES (ephemeral ECDH-P256 → HKDF-SHA256 → AES-GCM key-wrap).
  // The viewer's private key lives in the VAULT (IndexedDB, non-extractable CryptoKey — the raw
  // key material never enters JS/DOM). Not a recipient → unwrap throws → the layer stays gibberish.
  // Everything here is crypto.subtle. We arrange proven primitives; we do NOT invent crypto.
  const sc = (self.crypto && self.crypto.subtle) || null;
  const b64 = { enc: (b) => btoa(String.fromCharCode(...new Uint8Array(b))),
                dec: (s) => Uint8Array.from(atob(s), c => c.charCodeAt(0)) };
  const utf8 = { enc: (s) => new TextEncoder().encode(s), dec: (b) => new TextDecoder().decode(b) };

  // The vault: get-or-create the viewer's ECDH-P256 keypair, private key non-extractable.
  const vault = {
    async _db() {
      return await new Promise((res, rej) => {
        const r = indexedDB.open('svgbb_vault', 1);
        r.onupgradeneeded = () => r.result.createObjectStore('keys');
        r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
      });
    },
    async _get(k) { const db = await this._db(); return new Promise((res) => { const t = db.transaction('keys').objectStore('keys').get(k); t.onsuccess = () => res(t.result); t.onerror = () => res(null); }); },
    async _put(k, v) { const db = await this._db(); return new Promise((res) => { const t = db.transaction('keys', 'readwrite').objectStore('keys').put(v, k); t.onsuccess = () => res(true); t.onerror = () => res(false); }); },
    async keypair() {
      let pair = await this._get('ecdh');
      if (!pair) {
        pair = await sc.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, false, ['deriveBits']); // priv non-extractable
        await this._put('ecdh', pair);
      }
      return pair;
    },
    async pubRaw() { const p = await this.keypair(); return b64.enc(await sc.exportKey('raw', p.publicKey)); }, // shareable recipient id
    async forget() { const db = await this._db(); return new Promise((res) => { const t = db.transaction('keys', 'readwrite').objectStore('keys').delete('ecdh'); t.onsuccess = () => res(true); t.onerror = () => res(false); }); },
  };

  async function _hkdfAes(sharedBits, mode) {                 // shared ECDH bits → an AES-GCM key
    const base = await sc.importKey('raw', sharedBits, 'HKDF', false, ['deriveKey']);
    return sc.deriveKey({ name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: utf8.enc('svgbb-layer-wrap') },
      base, { name: 'AES-GCM', length: 256 }, false, [mode]);
  }
  // ECIES wrap: raw AES content-key → { epub, wiv, wct } bound to a recipient public key.
  async function wrapToRecipient(rawKey, recipientPubRaw) {
    const rpub = await sc.importKey('raw', b64.dec(recipientPubRaw), { name: 'ECDH', namedCurve: 'P-256' }, false, []);
    const eph = await sc.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveBits']);
    const shared = await sc.deriveBits({ name: 'ECDH', public: rpub }, eph.privateKey, 256);
    const wrapKey = await _hkdfAes(shared, 'encrypt');
    const wiv = crypto.getRandomValues(new Uint8Array(12));
    const wct = await sc.encrypt({ name: 'AES-GCM', iv: wiv }, wrapKey, rawKey);
    return { epub: b64.enc(await sc.exportKey('raw', eph.publicKey)), wiv: b64.enc(wiv), wct: b64.enc(wct) };
  }
  // ECIES unwrap: { epub, wiv, wct } + the vault private key → raw AES content-key (throws if not a recipient).
  async function unwrapWithVault(w, privKey) {
    const epub = await sc.importKey('raw', b64.dec(w.epub), { name: 'ECDH', namedCurve: 'P-256' }, false, []);
    const shared = await sc.deriveBits({ name: 'ECDH', public: epub }, privKey, 256);
    const wrapKey = await _hkdfAes(shared, 'decrypt');
    return new Uint8Array(await sc.decrypt({ name: 'AES-GCM', iv: b64.dec(w.wiv) }, wrapKey, b64.dec(w.wct)));
  }

  // MINT: turn plaintext layer markup into a locked <atlas:layer type="encrypted"> for a recipient set.
  //   as = the layer's TRUE type once unlocked (render|op|style) · recipients = [pubRaw,…]
  async function mintEncrypted(innerMarkup, asType, z, recipientsPubRaw) {
    const key = await sc.generateKey({ name: 'AES-GCM', length: 256 }, true, ['encrypt']);
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const ct = await sc.encrypt({ name: 'AES-GCM', iv }, key, utf8.enc(innerMarkup));
    const rawKey = await sc.exportKey('raw', key);
    const wraps = [];
    for (const rp of recipientsPubRaw) { const w = await wrapToRecipient(rawKey, rp); wraps.push(w); }
    const wrapXml = wraps.map(w => `<atlas:wrap epub="${w.epub}" wiv="${w.wiv}" wct="${w.wct}"/>`).join('');
    return `<atlas:layer type="encrypted" as="${asType}" z="${z}" iv="${b64.enc(iv)}" ct="${b64.enc(ct)}">${wrapXml}</atlas:layer>`;
  }

  // ── HASHLOCK · the BitwiseX capability gate (§3/§6) ───────────────────────────
  // Unlocked by KNOWLEDGE of a preimage (the token/instruction), not by identity. The card stores
  // H(preimage); presenting the preimage self-verifies (H(revealed)==stored) and derives the AES key.
  // No blockchain, no ledger — the crypto exists as-is in the card. Held tokens live in localStorage.
  async function sha256hex(s) {
    const h = await sc.digest('SHA-256', utf8.enc(s));
    return [...new Uint8Array(h)].map(b => b.toString(16).padStart(2, '0')).join('');
  }
  async function keyFromPreimage(preimage, mode) {            // preimage → HKDF → AES-GCM key
    const base = await sc.importKey('raw', utf8.enc(preimage), 'HKDF', false, ['deriveKey']);
    return sc.deriveKey({ name: 'HKDF', hash: 'SHA-256', salt: utf8.enc('svgbb-hashlock'), info: utf8.enc('bitwisex') },
      base, { name: 'AES-GCM', length: 256 }, false, [mode]);
  }
  const tokens = {                                           // the BitwiseX tokens (preimages) this viewer holds
    _k: 'svgbb_tokens',
    list() { try { return JSON.parse(localStorage.getItem(this._k) || '[]'); } catch (_) { return []; } },
    add(t) { const s = new Set(this.list()); s.add(t); localStorage.setItem(this._k, JSON.stringify([...s])); return true; },
    clear() { localStorage.removeItem(this._k); },
  };
  // MINT a hashlock layer: content AES-GCM'd under a key derived from `preimage`; only H(preimage) is public.
  async function mintHashlock(markup, asType, z, preimage) {
    const key = await keyFromPreimage(preimage, 'encrypt');
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const ct = await sc.encrypt({ name: 'AES-GCM', iv }, key, utf8.enc(markup));
    return `<atlas:layer type="hashlock" as="${asType}" z="${z}" hash="${await sha256hex(preimage)}" iv="${b64.enc(iv)}" ct="${b64.enc(ct)}"></atlas:layer>`;
  }

  // UNLOCK: open every locked layer this viewer can (identity key OR held token); splice it back as its
  // true type; silently drop the rest (reach ≠ readability). Returns the permitted doc. No key/token → public only.
  async function unlockDoc(docText) {
    if (!sc || (docText.indexOf('type="encrypted"') < 0 && docText.indexOf('type="hashlock"') < 0)) return docText;
    const doc = new DOMParser().parseFromString(docText, 'image/svg+xml');
    const enc = [...doc.getElementsByTagNameNS(NS, 'layer')].filter(L => { const t = L.getAttribute('type'); return t === 'encrypted' || t === 'hashlock'; });
    if (!enc.length) return docText;
    let priv = null;
    try { priv = (await vault.keypair()).privateKey; } catch (_) { priv = null; }
    const held = tokens.list();
    for (const L of enc) {
      let opened = null;
      const ltype = L.getAttribute('type');
      if (ltype === 'encrypted' && priv) {
        for (const w of [...L.getElementsByTagNameNS(NS, 'wrap')]) {
          try {
            const rawKey = await unwrapWithVault({ epub: w.getAttribute('epub'), wiv: w.getAttribute('wiv'), wct: w.getAttribute('wct') }, priv);
            const key = await sc.importKey('raw', rawKey, 'AES-GCM', false, ['decrypt']);
            const pt = await sc.decrypt({ name: 'AES-GCM', iv: b64.dec(L.getAttribute('iv')) }, key, b64.dec(L.getAttribute('ct')));
            opened = utf8.dec(pt); break;                     // first wrap that opens wins
          } catch (_) { /* not this wrap / not a recipient */ }
        }
      } else if (ltype === 'hashlock') {
        const want = L.getAttribute('hash');
        for (const tok of held) {
          try {
            if (await sha256hex(tok) !== want) continue;      // self-verify H(revealed)==stored
            const key = await keyFromPreimage(tok, 'decrypt');
            const pt = await sc.decrypt({ name: 'AES-GCM', iv: b64.dec(L.getAttribute('iv')) }, key, b64.dec(L.getAttribute('ct')));
            opened = utf8.dec(pt); break;
          } catch (_) { /* wrong token */ }
        }
      }
      if (opened != null) {                                   // splice decrypted content back as its true type
        const asType = L.getAttribute('as') || 'render';
        const nl = doc.createElementNS(NS, 'layer');
        nl.setAttribute('type', asType);
        if (L.getAttribute('z') != null) nl.setAttribute('z', L.getAttribute('z'));
        if (asType === 'render') {                            // parse in the SVG namespace so children are real SVG els, not atlas:*
          const frag = new DOMParser().parseFromString(
            '<svg xmlns="' + SVGNS + '">' + opened + '</svg>', 'image/svg+xml').documentElement;
          for (const child of [...frag.childNodes]) nl.appendChild(doc.importNode(child, true));
        } else {
          nl.textContent = opened;                             // op(.bb) / style are text payloads
        }
        L.parentNode.replaceChild(nl, L);
      } else {
        L.parentNode.removeChild(L);                          // stays gibberish — never rendered
      }
    }
    return new XMLSerializer().serializeToString(doc);
  }

  // ── RECOVERY · off-disk backup + social (guardian) recovery of a device-bound scope ──────────
  // A device key is non-extractable (can't be lost-and-copied). So we recover the SCOPE via a separate
  // recovery SECRET that also opens the admin layer. That secret is either (a) passphrase-sealed to a
  // flash drive, or (b) Shamir-split across guardian friends: K-of-N reconstruct it, any single share is
  // pure noise — useless to the guardian, useless below threshold. Shamir is a standard algorithm over
  // GF(256); the sealing is WebCrypto (PBKDF2 → AES-GCM). We implement the well-defined SSS, not new crypto.
  const _EXP = new Uint8Array(512), _LOG = new Uint8Array(256);
  (function () { let x = 1; for (let i = 0; i < 255; i++) { _EXP[i] = x; _LOG[x] = i; let d = (x << 1) ^ ((x & 0x80) ? 0x11b : 0); x = (d ^ x) & 0xff; } for (let i = 255; i < 512; i++) _EXP[i] = _EXP[i - 255]; })();
  const _gmul = (a, b) => (a === 0 || b === 0) ? 0 : _EXP[_LOG[a] + _LOG[b]];
  const _ginv = (a) => _EXP[255 - _LOG[a]];
  const recovery = {
    gen() { return crypto.getRandomValues(new Uint8Array(32)); },            // a 32-byte recovery secret
    split(secret, n, k) {                                                    // → n shares, any k reconstruct
      const shares = Array.from({ length: n }, (_, i) => ({ x: i + 1, y: new Uint8Array(secret.length) }));
      for (let b = 0; b < secret.length; b++) {
        const co = new Uint8Array(k); co[0] = secret[b]; crypto.getRandomValues(co.subarray(1));
        for (const s of shares) { let acc = 0, xp = 1; for (let c = 0; c < k; c++) { acc ^= _gmul(co[c], xp); xp = _gmul(xp, s.x); } s.y[b] = acc; }
      }
      return shares.map(s => s.x + ':' + b64.enc(s.y));                       // each = a "recovery link" a friend holds
    },
    combine(links) {                                                         // K shares → the secret (Lagrange at 0)
      const sh = links.map(l => { const [x, y] = l.split(':'); return { x: +x, y: b64.dec(y) }; });
      const len = sh[0].y.length, out = new Uint8Array(len);
      for (let b = 0; b < len; b++) { let acc = 0;
        for (let i = 0; i < sh.length; i++) { let num = 1, den = 1;
          for (let j = 0; j < sh.length; j++) { if (i === j) continue; num = _gmul(num, sh[j].x); den = _gmul(den, sh[i].x ^ sh[j].x); }
          acc ^= _gmul(sh[i].y[b], _gmul(num, _ginv(den))); }
        out[b] = acc; }
      return out;
    },
    async toBackup(secret, passphrase) {                                     // flash-drive blob (passphrase-sealed)
      const salt = crypto.getRandomValues(new Uint8Array(16)), iv = crypto.getRandomValues(new Uint8Array(12));
      const base = await sc.importKey('raw', utf8.enc(passphrase), 'PBKDF2', false, ['deriveKey']);
      const key = await sc.deriveKey({ name: 'PBKDF2', salt, iterations: 200000, hash: 'SHA-256' }, base, { name: 'AES-GCM', length: 256 }, false, ['encrypt']);
      return { v: 1, salt: b64.enc(salt), iv: b64.enc(iv), ct: b64.enc(await sc.encrypt({ name: 'AES-GCM', iv }, key, secret)) };
    },
    async fromBackup(blob, passphrase) {
      const base = await sc.importKey('raw', utf8.enc(passphrase), 'PBKDF2', false, ['deriveKey']);
      const key = await sc.deriveKey({ name: 'PBKDF2', salt: b64.dec(blob.salt), iterations: 200000, hash: 'SHA-256' }, base, { name: 'AES-GCM', length: 256 }, false, ['decrypt']);
      return new Uint8Array(await sc.decrypt({ name: 'AES-GCM', iv: b64.dec(blob.iv) }, key, b64.dec(blob.ct)));
    },
  };

  // mount(container, docText) — unlock permitted layers, run the .bb, paint, wire interactions.
  async function mount(container, docText, opts) {
    opts = opts || {};
    const base = opts.engine || '';
    window.SvgBb.base = base;
    const res = await post(base + '/api/svgbb/run', { doc: docText });   // store from PUBLIC op layers (server never sees plaintext)
    docText = await unlockDoc(docText);                       // decrypt paid layers client-side, in the vault-holding socket only
    const S = Object.assign({}, (res && res.store) || {});   // client state overlays the .bb store

    // Execute any declarative JSON call layers in document order and merge results into the store.
    const jsonLayers = [...new DOMParser().parseFromString(docText, 'image/svg+xml').getElementsByTagNameNS(NS, 'layer')]
      .filter(L => L.getAttribute('type') === 'json')
      .sort((a, b) => (+a.getAttribute('z') || 0) - (+b.getAttribute('z') || 0));
    for (const L of jsonLayers) {
      const method = (L.getAttribute('method') || 'GET').toUpperCase();
      const endpoint = L.getAttribute('endpoint') || '/';
      const prefix = L.getAttribute('store_prefix') || '';
      let body = {};
      const bodyEl = L.getElementsByTagNameNS(NS, 'body')[0];
      if (bodyEl) { try { body = JSON.parse(bodyEl.textContent); } catch (_) {} }
      try {
        const url = (base || '') + endpoint;
        let r;
        if (method === 'GET') {
          r = await (await fetch(url, { cache: 'no-store' })).json();
        } else {
          r = await (await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json();
        }
        Object.assign(S, r.store || r);
        if (prefix) S[prefix + '_ok'] = (r.ok !== false) ? 1 : 0;
      } catch (e) {
        if (prefix) S[prefix + '_err'] = String(e.message || e);
      }
    }

    let svg;
    function paint() {
      svg = assemble(docText, S);
      svg.querySelectorAll('[data-do]').forEach(el => {
        el.style.cursor = 'pointer';
        el.addEventListener('click', async (e) => {
          e.stopPropagation();
          const cmd = el.getAttribute('data-do');
          const cmds = cmd.split(';').map(c => c.trim()).filter(Boolean);
          let repaint = false;
          for (const c of cmds) {
            const sp = c.split(/\s+/), verb = sp[0];
            if (verb === 'submit') {                         // gather <foreignObject> form fields → POST → reload surface
              const payload = Object.assign({}, S);
              container.querySelectorAll('[data-field]').forEach(f => { payload[f.getAttribute('data-field')] = f.value; });
              await post((base || '') + sp[1], payload);
              if (opts.src) return mount(container, await (await fetch(opts.src)).text(), opts);
              return;
            }
            if (await dispatch(c, S, base, docText)) repaint = true;
          }
          if (repaint) paint();
        });
      });
      container.replaceChildren(svg);
    }
    paint();
    if (opts.loop) {                                      // re-run for animation / live data
      clearInterval(container.__svgbbTimer);
      container.__svgbbTimer = setInterval(async () => {
        const r = await post(base + '/api/svgbb/run', { doc: docText });
        Object.assign(S, (r && r.store) || {}); paint();
      }, opts.loop);
    }
    return { store: S, svg, errors: (res && res.errors) || [] };
  }

  async function mountUrl(container, url, opts) {
    opts = Object.assign({}, opts, { src: url });          // remember the source so `submit` can reload the surface
    const docText = await (await fetch(url)).text();
    return mount(container, docText, opts);
  }

  window.SvgBb = { mount, mountUrl, assemble, resolveBindings,
    base: '',                                             // set per mount call below
    vault, mintEncrypted, unlockDoc, wrapToRecipient,     // identity-encrypted tier
    tokens, mintHashlock, sha256hex,                      // BitwiseX hashlock tier
    recovery };                                           // off-disk + social (guardian) key recovery
})();
