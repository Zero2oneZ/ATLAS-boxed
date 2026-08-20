"""
Automation Graph API Server — :7831
Production API for agentic pipelines, document intake, HITL tasks, and execution.

New v2 endpoints:
  Templates
    GET  /api/templates                list
    POST /api/templates                create
    GET  /api/templates/{id}           get
    DELETE /api/templates/{id}         delete

  Documents (intake)
    GET  /api/documents                list
    POST /api/documents                create (metadata)
    POST /api/documents/upload         multipart upload
    GET  /api/documents/{id}           get
    PATCH /api/documents/{id}          update status/class/etc

  Tasks (HITL + agent)
    GET  /api/tasks                    list
    POST /api/tasks                    create
    GET  /api/tasks/{id}               get
    PATCH /api/tasks/{id}            resolve / claim

  Executions (step-level pipeline runs)
    GET  /api/executions               list
    POST /api/executions               start
    GET  /api/executions/{id}          get + steps
    PATCH /api/executions/{id}         pause/resume/cancel

  Execution Steps
    POST /api/executions/{id}/steps    add step
    PATCH /api/steps/{id}              update step

  Lookups
    POST /api/lookups                  record lookup results
    GET  /api/lookups                  list

  Decisions
    POST /api/decisions                record decision options
    PATCH /api/decisions/{id}          choose
"""
import io
import json
import os
import sys
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

ATLAS = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "automation_graph"))
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "document_hub"))
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "northstar"))
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "risk_manager"))
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "gpu_pool"))
# sys.path order leaves document_hub/store.py shadowing automation_graph/store.py
# for a bare `import store` (document_hub's own email_intake.py needs ITS store
# via that path, so reordering is not an option). Load the automation_graph
# store by explicit file location instead. (2026-08-15 — fleet-boot crash)
import importlib.util as _ilu
_st_spec = _ilu.spec_from_file_location(
    "automation_graph_store",
    ATLAS / "BACKEND" / "logic" / "automation_graph" / "store.py",
)
store = _ilu.module_from_spec(_st_spec)
_st_spec.loader.exec_module(store)
# Recorder + analyzer — same importlib pattern (2026-08-19).
for _name, _file in (("automation_graph_recorder", "recorder.py"),
                     ("automation_graph_analyze", "analyze.py")):
    _spec = _ilu.spec_from_file_location(
        _name, ATLAS / "BACKEND" / "logic" / "automation_graph" / _file)
    globals()[_name.split("_")[-1]] = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(globals()[_name.split("_")[-1]])
import extract
try:
    import scorer as northstar_scorer
except Exception:
    northstar_scorer = None
try:
    import manager as risk_manager
except Exception:
    risk_manager = None
try:
    import pool_store as gpu_pool
except Exception:
    gpu_pool = None

PORT = int(os.environ.get("AUTOMATION_PORT", 7831))
MEDIA_IMPORT = ATLAS / "MEDIA" / "import"
MEDIA_IMPORT.mkdir(parents=True, exist_ok=True)


def _json(obj):
    return json.dumps(obj).encode()


