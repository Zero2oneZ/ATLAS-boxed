"""The local-model loop: consume pending requests, ingest ATLAS, call ollama, save artifacts."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .ingest import compact_summary, ingest
from .prompts import design_prompt, parse_model_response
from .render import save_artifacts
from .store import QueueStore

# The one inference→design gateway (2026-08-02). bin/design_loop puts
# BACKEND/logic on PYTHONPATH; the file-path fallback covers other launchers.
try:
    from infer_design import gateway as _idg
except Exception:
    import importlib.util as _iu
    _s = _iu.spec_from_file_location(
        "_infer_design_gw", "/data/Projects/ATLAS/BACKEND/logic/infer_design/gateway.py")
    _idg = _iu.module_from_spec(_s); _s.loader.exec_module(_idg)

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
DEFAULT_MODEL = os.environ.get("DESIGN_LOOP_MODEL", "qwen3.5:0.8b")
DRY_RUN = os.environ.get("DESIGN_LOOP_DRY_RUN", "").lower() in ("1", "true", "yes")


def _load_prior(target: str, kind: str) -> tuple[str | None, str | None]:
    """Find the most recent HTML/CSS for the same target/kind to enable iterative improvement."""
    base = Path("/data/Projects/ATLAS/FRONTEND/design_loop")
    html_dir = base / "html"
    css_dir = base / "css"
    if not html_dir.exists():
        return None, None

    candidates = [p for p in html_dir.glob("*.html") if target.lower().replace(" ", "_") in p.name.lower()]
    if not candidates:
        return None, None

    latest = max(candidates, key=lambda p: p.stat().st_mtime)
    html_text = latest.read_text(encoding="utf-8")
    # Extract only the inner <main> content so the model improves the body,
    # not our wrapper/header/footer.
    import re
    m = re.search(r"<main>(.*)</main>", html_text, re.S | re.I)
    prior_html = m.group(1).strip() if m else html_text
    css_name = latest.name.replace(".html", ".css")
    css_file = css_dir / css_name
    prior_css = css_file.read_text(encoding="utf-8") if css_file.exists() else None
    return prior_html, prior_css


def _ollama_generate(prompt: str, model: str | None = None) -> str:
    """Call ollama generate endpoint. In dry-run mode, echo a deterministic stub."""
    model = model or DEFAULT_MODEL
    if DRY_RUN:
        return (
            "```html\n"
            "<section class='dry-run'>\n"
            "  <h1>Dry-run design for ATLAS</h1>\n"
            "  <p>Model would generate real markup here.</p>\n"
            "</section>\n"
            "```\n"
            "```css\n"
            ".dry-run { padding: 2rem; text-align: center; }\n"
            "```\n"
            "```xml\n"
            "<design id='dry-run' target='*' kind='dry-run'/>\n"
            "```"
        )
    r = _idg.generate(prompt, model=model, caller="design_loop", intent="design",
                      temperature=0.7, num_predict=2048, timeout=300)
    if not r.get("ok"):
        return f"<!-- ollama unreachable: {r.get('error', 'unknown')} -->"
    return r["text"]


def process_one(item: dict[str, Any]) -> dict[str, Any]:
    """Process a single queue item end-to-end."""
    store = QueueStore()
    store.update(item["id"], {"status": "running", "tries": item.get("tries", 0) + 1})

    try:
        atlas_data = ingest()
        atlas_summary = compact_summary(atlas_data)
        prior_html, prior_css = _load_prior(item.get("target", ""), item.get("kind", "design"))
        prompt = design_prompt(
            kind=item.get("kind", "design"),
            target=item.get("target", "*"),
            user_prompt=item.get("prompt", ""),
            atlas_summary=atlas_summary,
            prior_html=prior_html,
            prior_css=prior_css,
        )
        raw = _ollama_generate(prompt, item.get("model"))
        parsed = parse_model_response(raw)
        artifacts = save_artifacts(
            item_id=item["id"],
            target=item.get("target", "*"),
            kind=item.get("kind", "design"),
            parsed=parsed,
            data=atlas_data,
        )
        return store.update(item["id"], {"status": "done", "artifacts": artifacts, "model": raw[:200]})
    except Exception as e:
        return store.update(item["id"], {"status": "failed", "error": str(e)})


def tick() -> dict[str, Any] | None:
    """Run one pending request and return the result."""
    store = QueueStore()
    item = store.next_pending()
    if not item:
        return None
    return process_one(item)


def run_loop(interval: float = 1.0, once: bool = False) -> None:
    """Continuous loop runner."""
    while True:
        result = tick()
        if result:
            print(json.dumps({"id": result.get("id"), "status": result.get("status"), "artifacts": result.get("artifacts")}, indent=2))
        if once:
            break
        time.sleep(interval)
