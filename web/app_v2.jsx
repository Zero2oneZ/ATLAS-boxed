/* nixstring · app_v2.jsx
 * ============================================================================
 * Restored Jun 5 spec: single chatbot · sidebar of chats · workflow picker.
 * Adjustments from 2026-07-01 UX audit:
 *   · top chrome: `+ new nix` (builder) + wordmark on the LEFT
 *   · left shelf: single toggle [ Chats | Flows ] · nothing else
 *   · main pane: chat feed OR the canonical 6-card workflow picker
 *
 * DELIBERATELY EXCLUDED (moved to labs = old app.jsx via ?labs=1):
 *   ✗ top nav row (All/Generate/Capture/Library/Chat/I/O/Assets/Cipher/Graph)
 *   ✗ sub-nav row (+ New Doc / Decipher / Make / Dispatch / Hunt Domain / …)
 *   ✗ WAVE STATUS · CLEANLY FEED · CONSENT GATES · AGENTS section
 *   ✗ fooBASH folder · Case rail dock · Community chrome bar
 *   ✗ 3-axis IA of any kind
 *
 * Rule established this session:
 *   Workflow manifests populate the workflow picker ONLY — never the top nav.
 *
 * Self-contained: no imports from app.jsx. Reuses existing /api/* endpoints.
 * Target size: ≤ 700 lines. Add nothing without passing the simplicity gate.
 * ==========================================================================*/

const { useState, useEffect, useRef, useCallback } = React;

/* ─── apiFetch + auth ────────────────────────────────────────────────────── */
/* DEV BYPASS: matches the old app.jsx pattern. On localhost with no real
 * session, we synthesize a `dev-localhost` bearer token so nothing blocks.
 * The server's _tenant_from_session returns "main" for unknown Bearer tokens
 * so this hits the backend's permissive default. Never triggers on real hosts.
 */
const SESSION_KEY = "nixstring.session";

const _isLocalDev = (typeof window !== "undefined") &&
  /^(localhost|127\.0\.0\.1|::1|z21)$/.test(window.location.hostname);

function loadSession() {
  try {
    const s = JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
    if (s && s.token) return s;
  } catch {}
  // dev bypass — never returns null on localhost
  if (_isLocalDev) return { token: "dev-localhost", user: { email: "you@localhost" } };
  return null;
}
function saveSession(s) { localStorage.setItem(SESSION_KEY, JSON.stringify(s)); }
function clearSession() { localStorage.removeItem(SESSION_KEY); }

function apiFetch(url, opts = {}) {
  const s = loadSession();
  const headers = Object.assign({}, opts.headers || {},
    s && s.token ? { Authorization: "Bearer " + s.token } : {});
  return fetch(url, Object.assign({}, opts, { headers })).then((r) => {
    // on 401 in dev, DON'T reload (that infinite-loops); just let the empty
    // state show. In prod, clear and reload as before.
    if (r.status === 401 && !_isLocalDev) { clearSession(); location.reload(); }
    return r;
  });
}

function useAuth() {
  const [session, setSession] = useState(loadSession());
  const login = useCallback((s) => { saveSession(s); setSession(s); }, []);
  const logout = useCallback(() => {
    clearSession();
    if (!_isLocalDev) setSession(null);
    else setSession(loadSession());   // dev bypass re-mints immediately
  }, []);
  return { session, login, logout, token: session && session.token };
}

/* Minimal login: pw entry hitting the existing endpoint. If no auth is
 * required in dev, apiFetch's 401 handler + a bypass token also work. */
