"""cascade_drive.bb_compiler — the tiny model IS the .bb compiler.

A large codebase → chunked → fed to qwen3.5:0.8b → emits .bb tokens.
The .bb tokens are cached (content-addressed) and become the canonical source.
To reconstruct, feed .bb back to the tiny model → it materializes the original.

This means: .bb IS the code. The tiny model is the runtime.
"""
from __future__ import annotations
import hashlib
import json
import os
import sys
from typing import Any

from . import drive, ollama_client

# ── import ai_cache from bin/ ─────────────────────────────────────────────
_ATLAS_BIN = "/data/Projects/ATLAS/bin"
if _ATLAS_BIN not in sys.path:
    sys.path.insert(0, _ATLAS_BIN)
import ai_cache  # noqa: E402

# qwen3.5:0.8b can return empty on complex prompts; llama3:latest is the reliable fallback.
COMPILER_MODEL = os.environ.get("CASCADE_COMPILER", "llama3:latest")

# ── compiler system prompt ────────────────────────────────────────────────
COMPILER_SYSTEM = """You are BB_COMPILER. Your job is to losslessly encode source code into .bb tokens.

Rules:
- Output ONLY .bb tokens. No markdown fences. No prose.
- Every meaningful unit becomes a node:
  #[bb_node] <name>
    #[bb_elem] kind <function|class|import|comment|literal|block>
    #[bb_elem] signature <text>
    #[bb_elem] body <text>
    #[bb_elem] hash <sha256-of-original>
  #>
- Preserve ALL identifiers, ALL strings, ALL comments. Do NOT summarize.
- If a chunk is truncated, emit #[bb_elem] truncated true and the last line.
- Use #[bb_node] chunk_<n> for top-level grouping.
- The output must be parseable by a machine. One token per line.
"""

# ── runner system prompt ─────────────────────────────────────────────────
RUNNER_SYSTEM = """You are BB_RUNNER. Your job is to reconstruct source code from .bb tokens.

Rules:
- Read the .bb tokens and output the ORIGINAL source code they represent.
- Reproduce ALL identifiers, strings, comments EXACTLY.
- If #[bb_elem] truncated true is present, emit a comment: # truncated — do not fabricate missing code.
- Output ONLY the source code. No markdown fences. No extra prose.
"""


def _source_cid(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _chunk(text: str, max_chars: int = 2048) -> list[str]:
    """Split text into chunks at line boundaries, max max_chars each."""
    lines = text.splitlines(keepends=True)
    chunks: list[str] = []
    current = ""
    for line in lines:
        if len(current) + len(line) > max_chars and current:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)
    return chunks if chunks else [text]


# ── compile: source → .bb ─────────────────────────────────────────────────
def bb_compile(source: str, scope: str = "rlp-cascade") -> dict:
    """Compile source code into a .bb program via the tiny model.
    Returns {ok, program_cid, chunks, bb_lines}."""
    cid = _source_cid(source)
    chunks = _chunk(source)
    bb_lines: list[str] = [f"#[bb_node] program {cid}", f"  #[bb_elem] chunks {len(chunks)}"]
    compiled: list[dict] = []

    for i, chunk in enumerate(chunks):
        chunk_cid = _source_cid(chunk)
        prompt = (
            f"{COMPILER_SYSTEM}\n\n"
            f"CHUNK {i}/{len(chunks)} (cid={chunk_cid}):\n```\n{chunk}\n```\n\n"
            f"Compile this chunk into .bb tokens:"
        )

        def _infer():
            # llama3:latest is reliable; qwen3.5:0.8b may return empty on complex prompts.
            # Try configured model first, then fall back.
            models_to_try = [COMPILER_MODEL]
            fallback = "qwen3.5:0.8b" if COMPILER_MODEL != "qwen3.5:0.8b" else "llama3:latest"
            if fallback not in models_to_try:
                models_to_try.append(fallback)
            for model in models_to_try:
                for attempt, num_predict in enumerate((4096, 8192), start=1):
                    r = ollama_client.generate(
                        prompt, model,
                        temperature=0.1, num_predict=num_predict, num_ctx=8192,
                    )
                    if r.get("error"):
                        if attempt == 2 and model == models_to_try[-1]:
                            raise RuntimeError(f"bb_compiler error: {r['error']}")
                        continue
                    out = r.get("response", "")
                    if out.strip():
                        return out
            raise RuntimeError("bb_compiler returned empty")

        cached = ai_cache.cached(
            workflow="bb:compile",
            inputs=[chunk_cid, str(i)],
            infer=_infer,
            params={"model": COMPILER_MODEL, "chunk": i, "scope": scope},
            scope=scope,
            label=f"bb_compile:{cid}:{i}",
            kind="bb",
            intent=f"bb_compile:{cid}:{i}",
            model=COMPILER_MODEL,
        )

        bb_chunk = cached["output"]
        bb_lines.append(f"  #[bb_node] chunk_{i}")
        bb_lines.append(f"    #[bb_elem] cid {chunk_cid}")
        bb_lines.append(f"    #[bb_elem] cache {'hit' if cached['cache_hit'] else 'miss'}")
        for line in bb_chunk.strip().splitlines():
            bb_lines.append(f"    {line}")
        bb_lines.append("  #>")
        compiled.append({
            "idx": i,
            "chunk_cid": chunk_cid,
            "bb_cid": cached["output_cid"],
            "cache_hit": cached["cache_hit"],
            "dt_ms": cached.get("dt_ms", 0),
        })

    bb_lines.append("#>")
    program = "\n".join(bb_lines)
    program_cid = _source_cid(program)

    # write to drive
    drive.plan_write(cid, {
        "program_cid": program_cid,
        "scope": scope,
        "chunks": len(chunks),
        "compiled": compiled,
        "bb_program": program,
    })

    return {
        "ok": True,
        "program_cid": program_cid,
        "source_cid": cid,
        "chunks": len(chunks),
        "bb_program": program,
        "compiled": compiled,
    }


