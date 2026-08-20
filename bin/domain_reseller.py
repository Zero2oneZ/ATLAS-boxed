"""
domain_reseller.py — Cloudflare Registrar adapter + Caddy verify helper.

Spawned by Wave-A agent 2 of the 30-agent ATLAS build (Task 19a/19b).
Spec: /data/Projects/ATLAS/docs/architecture/domain-reseller.md
Consumer: cases-substrate.md "Public hosting flow" (Caddy on_demand_tls).

Stdlib only (urllib, json, threading, subprocess, socket). No external
HTTP libs. Credentials read lazily at call time so module import never
fails if env is missing.

Public surface:
    class DomainResellerError(Exception)
    class DomainReseller(Protocol)
    class CloudflareRegistrar(DomainReseller)
    def get_reseller() -> DomainReseller
    def verify_domain_for_caddy(host: str) -> bool
    def claim_domain(tenant, domain, case_id) -> dict
    def release_domain(tenant, domain) -> bool
    def list_claimed_domains(tenant) -> list[dict]
    def issue_verification_token(domain) -> str
    def poll_verification(domain, timeout_s=3600) -> bool
"""
from __future__ import annotations

import datetime as _dt
import glob
import json
import os
import secrets as _secrets
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Protocol

# ---------------------------------------------------------------------------
# Paths & constants
# ---------------------------------------------------------------------------

ATLAS_ROOT = "/data/Projects/ATLAS"
SLUGS_DIR = os.path.join(ATLAS_ROOT, "slugs")
STUBS_LEDGER = os.path.join(ATLAS_ROOT, "forge", "stubs.jsonl")

CF_API_BASE = "https://api.cloudflare.com/client/v4"
HTTP_TIMEOUT_S = 30.0
AGENT_ID = "wave-A/2"
TASK_ID = "19a"

# Concurrency: one lock per tenant file is overkill; a single module lock
# guards every JSON I/O. These files are tiny.
_FILE_LOCK = threading.Lock()
_STUB_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class DomainResellerError(Exception):
    """Raised on non-2xx from registrar API or local I/O failures."""

    def __init__(self, status: int | str, body: Any):
        self.status = status
        self.body = body
        super().__init__(f"DomainResellerError(status={status}, body={body!r})")


# ---------------------------------------------------------------------------
# Stub ledger (per STUB_DISCIPLINE.md)
# ---------------------------------------------------------------------------


