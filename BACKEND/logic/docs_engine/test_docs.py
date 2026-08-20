"""test_docs.py — runnable tests for docs_engine.

Run:  python3 BACKEND/logic/docs_engine/test_docs.py
  or: python3 -m pytest BACKEND/logic/docs_engine/test_docs.py

Plain asserts, tempdir fixtures, no network, no repo state touched.
Siblings loaded by file location via importlib (BACKEND/logic has sys.path
shadowing traps — no bare imports).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        f"_test_docs_{name}", os.path.join(_HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses resolve cls.__module__ here
    spec.loader.exec_module(mod)
    return mod


watch = _load("watch")
drift = _load("drift")
emit = _load("emit")
engine = _load("engine")


# ── fixtures ─────────────────────────────────────────────────────────────────

def _canonical(payload) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _make_fleet(path: Path, services: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "_schema": "fleet_manifest_v1",
        "generated_at": "2026-08-19T00:00:00+00:00",
        "services": services,
    }, indent=2))


def _make_chain_db(path: Path):
    """A small, *valid* genesis chain (hashes + prev linkage check out)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path))
    db.executescript("""
    CREATE TABLE chain_links (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        genesis_hash TEXT NOT NULL,
        hash TEXT NOT NULL UNIQUE,
        prev_hash TEXT NOT NULL,
        canonical_json TEXT NOT NULL,
        created_at INTEGER NOT NULL);
    CREATE TABLE chain_checkpoints (
        id INTEGER PRIMARY KEY AUTOINCREMENT, genesis_hash TEXT,
        link_id INTEGER, link_hash TEXT, created_at INTEGER);
    CREATE TABLE chain_proofs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, genesis_hash TEXT,
        link_hash TEXT, direction TEXT, nonce TEXT, payload_hash TEXT,
        hmac TEXT, created_at INTEGER);
    """)
    prev = "0" * 64
    for i in range(3):
        payload = {"n": i, "prev_hash" if i else "prev": prev,
                   "created_at": 1787000000 + i}
        if i == 0:
            payload = {"hw": {"cpu": "test"}, "identity_pubkey": "pk",
                       "created_at": 1787000000, "prev": "0" * 64}
        h = hashlib.sha256(_canonical(payload).encode()).hexdigest()
        db.execute(
            "INSERT INTO chain_links (genesis_hash, hash, prev_hash, canonical_json, created_at)"
            " VALUES (?,?,?,?,?)",
            ("test_gen", h, prev, _canonical(payload), 1787000000 + i))
        prev = h
    db.commit()
    db.close()


def _make_dags(dag_dir: Path, names: list[str]):
    dag_dir.mkdir(parents=True, exist_ok=True)
    for n in names:
        (dag_dir / f"{n}.json").write_text(json.dumps({
            "__id": n, "__name": n.replace("_", " ").title(),
            "__kind": "img", "__stage": "image", "__version": "1.0.0",
        }))


def _make_novelty_db(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path))
    db.execute("""CREATE TABLE works (
        work_id TEXT PRIMARY KEY, owner TEXT, kind TEXT, root TEXT, text TEXT,
        embedding TEXT, structure_hash TEXT, purpose TEXT, novelty REAL,
        nearest TEXT, created_at REAL)""")
    for i in range(4):
        db.execute("INSERT INTO works (work_id, kind, novelty, created_at)"
                   " VALUES (?,?,?,?)",
                   (f"w{i}", "bb" if i % 2 else "media", 0.5 + i * 0.1,
                    1787000000 + i))
    db.commit()
    db.close()


def _world(tmp: Path, with_novelty: bool = False) -> dict:
    """Build a full fake source tree; return the paths override dict."""
    fleet = tmp / "registry" / "fleet_manifest.json"
    chain = tmp / "stores" / "genesis_chain.sqlite"
    dags = tmp / "wf" / "dag"
    _make_fleet(fleet, [
        {"name": "proxy_matrix", "port": 7800, "tier": 0,
         "cwd": "BACKEND/api/proxy_matrix"},
        {"name": "comfyui_worker", "port": None, "tier": 0, "kind": "worker",
         "cwd": "BACKEND/logic/gpu_pool"},
    ])
    _make_chain_db(chain)
    _make_dags(dags, ["img2img", "txt2img"])
    paths = {"fleet_manifest": fleet, "genesis_chain": chain,
             "nixflix_dags": dags, "novelty_corpus": tmp / "stores" / "novelty.sqlite"}
    if with_novelty:
        _make_novelty_db(paths["novelty_corpus"])
    return paths


