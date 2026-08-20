"""document_hub — Document Intake Hub (DIP) for ATLAS.

Unified document processing: PDF → SQL, CSV → DB, Email → Contacts + Tasks,
with AI classification, feature extraction, and auto-generated task workflows.

Modules:
  store        — SQLite schema + CRUD
  extract      — PDF/DOCX/CSV/Email/Image text extraction
  classify     — Document classification (heuristic + cold_cache + intent_rotor)
  contacts     — Contact extraction + normalization + dedup
  tasks        — Task auto-generation from document context
  email_intake — Email parsing + attachment processing pipeline

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

from .store import init_schema, insert_document, get_document, list_documents, update_document
from .store import insert_contact, get_contact, list_contacts
from .store import insert_task, get_task, list_tasks, update_task
from .store import insert_feature, list_features
from .store import log_transform, list_transforms
from .store import insert_form, get_form, list_forms, stats

from .extract import extract, extract_pdf, extract_docx, extract_csv, extract_email, extract_image
from .classify import classify, urgency_score
from .contacts import extract_contacts_from_text, extract_contacts_from_csv
from .tasks import generate_tasks
from .email_intake import process_email

__all__ = [
    # store
    "init_schema", "insert_document", "get_document", "list_documents", "update_document",
    "insert_contact", "get_contact", "list_contacts",
    "insert_task", "get_task", "list_tasks", "update_task",
    "insert_feature", "list_features",
    "log_transform", "list_transforms",
    "insert_form", "get_form", "list_forms", "stats",
    # extract
    "extract", "extract_pdf", "extract_docx", "extract_csv", "extract_email", "extract_image",
    # classify
    "classify", "urgency_score",
    # contacts
    "extract_contacts_from_text", "extract_contacts_from_csv",
    # tasks
    "generate_tasks",
    # email_intake
    "process_email",
]