def _ledger_stub(
    file: str,
    symbol: str,
    reason: str,
    todo: str,
    severity: str = "medium",
) -> None:
    """Append one JSON line to forge/stubs.jsonl. Best-effort, never raises."""
    rec = {
        "ts": _dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "agent": AGENT_ID,
        "task_id": TASK_ID,
        "file": file,
        "symbol": symbol,
        "reason": reason,
        "todo": todo,
        "severity": severity,
    }
    try:
        with _STUB_LOCK:
            os.makedirs(os.path.dirname(STUBS_LEDGER), exist_ok=True)
            with open(STUBS_LEDGER, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
    except Exception:
        # Telemetry can never break callers.
        pass


# ---------------------------------------------------------------------------
# Atomic JSON I/O
# ---------------------------------------------------------------------------


def _ensure_slugs_dir() -> None:
    os.makedirs(SLUGS_DIR, exist_ok=True)


def _read_json(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, OSError) as e:
        raise DomainResellerError("io_read", f"{path}: {e}") from e


def _write_json_atomic(path: str, data: Any) -> None:
    _ensure_slugs_dir()
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except OSError as e:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        raise DomainResellerError("io_write", f"{path}: {e}") from e


def _tenant_domains_path(tenant: str) -> str:
    safe = tenant.replace("/", "_").replace("..", "_")
    return os.path.join(SLUGS_DIR, f"{safe}.domains.json")


def _tenant_pending_path(tenant: str) -> str:
    safe = tenant.replace("/", "_").replace("..", "_")
    return os.path.join(SLUGS_DIR, f"{safe}.pending_verifications.json")


def _load_tenant_domains(tenant: str) -> dict:
    return _read_json(
        _tenant_domains_path(tenant),
        {"tenant": tenant, "domains": {}},
    )


def _save_tenant_domains(tenant: str, doc: dict) -> None:
    _write_json_atomic(_tenant_domains_path(tenant), doc)


def _load_tenant_pending(tenant: str) -> dict:
    return _read_json(
        _tenant_pending_path(tenant),
        {"tenant": tenant, "pending": {}},
    )


def _save_tenant_pending(tenant: str, doc: dict) -> None:
    _write_json_atomic(_tenant_pending_path(tenant), doc)


def _utc_iso() -> str:
    return _dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_iso_plus_years(years: int) -> str:
    # 365 days * years; close enough — registrar source-of-truth is authoritative.
    return (
        _dt.datetime.utcnow() + _dt.timedelta(days=365 * max(int(years), 1))
    ).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Credentials (lazy)
# ---------------------------------------------------------------------------


def _read_env_credentials() -> tuple[str | None, str | None]:
    """Return (CF_API_TOKEN, CF_ACCOUNT_ID), preferring secrets_store, falling
    back to environment. Read at call time so swapping creds takes effect
    without process restart."""
    token: str | None = None
    account: str | None = None
    try:
        from secrets_store import secret_get as _sg  # type: ignore

        token = (_sg("CF_API_TOKEN") or "").strip() or None
        account = (_sg("CF_ACCOUNT_ID") or "").strip() or None
    except Exception:
        token = None
        account = None
    if not token:
        token = (os.environ.get("CF_API_TOKEN") or "").strip() or None
    if not account:
        account = (os.environ.get("CF_ACCOUNT_ID") or "").strip() or None
    return token, account


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def _cf_request(
    method: str,
    path: str,
    token: str,
    body: dict | None = None,
) -> dict:
    url = CF_API_BASE.rstrip("/") + "/" + path.lstrip("/")
    data: bytes | None = None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "atlas-domain-reseller/1",
    }
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url=url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            raw = resp.read()
            status = resp.status
            try:
                parsed = json.loads(raw.decode("utf-8")) if raw else {}
            except json.JSONDecodeError:
                parsed = {"raw": raw.decode("utf-8", errors="replace")}
            if not (200 <= status < 300):
                raise DomainResellerError(status, parsed)
            return parsed
    except urllib.error.HTTPError as e:
        try:
            body_txt = e.read().decode("utf-8", errors="replace")
        except Exception:
            body_txt = ""
        try:
            parsed = json.loads(body_txt) if body_txt else {"error": str(e)}
        except json.JSONDecodeError:
            parsed = {"raw": body_txt}
        raise DomainResellerError(e.code, parsed) from e
    except urllib.error.URLError as e:
        raise DomainResellerError("network", str(e)) from e
    except TimeoutError as e:
        raise DomainResellerError("timeout", str(e)) from e


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


class DomainReseller(Protocol):
    def check_available(self, domain: str) -> dict: ...
    def register(self, domain: str, contact: dict, years: int = 1) -> dict: ...
    def renew(self, domain: str, years: int = 1) -> dict: ...
    def set_nameservers(self, domain: str, ns_list: list[str]) -> bool: ...
    def transfer_lock(self, domain: str, locked: bool) -> bool: ...
    def list_owned(self, tenant: str) -> list[dict]: ...


# ---------------------------------------------------------------------------
# Cloudflare Registrar implementation
# ---------------------------------------------------------------------------