function LoginScreen({ onLogin }) {
  const [email, setEmail] = useState("");
  const [pw, setPw] = useState("");
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault(); setBusy(true); setErr(null);
    try {
      const r = await fetch("/api/auth/pw/login", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password: pw })
      });
      const j = await r.json();
      if (!r.ok || !j.token) throw new Error(j.error || "login failed");
      onLogin({ token: j.token, user: j.user });
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <div className="v2-login">
      <div className="v2-login-card">
        <div className="v2-brand">∩ nixstring</div>
        <form onSubmit={submit}>
          <input type="email" placeholder="email" value={email}
                 onChange={(e) => setEmail(e.target.value)} required autoFocus />
          <input type="password" placeholder="password" value={pw}
                 onChange={(e) => setPw(e.target.value)} required />
          <button type="submit" disabled={busy}>
            {busy ? "…" : "sign in"}
          </button>
          {err && <div className="v2-err">{err}</div>}
        </form>
      </div>
    </div>
  );
}

/* ─── top chrome ─────────────────────────────────────────────────────────── */

function TopChrome({ onOpenBuilder, onSearchChange, user, onSignOut }) {
  return (
    <header className="v2-top">
      <div className="v2-top-left">
        <button className="v2-nix-builder" onClick={onOpenBuilder}
                title="Build a new nix">
          <span className="v2-plus">+</span>
          <span>new nix</span>
        </button>
        <div className="v2-wordmark">∩ nixstring</div>
      </div>
      <div className="v2-top-center">
        <input className="v2-search" placeholder="search chats, docs, images…"
               onChange={(e) => onSearchChange && onSearchChange(e.target.value)} />
      </div>
      <div className="v2-top-right">
        <div className="v2-user">{user ? user.email || user.handle || "user" : "anonymous"}</div>
        <button className="v2-icon" title="settings">⚙</button>
        <button className="v2-icon" title="sign out" onClick={onSignOut}>⏻</button>
      </div>
    </header>
  );
}

/* ─── the nix builder (LEFT-triggered) ───────────────────────────────────── */

function NixBuilder({ onClose, onCreated }) {
  const [kind, setKind] = useState("chat");   // chat · flow · case
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);

  async function create() {
    if (!title.trim()) return;
    setBusy(true);
    try {
      if (kind === "chat") {
        // Mint chat name from title; server auto-creates on first /api/chat POST.
        const chatName = "chat-" + Math.random().toString(36).slice(2, 8) +
                         "-" + title.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 20);
        onCreated && onCreated({ kind: "chat", id: chatName, title });
      } else if (kind === "flow") {
        onCreated && onCreated({ kind: "flow", title });
      } else if (kind === "case") {
        const body = new URLSearchParams({ name: title });
        const r = await apiFetch("/api/cases/create", { method: "POST", body });
        const j = await r.json().catch(() => ({}));
        onCreated && onCreated({ kind: "case", id: j.id || title, title });
      }
      onClose();
    } finally { setBusy(false); }
  }

  return (
    <div className="v2-builder-scrim" onClick={onClose}>
      <div className="v2-builder" onClick={(e) => e.stopPropagation()}>
        <div className="v2-builder-title">Build a new nix</div>
        <div className="v2-builder-kinds">
          {["chat", "flow", "case"].map((k) => (
            <button key={k}
                    className={"v2-kind" + (kind === k ? " active" : "")}
                    onClick={() => setKind(k)}>{k}</button>
          ))}
        </div>
        <input className="v2-builder-input" autoFocus placeholder={
          kind === "chat" ? "chat title" :
          kind === "flow" ? "what do you want to do?" :
          "case name"
        } value={title} onChange={(e) => setTitle(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && create()} />
        <div className="v2-builder-actions">
          <button className="v2-btn-secondary" onClick={onClose}>cancel</button>
          <button className="v2-btn-primary" onClick={create} disabled={busy || !title.trim()}>
            {busy ? "…" : "create"}
          </button>
        </div>
      </div>
    </div>
  );
}

/* ─── left shelf ─────────────────────────────────────────────────────────── */

