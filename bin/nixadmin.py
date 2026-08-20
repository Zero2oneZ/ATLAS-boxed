"""nixadmin — the nixstring master control plane.

nixstring is the ROOT profile (Tom, = principals default_owner_wallet). Lyv Realty +
Lennox Insurance Group are CHILD accounts under it, pre-built + case-use-ready for friends.
The master can manage/customize any account and mint agentic bots; everyone else needs
KYC + subscription unless they contribute compute / network-graph / dataset (tier_policy_v0).

Self-contained: operates on the SAME data files server.py owns (accounts.json · entities/ ·
slugs/principals.json · slugs/<tenant>.subscription.json · passes/tier_policy_v0.json) — no
monolith import, so it's safe to call from bin/home (:7900) same-origin for the GUI.
"""
from __future__ import annotations
import json, os, time, hashlib
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
ACCOUNTS = ATLAS / "accounts.json"
PRINCIPALS = ATLAS / "slugs" / "principals.json"
ENTITIES = ATLAS / "entities"
POLICY_PATH = ATLAS / "passes" / "tier_policy_v0.json"

MASTER = "nixstring"
CHILDREN = [
    {"tenant": "lyv-realty",             "name": "Lyv Realty",             "tier": "pro"},
    {"tenant": "lennox-insurance-group", "name": "Lennox Insurance Group", "tier": "pro"},
    {"tenant": "homerender3d",           "name": "HomeRender3D",           "tier": "pro"},
]

try:
    import bcrypt as _bcrypt
    _HAS_BCRYPT = True
except Exception:
    _HAS_BCRYPT = False


# ─── file helpers (atomic, tmp+rename — matches plan.py / home pattern) ────
def _load(p, default):
    try: return json.loads(Path(p).read_text())
    except Exception: return default

def _save(p, obj):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp"); tmp.write_text(json.dumps(obj, indent=1)); tmp.replace(p)
    try: os.chmod(p, 0o600) if p.name == "accounts.json" else None
    except Exception: pass

def _now(): return int(time.time())
def _pw_hash(pw): return _bcrypt.hashpw(pw.encode(), _bcrypt.gensalt()).decode("ascii") if _HAS_BCRYPT else ""
def _virtual_wallet(ident): return "0x" + hashlib.sha256(("email:" + (ident or "").strip().lower()).encode()).hexdigest()[:40]


# ─── admin identity: session bearer → wallet → is master ──────────────────
def default_owner():
    return (_load(PRINCIPALS, {}) or {}).get("default_owner_wallet")

def session_wallet(bearer):
    if not bearer: return None
    tok = bearer.split(" ", 1)[1].strip() if bearer.startswith("Bearer ") else bearer.strip()
    if not tok: return None
    th = hashlib.sha256(tok.encode()).hexdigest()
    for s in (_load(ACCOUNTS, {}).get("sessions") or []):
        if s.get("token_hash") == th: return s.get("wallet")
    return None

def is_admin(bearer):
    w = session_wallet(bearer); do = default_owner()
    return bool(w and do and w.lower() == do.lower())


# ─── tenant entities (the hierarchy) ──────────────────────────────────────
def _tenant_entities():
    out = {}
    if ENTITIES.is_dir():
        for f in ENTITIES.glob("*.json"):
            try: e = json.loads(f.read_text())
            except Exception: continue
            if e.get("kind") == "tenant": out[e.get("name") or e.get("tenant")] = (f, e)
    return out