class CloudflareRegistrar:
    """Cloudflare Registrar adapter.

    All calls require both CF_API_TOKEN and CF_ACCOUNT_ID. If either is
    missing at call time, the call is stubbed (returns deterministic fake
    response and logs a high-severity stub row) — per task contract.
    """

    backend = "cloudflare"

    def _creds_or_stub(self, symbol: str) -> tuple[str | None, str | None, bool]:
        token, account = _read_env_credentials()
        if not token or not account:
            _ledger_stub(
                file="domain_reseller.py",
                symbol=f"CloudflareRegistrar.{symbol}",
                reason="CF_API_TOKEN or CF_ACCOUNT_ID not configured — returning fake response",
                todo="set CF_API_TOKEN + CF_ACCOUNT_ID in secrets_store or env",
                severity="high",
            )
            return token, account, True
        return token, account, False

    # -- availability --------------------------------------------------------

    def check_available(self, domain: str) -> dict:
        # STUB: high-severity fake when CF creds are missing
        token, account, stubbed = self._creds_or_stub("check_available")
        if stubbed:
            return {
                "domain": domain,
                "available": True,
                "stub": True,
                "backend": self.backend,
                "reason": "no_credentials",
            }
        path = f"/accounts/{account}/registrar/domains/{urllib.parse.quote(domain)}"
        try:
            result = _cf_request("GET", path, token=token)  # type: ignore[arg-type]
            payload = result.get("result") or {}
            available = bool(payload.get("available", False)) if payload else False
            return {
                "domain": domain,
                "available": available,
                "raw": payload,
                "backend": self.backend,
            }
        except DomainResellerError as e:
            # 404 from CF on this endpoint indicates "not in your account" —
            # treat as available=True only when CF explicitly says so. Otherwise
            # surface the error.
            if e.status == 404:
                return {
                    "domain": domain,
                    "available": True,
                    "raw": e.body,
                    "backend": self.backend,
                }
            raise

    # -- register ------------------------------------------------------------

    def register(self, domain: str, contact: dict, years: int = 1) -> dict:
        # STUB: high-severity fake when CF creds are missing
        token, account, stubbed = self._creds_or_stub("register")
        if stubbed:
            return {
                "domain": domain,
                "registered": True,
                "stub": True,
                "backend": self.backend,
                "years": years,
                "contact": {"masked": True},
                "expires_at": _utc_iso_plus_years(years),
            }
        body = {
            "name": domain,
            "period": int(years),
            "privacy": True,  # WHOIS privacy on by default
            "auto_renew": False,  # Operator confirms renewal explicitly
            "registrant_contact": contact,
        }
        path = f"/accounts/{account}/registrar/domains"
        result = _cf_request("POST", path, token=token, body=body)  # type: ignore[arg-type]
        payload = result.get("result") or {}
        return {
            "domain": domain,
            "registered": True,
            "backend": self.backend,
            "years": years,
            "raw": payload,
            "expires_at": payload.get("expires_at") or _utc_iso_plus_years(years),
        }

    # -- renew ---------------------------------------------------------------

    def renew(self, domain: str, years: int = 1) -> dict:
        # STUB: high-severity fake when CF creds are missing
        token, account, stubbed = self._creds_or_stub("renew")
        if stubbed:
            return {
                "domain": domain,
                "renewed": True,
                "stub": True,
                "backend": self.backend,
                "years": years,
                "expires_at": _utc_iso_plus_years(years),
            }
        path = f"/accounts/{account}/registrar/domains/{urllib.parse.quote(domain)}"
        body = {"period": int(years)}
        result = _cf_request("PUT", path, token=token, body=body)  # type: ignore[arg-type]
        payload = result.get("result") or {}
        return {
            "domain": domain,
            "renewed": True,
            "backend": self.backend,
            "years": years,
            "raw": payload,
            "expires_at": payload.get("expires_at") or _utc_iso_plus_years(years),
        }

    # -- set_nameservers -----------------------------------------------------

    def set_nameservers(self, domain: str, ns_list: list[str]) -> bool:
        # STUB: high-severity fake when CF creds are missing
        token, account, stubbed = self._creds_or_stub("set_nameservers")
        if stubbed:
            return True
        path = f"/accounts/{account}/registrar/domains/{urllib.parse.quote(domain)}"
        body = {"name_servers": list(ns_list)}
        result = _cf_request("PATCH", path, token=token, body=body)  # type: ignore[arg-type]
        return bool(result.get("success", True))

    # -- transfer_lock -------------------------------------------------------

    def transfer_lock(self, domain: str, locked: bool) -> bool:
        # STUB: high-severity fake when CF creds are missing
        token, account, stubbed = self._creds_or_stub("transfer_lock")
        if stubbed:
            return bool(locked)
        path = f"/accounts/{account}/registrar/domains/{urllib.parse.quote(domain)}"
        body = {"locked": bool(locked)}
        result = _cf_request("PATCH", path, token=token, body=body)  # type: ignore[arg-type]
        return bool(result.get("success", True))

    # -- list_owned ----------------------------------------------------------

    def list_owned(self, tenant: str) -> list[dict]:
        """CF Registrar API returns all domains under the account. We filter
        by domains that this tenant has actually claimed in slugs/<tenant>.domains.json
        so the result is tenant-scoped (CF account is multi-tenant for us)."""
        claimed = list_claimed_domains(tenant)
        claimed_set = {d.get("domain") for d in claimed if d.get("domain")}

        # STUB: high-severity fake when CF creds are missing
        token, account, stubbed = self._creds_or_stub("list_owned")
        if stubbed:
            # Return the locally claimed set as-is; status field marks fake.
            return [
                {**d, "status": "stub_no_cf_creds", "backend": self.backend}
                for d in claimed
            ]
        path = f"/accounts/{account}/registrar/domains"
        try:
            result = _cf_request("GET", path, token=token)  # type: ignore[arg-type]
        except DomainResellerError:
            # Cloudflare-side failure should not zero out the local view.
            return [{**d, "backend": self.backend, "cf_unreachable": True} for d in claimed]

        cf_payload = result.get("result") or []
        cf_by_name = {row.get("name"): row for row in cf_payload if isinstance(row, dict)}

        merged: list[dict] = []
        for rec in claimed:
            dom = rec.get("domain")
            cf_row = cf_by_name.get(dom, {})
            merged.append(
                {
                    **rec,
                    "backend": self.backend,
                    "cf_status": cf_row.get("status"),
                    "cf_expires_at": cf_row.get("expires_at"),
                }
            )
        # Domains in CF account but not yet claimed locally — surface as orphan rows
        for name, row in cf_by_name.items():
            if name and name not in claimed_set:
                merged.append(
                    {
                        "domain": name,
                        "backend": self.backend,
                        "orphan": True,
                        "cf_status": row.get("status"),
                        "cf_expires_at": row.get("expires_at"),
                    }
                )
        return merged


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