function LeftShelf({ mode, setMode, chats, flows, activeChat, onPickChat, onPickFlow, onNewChat, loading }) {
  return (
    <aside className="v2-shelf">
      <div className="v2-shelf-toggle">
        <button className={"v2-toggle" + (mode === "chats" ? " active" : "")}
                onClick={() => setMode("chats")}>Chats</button>
        <button className={"v2-toggle" + (mode === "flows" ? " active" : "")}
                onClick={() => setMode("flows")}>Flows</button>
      </div>

      {mode === "chats" && (
        <>
          <button className="v2-shelf-new" onClick={onNewChat}>
            <span className="v2-plus">+</span> New chat
          </button>
          <div className="v2-shelf-list">
            {loading && <div className="v2-shelf-empty">…</div>}
            {!loading && (chats || []).length === 0 && (
              <div className="v2-shelf-empty">No chats yet</div>
            )}
            {(chats || []).map((c) => (
              <button key={c.id}
                      className={"v2-shelf-item" + (activeChat === c.id ? " active" : "")}
                      onClick={() => onPickChat(c.id)}
                      title={c.sub ? `${c.title} · ${c.sub}` : (c.title || c.id)}>
                <span className="v2-dot"></span>
                <span className="v2-item-title">{c.title || c.id}</span>
                {c.sub && <span className="v2-item-sub">{c.sub}</span>}
              </button>
            ))}
          </div>
        </>
      )}

      {mode === "flows" && (
        <>
          <div className="v2-shelf-hint">Pick a flow to start</div>
          <div className="v2-shelf-list">
            {loading && <div className="v2-shelf-empty">…</div>}
            {!loading && (flows || []).length === 0 && (
              <div className="v2-shelf-empty">No flows registered</div>
            )}
            {(flows || []).map((f) => (
              <button key={f.id} className="v2-shelf-item"
                      onClick={() => onPickFlow(f)}
                      title={f.description || f.name}>
                <span className="v2-icon-em">{f.icon || "▸"}</span>
                <span className="v2-item-title">{f.label || f.name}</span>
              </button>
            ))}
          </div>
        </>
      )}
    </aside>
  );
}

/* ─── the canonical 6-card workflow picker (Jun 5 spec) ──────────────────── */

const CANONICAL_FLOWS = [
  { id: "just_chat", label: "Just chat", icon: "🤖",
    desc: "Freeform chat with Claude / DeepSeek / local Ollama." },
  { id: "mcp", label: "MCP", icon: "🔌",
    desc: "Model Context Protocol tool browser." },
  { id: "make_picture", label: "Make a picture", icon: "🖼",
    desc: "FLUX-schnell text-to-image." },
  { id: "make_clip", label: "Make a clip", icon: "🎬",
    desc: "Text → scene → 3D → cinematic video clip." },
  { id: "make_3d", label: "Make a 3D thing", icon: "🧊",
    desc: "Prompt → TRELLIS-2 mesh GLB (no video)." },
  { id: "capture_space", label: "Capture a space", icon: "🏠",
    desc: "Phone walk → Gaussian Splat → shareable property walkthrough." },
];

function WorkflowPicker({ onPick, onSend }) {
  const [text, setText] = useState("");
  return (
    <div className="v2-picker">
      <h1 className="v2-picker-title">Pick a workflow to start</h1>
      <p className="v2-picker-sub">
        Each workflow walks you through a guided flow — answer the prompts,
        the GPU does the work, your result lands inline.
      </p>
      <div className="v2-picker-grid">
        {CANONICAL_FLOWS.map((f) => (
          <button key={f.id} className="v2-card" onClick={() => onPick(f)}>
            <div className="v2-card-icon">{f.icon}</div>
            <div className="v2-card-label">{f.label}</div>
            <div className="v2-card-desc">{f.desc}</div>
          </button>
        ))}
      </div>
      <div className="v2-picker-compose">
        <input className="v2-compose-input"
               placeholder="Message nixstring… (Enter to send, Shift+Enter for newline)"
               value={text} onChange={(e) => setText(e.target.value)}
               onKeyDown={(e) => {
                 if (e.key === "Enter" && !e.shiftKey) {
                   e.preventDefault();
                   if (text.trim()) { onSend(text); setText(""); }
                 }
               }} />
        <button className="v2-compose-send" onClick={() => {
          if (text.trim()) { onSend(text); setText(""); }
        }}>↑</button>
      </div>
    </div>
  );
}