def _allowed_origin(handler):
    """SECURITY (2026-08-19): loopback origins only — a 3rd-party page in the
    user's browser must not read recordings or drive workflows. No Origin
    header (curl/server fetches) gets no CORS header, which is correct."""
    from urllib.parse import urlparse
    origin = handler.headers.get("Origin")
    if not origin:
        return None
    try:
        host = urlparse(origin).hostname
    except Exception:
        return None
    return origin if host in ("127.0.0.1", "localhost", "::1") else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body=None, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        o = _allowed_origin(self)
        if o:
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        if body is not None:
            self.wfile.write(body if isinstance(body, bytes) else _json(body))

    def do_OPTIONS(self):
        if not _allowed_origin(self):
            self.send_response(403)
            self.end_headers()
            return
        self._send(204)

    def _body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length:
            try:
                return json.loads(self.rfile.read(length))
            except Exception:
                return {}
        return {}

    # ── Routing ──────────────────────────────────────────────────────────

    def do_GET(self):
        p = self.path

        if p == "/health":
            self._send(200, {"ok": True, "version": "v2"})
            return

        # ── Recorder (2026-08-19) ──
        if p == "/api/recordings":
            from urllib.parse import urlparse, parse_qs
            qs = parse_qs(urlparse(self.path).query)
            self._send(200, {"recordings": recorder.list_sessions(
                owner_id=qs.get("owner_id", [None])[0],
                status=qs.get("status", [None])[0])})
            return
        if p.startswith("/api/recordings/"):
            sid = p.split("/")[3]
            if p.endswith("/events"):
                self._send(200, {"events": recorder.list_events(sid)})
                return
            if p.endswith("/notes"):
                self._send(200, {"notes": recorder.list_notes(sid)})
                return
            if p.endswith("/bundle"):
                self._send(200, recorder.session_bundle(sid))
                return
            if p.endswith("/idle"):
                secs = recorder.idle_seconds(sid)
                s = recorder.get_session(sid)
                self._send(200, {
                    "ok": bool(s), "idle_seconds": secs,
                    "should_toast": bool(s and s.get("status") == "recording"
                                       and secs is not None
                                       and secs >= recorder.IDLE_TOAST_SECONDS),
                    "threshold": recorder.IDLE_TOAST_SECONDS})
                return
            s = recorder.get_session(sid)
            self._send(200 if s else 404, s or {"ok": False, "error": "not found"})
            return

        # Workflows
        if p == "/api/workflows":
            self._send(200, store.list_workflows())
            return
        if p.startswith("/api/workflows/") and "/" not in p[16:]:
            wid = p.split("/")[3]
            g = store.get_graph(wid)
            if g["workflow"]:
                self._send(200, g)
            else:
                self._send(404, {"error": "not found"})
            return
        if p.startswith("/api/workflows/") and p.endswith("/nodes"):
            wid = p.split("/")[3]
            self._send(200, store.list_nodes(wid))
            return
        if p.startswith("/api/workflows/") and p.endswith("/edges"):
            wid = p.split("/")[3]
            self._send(200, store.list_edges(wid))
            return
        if p.startswith("/api/workflows/") and p.endswith("/runs"):
            wid = p.split("/")[3]
            self._send(200, store.list_runs(wid))
            return

        # Templates
        if p == "/api/templates":
            cat = self._qs("category")
            self._send(200, store.list_templates(category=cat))
            return
        if p.startswith("/api/templates/") and "/" not in p[15:]:
            tid = p.split("/")[3]
            t = store.get_template(tid)
            self._send(200 if t else 404, t or {"error": "not found"})
            return

        # Documents
        if p == "/api/documents":
            wf = self._qs("workflow_id")
            st = self._qs("status")
            self._send(200, store.list_documents(workflow_id=wf, status=st))
            return
        if p.startswith("/api/documents/") and "/" not in p[15:]:
            did = p.split("/")[3]
            d = store.get_document(did)
            self._send(200 if d else 404, d or {"error": "not found"})
            return

        # Tasks
        if p == "/api/tasks":
            wf = self._qs("workflow_id")
            st = self._qs("status")
            self._send(200, store.list_tasks(workflow_id=wf, status=st))
            return
        if p.startswith("/api/tasks/") and "/" not in p[11:]:
            tid = p.split("/")[3]
            t = store.get_task(tid)
            self._send(200 if t else 404, t or {"error": "not found"})
            return

        # Executions
        if p == "/api/executions":
            wf = self._qs("workflow_id")
            st = self._qs("status")
            self._send(200, store.list_executions(workflow_id=wf, status=st))
            return
        if p.startswith("/api/executions/"):
            parts = p.split("/")
            if len(parts) == 4:
                eid = parts[3]
                ex = store.get_execution(eid)
                if ex:
                    ex["steps"] = store.list_steps(eid)
                    self._send(200, ex)
                else:
                    self._send(404, {"error": "not found"})
                return
            if len(parts) == 5 and parts[4] == "steps":
                eid = parts[3]
                self._send(200, store.list_steps(eid))
                return

        # Runs (legacy)
        if p.startswith("/api/runs/"):
            rid = p.split("/")[3]
            for r in store.list_runs(limit=1000):
                if r["run_id"] == rid:
                    self._send(200, r)
                    return
            self._send(404, {"error": "not found"})
            return

        # Lookups
        if p == "/api/lookups":
            eid = self._qs("execution_id")
            nid = self._qs("node_id")
            self._send(200, store.list_lookups(execution_id=eid, node_id=nid))
            return

        # Decisions
        if p == "/api/decisions":
            eid = self._qs("execution_id")
            nid = self._qs("node_id")
            self._send(200, store.list_decisions(execution_id=eid, node_id=nid))
            return

        # ── Northstar ───────────────────────────────────────────────────────
        if p == "/api/northstar/summary":
            if northstar_scorer:
                self._send(200, northstar_scorer.summary())
            else:
                self._send(503, {"error": "northstar module not loaded"})
            return
        if p == "/api/northstar/tasks":
            if northstar_scorer:
                day = self._qs("day")
                self._send(200, northstar_scorer.list_tasks(day=day))
            else:
                self._send(503, {"error": "northstar module not loaded"})
            return

        # ── Risk Manager ────────────────────────────────────────────────────
        if p == "/api/risk/circuits":
            if risk_manager:
                sc = self._qs("scope")
                self._send(200, risk_manager.list_circuits(scope=sc))
            else:
                self._send(503, {"error": "risk_manager module not loaded"})
            return
        if p == "/api/risk/status":
            if risk_manager:
                sc = self._qs("scope") or "global"
                ta = self._qs("target") or "_"
                self._send(200, risk_manager.circuit_status(scope=sc, target=ta))
            else:
                self._send(503, {"error": "risk_manager module not loaded"})
            return

        # ── GPU Pool ────────────────────────────────────────────────────────
        if p == "/api/gpu/nodes":
            if gpu_pool:
                st = self._qs("status")
                self._send(200, gpu_pool.list_nodes_with_vram(status=st))
            else:
                self._send(503, {"error": "gpu_pool module not loaded"})
            return
        if p == "/api/gpu/jobs":
            if gpu_pool:
                st = self._qs("status")
                lim = int(self._qs("limit") or 50)
                off = int(self._qs("offset") or 0)
                self._send(200, gpu_pool.list_jobs(status=st, limit=lim, offset=off))
            else:
                self._send(503, {"error": "gpu_pool module not loaded"})
            return

        self._send(404, {"error": "unknown route"})

    def do_POST(self):
        p = self.path
        body = self._body()

        # ── Recorder (2026-08-19) ──
        if p == "/api/recordings":
            prompt = (body.get("prompt") or "").strip()
            if not prompt:
                self._send(400, {"ok": False, "error": "prompt required — what are you automating?"})
                return
            self._send(201, recorder.start_session(
                prompt, owner_id=body.get("owner_id"), origin=body.get("origin", "client")))
            return
        if p.startswith("/api/recordings/"):
            sid = p.split("/")[3]
            if p.endswith("/events"):
                r = recorder.append_event(
                    sid, body.get("kind", ""), url=body.get("url"), tab_id=body.get("tab_id"),
                    selector=body.get("selector"), label=body.get("label"),
                    value_kind=body.get("value_kind"), value=body.get("value"),
                    meta=body.get("meta"))
                self._send(201 if r.get("ok") else 400, r)
                return
            if p.endswith("/notes"):
                txt = (body.get("body") or "").strip()
                if not txt:
                    self._send(400, {"ok": False, "error": "note body required"})
                    return
                self._send(201, recorder.add_note(sid, txt, source=body.get("source", "manual")))
                return
            if p.endswith("/stop"):
                self._send(200, recorder.stop_session(sid))
                return
            if p.endswith("/analyze"):
                # SECURITY (2026-08-19): the caller may NOT pick the model.
                # A client-supplied cloud model would exfiltrate the raw
                # recording bundle off-box. Model comes from env or default
                # only, and :cloud tags are refused outright.
                self._send(200, analyze.analyze_session(sid))
                return
            if p.endswith("/promote"):
                self._send(200, analyze.promote(sid, store))
                return

        # Workflows
        if p == "/api/workflows":
            wid = store.create_workflow(
                name=body.get("name", "Untitled"),
                description=body.get("description", ""),
                owner_id=body.get("owner_id"),
            )
            self._send(201, {"workflow_id": wid})
            return
        if p.startswith("/api/workflows/") and p.endswith("/nodes"):
            wid = p.split("/")[3]
            nid = store.add_node(
                workflow_id=wid,
                kind=body.get("kind", "action"),
                label=body.get("label", ""),
                config=body.get("config", {}),
                x=body.get("x", 0),
                y=body.get("y", 0),
            )
            self._send(201, {"node_id": nid})
            return
        if p.startswith("/api/workflows/") and p.endswith("/edges"):
            wid = p.split("/")[3]
            eid = store.add_edge(
                workflow_id=wid,
                source_id=body["source_id"],
                target_id=body["target_id"],
                label=body.get("label"),
            )
            self._send(201, {"edge_id": eid})
            return
        if p.startswith("/api/workflows/") and p.endswith("/runs"):
            wid = p.split("/")[3]
            rid = store.start_run(
                workflow_id=wid,
                triggered_by=body.get("triggered_by", "manual"),
                payload=body.get("payload"),
            )
            self._send(201, {"run_id": rid})
            return

        # Templates
        if p == "/api/templates":
            tid = store.create_template(
                name=body.get("name", "Template"),
                description=body.get("description", ""),
                category=body.get("category", "general"),
                graph_json=body.get("graph_json"),
                owner_id=body.get("owner_id"),
            )
            self._send(201, {"template_id": tid})
            return

        # Documents
        if p == "/api/documents":
            did = store.add_document(
                original_name=body.get("original_name", "untitled"),
                mime_type=body.get("mime_type"),
                file_size=body.get("file_size", 0),
                file_path=body.get("file_path"),
                workflow_id=body.get("workflow_id"),
                source=body.get("source", "upload"),
            )
            self._send(201, {"doc_id": did})
            return
        if p == "/api/documents/upload":
            self._handle_upload()
            return

        # Tasks
        if p == "/api/tasks":
            tid = store.create_task(
                workflow_id=body.get("workflow_id"),
                run_id=body.get("run_id"),
                node_id=body.get("node_id"),
                task_kind=body.get("task_kind", "hitl"),
                title=body.get("title", ""),
                description=body.get("description", ""),
                context=body.get("context"),
                assigned_to=body.get("assigned_to"),
                due_at=body.get("due_at"),
            )
            self._send(201, {"task_id": tid})
            return

        # Executions
        if p == "/api/executions":
            eid = store.start_execution(
                workflow_id=body.get("workflow_id"),
                payload=body.get("payload"),
            )
            self._send(201, {"execution_id": eid})
            return
        if p.startswith("/api/executions/") and p.endswith("/steps"):
            eid = p.split("/")[3]
            sid = store.add_step(
                execution_id=eid,
                node_id=body.get("node_id"),
                step_kind=body.get("step_kind", "action"),
                input_json=body.get("input_json"),
            )
            self._send(201, {"step_id": sid})
            return

        # Lookups
        if p == "/api/lookups":
            lid = store.add_lookup(
                execution_id=body.get("execution_id"),
                node_id=body.get("node_id"),
                query=body.get("query", ""),
                sources=body.get("sources"),
                results_json=body.get("results_json"),
            )
            self._send(201, {"lookup_id": lid})
            return

        # Decisions
        if p == "/api/decisions":
            did = store.add_decision(
                execution_id=body.get("execution_id"),
                node_id=body.get("node_id"),
                options_json=body.get("options_json"),
            )
            self._send(201, {"decision_id": did})
            return

        # ── Risk Manager ────────────────────────────────────────────────────
        if p == "/api/risk/reset":
            if risk_manager:
                self._send(200, risk_manager.daily_reset())
            else:
                self._send(503, {"error": "risk_manager module not loaded"})
            return

        self._send(404, {"error": "unknown route"})

    def do_PATCH(self):
        p = self.path
        body = self._body()

        # Workflows
        if p.startswith("/api/workflows/") and "/" not in p[16:]:
            wid = p.split("/")[3]
            ok = store.update_workflow(wid, **body)
            self._send(200 if ok else 404, {"ok": ok})
            return

        # Nodes
        if p.startswith("/api/nodes/"):
            nid = p.split("/")[3]
            ok = store.update_node(nid, **body)
            self._send(200 if ok else 404, {"ok": ok})
            return

        # Runs (legacy finish)
        if p.startswith("/api/runs/"):
            rid = p.split("/")[3]
            store.finish_run(rid, status=body.get("status", "completed"), result=body.get("result"))
            self._send(200, {"ok": True})
            return

        # Documents
        if p.startswith("/api/documents/") and "/" not in p[15:]:
            did = p.split("/")[3]
            ok = store.update_document(did, **body)
            self._send(200 if ok else 404, {"ok": ok})
            return

        # Tasks
        if p.startswith("/api/tasks/") and "/" not in p[11:]:
            tid = p.split("/")[3]
            store.resolve_task(
                task_id=tid,
                status=body.get("status", "resolved"),
                resolution=body.get("resolution"),
                assigned_to=body.get("assigned_to"),
            )
            self._send(200, {"ok": True})
            return

        # Executions
        if p.startswith("/api/executions/") and "/" not in p[16:]:
            eid = p.split("/")[3]
            ok = store.update_execution(eid, **body)
            self._send(200 if ok else 404, {"ok": ok})
            return

        # Steps
        if p.startswith("/api/steps/"):
            sid = p.split("/")[3]
            ok = store.update_step(sid, **body)
            self._send(200 if ok else 404, {"ok": ok})
            return

        # Decisions
        if p.startswith("/api/decisions/") and "/" not in p[15:]:
            did = p.split("/")[3]
            store.update_decision(
                decision_id=did,
                chosen_idx=body.get("chosen_idx"),
                chosen_reason=body.get("chosen_reason"),
                confidence=body.get("confidence"),
            )
            self._send(200, {"ok": True})
            return

        self._send(404, {"error": "unknown route"})

    def do_DELETE(self):
        p = self.path
        if p.startswith("/api/workflows/") and "/" not in p[16:]:
            wid = p.split("/")[3]
            store.delete_workflow(wid)
            self._send(200, {"ok": True})
            return
        if p.startswith("/api/nodes/"):
            nid = p.split("/")[3]
            store.delete_node(nid)
            self._send(200, {"ok": True})
            return
        if p.startswith("/api/edges/"):
            eid = p.split("/")[3]
            store.delete_edge(eid)
            self._send(200, {"ok": True})
            return
        if p.startswith("/api/templates/") and "/" not in p[15:]:
            tid = p.split("/")[3]
            store.delete_template(tid)
            self._send(200, {"ok": True})
            return
        self._send(404, {"error": "unknown route"})

    # ── Helpers ──────────────────────────────────────────────────────────

    def _qs(self, key):
        from urllib.parse import parse_qs, urlparse
        qs = urlparse(self.path).query
        vals = parse_qs(qs).get(key, [None])
        return vals[0]

    def _handle_upload(self):
        """Handle multipart form upload for documents."""
        ctype = self.headers.get("Content-Type", "")
        if not ctype.startswith("multipart/form-data"):
            self._send(400, {"error": "Expected multipart/form-data"})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = self.rfile.read(length)
            boundary = ctype.split("boundary=")[1].split(";")[0].strip()
            parts = data.split(("--" + boundary).encode())

            file_name = "uploaded"
            file_bytes = b""
            workflow_id = None
            source = "upload"

            for part in parts:
                if b"Content-Disposition:" not in part:
                    continue
                header_end = part.find(b"\r\n\r\n")
                if header_end == -1:
                    continue
                headers = part[:header_end].decode("utf-8", errors="ignore")
                body = part[header_end + 4:]
                if body.endswith(b"\r\n"):
                    body = body[:-2]

                if "filename=" in headers:
                    for line in headers.split("\r\n"):
                        if "filename=" in line:
                            file_name = line.split("filename=")[1].strip('"')
                    file_bytes = body
                elif 'name="workflow_id"' in headers:
                    workflow_id = body.decode("utf-8", errors="ignore").strip()
                elif 'name="source"' in headers:
                    source = body.decode("utf-8", errors="ignore").strip()

            if not file_bytes:
                self._send(400, {"error": "No file uploaded"})
                return

            ext = Path(file_name).suffix or ".bin"
            safe_name = f"doc_{os.urandom(4).hex()}{ext}"
            dest = MEDIA_IMPORT / safe_name
            with open(dest, "wb") as f:
                f.write(file_bytes)

            # Auto-extract if text-like
            extracted = None
            mime = None
            try:
                info = extract.extract(str(dest))
                extracted = info.get("text", "") or info.get("markdown", "")
                mime = info.get("mime_type", "application/octet-stream")
            except Exception:
                pass

            did = store.add_document(
                original_name=file_name,
                mime_type=mime or "application/octet-stream",
                file_size=len(file_bytes),
                file_path=str(dest),
                extracted_text=extracted,
                workflow_id=workflow_id,
                source=source,
            )

            self._send(201, {"doc_id": did, "original_name": file_name, "path": str(dest)})
        except Exception as e:
            self._send(500, {"error": str(e)})


if __name__ == "__main__":
    srv = HTTPServer(("127.0.0.1", PORT), Handler)  # 2026-08-19: was 0.0.0.0 — LAN-exposed with zero auth
    print(f"automation_server v2 listening on :{PORT}")
    srv.serve_forever()
