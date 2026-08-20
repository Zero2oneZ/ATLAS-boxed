"""context_compiler.py — XML-spec-driven context gatherer.

Accepts an XML-like spec describing files, chats, DCC claims, and other
sources to pull into a single context bundle. Used by the network
orchestrator loop and agents to target context across ATLAS codebases.

Spec format:
  <context>
    <file path="BACKEND/logic/lyv/server.py" limit="80" />
    <chat log="ledgers/chats/2026-07-27/*.jsonl" grep="archviz" />
    <dcc claims="archviz_hub" limit="20" />
    <pass name="domain_graph_v0" />
  </context>

Output is a JSON bundle with sha256 fingerprints per source.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_file(path: str, limit: int = 0) -> dict:
    p = ATLAS / path
    if not p.exists():
        return {"kind": "file", "path": path, "error": "not found"}
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
        original_len = len(text)
        if limit and limit > 0:
            lines = text.splitlines()
            if len(lines) > limit:
                lines = lines[:limit] + ["\n... truncated ..."]
                text = "\n".join(lines)
        return {
            "kind": "file",
            "path": path,
            "bytes": original_len,
            "sha256": _sha256_text(text),
            "content": text,
        }
    except Exception as e:
        return {"kind": "file", "path": path, "error": str(e)}


def _read_pass(name: str) -> dict:
    import glob
    pattern = ATLAS / "passes" / f"{name}_v*.json"
    files = sorted(glob.glob(str(pattern)), key=lambda f: int(re.search(r"_v(\d+)", f).group(1)))
    if not files:
        return {"kind": "pass", "name": name, "error": "no matching pass file"}
    latest = files[-1]
    p = Path(latest)
    text = p.read_text(encoding="utf-8")
    return {"kind": "pass", "name": name, "path": str(p.relative_to(ATLAS)), "sha256": _sha256_text(text), "content": json.loads(text)}


def _read_chat(log_glob: str, grep: str | None, limit: int) -> list[dict]:
    out = []
    for p in sorted(ATLAS.glob(log_glob)):
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    text = json.dumps(rec, ensure_ascii=False)
                    if grep and grep.lower() not in text.lower():
                        continue
                    out.append({"file": str(p.relative_to(ATLAS)), "record": rec})
                    if limit and len(out) >= limit:
                        return out
        except Exception as e:
            out.append({"file": str(p.relative_to(ATLAS)), "error": str(e)})
    return out


def _read_dcc(claims_kind: str | None, limit: int) -> list[dict]:
    try:
        cmd = [str(ATLAS / "bin" / "dcc"), "claims", "--json"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            return [{"error": r.stderr or "dcc claims failed"}]
        data = json.loads(r.stdout)
        if not isinstance(data, list):
            return [{"error": "unexpected dcc claims shape"}]
        if claims_kind:
            data = [c for c in data if c.get("scope") == claims_kind or claims_kind in c.get("scope", "")]
        return data[:limit]
    except Exception as e:
        return [{"error": str(e)}]


def _read_sqlite(path: str, table: str, where: str | None, limit: int) -> list[dict]:
    p = ATLAS / path
    if not p.exists():
        return [{"error": f"sqlite not found: {path}"}]
    try:
        conn = sqlite3.connect(str(p), timeout=10)
        conn.row_factory = sqlite3.Row
        q = f"SELECT * FROM {table}"
        vals = []
        if where:
            q += f" WHERE {where}"
        q += f" LIMIT {limit}"
        rows = conn.execute(q, vals).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        return [{"error": str(e)}]


def compile_context(spec_text: str) -> dict:
    """Parse XML spec and return a context bundle."""
    try:
        root = ET.fromstring(spec_text)
    except ET.ParseError as e:
        return {"ok": False, "error": f"xml parse: {e}"}

    sources = []
    for el in root:
        tag = el.tag.lower()
        if tag == "file":
            path = el.get("path", "")
            limit = int(el.get("limit", "0") or "0")
            sources.append(_read_file(path, limit))
        elif tag == "pass":
            name = el.get("name", "")
            sources.append(_read_pass(name))
        elif tag == "chat":
            log_glob = el.get("log", "")
            grep = el.get("grep") or None
            limit = int(el.get("limit", "50") or "50")
            sources.append({"kind": "chat", "log": log_glob, "matches": _read_chat(log_glob, grep, limit)})
        elif tag == "dcc":
            kind = el.get("claims") or None
            limit = int(el.get("limit", "20") or "20")
            sources.append({"kind": "dcc", "claims": _read_dcc(kind, limit)})
        elif tag == "sqlite":
            path = el.get("path", "")
            table = el.get("table", "")
            where = el.get("where") or None
            limit = int(el.get("limit", "20") or "20")
            sources.append({"kind": "sqlite", "path": path, "table": table, "rows": _read_sqlite(path, table, where, limit)})
        else:
            sources.append({"kind": "unknown", "tag": tag})

    bundle_text = json.dumps(sources, sort_keys=True, default=str)
    return {
        "ok": True,
        "source_count": len(sources),
        "bundle_sha256": _sha256_text(bundle_text),
        "sources": sources,
    }