/* ─── chat feed (thin — just messages + compose) ─────────────────────────── */

function ChatFeed({ chatId }) {
  const [msgs, setMsgs] = useState([]);
  const [text, setText] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const endRef = useRef(null);

  // Real endpoint: /api/chat.json?c=<name> → array [{role, text}]
  const refreshMessages = useCallback(() => {
    if (!chatId) return;
    apiFetch(`/api/chat.json?c=${encodeURIComponent(chatId)}`)
      .then((r) => r.ok ? r.json() : [])
      .then((j) => { setMsgs(Array.isArray(j) ? j : []); setLoading(false); })
      .catch(() => setLoading(false));
  }, [chatId]);

  useEffect(() => { setLoading(true); refreshMessages(); }, [chatId, refreshMessages]);
  // Poll while a message is in flight (server does async work)
  useEffect(() => {
    if (!chatId) return;
    const t = setInterval(refreshMessages, 3500);
    return () => clearInterval(t);
  }, [chatId, refreshMessages]);
  useEffect(() => { if (endRef.current) endRef.current.scrollIntoView({ behavior: "smooth" }); }, [msgs]);

  async function send() {
    const t = text.trim(); if (!t || sending) return;
    setSending(true);
    setMsgs((m) => [...m, { role: "user", text: t }]); setText("");
    try {
      // Real endpoint: POST /api/chat form-encoded {c, m}. Server auto-creates
      // the chat if it doesn't exist. Response is not the reply — server writes
      // the reply into the chat's persisted transcript; we re-fetch to see it.
      const body = new URLSearchParams({ c: chatId, m: t });
      await apiFetch("/api/chat", { method: "POST", body });
      // brief settle, then refresh
      setTimeout(refreshMessages, 500);
      setTimeout(refreshMessages, 2000);
    } catch (e) { /* optimistic user msg stays */ }
    finally { setSending(false); }
  }

  return (
    <div className="v2-chat">
      <div className="v2-chat-feed">
        {loading && <div className="v2-chat-empty">…</div>}
        {!loading && msgs.length === 0 && (
          <div className="v2-chat-empty">Start typing below.</div>
        )}
        {msgs.map((m, i) => (
          <div key={i} className={"v2-msg v2-msg-" + (m.role || "user")}>
            <div className="v2-msg-role">{m.role || "user"}</div>
            <div className="v2-msg-body">{m.text || m.content || ""}</div>
          </div>
        ))}
        <div ref={endRef} />
      </div>
      <div className="v2-chat-compose">
        <input className="v2-compose-input" placeholder="Message… (Enter to send)"
               value={text} onChange={(e) => setText(e.target.value)}
               onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
        <button className="v2-compose-send" onClick={send}>↑</button>
      </div>
    </div>
  );
}

/* ─── shell ──────────────────────────────────────────────────────────────── */