def ensure_tenant(name, *, parent=None, tier="starter", is_master=False, owner_wallet=None):
    ents = _tenant_entities()
    if name in ents:
        f, e = ents[name]
        e.setdefault("profile", {}); e["profile"].update({"parent": parent, "tier": tier, "is_master": is_master})
        if owner_wallet: e["profile"]["owner_wallet"] = owner_wallet
        e["updated"] = _now(); _save(f, e); return e
    eid = "tenant_" + hashlib.sha256(f"tenant|{name}|{_now()}".encode()).hexdigest()[:12]
    e = {"id": eid, "kind": "tenant", "tenant": name, "name": name,
         "profile": {"parent": parent, "tier": tier, "is_master": is_master,
                     "owner_wallet": owner_wallet, "kyc_exempt": bool(is_master or parent == MASTER)},
         "events": [{"t": _now(), "ev": "created"}], "created": _now(), "updated": _now()}
    _save(ENTITIES / f"{eid}.json", e)
    set_subscription(name, tier)
    return e

def set_subscription(tenant, tier):
    safe = "".join(c for c in (tenant or "main") if c.isalnum() or c in "-_") or "main"
    _save(ATLAS / "slugs" / f"{safe}.subscription.json", {"tenant": tenant, "tier": tier, "updated": _now()})


# ─── accounts (the users) ─────────────────────────────────────────────────
def _accounts(): return _load(ACCOUNTS, {})

def _find_login(af, ident):
    return (af.get("email_login") or {}).get(ident)

def list_users():
    af = _accounts(); ents = _tenant_entities(); out = []
    for ident, rec in (af.get("email_login") or {}).items():
        tenant = rec.get("tenant") or "main"
        te = ents.get(tenant, (None, {}))[1].get("profile", {}) if tenant in ents else {}
        out.append({
            "ident": ident, "username": rec.get("username"), "display_name": rec.get("display_name"),
            "tenant": tenant, "parent": rec.get("parent") or te.get("parent"),
            "role": rec.get("role") or ("master" if (rec.get("wallet") or "").lower() == (default_owner() or "").lower() else "member"),
            "tier": rec.get("tier") or te.get("tier") or "starter",
            "bot": bool(rec.get("bot")), "kyc_exempt": bool(rec.get("kyc_exempt") or te.get("kyc_exempt")),
            "contributes": rec.get("contributes") or [],
            "has_password": bool(rec.get("pw_hash")), "wallet": rec.get("wallet"),
            "created_at": rec.get("created_at"),
        })
    out.sort(key=lambda u: (u["tenant"] != MASTER, u["tenant"], u["ident"]))
    return out

def create_user(*, username, password=None, tenant=None, parent=MASTER, tier="pro",
                bot=False, capability="write", display_name="", role="member",
                wallet=None, kyc_exempt=None):
    """Master pre-builds a child account (friend, ready-to-go). password optional
    (empty → they set it via the onboard link). Ensures the tenant exists under parent."""
    username = (username or "").strip()
    if not username: raise ValueError("username required")
    tenant = tenant or username
    ensure_tenant(tenant, parent=parent, tier=tier)
    af = _accounts(); af.setdefault("email_login", {})
    rec = af["email_login"].get(username) or {}
    rec.update({
        "email": rec.get("email"), "username": username,
        "display_name": display_name or rec.get("display_name") or username,
        "pw_hash": (_pw_hash(password) if password else rec.get("pw_hash", "")),
        "wallet": wallet or rec.get("wallet") or _virtual_wallet(username),
        "tenant": tenant, "parent": parent, "role": role, "tier": tier,
        "bot": bool(bot), "capability": capability,
        "kyc_exempt": bool(kyc_exempt if kyc_exempt is not None else (parent == MASTER)),
        "contributes": rec.get("contributes") or [],
        "created_at": rec.get("created_at") or _now(), "last_login": rec.get("last_login"),
    })
    af["email_login"][username] = rec; _save(ACCOUNTS, af)
    return {"ok": True, "ident": username, "tenant": tenant, "parent": parent,
            "tier": tier, "bot": bool(bot), "has_password": bool(rec["pw_hash"])}

_CUSTOMIZE_FIELDS = {"tenant", "parent", "tier", "bot", "capability", "kyc_exempt", "contributes", "display_name", "role"}