_RESELLER_SINGLETON: DomainReseller | None = None


def get_reseller() -> DomainReseller:
    """Returns the configured reseller (CloudflareRegistrar by default).

    Future: switch on ATLAS_DOMAIN_RESELLER env (cloudflare|namecheap).
    """
    global _RESELLER_SINGLETON
    if _RESELLER_SINGLETON is None:
        backend = (os.environ.get("ATLAS_DOMAIN_RESELLER") or "cloudflare").strip().lower()
        if backend in ("", "cloudflare", "cf"):
            _RESELLER_SINGLETON = CloudflareRegistrar()
        else:
            # Only Cloudflare is implemented in Phase 1. Fall back rather than crash.
            _ledger_stub(
                file="domain_reseller.py",
                symbol="get_reseller",
                reason=f"unknown backend '{backend}' — falling back to CloudflareRegistrar",
                todo="implement NamecheapResellerAPI per domain-reseller.md table",
                severity="medium",
            )
            _RESELLER_SINGLETON = CloudflareRegistrar()
    return _RESELLER_SINGLETON


# ---------------------------------------------------------------------------
# Local claim store (slugs/<tenant>.domains.json)
# ---------------------------------------------------------------------------


def claim_domain(tenant: str, domain: str, case_id: str) -> dict:
    """Write a domain-claim record to slugs/<tenant>.domains.json.

    Idempotent: re-claiming the same (tenant, domain) updates case_id and
    refreshes registered_at. Returns the resulting mapping record.
    """
    domain = domain.strip().lower()
    if not tenant or not domain:
        raise DomainResellerError("invalid_args", {"tenant": tenant, "domain": domain})
    with _FILE_LOCK:
        doc = _load_tenant_domains(tenant)
        doc.setdefault("tenant", tenant)
        doc.setdefault("domains", {})
        existing = doc["domains"].get(domain) or {}
        rec = {
            "case_id": case_id,
            "registered_via": existing.get("registered_via", "cloudflare"),
            "registered_at": existing.get("registered_at") or _utc_iso(),
            "expires_at": existing.get("expires_at") or _utc_iso_plus_years(1),
            "auto_renew": existing.get("auto_renew", True),
            "ns_set": existing.get("ns_set") or [],
            "txt_verified": existing.get("txt_verified"),
        }
        doc["domains"][domain] = rec
        _save_tenant_domains(tenant, doc)
        return {"domain": domain, **rec}