function Shell() {
  const auth = useAuth();
  const [shelfMode, setShelfMode] = useState("chats");
  const [chats, setChats] = useState([]);
  const [flows, setFlows] = useState([]);
  const [activeChat, setActiveChat] = useState(null);
  const [builderOpen, setBuilderOpen] = useState(false);
  const [loading, setLoading] = useState({ chats: true, flows: true });

  // Real endpoint: /api/chats.json → [{name, flow, step, mtime, ...}]
  const refreshChats = useCallback(() => {
    apiFetch("/api/chats.json").then((r) => r.ok ? r.json() : null).then((j) => {
      const arr = Array.isArray(j) ? j : [];
      // Normalize to {id, title, sub}
      const norm = arr.map((c) => ({
        id: c.name, title: c.name, sub: c.flow || "", mtime: c.mtime || 0,
      })).sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
      setChats(norm); setLoading((l) => ({ ...l, chats: false }));
    }).catch(() => setLoading((l) => ({ ...l, chats: false })));
  }, []);
  useEffect(() => { if (auth.token) refreshChats(); }, [auth.token, refreshChats]);

  // Real endpoint: /api/workflows.json → object keyed by workflow id
  useEffect(() => {
    if (!auth.token) return;
    apiFetch("/api/workflows.json").then((r) => r.ok ? r.json() : null).then((j) => {
      let items = [];
      if (Array.isArray(j)) items = j;
      else if (j && typeof j === "object") items = Object.entries(j).map(([id, v]) => ({ id, ...v }));
      const norm = items.map((w) => ({
        id: w.id, name: w.name, label: w.label || w.name || w.id,
        icon: w.icon || "▸", description: w.description || w.tagline || "",
      }));
      setFlows(norm); setLoading((l) => ({ ...l, flows: false }));
    }).catch(() => setLoading((l) => ({ ...l, flows: false })));
  }, [auth.token]);

  if (!auth.token) return <LoginScreen onLogin={auth.login} />;

  function pickChat(id) { setActiveChat(id); }

  function mintChatName(prefix) {
    const p = (prefix || "chat").toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 20);
    const suf = Math.random().toString(36).slice(2, 8);
    return `${p}-${suf}`;
  }

  // Starting a flow = mint a new chat that references the workflow.
  // The server routes to the workflow's step machine based on the `flow` arg.
  function pickFlow(f) {
    setBuilderOpen(false);
    const name = mintChatName(f.id || f.label);
    // Seed the chat by sending an empty prompt with the flow attached — server
    // creates the chat + runs step 1 of the flow.
    const body = new URLSearchParams({ c: name, m: "", flow: f.id });
    apiFetch("/api/chat", { method: "POST", body }).then(() => {
      setActiveChat(name);
      setChats((cs) => [{ id: name, title: f.label || name, sub: f.id, mtime: Date.now() / 1000 }, ...cs]);
    });
  }

  function newChat() { setBuilderOpen(true); }

  // Freeform send from the picker = create a "studio" style chat and post.
  function pickerSend(t) {
    const name = mintChatName(t);
    const body = new URLSearchParams({ c: name, m: t });
    apiFetch("/api/chat", { method: "POST", body }).then(() => {
      setActiveChat(name);
      setChats((cs) => [{ id: name, title: t.slice(0, 40), sub: "", mtime: Date.now() / 1000 }, ...cs]);
    });
  }

  return (
    <div className="v2-app">
      <TopChrome onOpenBuilder={() => setBuilderOpen(true)}
                 user={auth.session && auth.session.user}
                 onSignOut={auth.logout} />
      <div className="v2-body">
        <LeftShelf mode={shelfMode} setMode={setShelfMode}
                   chats={chats} flows={flows} activeChat={activeChat}
                   onPickChat={pickChat} onPickFlow={pickFlow} onNewChat={newChat}
                   loading={shelfMode === "chats" ? loading.chats : loading.flows} />
        <main className="v2-main">
          {activeChat ? <ChatFeed chatId={activeChat} />
                      : <WorkflowPicker onPick={pickFlow} onSend={pickerSend} />}
        </main>
      </div>
      {builderOpen && <NixBuilder onClose={() => setBuilderOpen(false)}
                                  onCreated={(x) => {
                                    if (x.kind === "chat" && x.id) {
                                      setActiveChat(x.id);
                                      setChats((cs) => [{ id: x.id, title: x.title }, ...cs]);
                                    } else if (x.kind === "flow") {
                                      setShelfMode("flows");
                                    }
                                  }} />}
    </div>
  );
}

/* ─── mount ──────────────────────────────────────────────────────────────── */

ReactDOM.createRoot(document.getElementById("root")).render(<Shell />);