def customize_user(ident, **fields):
    """Master edits any account — the 'customize all accounts as I see fit' power."""
    af = _accounts(); rec = _find_login(af, ident)
    if not rec: raise ValueError(f"no such account: {ident}")
    for k, v in fields.items():
        if k in _CUSTOMIZE_FIELDS and v is not None:
            rec[k] = bool(v) if k == "bot" else v
    if "tenant" in fields and fields["tenant"]:
        ensure_tenant(fields["tenant"], parent=rec.get("parent") or MASTER, tier=rec.get("tier") or "pro")
    if "tier" in fields and fields["tier"] and rec.get("tenant"):
        set_subscription(rec["tenant"], fields["tier"])
    af["email_login"][ident] = rec; _save(ACCOUNTS, af)
    return {"ok": True, "ident": ident, "tenant": rec.get("tenant"), "tier": rec.get("tier"),
            "bot": bool(rec.get("bot")), "kyc_exempt": bool(rec.get("kyc_exempt")), "contributes": rec.get("contributes")}


# ─── access policy (KYC / subscription resolution) ────────────────────────
def access_for(*, tenant=None, ident=None):
    pol = _load(POLICY_PATH, {})
    roles = pol.get("roles", {})
    if tenant == MASTER: return {"role": "master", **roles.get("master", {})}
    af = _accounts(); rec = _find_login(af, ident) if ident else None
    contributes = (rec or {}).get("contributes") or []
    ents = _tenant_entities()
    parent = (rec or {}).get("parent") or (ents.get(tenant, (None, {}))[1].get("profile", {}) if tenant in ents else {}).get("parent")
    if parent == MASTER or (rec or {}).get("kyc_exempt"):
        return {"role": "child", **roles.get("child", {})}
    ex = pol.get("contribution_exemption", {})
    if any(c in (ex.get("any_of") or []) for c in contributes):
        base = dict(roles.get("member", {}))
        for w in ex.get("waives", []): base[w] = False
        base["role"] = "member"; base["exempt_via"] = contributes; return base
    return {"role": "member", **roles.get("member", {})}


# ─── bootstrap the hierarchy ──────────────────────────────────────────────
def ensure_hierarchy():
    do = default_owner()
    ensure_tenant(MASTER, parent=None, tier="unlimited", is_master=True, owner_wallet=do)
    for ch in CHILDREN:
        ensure_tenant(ch["tenant"], parent=MASTER, tier=ch["tier"])
    # the master login account — binds to default_owner_wallet so login → is_platform_admin.
    # pw_hash empty until Tom sets it via the onboard addon (username=nixstring); _account_upsert preserves this wallet.
    af = _accounts(); af.setdefault("email_login", {})
    m = af["email_login"].get(MASTER) or {}
    m.update({"username": MASTER, "display_name": rec_display(m, "nixstring"),
              "pw_hash": m.get("pw_hash", ""), "wallet": do or m.get("wallet") or _virtual_wallet(MASTER),
              "tenant": MASTER, "parent": None, "role": "master", "tier": "unlimited",
              "bot": False, "kyc_exempt": True, "contributes": m.get("contributes") or [],
              "created_at": m.get("created_at") or _now(), "last_login": m.get("last_login")})
    af["email_login"][MASTER] = m; _save(ACCOUNTS, af)
    return {"master": MASTER, "owner_wallet": do, "children": [c["tenant"] for c in CHILDREN],
            "master_has_password": bool(m.get("pw_hash"))}

def rec_display(rec, default):
    return rec.get("display_name") or default


# ─── rotating SHA256 (timeclock + random app datapoint + counter) ─────────
# Per Tom's janus spec: the rotation salts from a timeclock, a live random
# datapoint pulled from the app's own chains, and a monotonic counter. Each
# rotation is logged with its provenance so it can be re-derived for audit.
ROTATION_STATE = ATLAS / "stores" / "rotation_state.json"

