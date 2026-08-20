"""athmaas — Annotation-Threaded-Hash Memory-as-a-Service.

Companion: BACKEND/logic/nixi_annotate/annotate_store.py, BACKEND/api/nixi_annotate/server.py.
Submodules:
  signature  — extract {ocr_text, bbox, visual_hash, src_hash} from a page element
  attach     — bind an annotation (note) to a signature, emit DCC claim
  rehydrate  — find the re-attached element on a refreshed page
"""