def release_domain(tenant: str, domain: str) -> bool:
    """Mark domain for non-renewal. Does NOT delete from Cloudflare in-cycle
    (per domain-reseller.md failure-modes table)."""
    domain = domain.strip().lower()
    with _FILE_LOCK:
        doc = _load_tenant_domains(tenant)
        domains = doc.get("domains") or {}
        if domain not in domains:
            return False
        domains[domain]["auto_renew"] = False
        domains[domain]["released_at"] = _utc_iso()
        doc["domains"] = domains
        _save_tenant_domains(tenant, doc)
        return True


def list_claimed_domains(tenant: str) -> list[dict]:
    """All domains owned by this tenant (local view)."""
    with _FILE_LOCK:
        doc = _load_tenant_domains(tenant)
    out: list[dict] = []
    for dom, rec in (doc.get("domains") or {}).items():
        out.append({"domain": dom, "tenant": tenant, **rec})
    return out


# ---------------------------------------------------------------------------
# Caddy on_demand_tls verify endpoint
# ---------------------------------------------------------------------------


def verify_domain_for_caddy(host: str) -> bool:
    """Returns True if host is claimed by ANY tenant.

    Used by Caddy's on_demand_tls `ask` directive. server.py exposes
    /api/domain/verify which calls this; Caddy issues cert iff True.
    """
    if not host:
        return False
    target = host.strip().lower()
    if not target:
        return False
    # Strip a possible port
    if ":" in target:
        target = target.split(":", 1)[0]
    try:
        files = glob.glob(os.path.join(SLUGS_DIR, "*.domains.json"))
    except OSError:
        return False
    for path in files:
        try:
            doc = _read_json(path, {"domains": {}})
        except DomainResellerError:
            continue
        domains = doc.get("domains") or {}
        if target in domains:
            return True
    return False


# ---------------------------------------------------------------------------
# Existing-domain verification (Phase 1) — TXT record poll
# ---------------------------------------------------------------------------


def _domain_to_tenant_guess(domain: str) -> str:
    """When tenant is not specified, store pending verifications under the
    "main" tenant. Caller can adopt the verified record into the proper
    tenant on confirm."""
    # If a tenant happens to match the domain prefix exactly, prefer that.
    # Otherwise default to "main".
    try:
        candidate = domain.split(".")[0]
        if os.path.exists(_tenant_domains_path(candidate)):
            return candidate
    except Exception:
        pass
    return "main"


def issue_verification_token(domain: str) -> str:
    """Generate a random token and store it in
    slugs/<tenant>.pending_verifications.json. Returns the bare token; callers
    instruct the operator to add a TXT record `nixzlab-verify=<token>` to
    the domain root."""
    domain = domain.strip().lower()
    if not domain:
        raise DomainResellerError("invalid_args", {"domain": domain})
    token = _secrets.token_urlsafe(24)
    tenant = _domain_to_tenant_guess(domain)
    with _FILE_LOCK:
        doc = _load_tenant_pending(tenant)
        doc.setdefault("tenant", tenant)
        doc.setdefault("pending", {})
        doc["pending"][domain] = {
            "token": token,
            "issued_at": _utc_iso(),
            "verified_at": None,
        }
        _save_tenant_pending(tenant, doc)
    return token


def _expected_txt_value(token: str) -> str:
    return f"nixzlab-verify={token}"


def _lookup_token_for_domain(domain: str) -> tuple[str | None, str | None]:
    """Return (tenant, token) for a pending domain, or (None, None) if unknown."""
    try:
        files = glob.glob(os.path.join(SLUGS_DIR, "*.pending_verifications.json"))
    except OSError:
        return None, None
    for path in files:
        try:
            doc = _read_json(path, {"pending": {}})
        except DomainResellerError:
            continue
        pending = doc.get("pending") or {}
        rec = pending.get(domain)
        if rec and rec.get("token"):
            return doc.get("tenant"), rec["token"]
    return None, None