def _random_app_datapoint():
    """A live random datapoint from the app's chains — a random CCU pin cid.
    Falls back to os.urandom if the graph is empty/unavailable."""
    try:
        import sqlite3
        db = ATLAS / "stores" / "ccu.sqlite"
        if db.exists():
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            try:
                row = con.execute("SELECT cid FROM pins ORDER BY RANDOM() LIMIT 1").fetchone()
            finally: con.close()
            if row and row[0]: return str(row[0])
    except Exception: pass
    return os.urandom(8).hex()

def rotate_token(label="master"):
    st = _load(ROTATION_STATE, {"counter": 0, "rotations": []})
    counter = int(st.get("counter", 0)) + 1
    timeclock = _now()                       # timeclock datapoint
    datapoint = _random_app_datapoint()      # random live datapoint from the chains
    nonce = os.urandom(8).hex()
    master_salt = default_owner() or MASTER
    material = f"{label}|{timeclock}|{datapoint}|{nonce}|{counter}|{master_salt}"
    token = hashlib.sha256(material.encode()).hexdigest()
    prov = {"label": label, "counter": counter, "timeclock": timeclock,
            "datapoint": datapoint[:16], "token_prefix": token[:12], "rotated_at": timeclock}
    st["counter"] = counter
    st["current"] = {**prov, "token": token, "nonce": nonce}
    st.setdefault("rotations", []).insert(0, prov)
    st["rotations"] = st["rotations"][:50]
    _save(ROTATION_STATE, st)
    return {"ok": True, **prov, "token": token}

def rotation_state():
    st = _load(ROTATION_STATE, {"counter": 0, "rotations": [], "current": None})
    cur = st.get("current") or {}
    return {"counter": st.get("counter", 0),
            "current": {k: cur.get(k) for k in ("label", "counter", "timeclock", "datapoint", "token_prefix")} if cur else None,
            "active_token": cur.get("token"),   # the live rotated token (master-gated endpoint only)
            "history": st.get("rotations", [])[:10]}


# ─── App Dev catalog (the master toolbox) ─────────────────────────────────
APPDEV_PATH = ATLAS / "passes" / "appdev_tools_v0.json"

MASTER_KEY_FILE = ATLAS / ".atlas_master.key"
CREDENTIALS = ATLAS / "credentials.json"
CLIENT_LINKS = ATLAS / "stores" / "client_links.json"

def gateway_available():
    """This machine is the master's gateway iff it holds the master key + the credential index."""
    return MASTER_KEY_FILE.exists() and CREDENTIALS.exists()

def gateway_signin():
    """Local-machine gateway sign-in — no password. This machine holds .atlas_master.key +
    credentials.json, so it IS the master's gateway; mint a master session bound to the
    default_owner wallet. bin/home binds 127.0.0.1 only, so this is inherently local-only."""
    if not gateway_available():
        return {"ok": False, "error": "not the master gateway (missing .atlas_master.key or credentials.json)"}
    ensure_hierarchy()
    do = default_owner()
    import base64
    tok = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")
    af = _accounts(); sess = af.setdefault("sessions", [])
    # prune old local-gateway sessions (keep the last few) so this doesn't grow unbounded
    gl = [s for s in sess if s.get("kind") == "gateway_local"]
    for s in gl[:-4]:
        try: sess.remove(s)
        except ValueError: pass
    sess.append({"token_hash": hashlib.sha256(tok.encode()).hexdigest(), "username": MASTER,
                 "wallet": do, "tenant": MASTER, "created_at": _now(), "kind": "gateway_local"})
    m = (af.get("email_login") or {}).get(MASTER)
    if m: m["last_login"] = _now()
    _save(ACCOUNTS, af)
    return {"ok": True, "session_token": tok, "username": MASTER, "tenant": MASTER, "wallet": do,
            "role": "master", "is_platform_admin": True, "via": "local-gateway"}