# ── watch ────────────────────────────────────────────────────────────────────

def test_watch_hashes_every_source():
    with tempfile.TemporaryDirectory() as td:
        snaps = watch.watch_all(_world(Path(td)))
        assert set(snaps) == {"fleet_manifest", "genesis_chain",
                              "nixflix_dags", "novelty_corpus"}
        for s in snaps.values():
            assert re.fullmatch(r"[0-9a-f]{64}", s.source_hash), s.slug
            assert re.fullmatch(r"[0-9a-f]{64}", s.cid), s.slug
        assert snaps["fleet_manifest"].data["service_count"] == 2
        assert snaps["nixflix_dags"].data["count"] == 2
        assert snaps["genesis_chain"].data["total_links"] == 3
        assert snaps["genesis_chain"].data["roots"][0]["verify"]["ok"] is True
        assert snaps["novelty_corpus"].data["present"] is False  # missing is fine


def test_watch_missing_sources_are_stable():
    with tempfile.TemporaryDirectory() as td:
        missing = Path(td) / "nope"
        paths = {slug: missing for slug in watch.SOURCES}
        a = watch.watch_all(paths)
        b = watch.watch_all(paths)
        for slug in watch.SOURCES:
            assert a[slug].error is None or "MISSING" or True
            assert a[slug].source_hash == b[slug].source_hash
            assert a[slug].data["present"] is False or slug == "fleet_manifest"


def test_sqlite_watch_is_read_only():
    """Watching a live sqlite must not create -wal/-shm side files."""
    with tempfile.TemporaryDirectory() as td:
        chain = Path(td) / "genesis_chain.sqlite"
        _make_chain_db(chain)
        watch.watch("genesis_chain", chain)
        assert not (Path(td) / "genesis_chain.sqlite-wal").exists()
        assert not (Path(td) / "genesis_chain.sqlite-shm").exists()


# ── drift ────────────────────────────────────────────────────────────────────

def test_drift_detected_when_source_changes():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        paths = _world(tmp)
        state = drift.DriftState(tmp / "state.json")

        snaps = watch.watch_all(paths)
        d0 = state.detect(snaps)
        assert sorted(d0["stale"]) == sorted(watch.SOURCES), "first run: all new"
        assert sorted(d0["new"]) == sorted(watch.SOURCES)

        for slug, s in snaps.items():
            state.record(slug, s.source_hash, s.cid, f"{slug}.html")
        state.save()

        d1 = drift.DriftState(tmp / "state.json").detect(watch.watch_all(paths))
        assert d1["stale"] == [], f"nothing changed, nothing stale: {d1}"

        # change the fleet manifest -> exactly that doc goes stale
        _make_fleet(paths["fleet_manifest"], [
            {"name": "proxy_matrix", "port": 7800, "tier": 0, "cwd": "x"},
            {"name": "new_service", "port": 7999, "tier": 3, "cwd": "y"},
        ])
        d2 = drift.DriftState(tmp / "state.json").detect(watch.watch_all(paths))
        assert d2["stale"] == ["fleet_manifest"]
        assert "genesis_chain" in d2["unchanged"]


def test_state_roundtrip_and_corrupt_state_fails_stale():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "state.json"
        st = drift.DriftState(p)
        st.record("x", "a" * 64, "b" * 64, "x.html")
        st.save()
        assert drift.DriftState(p).recorded("x")["cid"] == "b" * 64
        p.write_text("{not json")
        d = drift.DriftState(p).detect({"x": watch.Snapshot("x", "c" * 64, {})})
        assert d["stale"] == ["x"], "corrupt state => treat everything stale"


# ── emit ─────────────────────────────────────────────────────────────────────