def _read_txt_records(domain: str) -> list[str]:
    """Best-effort TXT record reader. Prefer `dig`; if unavailable, fall back
    to socket.getaddrinfo (which cannot read TXT) and log a stub."""
    dig_path = shutil.which("dig")
    if dig_path:
        try:
            out = subprocess.run(
                [dig_path, "+short", "TXT", domain],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if out.returncode != 0:
                return []
            lines = [ln.strip().strip('"') for ln in out.stdout.splitlines() if ln.strip()]
            # dig wraps long records in quotes and may concatenate chunks
            cleaned: list[str] = []
            for ln in lines:
                # Strip dig's surrounding quoting and collapse interior `" "` joins
                cleaned.append(ln.replace('" "', "").strip().strip('"'))
            return cleaned
        except (OSError, subprocess.SubprocessError):
            return []
    # STUB: dig not installed — getaddrinfo cannot read TXT
    _ledger_stub(
        file="domain_reseller.py",
        symbol="_read_txt_records",
        reason="dig binary not available; cannot read TXT via stdlib socket",
        todo="install bind-tools (dig) on host, or add async DNS-over-HTTPS resolver",
        severity="medium",
    )
    # Confirm name resolves at all (so we can distinguish "no domain" from "no TXT"):
    try:
        socket.getaddrinfo(domain, None)
    except socket.gaierror:
        pass
    return []


def poll_verification(domain: str, timeout_s: int = 3600) -> bool:
    """Poll DNS every 60s for the expected TXT record. Return True on
    found, False on timeout. Updates the pending record on success."""
    domain = domain.strip().lower()
    if not domain:
        return False
    tenant, token = _lookup_token_for_domain(domain)
    if not token:
        return False
    expected = _expected_txt_value(token)
    deadline = time.monotonic() + max(int(timeout_s), 0)
    interval = 60.0
    while True:
        records = _read_txt_records(domain)
        for r in records:
            if expected in r:
                # Mark verified on the pending doc
                if tenant:
                    with _FILE_LOCK:
                        doc = _load_tenant_pending(tenant)
                        rec = (doc.get("pending") or {}).get(domain)
                        if rec:
                            rec["verified_at"] = _utc_iso()
                            doc["pending"][domain] = rec
                            _save_tenant_pending(tenant, doc)
                return True
        if time.monotonic() >= deadline:
            return False
        # Sleep until next poll or deadline, whichever is sooner.
        remaining = deadline - time.monotonic()
        time.sleep(min(interval, max(remaining, 0.0)))


# ---------------------------------------------------------------------------
# CLI smoke
# ---------------------------------------------------------------------------


if __name__ == "__main__":  # pragma: no cover
    import argparse

    p = argparse.ArgumentParser(description="domain_reseller smoke harness")
    p.add_argument("cmd", choices=["check", "claim", "release", "list", "verify", "token", "poll"])
    p.add_argument("--tenant", default="main")
    p.add_argument("--domain", default="")
    p.add_argument("--case-id", default="")
    p.add_argument("--timeout", type=int, default=120)
    args = p.parse_args()

    reseller = get_reseller()
    if args.cmd == "check":
        print(json.dumps(reseller.check_available(args.domain), indent=2))
    elif args.cmd == "claim":
        print(json.dumps(claim_domain(args.tenant, args.domain, args.case_id), indent=2))
    elif args.cmd == "release":
        print(json.dumps({"released": release_domain(args.tenant, args.domain)}, indent=2))
    elif args.cmd == "list":
        print(json.dumps(list_claimed_domains(args.tenant), indent=2))
    elif args.cmd == "verify":
        print(json.dumps({"claimed": verify_domain_for_caddy(args.domain)}, indent=2))
    elif args.cmd == "token":
        print(json.dumps({"token": issue_verification_token(args.domain)}, indent=2))
    elif args.cmd == "poll":
        print(json.dumps({"verified": poll_verification(args.domain, args.timeout)}, indent=2))