# ─── salted credential propagation → clients, link-back through the droplet ─
def _master_key_ref():
    """A stable FINGERPRINT of the master key — never the key itself."""
    try: return hashlib.sha256(MASTER_KEY_FILE.read_bytes()).hexdigest()
    except Exception: return None

def _droplet_host():
    env = ATLAS / ".env"
    try:
        for line in env.read_text().splitlines():
            if line.startswith("DROPLET_HOST"):
                return line.split("=", 1)[1].strip().strip('"').strip("'") or "droplet-1"
    except Exception: pass
    return "droplet-1 (tailscale) · 159.89.181.146"

def salt_credentials_for_client(client_id, install_order=None, creation_event=None):
    """Produce a SALTED credential manifest for a client install. Each slot becomes a per-client
    salted CONNECTION TOKEN (sha256 of the master-key fingerprint + salt + client + slot) — NOT the
    real secret. The client's own added keys + these tokens route BACK to the master's vault via the
    droplet. A link-back provenance row ties the install/creation event to the main credentials.json.
    Real secrets NEVER leave this machine."""
    mkref = _master_key_ref()
    if not mkref: return {"ok": False, "error": "master key unavailable — not the gateway"}
    cred = _load(CREDENTIALS, {})
    salt = os.urandom(16).hex()
    slots = {}
    for agent, adef in (cred.get("agents") or {}).items():
        for slot, sdef in (adef.get("slots") or {}).items():
            token = hashlib.sha256(f"{mkref}|{salt}|{client_id}|{agent}.{slot}".encode()).hexdigest()[:40]
            slots[f"{agent}.{slot}"] = {"connection_token": token, "routes_to": "master-vault-via-droplet",
                                        "status": sdef.get("status", "unknown")}
    cred_cid = hashlib.sha256(json.dumps(cred, sort_keys=True).encode()).hexdigest()[:16]
    row = {"client_id": client_id, "install_order": install_order, "creation_event": creation_event,
           "links_to_credentials_cid": cred_cid, "via": "droplet", "droplet": _droplet_host(),
           "slot_count": len(slots), "created_at": _now()}
    links = _load(CLIENT_LINKS, {"links": []})
    links.setdefault("links", []).insert(0, row); links["links"] = links["links"][:500]
    _save(CLIENT_LINKS, links)
    return {"ok": True, "client_id": client_id, "credentials_cid": cred_cid, "via": "droplet",
            "droplet": _droplet_host(),
            "salted_manifest": {"client_id": client_id, "master_credentials_cid": cred_cid, "slots": slots},
            "link_back": row,
            "note": "connection tokens route back to the master vault via the droplet; real secrets never leave this machine"}

def client_links():
    return _load(CLIENT_LINKS, {"links": []}).get("links", [])[:50]


import re as _re
def _fts_query(q):
    """Prefix-match every word — robust against FTS5 syntax errors from raw input."""
    terms = _re.findall(r"\w+", q or "")
    return " ".join(t + "*" for t in terms) if terms else None

def _ro(db):
    import sqlite3
    return sqlite3.connect(f"file:{ATLAS}/stores/{db}?mode=ro", uri=True)