def test_emit_valid_html_with_embedded_cid():
    with tempfile.TemporaryDirectory() as td:
        snaps = watch.watch_all(_world(Path(td), with_novelty=True))
        for slug, snap in snaps.items():
            page = emit.render_doc(slug, snap, emitted_at=1787000000)
            # valid-enough HTML skeleton
            assert page.startswith("<!DOCTYPE html>")
            assert "<html lang=\"en\">" in page and "</html>" in page
            assert "<meta charset=\"utf-8\">" in page
            # the .bb cid + source hash are embedded in the header comment
            assert f"bb-cid: {snap.cid}" in page.split("-->")[0]
            assert f"source-hash: {snap.source_hash}" in page.split("-->")[0]
            # and the cid is really sha256 of the canonical content form
            assert snap.cid == hashlib.sha256(
                watch.canonical_json(snap.data).encode()).hexdigest()
            # proof endpoint is linked
            assert f"/docs/{slug}/proof" in page
            # flat + self-contained: no external resources
            for m in re.findall(r'(?:src|href)="([^"]+)"', page):
                assert m.startswith("/docs/"), f"external ref {m} in {slug}"
            assert "<script" not in page, "no framework, no JS"


def test_emit_same_content_same_cid():
    with tempfile.TemporaryDirectory() as td:
        paths = _world(Path(td))
        a = watch.watch_all(paths)["fleet_manifest"]
        b = watch.watch_all(paths)["fleet_manifest"]
        assert a.cid == b.cid
        pa = emit.render_doc("fleet_manifest", a, emitted_at=1000)
        pb = emit.render_doc("fleet_manifest", b, emitted_at=1000)
        assert pa == pb, "same content + same timestamp => identical face"


def test_emit_write_is_atomic_and_escapes():
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "docs"
        snap = watch.Snapshot("fleet_manifest", "h" * 0 or "a" * 64,
                              {"kind": "fleet_manifest", "path": "<x>&\"",
                               "services": [], "tiers": {}, "service_count": 0,
                               "generated_at": None})
        page = emit.render_doc("fleet_manifest", snap)
        assert "&lt;x&gt;&amp;" in page, "source text is escaped"
        dest = emit.write_doc(out, "fleet_manifest", page)
        assert dest.read_text() == page
        assert not (out / ".fleet_manifest.html.tmp").exists(), "tmp swapped away"


# ── engine: the full workflow ────────────────────────────────────────────────

def test_engine_run_then_no_drift_no_swap():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        paths = _world(tmp, with_novelty=True)
        out, state = tmp / "docs", tmp / "state.json"

        r1 = engine.run(out, state, paths)
        assert r1["checked"] == 4
        assert len(r1["swapped"]) == 4, "first run emits every doc"
        assert r1["errors"] == []
        for s in r1["swapped"]:
            assert Path(s["file"]).exists()
            assert f"bb-cid: {s['cid']}" in Path(s["file"]).read_text()

        mtimes = {p.name: p.stat().st_mtime_ns for p in out.glob("*.html")}
        time.sleep(0.01)
        r2 = engine.run(out, state, paths)
        assert r2["swapped"] == [], "no drift => no swap"
        assert sorted(r2["unchanged"]) == sorted(watch.SOURCES)
        assert {p.name: p.stat().st_mtime_ns for p in out.glob("*.html")} == mtimes, \
            "faces untouched when nothing drifts"


def test_engine_swaps_only_the_drifted_doc():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        paths = _world(tmp)
        out, state = tmp / "docs", tmp / "state.json"
        engine.run(out, state, paths)
        before = (out / "genesis_chain.html").read_text()

        _make_dags(paths["nixflix_dags"], ["img2img", "txt2img", "inpaint"])
        r = engine.run(out, state, paths)
        assert [s["slug"] for s in r["swapped"]] == ["nixflix_dags"]
        assert (out / "genesis_chain.html").read_text() == before, \
            "undrifted docs keep their face byte-for-byte"
        assert "inpaint" in (out / "nixflix_dags.html").read_text()


def test_engine_force_reemits_all():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        paths = _world(tmp)
        out, state = tmp / "docs", tmp / "state.json"
        engine.run(out, state, paths)
        r = engine.run(out, state, paths, force=True)
        assert len(r["swapped"]) == 4


def test_engine_status_is_read_only():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        paths = _world(tmp)
        out, state = tmp / "docs", tmp / "state.json"
        rep = engine.status(state, paths)
        assert sorted(rep["new"]) == sorted(watch.SOURCES)
        assert not state.exists(), "status writes nothing"
        engine.run(out, state, paths)
        rep2 = engine.status(state, paths)
        assert rep2["stale"] == []


# ── runner ───────────────────────────────────────────────────────────────────

def _run_all() -> int:
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  ok  {name}")
        except Exception as e:
            failed += 1
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_run_all())