# ── run: .bb → source ─────────────────────────────────────────────────────
def bb_run(program: str, scope: str = "rlp-cascade") -> dict:
    """Execute a .bb program to reconstruct source code.
    Returns {ok, source_cid, source_text, chunks}."""
    # Simple parser: extract chunk bodies between #[bb_node] chunk_* and #>
    chunks: list[str] = []
    lines = program.splitlines()
    in_chunk = False
    chunk_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#[bb_node] chunk_"):
            in_chunk = True
            chunk_lines = []
        elif in_chunk and stripped == "#>":
            in_chunk = False
            # reconstruct this chunk via tiny model
            chunk_bb = "\n".join(chunk_lines)
            chunk_bb_cid = _source_cid(chunk_bb)

            def _infer():
                models_to_try = [COMPILER_MODEL]
                fallback = "qwen3.5:0.8b" if COMPILER_MODEL != "qwen3.5:0.8b" else "llama3:latest"
                if fallback not in models_to_try:
                    models_to_try.append(fallback)
                for model in models_to_try:
                    for attempt, num_predict in enumerate((4096, 8192), start=1):
                        r = ollama_client.generate(
                            f"{RUNNER_SYSTEM}\n\n.bb TOKENS:\n{chunk_bb}\n\nReconstruct the source code:",
                            model,
                            temperature=0.1, num_predict=num_predict, num_ctx=8192,
                        )
                        if r.get("error"):
                            if attempt == 2 and model == models_to_try[-1]:
                                raise RuntimeError(f"bb_runner error: {r['error']}")
                            continue
                        out = r.get("response", "")
                        if out.strip():
                            return out
                raise RuntimeError("bb_runner returned empty")

            cached = ai_cache.cached(
                workflow="bb:run",
                inputs=[chunk_bb_cid],
                infer=_infer,
                params={"model": COMPILER_MODEL},
                scope=scope,
                label=f"bb_run:{chunk_bb_cid}",
                kind="inference",
                intent=f"bb_run:{chunk_bb_cid}",
                model=COMPILER_MODEL,
            )
            chunks.append(cached["output"])
            chunk_lines = []
        elif in_chunk:
            chunk_lines.append(line)

    source_text = "\n".join(chunks)
    source_cid = _source_cid(source_text)
    return {
        "ok": True,
        "source_cid": source_cid,
        "source_text": source_text,
        "chunks": len(chunks),
    }


# ── materialize: source file → .bb file ───────────────────────────────────
def bb_materialize(source_path: str, out_dir: str | None = None) -> dict:
    """Compile a source file into a .bb file on disk.
    Returns {ok, bb_path, program_cid}."""
    from pathlib import Path
    src = Path(source_path)
    if not src.exists():
        return {"ok": False, "error": f"not found: {source_path}"}
    text = src.read_text(encoding="utf-8", errors="replace")
    result = bb_compile(text, scope=f"rlp-bb:{src.name}")
    if not result["ok"]:
        return result
    out_dir = Path(out_dir) if out_dir else src.parent / "bb"
    out_dir.mkdir(parents=True, exist_ok=True)
    bb_path = out_dir / f"{src.stem}.bb"
    bb_path.write_text(result["bb_program"], encoding="utf-8")
    return {"ok": True, "bb_path": str(bb_path), "program_cid": result["program_cid"]}


# ── dematerialize: .bb file → source file ─────────────────────────────────
def bb_dematerialize(bb_path: str, out_dir: str | None = None) -> dict:
    """Run a .bb file to reconstruct the original source.
    Returns {ok, source_path, source_cid}."""
    from pathlib import Path
    bb = Path(bb_path)
    if not bb.exists():
        return {"ok": False, "error": f"not found: {bb_path}"}
    program = bb.read_text(encoding="utf-8")
    result = bb_run(program, scope=f"rlp-bb:{bb.stem}")
    if not result["ok"]:
        return result
    out_dir = Path(out_dir) if out_dir else bb.parent.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    source_path = out_dir / bb.stem
    source_path.write_text(result["source_text"], encoding="utf-8")
    return {"ok": True, "source_path": str(source_path), "source_cid": result["source_cid"]}
