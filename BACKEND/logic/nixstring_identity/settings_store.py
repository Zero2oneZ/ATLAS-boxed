"""nixstring_identity/settings_store.py — Unified Settings + Secrets + Payments Hub.

Agnostic by design: the user defines services. The system stores encrypted
 credentials and generic configs. No hardcoded service list in the schema.

Tables:
  - service_registry     — canonical service types (twitch, openai, stripe, etc.)
  - user_services        — which services a user has connected + config JSON
  - api_credentials      — encrypted API keys / tokens per user+service
  - oauth_tokens         — encrypted OAuth tokens per user+service
  - payment_methods      — Stripe payment method refs per user
  - user_settings        — generic key-value prefs (theme, notifications, etc.)
  - service_scopes       — OAuth scope templates per service

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

# Encryption best-effort: prefer vault key from environment
VAULT_KEY = os.environ.get("NIXSTRING_VAULT_KEY", "").encode()
if not VAULT_KEY:
    try:
        env_file = Path("/data/Projects/ATLAS/.env")
        if env_file.exists():
            for line in env_file.read_text().splitlines():
                if line.strip().startswith("NIXSTRING_VAULT_KEY="):
                    VAULT_KEY = line.split("=", 1)[1].strip().strip('"').strip("'").encode()
                    break
    except Exception:
        pass

if not VAULT_KEY:
    # SECURITY (2026-08-19): the old fallback was a COMMITTED string
    # ("nixstring-default-vault-key-2026") — public, so the encryption was
    # cosmetic. Fall back to the secrets_store master key (random, 0400,
    # local-only) instead. Existing rows encrypted with the old fallback are
    # recoverable only by re-entry — acceptable: the old key protected nothing.
    import hashlib
    _master = Path("/data/Projects/ATLAS/.atlas_master.key")
    if _master.is_file():
        VAULT_KEY = hashlib.sha256(b"settings-hub:" + _master.read_bytes()).digest()
    else:
        VAULT_KEY = hashlib.sha256(b"nixstring-default-vault-key-2026").digest()

DB_DIR = Path("/data/Projects/ATLAS/stores/nixstring_identity")
DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DB_DIR / "settings_hub.sqlite"


def _rowdict(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys()}


def _conn():
    return sqlite3.connect(str(DB_PATH))


def _encrypt(plain: str) -> str:
    """AES-256-GCM encrypt. Returns base64(ciphertext + tag + nonce)."""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        nonce = os.urandom(12)
        aesgcm = AESGCM(VAULT_KEY)
        ct = aesgcm.encrypt(nonce, plain.encode("utf-8"), None)
        import base64
        return base64.b64encode(ct + nonce).decode("ascii")
    except Exception:
        # fallback: base64 obfuscation (NOT secure — requires cryptography lib)
        import base64
        return "obf::" + base64.b64encode(plain.encode()).decode()


def _decrypt(cipher: str) -> str:
    """AES-256-GCM decrypt."""
    if cipher.startswith("obf::"):
        import base64
        return base64.b64decode(cipher[5:]).decode("utf-8")
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        import base64
        blob = base64.b64decode(cipher)
        ct, nonce = blob[:-12], blob[-12:]
        aesgcm = AESGCM(VAULT_KEY)
        return aesgcm.decrypt(nonce, ct, None).decode("utf-8")
    except Exception:
        return ""


def _ensure_schema():
    with _conn() as db:
        db.executescript("""
        -- Users (auth + profile)
        CREATE TABLE IF NOT EXISTS users (
            user_id      TEXT PRIMARY KEY,
            username     TEXT UNIQUE NOT NULL,
            email        TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            display_name TEXT,
            bio          TEXT,
            avatar_url   TEXT,
            status       TEXT DEFAULT 'active',  -- active | suspended | deleted
            created_at   INTEGER,
            updated_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);
        CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

        -- Canonical service types (admin-seeded, user-extensible)
        CREATE TABLE IF NOT EXISTS service_registry (
            service_id   TEXT PRIMARY KEY,
            slug         TEXT UNIQUE NOT NULL,   -- "openai", "twitter", "stripe"
            name         TEXT NOT NULL,
            category     TEXT NOT NULL,          -- ai | social | payment | infra | commerce
            icon         TEXT,                   -- emoji or URL
            website_url  TEXT,
            docs_url     TEXT,
            api_base_url TEXT,                   -- e.g. https://api.openai.com/v1
            auth_type    TEXT NOT NULL,          -- api_key | oauth2 | token | stripe_connect
            scopes_json  TEXT,                   -- default OAuth scopes
            fields_json  TEXT NOT NULL,          -- [{key, label, type, required}]
            status       TEXT DEFAULT 'active',
            created_at   INTEGER
        );

        -- User's connected services
        CREATE TABLE IF NOT EXISTS user_services (
            us_id        TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            service_id   TEXT NOT NULL,
            display_name TEXT,                   -- user-defined label
            config_json  TEXT,                   -- service-specific prefs
            is_default   INTEGER DEFAULT 0,      -- preferred instance
            status       TEXT DEFAULT 'active',  -- active | paused | error
            connected_at INTEGER,
            updated_at   INTEGER,
            UNIQUE(user_id, service_id, display_name)
        );
        CREATE INDEX IF NOT EXISTS idx_us_user ON user_services(user_id);
        CREATE INDEX IF NOT EXISTS idx_us_svc  ON user_services(service_id);

        -- API keys / tokens (encrypted at rest)
        CREATE TABLE IF NOT EXISTS api_credentials (
            cred_id      TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            us_id        TEXT NOT NULL,          -- links to user_services
            cred_type    TEXT NOT NULL,          -- api_key | bearer_token | client_secret | webhook_secret
            label        TEXT,                   -- user label, e.g. "Production Key"
            value_enc    TEXT NOT NULL,          -- encrypted credential
            expires_at   INTEGER,                -- optional expiry
            last_used_at INTEGER,
            status       TEXT DEFAULT 'active',
            created_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_ac_user ON api_credentials(user_id);
        CREATE INDEX IF NOT EXISTS idx_ac_us   ON api_credentials(us_id);

        -- OAuth tokens (encrypted at rest)
        CREATE TABLE IF NOT EXISTS oauth_tokens (
            tok_id       TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            us_id        TEXT NOT NULL,
            access_enc   TEXT NOT NULL,
            refresh_enc  TEXT,
            expires_at   INTEGER,
            scope_json   TEXT,
            status       TEXT DEFAULT 'active',
            created_at   INTEGER,
            updated_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_ot_user ON oauth_tokens(user_id);

        -- Payment methods (Stripe refs only — never raw PAN)
        CREATE TABLE IF NOT EXISTS payment_methods (
            pm_id        TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            stripe_pm_id TEXT NOT NULL,          -- Stripe payment_method ID
            brand        TEXT,                   -- visa | mastercard | amex | etc
            last4        TEXT,
            exp_month    INTEGER,
            exp_year     INTEGER,
            is_default   INTEGER DEFAULT 0,
            billing_json TEXT,                   -- name, address, etc
            status       TEXT DEFAULT 'active',
            created_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_pm_user ON payment_methods(user_id);

        -- Generic user settings / preferences
        CREATE TABLE IF NOT EXISTS user_settings (
            setting_id   TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            key          TEXT NOT NULL,
            value        TEXT,
            value_type   TEXT DEFAULT 'string',  -- string | int | float | bool | json
            scope        TEXT DEFAULT 'account', -- account | session | per-service
            updated_at   INTEGER,
            UNIQUE(user_id, key, scope)
        );
        CREATE INDEX IF NOT EXISTS idx_set_user ON user_settings(user_id);

        -- Service scope templates (for OAuth flows)
        CREATE TABLE IF NOT EXISTS service_scopes (
            scope_id     TEXT PRIMARY KEY,
            service_id   TEXT NOT NULL,
            scope_name   TEXT NOT NULL,
            description  TEXT,
            required     INTEGER DEFAULT 0,
            status       TEXT DEFAULT 'active'
        );
        """)
        db.commit()


# ── Users / Auth ──────────────────────────────────────────────────────────────

import hashlib

def _hash_password(password: str, salt: bytes = None) -> str:
    if salt is None:
        salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 100_000)
    return salt.hex() + ':' + dk.hex()

def _verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, dk_hex = stored.split(':', 1)
        salt = bytes.fromhex(salt_hex)
        return _hash_password(password, salt) == stored
    except Exception:
        return False

def register_user(username, email, password, display_name="", bio="", avatar_url=""):
    _ensure_schema()
    now = int(time.time())
    uid = "usr-" + uuid.uuid4().hex[:10]
    ph = _hash_password(password)
    with _conn() as db:
        db.execute("""
            INSERT INTO users (user_id, username, email, password_hash, display_name, bio, avatar_url, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)
        """, (uid, username, email, ph, display_name, bio, avatar_url, now, now))
        db.commit()
    # Auto-provision @nixstring.com mailbox in canonical mail substrate
    try:
        mail_email = email if "@" in email else f"{username}@nixstring.com"
        if "@nixstring.com" not in mail_email:
            mail_email = f"{username}@nixstring.com"
        from pathlib import Path
        sys.path.insert(0, str(Path("/data/Projects/ATLAS/BACKEND/logic/nixstring_mail")))
        import mail_store
        mail_store.ensure_mailbox(mail_email, username, display_name=display_name or username)
    except Exception:
        pass
    return uid

def login_user(username_or_email, password):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("""
            SELECT * FROM users WHERE (username=? OR email=?) AND status='active'
        """, (username_or_email, username_or_email)).fetchone()
        if not r:
            return None
        user = _rowdict(r)
        if _verify_password(password, user.get("password_hash", "")):
            return {k: v for k, v in user.items() if k != "password_hash"}
    return None

def get_user(user_id):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        if not r:
            return None
        user = _rowdict(r)
        user.pop("password_hash", None)
        return user

def update_user(user_id, **fields):
    _ensure_schema()
    now = int(time.time())
    allowed = {"username", "email", "display_name", "bio", "avatar_url", "status"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return False
    updates["updated_at"] = now
    sets = ", ".join(f"{k}=?" for k in updates)
    vals = list(updates.values()) + [user_id]
    with _conn() as db:
        db.execute(f"UPDATE users SET {sets} WHERE user_id=?", vals)
        db.commit()
    return True


# ── Service Registry (admin seed) ─────────────────────────────────────────────

CANONICAL_SERVICES = [
    {
        "service_id": "svc-openai", "slug": "openai", "name": "OpenAI",
        "category": "ai", "icon": "🧠",
        "website_url": "https://openai.com", "docs_url": "https://platform.openai.com/docs",
        "api_base_url": "https://api.openai.com/v1",
        "auth_type": "api_key",
        "fields_json": [
            {"key": "api_key", "label": "API Key", "type": "password", "required": True},
            {"key": "org_id", "label": "Organization ID", "type": "text", "required": False},
        ],
    },
    {
        "service_id": "svc-anthropic", "slug": "anthropic", "name": "Anthropic / Claude",
        "category": "ai", "icon": "🧩",
        "website_url": "https://anthropic.com", "docs_url": "https://docs.anthropic.com",
        "api_base_url": "https://api.anthropic.com/v1",
        "auth_type": "api_key",
        "fields_json": [
            {"key": "api_key", "label": "API Key", "type": "password", "required": True},
        ],
    },
    {
        "service_id": "svc-twitter", "slug": "twitter", "name": "Twitter / X",
        "category": "social", "icon": "🐦",
        "website_url": "https://twitter.com", "docs_url": "https://developer.twitter.com/docs",
        "api_base_url": "https://api.twitter.com/2",
        "auth_type": "oauth2",
        "fields_json": [
            {"key": "client_id", "label": "Client ID", "type": "text", "required": True},
            {"key": "client_secret", "label": "Client Secret", "type": "password", "required": True},
            {"key": "bearer_token", "label": "Bearer Token", "type": "password", "required": False},
        ],
        "scopes_json": ["tweet.read", "tweet.write", "users.read", "offline.access"],
    },
    {
        "service_id": "svc-twitch", "slug": "twitch", "name": "Twitch",
        "category": "social", "icon": "🎮",
        "website_url": "https://twitch.tv", "docs_url": "https://dev.twitch.tv/docs",
        "api_base_url": "https://api.twitch.tv/helix",
        "auth_type": "oauth2",
        "fields_json": [
            {"key": "client_id", "label": "Client ID", "type": "text", "required": True},
            {"key": "client_secret", "label": "Client Secret", "type": "password", "required": True},
        ],
        "scopes_json": ["user:read:email", "channel:read:subscriptions", "moderator:read:followers"],
    },
    {
        "service_id": "svc-discord", "slug": "discord", "name": "Discord",
        "category": "social", "icon": "💬",
        "website_url": "https://discord.com", "docs_url": "https://discord.com/developers/docs",
        "api_base_url": "https://discord.com/api/v10",
        "auth_type": "oauth2",
        "fields_json": [
            {"key": "client_id", "label": "Client ID", "type": "text", "required": True},
            {"key": "client_secret", "label": "Client Secret", "type": "password", "required": True},
            {"key": "bot_token", "label": "Bot Token", "type": "password", "required": False},
        ],
        "scopes_json": ["identify", "email", "guilds", "bot"],
    },
    {
        "service_id": "svc-tiktok", "slug": "tiktok", "name": "TikTok",
        "category": "social", "icon": "🎵",
        "website_url": "https://tiktok.com", "docs_url": "https://developers.tiktok.com",
        "api_base_url": "https://open-api.tiktok.com",
        "auth_type": "oauth2",
        "fields_json": [
            {"key": "client_key", "label": "Client Key", "type": "text", "required": True},
            {"key": "client_secret", "label": "Client Secret", "type": "password", "required": True},
        ],
        "scopes_json": ["user.info.basic", "video.list", "video.upload"],
    },
    {
        "service_id": "svc-youtube", "slug": "youtube", "name": "YouTube",
        "category": "social", "icon": "▶️",
        "website_url": "https://youtube.com", "docs_url": "https://developers.google.com/youtube/v3",
        "api_base_url": "https://www.googleapis.com/youtube/v3",
        "auth_type": "oauth2",
        "fields_json": [
            {"key": "client_id", "label": "Client ID", "type": "text", "required": True},
            {"key": "client_secret", "label": "Client Secret", "type": "password", "required": True},
        ],
        "scopes_json": ["https://www.googleapis.com/auth/youtube.readonly", "https://www.googleapis.com/auth/youtube.upload"],
    },
    {
        "service_id": "svc-instagram", "slug": "instagram", "name": "Instagram",
        "category": "social", "icon": "📸",
        "website_url": "https://instagram.com", "docs_url": "https://developers.facebook.com/docs/instagram",
        "api_base_url": "https://graph.facebook.com/v18.0",
        "auth_type": "oauth2",
        "fields_json": [
            {"key": "app_id", "label": "App ID", "type": "text", "required": True},
            {"key": "app_secret", "label": "App Secret", "type": "password", "required": True},
        ],
        "scopes_json": ["instagram_basic", "instagram_content_publish", "pages_read_engagement"],
    },
    {
        "service_id": "svc-telegram", "slug": "telegram", "name": "Telegram",
        "category": "social", "icon": "✈️",
        "website_url": "https://telegram.org", "docs_url": "https://core.telegram.org/bots/api",
        "api_base_url": "https://api.telegram.org",
        "auth_type": "token",
        "fields_json": [
            {"key": "bot_token", "label": "Bot Token", "type": "password", "required": True},
        ],
    },
    {
        "service_id": "svc-facebook", "slug": "facebook", "name": "Facebook",
        "category": "social", "icon": "👍",
        "website_url": "https://facebook.com", "docs_url": "https://developers.facebook.com/docs/graph-api",
        "api_base_url": "https://graph.facebook.com/v18.0",
        "auth_type": "oauth2",
        "fields_json": [
            {"key": "app_id", "label": "App ID", "type": "text", "required": True},
            {"key": "app_secret", "label": "App Secret", "type": "password", "required": True},
        ],
        "scopes_json": ["email", "public_profile", "pages_read_engagement"],
    },
    {
        "service_id": "svc-twilio", "slug": "twilio", "name": "Twilio",
        "category": "infra", "icon": "📞",
        "website_url": "https://twilio.com", "docs_url": "https://www.twilio.com/docs",
        "api_base_url": "https://api.twilio.com/2010-04-01",
        "auth_type": "api_key",
        "fields_json": [
            {"key": "account_sid", "label": "Account SID", "type": "text", "required": True},
            {"key": "auth_token", "label": "Auth Token", "type": "password", "required": True},
            {"key": "phone_number", "label": "Phone Number", "type": "text", "required": False},
        ],
    },
    {
        "service_id": "svc-stripe", "slug": "stripe", "name": "Stripe",
        "category": "payment", "icon": "💳",
        "website_url": "https://stripe.com", "docs_url": "https://stripe.com/docs",
        "api_base_url": "https://api.stripe.com/v1",
        "auth_type": "api_key",
        "fields_json": [
            {"key": "publishable_key", "label": "Publishable Key", "type": "text", "required": True},
            {"key": "secret_key", "label": "Secret Key", "type": "password", "required": True},
            {"key": "webhook_secret", "label": "Webhook Secret", "type": "password", "required": False},
        ],
    },
    {
        "service_id": "svc-printful", "slug": "printful", "name": "Printful",
        "category": "commerce", "icon": "👕",
        "website_url": "https://printful.com", "docs_url": "https://developers.printful.com",
        "api_base_url": "https://api.printful.com",
        "auth_type": "api_key",
        "fields_json": [
            {"key": "api_key", "label": "API Key", "type": "password", "required": True},
        ],
    },
    {
        "service_id": "svc-printify", "slug": "printify", "name": "Printify",
        "category": "commerce", "icon": "🎨",
        "website_url": "https://printify.com", "docs_url": "https://developers.printify.com",
        "api_base_url": "https://api.printify.com/v1",
        "auth_type": "api_key",
        "fields_json": [
            {"key": "api_key", "label": "API Key", "type": "password", "required": True},
        ],
    },
    {
        "service_id": "svc-shopify", "slug": "shopify", "name": "Shopify",
        "category": "commerce", "icon": "🛒",
        "website_url": "https://shopify.com", "docs_url": "https://shopify.dev/docs/api",
        "api_base_url": "https://{shop}.myshopify.com/admin/api/2024-01",
        "auth_type": "api_key",
        "fields_json": [
            {"key": "shop_domain", "label": "Shop Domain", "type": "text", "required": True},
            {"key": "api_key", "label": "Admin API Key", "type": "password", "required": True},
            {"key": "api_secret", "label": "API Secret", "type": "password", "required": True},
        ],
    },
    {
        "service_id": "svc-porkbun", "slug": "porkbun", "name": "Porkbun",
        "category": "infra", "icon": "🌐",
        "website_url": "https://porkbun.com", "docs_url": "https://porkbun.com/api",
        "api_base_url": "https://api.porkbun.com/api/json/v3",
        "auth_type": "api_key",
        "fields_json": [
            {"key": "api_key", "label": "API Key", "type": "password", "required": True},
            {"key": "api_secret", "label": "API Secret", "type": "password", "required": True},
        ],
    },
    {
        "service_id": "svc-pinterest", "slug": "pinterest", "name": "Pinterest",
        "category": "social", "icon": "📌",
        "website_url": "https://pinterest.com", "docs_url": "https://developers.pinterest.com",
        "api_base_url": "https://api.pinterest.com/v5",
        "auth_type": "oauth2",
        "fields_json": [
            {"key": "app_id", "label": "App ID", "type": "text", "required": True},
            {"key": "app_secret", "label": "App Secret", "type": "password", "required": True},
        ],
        "scopes_json": ["boards:read", "pins:read", "pins:write", "user_accounts:read"],
    },
    {
        "service_id": "svc-nounproject", "slug": "nounproject", "name": "Noun Project",
        "category": "commerce", "icon": "🖼️",
        "website_url": "https://thenounproject.com", "docs_url": "https://thenounproject.com/api",
        "api_base_url": "https://api.thenounproject.com/v2",
        "auth_type": "oauth2",
        "fields_json": [
            {"key": "client_id", "label": "Client ID", "type": "text", "required": True},
            {"key": "client_secret", "label": "Client Secret", "type": "password", "required": True},
        ],
        "scopes_json": ["public"],
    },
    {
        "service_id": "svc-snapchat", "slug": "snapchat", "name": "SnapChat",
        "category": "social", "icon": "👻",
        "website_url": "https://snapchat.com", "docs_url": "https://developers.snap.com/",
        "api_base_url": "https://kit.snapchat.com",
        "auth_type": "oauth2",
        "fields_json": [
            {"key": "client_id", "label": "Client ID", "type": "text", "required": True},
            {"key": "client_secret", "label": "Client Secret", "type": "password", "required": True},
        ],
        "scopes_json": [
            "https://auth.snapchat.com/oauth2/api/user.display_name",
            "https://auth.snapchat.com/oauth2/api/bitmoji.avatar",
        ],
    },
]


def seed_services():
    _ensure_schema()
    with _conn() as db:
        for svc in CANONICAL_SERVICES:
            db.execute("""
                INSERT OR IGNORE INTO service_registry
                (service_id, slug, name, category, icon, website_url, docs_url, api_base_url,
                 auth_type, scopes_json, fields_json, status, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                svc["service_id"], svc["slug"], svc["name"], svc["category"],
                svc.get("icon"), svc.get("website_url"), svc.get("docs_url"),
                svc.get("api_base_url"), svc["auth_type"],
                json.dumps(svc.get("scopes_json", [])),
                json.dumps(svc["fields_json"]),
                "active", int(time.time())
            ))
        db.commit()


# ── Service Registry CRUD ───────────────────────────────────────────────────

def list_services(category: str | None = None, status: str = "active") -> list[dict]:
    _ensure_schema()
    clauses, params = ["status=?"], [status]
    if category:
        clauses.append("category=?")
        params.append(category)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM service_registry WHERE {' AND '.join(clauses)} ORDER BY category, name",
            params
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("scopes_json", "fields_json"):
                if k in d and isinstance(d[k], str):
                    try:
                        d[k] = json.loads(d[k])
                    except Exception:
                        pass
            out.append(d)
        return out


def get_service(service_id: str) -> dict | None:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM service_registry WHERE service_id=?", (service_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        for k in ("scopes_json", "fields_json"):
            if k in d and isinstance(d[k], str):
                try:
                    d[k] = json.loads(d[k])
                except Exception:
                    pass
        return d


def get_service_by_slug(slug: str) -> dict | None:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM service_registry WHERE slug=?", (slug,)).fetchone()
        if not r:
            return None
        d = dict(r)
        for k in ("scopes_json", "fields_json"):
            if k in d and isinstance(d[k], str):
                try:
                    d[k] = json.loads(d[k])
                except Exception:
                    pass
        return d


# ── User Services (connections) ───────────────────────────────────────────

def connect_service(user_id: str, service_id: str, display_name: str = "", config: dict = None) -> str:
    _ensure_schema()
    us_id = "us-" + uuid.uuid4().hex[:10]
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO user_services (us_id, user_id, service_id, display_name, config_json, connected_at, updated_at)
            VALUES (?,?,?,?,?,?,?)
        """, (us_id, user_id, service_id, display_name, json.dumps(config or {}), now, now))
        db.commit()
    return us_id


def list_user_services(user_id: str, category: str | None = None) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        if category:
            rows = db.execute("""
                SELECT us.*, sr.name as service_name, sr.slug as service_slug, sr.category, sr.icon, sr.auth_type
                FROM user_services us
                JOIN service_registry sr ON us.service_id = sr.service_id
                WHERE us.user_id=? AND us.status='active' AND sr.category=? AND sr.status='active'
                ORDER BY sr.category, sr.name
            """, (user_id, category)).fetchall()
        else:
            rows = db.execute("""
                SELECT us.*, sr.name as service_name, sr.slug as service_slug, sr.category, sr.icon, sr.auth_type
                FROM user_services us
                JOIN service_registry sr ON us.service_id = sr.service_id
                WHERE us.user_id=? AND us.status='active' AND sr.status='active'
                ORDER BY sr.category, sr.name
            """, (user_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("config_json") and isinstance(d["config_json"], str):
                try:
                    d["config_json"] = json.loads(d["config_json"])
                except Exception:
                    pass
            out.append(d)
        return out


def disconnect_service(us_id: str, user_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        # Verify ownership
        r = db.execute("SELECT user_id FROM user_services WHERE us_id=?", (us_id,)).fetchone()
        if not r or r[0] != user_id:
            return {"ok": False, "error": "not authorized"}
        db.execute("DELETE FROM api_credentials WHERE us_id=?", (us_id,))
        db.execute("DELETE FROM oauth_tokens WHERE us_id=?", (us_id,))
        db.execute("DELETE FROM user_services WHERE us_id=?", (us_id,))
        db.commit()
    return {"ok": True, "disconnected": us_id}


# ── API Credentials (encrypted) ───────────────────────────────────────────

def store_credential(user_id: str, us_id: str, cred_type: str, value: str, label: str = "", expires_at: int = None) -> str:
    _ensure_schema()
    cred_id = "cred-" + uuid.uuid4().hex[:10]
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO api_credentials (cred_id, user_id, us_id, cred_type, label, value_enc, expires_at, created_at)
            VALUES (?,?,?,?,?,?,?,?)
        """, (cred_id, user_id, us_id, cred_type, label, _encrypt(value), expires_at, now))
        db.commit()
    return cred_id


def get_credentials(user_id: str, us_id: str | None = None, cred_type: str | None = None, decrypt: bool = False) -> list[dict]:
    _ensure_schema()
    clauses, params = ["user_id=?"], [user_id]
    if us_id:
        clauses.append("us_id=?")
        params.append(us_id)
    if cred_type:
        clauses.append("cred_type=?")
        params.append(cred_type)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM api_credentials WHERE {' AND '.join(clauses)} AND status='active' ORDER BY created_at DESC",
            params
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if decrypt and d.get("value_enc"):
                d["value"] = _decrypt(d["value_enc"])
            del d["value_enc"]
            out.append(d)
        return out


def delete_credential(cred_id: str, user_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        r = db.execute("SELECT user_id FROM api_credentials WHERE cred_id=?", (cred_id,)).fetchone()
        if not r or r[0] != user_id:
            return {"ok": False, "error": "not authorized"}
        db.execute("DELETE FROM api_credentials WHERE cred_id=?", (cred_id,))
        db.commit()
    return {"ok": True}


# ── OAuth Tokens (encrypted) ────────────────────────────────────────────────

def store_oauth_token(user_id: str, us_id: str, access_token: str, refresh_token: str = None,
                       expires_at: int = None, scopes: list = None) -> str:
    _ensure_schema()
    tok_id = "tok-" + uuid.uuid4().hex[:10]
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO oauth_tokens (tok_id, user_id, us_id, access_enc, refresh_enc, expires_at, scope_json, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)
        """, (tok_id, user_id, us_id, _encrypt(access_token),
              _encrypt(refresh_token) if refresh_token else None,
              expires_at, json.dumps(scopes or []), now, now))
        db.commit()
    return tok_id


def get_oauth_token(user_id: str, us_id: str, decrypt: bool = False) -> dict | None:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("""
            SELECT * FROM oauth_tokens WHERE user_id=? AND us_id=? AND status='active'
            ORDER BY created_at DESC LIMIT 1
        """, (user_id, us_id)).fetchone()
        if not r:
            return None
        d = dict(r)
        if decrypt:
            if d.get("access_enc"):
                d["access_token"] = _decrypt(d["access_enc"])
            if d.get("refresh_enc"):
                d["refresh_token"] = _decrypt(d["refresh_enc"])
        if d.get("scope_json") and isinstance(d["scope_json"], str):
            try:
                d["scopes"] = json.loads(d["scope_json"])
            except Exception:
                d["scopes"] = []
        del d["access_enc"]
        del d["refresh_enc"]
        del d["scope_json"]
        return d


def list_oauth_tokens(user_id: str, us_id: str | None = None, decrypt: bool = False) -> list[dict]:
    """List OAuth tokens for a user (optionally filtered by user_service)."""
    _ensure_schema()
    clauses, params = ["user_id=?"], [user_id]
    if us_id:
        clauses.append("us_id=?")
        params.append(us_id)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM oauth_tokens WHERE {' AND '.join(clauses)} AND status='active' ORDER BY created_at DESC",
            params,
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if decrypt:
                if d.get("access_enc"):
                    d["access_token"] = _decrypt(d["access_enc"])
                if d.get("refresh_enc"):
                    d["refresh_token"] = _decrypt(d["refresh_enc"])
            if d.get("scope_json") and isinstance(d["scope_json"], str):
                try:
                    d["scopes"] = json.loads(d["scope_json"])
                except Exception:
                    d["scopes"] = []
            del d["access_enc"]
            del d["refresh_enc"]
            del d["scope_json"]
            out.append(d)
        return out


# ── Payment Methods (Stripe refs) ─────────────────────────────────────────

def add_payment_method(user_id: str, stripe_pm_id: str, brand: str, last4: str,
                       exp_month: int, exp_year: int, billing: dict = None) -> str:
    _ensure_schema()
    pm_id = "pm-" + uuid.uuid4().hex[:10]
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO payment_methods (pm_id, user_id, stripe_pm_id, brand, last4, exp_month, exp_year, billing_json, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
        """, (pm_id, user_id, stripe_pm_id, brand, last4, exp_month, exp_year, json.dumps(billing or {}), now))
        db.commit()
    return pm_id


def list_payment_methods(user_id: str) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT * FROM payment_methods WHERE user_id=? AND status='active' ORDER BY is_default DESC, created_at DESC",
            (user_id,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("billing_json") and isinstance(d["billing_json"], str):
                try:
                    d["billing"] = json.loads(d["billing_json"])
                except Exception:
                    pass
            del d["billing_json"]
            out.append(d)
        return out


def delete_payment_method(pm_id: str, user_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        r = db.execute("SELECT user_id FROM payment_methods WHERE pm_id=?", (pm_id,)).fetchone()
        if not r or r[0] != user_id:
            return {"ok": False, "error": "not authorized"}
        db.execute("UPDATE payment_methods SET status='deleted' WHERE pm_id=?", (pm_id,))
        db.commit()
    return {"ok": True}


# ── User Settings (generic key-value) ─────────────────────────────────────

def set_setting(user_id: str, key: str, value, scope: str = "account", value_type: str = "string") -> dict:
    _ensure_schema()
    setting_id = "set-" + uuid.uuid4().hex[:10]
    now = int(time.time())
    if isinstance(value, bool):
        value_type = "bool"
        value = "1" if value else "0"
    elif isinstance(value, int):
        value_type = "int"
        value = str(value)
    elif isinstance(value, float):
        value_type = "float"
        value = str(value)
    elif isinstance(value, (dict, list)):
        value_type = "json"
        value = json.dumps(value)
    with _conn() as db:
        db.execute("""
            INSERT INTO user_settings (setting_id, user_id, key, value, value_type, scope, updated_at)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(user_id, key, scope) DO UPDATE SET
                value=excluded.value, value_type=excluded.value_type, updated_at=excluded.updated_at
        """, (setting_id, user_id, key, value, value_type, scope, now))
        db.commit()
    return {"ok": True, "key": key, "scope": scope}


def get_settings(user_id: str, scope: str | None = None, prefix: str | None = None) -> dict:
    _ensure_schema()
    clauses, params = ["user_id=?"], [user_id]
    if scope:
        clauses.append("scope=?")
        params.append(scope)
    if prefix:
        clauses.append("key LIKE ?")
        params.append(f"{prefix}%")
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT key, value, value_type, scope FROM user_settings WHERE {' AND '.join(clauses)} ORDER BY key",
            params
        ).fetchall()
        out = {}
        for r in rows:
            k, v, vt = r["key"], r["value"], r["value_type"]
            if vt == "bool":
                v = v == "1"
            elif vt == "int":
                v = int(v)
            elif vt == "float":
                v = float(v)
            elif vt == "json":
                try:
                    v = json.loads(v)
                except Exception:
                    pass
            out[k] = v
        return out


def get_setting(user_id: str, key: str, default=None, scope: str = "account"):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute(
            "SELECT value, value_type FROM user_settings WHERE user_id=? AND key=? AND scope=?",
            (user_id, key, scope)
        ).fetchone()
        if not r:
            return default
        v, vt = r["value"], r["value_type"]
        if vt == "bool":
            return v == "1"
        elif vt == "int":
            return int(v)
        elif vt == "float":
            return float(v)
        elif vt == "json":
            try:
                return json.loads(v)
            except Exception:
                return v
        return v


# ── Convenience: User Dashboard ───────────────────────────────────────────

def get_user_dashboard(user_id: str) -> dict:
    """One call: everything the settings hub needs to render."""
    _ensure_schema()
    services = list_user_services(user_id)
    payment_methods = list_payment_methods(user_id)
    settings = get_settings(user_id)
    # Count connected by category
    cats = {}
    for s in services:
        c = s.get("category", "other")
        cats[c] = cats.get(c, 0) + 1
    return {
        "ok": True,
        "user_id": user_id,
        "services_connected": len(services),
        "services_by_category": cats,
        "services": services,
        "payment_methods": payment_methods,
        "settings": settings,
    }


# ── Seed on import ────────────────────────────────────────────────────────
seed_services()
