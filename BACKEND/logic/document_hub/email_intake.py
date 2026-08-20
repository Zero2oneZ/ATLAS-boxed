"""email_intake.py — Email-based document intake pipeline.

Receives emails (via webhook or file drop), parses headers + body + attachments,
extracts contacts, creates document records for attachments, and auto-generates tasks.

Uses stdlib email.parser — no external dependencies.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import base64
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ATLAS / "BACKEND/logic/document_hub"))

import extract as _ex
import store as _st
import classify as _cl
import contacts as _co
import tasks as _ta

# Import DCC bridge for claims
sys.path.insert(0, str(ATLAS / "BACKEND/logic/agent_snake"))
try:
    import dcc_bridge as _dcc
except Exception:
    _dcc = None  # type: ignore


# ── Email processing ──────────────────────────────────────────────────────

def process_email(raw_bytes: bytes, tenant: str = "main",
                    source: str = "email_webhook") -> dict[str, Any]:
    """Process one email. Creates document records for body + attachments.

    Returns:
      {
        ok: bool,
        email_doc_id: str,       # document record for the email itself
        attachment_docs: [{doc_id, filename, status}],
        contacts: [{contact_id, name, email}],
        tasks: [{task_id, title}],
        errors: [str],
      }
    """
    errors: list[str] = []

    # 1. Parse email
    parsed = _ex.extract_email(raw_bytes=raw_bytes)
    if not parsed.get("ok"):
        return {"ok": False, "error": parsed.get("error", "email parse failed")}

    body_text = parsed.get("body_text", "")
    subject = parsed.get("subject", "")
    sender = parsed.get("from", "")
    date = parsed.get("date", "")

    # 2. Create document record for the email itself
    email_doc_id = f"doc-{uuid.uuid4().hex[:12]}"
    email_doc = {
        "doc_id": email_doc_id,
        "tenant": tenant,
        "source": source,
        "source_detail": json.dumps({
            "from": sender,
            "to": parsed.get("to", []),
            "subject": subject,
            "date": date,
            "message_id": parsed.get("message_id"),
        }),
        "original_name": f"email-{subject[:40].replace(' ', '_')}.eml",
        "original_path": "",
        "mime_type": "message/rfc822",
        "file_size": len(raw_bytes),
        "extracted_text": f"Subject: {subject}\nFrom: {sender}\nDate: {date}\n\n{body_text}",
        "extraction_note": "email",
        "doc_kind": "email",
        "doc_class": "letter",  # Emails are letters by default
        "status": "parsed",
    }
    r = _st.insert_document(email_doc)
    if not r.get("ok"):
        return {"ok": False, "error": f"failed to store email doc: {r.get('error')}"}

    # 3. Extract contacts from email body + headers
    contact_text = f"{subject}\n{body_text}\n{sender}"
    extracted_contacts = _co.extract_contacts_from_text(contact_text, doc_kind="email", doc_class="letter")

    # Always add sender as a contact
    if sender and "@" in sender:
        sender_email = _co._normalize_email(sender) or sender
        sender_name = _co._find_name_near(contact_text, sender) or ""
        # Check if already extracted
        if not any(c.get("email") == sender_email for c in extracted_contacts):
            extracted_contacts.append({
                "contact_type": "person",
                "name": sender_name,
                "email": sender_email,
                "phone": "",
                "address": "",
                "city": "",
                "state": "",
                "zip": "",
                "role": "customer",
                "confidence": 0.9,
                "extracted_json": {"source": "email_sender"},
            })

    contact_results: list[dict[str, Any]] = []
    contact_ids: list[int] = []
    for c in extracted_contacts:
        c["tenant"] = tenant
        c["doc_id"] = email_doc_id
        rc = _st.insert_contact(c)
        if rc.get("ok"):
            contact_ids.append(rc.get("contact_id"))
            contact_results.append({"contact_id": rc.get("contact_id"), "name": c.get("name"), "email": c.get("email")})

    # 4. Classify email body for features
    classification = _cl.classify(body_text, doc_kind="email")
    features = classification.get("features", [])
    doc_class = classification.get("doc_class", "letter")

    # Store features
    for f in features:
        _st.insert_feature(
            email_doc_id,
            f.get("key", "unknown"),
            f.get("key", ""),
            f.get("value"),
            f.get("confidence", 0.0),
            f.get("extractor", "regex"),
            f.get("span"),
        )

    # Update email doc with classification
    _st.update_document(email_doc_id, {
        "doc_class": doc_class,
        "confidence": classification.get("confidence", 0.0),
        "feature_json": features,
        "contact_refs": contact_ids,
    })

    # 5. Generate tasks for the email
    primary_contact_id = contact_ids[0] if contact_ids else None
    generated_tasks = _ta.generate_tasks(
        email_doc_id, doc_class, body_text, features,
        contact_id=primary_contact_id, tenant=tenant,
    )
    task_results: list[dict[str, Any]] = []
    task_ids: list[str] = []
    for t in generated_tasks:
        t["tenant"] = tenant
        t["doc_id"] = email_doc_id
        rt = _st.insert_task(t)
        if rt.get("ok"):
            task_ids.append(rt.get("task_id"))
            task_results.append({"task_id": rt.get("task_id"), "title": t.get("title")})

    # Update email doc with task refs
    if task_ids:
        _st.update_document(email_doc_id, {"task_refs": task_ids})

    # 6. Process attachments
    attachment_docs: list[dict[str, Any]] = []
    for att in parsed.get("attachments", []):
        att_result = _process_attachment(
            att, tenant, email_doc_id, source="email_attachment",
            parent_contacts=contact_ids,
        )
        attachment_docs.append(att_result)
        if not att_result.get("ok"):
            errors.append(f"attachment {att.get('filename')}: {att_result.get('error')}")

    # 7. Emit DCC claim
    if _dcc is not None:
        try:
            _dcc.emit_claim(
                kind="state",
                scope=f"document_hub/{tenant}",
                body={
                    "what": "email_intake_processed",
                    "doc_id": email_doc_id,
                    "attachment_count": len(attachment_docs),
                    "contact_count": len(contact_results),
                    "task_count": len(task_results),
                },
            )
        except Exception:
            pass

    return {
        "ok": True,
        "email_doc_id": email_doc_id,
        "attachment_docs": attachment_docs,
        "contacts": contact_results,
        "tasks": task_results,
        "errors": errors,
    }


def _process_attachment(att: dict[str, Any], tenant: str, parent_doc_id: str,
                        source: str, parent_contacts: list[int]) -> dict[str, Any]:
    """Process one attachment: save to disk, extract, classify, create contacts/tasks."""
    filename = att.get("filename", "unnamed")
    payload_b64 = att.get("payload_b64", "")
    content_type = att.get("content_type", "application/octet-stream")

    if not payload_b64:
        return {"ok": False, "error": "empty payload"}

    # Save to MEDIA/import/
    import_dir = ATLAS / "MEDIA" / "import" / tenant
    import_dir.mkdir(parents=True, exist_ok=True)
    safe_name = filename.replace("/", "_").replace("\\", "_")
    att_path = import_dir / safe_name

    try:
        payload = base64.b64decode(payload_b64)
        with open(att_path, "wb") as fh:
            fh.write(payload)
    except Exception as e:
        return {"ok": False, "error": f"save failed: {e}"}

    # Extract text
    extraction = _ex.extract(str(att_path))
    if not extraction.get("ok"):
        # Create document record anyway, mark as failed extraction
        doc_id = f"doc-{uuid.uuid4().hex[:12]}"
        _st.insert_document({
            "doc_id": doc_id,
            "tenant": tenant,
            "source": source,
            "source_detail": json.dumps({"parent_doc_id": parent_doc_id, "filename": filename}),
            "original_name": filename,
            "original_path": str(att_path),
            "mime_type": content_type,
            "file_size": len(payload),
            "extracted_text": "",
            "extraction_note": extraction.get("error", "extraction failed"),
            "doc_kind": extraction.get("doc_kind", "unknown"),
            "status": "parsed",
            "doc_class": "unknown",
        })
        return {"ok": True, "doc_id": doc_id, "filename": filename, "status": "extraction_failed"}

    text = extraction.get("text", "")
    doc_kind = extraction.get("doc_kind", "unknown")

    # Classify
    classification = _cl.classify(text, doc_kind=doc_kind)
    doc_class = classification.get("doc_class", "unknown")
    features = classification.get("features", [])

    # Create document record
    doc_id = f"doc-{uuid.uuid4().hex[:12]}"
    r = _st.insert_document({
        "doc_id": doc_id,
        "tenant": tenant,
        "source": source,
        "source_detail": json.dumps({"parent_doc_id": parent_doc_id, "filename": filename}),
        "original_name": filename,
        "original_path": str(att_path),
        "mime_type": content_type,
        "file_size": len(payload),
        "extracted_text": text,
        "extraction_note": extraction.get("note", ""),
        "doc_kind": doc_kind,
        "doc_class": doc_class,
        "confidence": classification.get("confidence", 0.0),
        "status": "parsed",
        "feature_json": features,
    })
    if not r.get("ok"):
        return {"ok": False, "error": f"db insert failed: {r.get('error')}"}

    # Extract contacts
    contact_ids: list[int] = []
    extracted_contacts = _co.extract_contacts_from_text(text, doc_kind=doc_kind, doc_class=doc_class)
    for c in extracted_contacts:
        c["tenant"] = tenant
        c["doc_id"] = doc_id
        rc = _st.insert_contact(c)
        if rc.get("ok"):
            contact_ids.append(rc.get("contact_id"))

    # Merge parent contacts (email sender) into attachment context
    all_contact_ids = list(set(parent_contacts + contact_ids))
    primary_contact_id = all_contact_ids[0] if all_contact_ids else None

    # Store features
    for f in features:
        _st.insert_feature(
            doc_id,
            f.get("key", "unknown"),
            f.get("key", ""),
            f.get("value"),
            f.get("confidence", 0.0),
            f.get("extractor", "regex"),
            f.get("span"),
        )

    # Generate tasks
    generated_tasks = _ta.generate_tasks(
        doc_id, doc_class, text, features,
        contact_id=primary_contact_id, tenant=tenant,
    )
    task_ids: list[str] = []
    for t in generated_tasks:
        t["tenant"] = tenant
        t["doc_id"] = doc_id
        rt = _st.insert_task(t)
        if rt.get("ok"):
            task_ids.append(rt.get("task_id"))

    # Update document with refs
    _st.update_document(doc_id, {
        "contact_refs": all_contact_ids,
        "task_refs": task_ids,
    })

    return {
        "ok": True,
        "doc_id": doc_id,
        "filename": filename,
        "status": "parsed",
        "doc_class": doc_class,
        "contact_count": len(contact_ids),
        "task_count": len(task_ids),
    }