def deep_search(q, limit=15):
    """The master deep-search harness — one query across the WHOLE backend: the CCU graph
    (nodes + chains + decisions), the wordgraph (161k labels), and the event/asset spine.
    AIA-reachable so the unison system can use it for SEO, decisions, and suggestions."""
    q = (q or "").strip()
    if not q: return {"ok": True, "query": "", "groups": {}, "total": 0}
    fts = _fts_query(q); like = f"%{q}%"; groups = {}
    # 1 · CCU graph nodes (full-text)
    try:
        c = _ro("ccu.sqlite")
        if fts:
            rows = c.execute("SELECT cid,kind,scope,label FROM ccu_fts WHERE ccu_fts MATCH ? LIMIT ?", (fts, limit)).fetchall()
            groups["graph_nodes"] = [{"cid": r[0], "kind": r[1], "scope": r[2], "label": (r[3] or "")[:120]} for r in rows]
        # decisions (why the chain is shaped this way — gold for the AIA)
        drows = c.execute("SELECT decision_cid,question,decision FROM decisions WHERE question LIKE ? OR decision LIKE ? LIMIT ?", (like, like, limit)).fetchall()
        groups["decisions"] = [{"cid": r[0], "question": (r[1] or "")[:100], "decision": (r[2] or "")[:100]} for r in drows]
        # chains touching the matched nodes
        cids = [n["cid"] for n in groups.get("graph_nodes", [])[:8]]
        if cids:
            ph = ",".join("?" * len(cids))
            prows = c.execute(f"SELECT from_cid,to_cid,rel_kind,scope FROM pins WHERE from_cid IN ({ph}) OR to_cid IN ({ph}) LIMIT ?", (*cids, *cids, limit)).fetchall()
            groups["chains"] = [{"from": r[0][:12], "to": r[1][:12], "rel": r[2], "scope": r[3]} for r in prows]
        c.close()
    except Exception as e:
        groups.setdefault("graph_nodes", []); groups["_ccu_err"] = str(e)[:80]
    # 2 · wordgraph labels
    try:
        c = _ro("wordgraph.sqlite")
        if fts:
            rows = c.execute("SELECT word,kind,source,asset_cid FROM labels_fts WHERE labels_fts MATCH ? LIMIT ?", (fts, limit)).fetchall()
            groups["words"] = [{"word": r[0], "kind": r[1], "source": r[2], "asset_cid": r[3]} for r in rows]
        c.close()
    except Exception as e: groups["_wordgraph_err"] = str(e)[:80]
    # 3 · events + assets
    try:
        c = _ro("events.sqlite")
        arows = c.execute("SELECT cid,path,kind,workflow_kind FROM assets WHERE path LIKE ? OR kind LIKE ? LIMIT ?", (like, like, limit)).fetchall()
        groups["assets"] = [{"cid": r[0], "path": (r[1] or "").split("/")[-1], "kind": r[2], "workflow": r[3]} for r in arows]
        erows = c.execute("SELECT ts_iso,bin,kind,path FROM events WHERE kind LIKE ? OR path LIKE ? OR bin LIKE ? ORDER BY id DESC LIMIT ?", (like, like, like, limit)).fetchall()
        groups["events"] = [{"ts": r[0], "bin": r[1], "kind": r[2], "path": (r[3] or "").split("/")[-1]} for r in erows]
        c.close()
    except Exception as e: groups["_events_err"] = str(e)[:80]
    total = sum(len(v) for k, v in groups.items() if isinstance(v, list))
    return {"ok": True, "query": q, "groups": groups, "total": total,
            "sources": ["ccu.graph", "ccu.decisions", "ccu.chains", "wordgraph.labels", "events", "assets"]}


def appdev_catalog():
    """The master App Dev toolbox, grouped by area. Enriches each tool's status:
    a tool marked 'live' whose bin is missing is downgraded to 'planned' (no lying)."""
    cat = _load(APPDEV_PATH, {"areas": []})
    for area in cat.get("areas", []):
        for t in area.get("tools", []):
            b = t.get("bin")
            if t.get("status") == "live" and b and not (ATLAS / b).exists():
                t["status"] = "planned"; t["_note"] = "bin not found — downgraded"
    return cat


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "hierarchy"
    if cmd == "hierarchy": print(json.dumps(ensure_hierarchy(), indent=2))
    elif cmd == "users": print(json.dumps(list_users(), indent=2))
    elif cmd == "access": print(json.dumps(access_for(tenant=sys.argv[2] if len(sys.argv) > 2 else None), indent=2))
    else: print("usage: nixadmin.py {hierarchy|users|access <tenant>}")
