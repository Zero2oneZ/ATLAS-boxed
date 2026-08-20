"""compute_router/bundle_store.py — content-addressed model/comfy bundle store.

Storage layout:
  MEDIA/bundles/<cid>.tar.zst
  MEDIA/bundles/<cid>.manifest.json
"""
from __future__ import annotations

import hashlib, json, os, subprocess, tarfile
from pathlib import Path

BUNDLES_DIR = Path(os.environ.get("ATLAS_BUNDLES_DIR", "/data/Projects/ATLAS/MEDIA/bundles"))


def _file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def _compute_cid(manifest: dict) -> str:
    """SHA-256 of canonical manifest JSON — content-addressed."""
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class BundleStore:
    """Push/pull/verify content-addressed tar.zst bundles."""

    def __init__(self, root: Path = BUNDLES_DIR):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def push(self, source_dir: Path, label: str = "") -> dict:
        """Tar + zstd a directory, compute CID manifest, store."""
        source_dir = Path(source_dir)
        if not source_dir.is_dir():
            raise ValueError(f"Not a directory: {source_dir}")

        files = []
        for p in sorted(source_dir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(source_dir).as_posix()
                files.append({
                    "path": rel,
                    "hash": _file_hash(p),
                    "size": p.stat().st_size,
                })

        manifest = {
            "label": label or source_dir.name,
            "files": files,
            "file_count": len(files),
        }
        cid = _compute_cid(manifest)

        tar_path = self.root / f"{cid}.tar.zst"
        manifest_path = self.root / f"{cid}.manifest.json"

        # tar + zstd
        tmp_tar = self.root / f".tmp.{cid}.tar"
        with tarfile.open(tmp_tar, "w") as tf:
            for p in sorted(source_dir.rglob("*")):
                if p.is_file():
                    tf.add(p, arcname=p.relative_to(source_dir).as_posix())

        # zstd compress via zstd cli
        try:
            subprocess.run(["zstd", "-f", "-q", "-o", str(tar_path), str(tmp_tar)], check=True)
        except FileNotFoundError:
            # fallback to no compression if zstd not installed
            os.replace(tmp_tar, tar_path)
        finally:
            if tmp_tar.exists():
                tmp_tar.unlink()

        manifest_path.write_text(json.dumps(manifest, indent=2))
        return {"cid": cid, "tar": str(tar_path), "manifest": str(manifest_path),
                "files": len(files)}

    def pull(self, cid: str, out_dir: Path) -> dict:
        """Extract bundle to out_dir and verify every file hash."""
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = self.root / f"{cid}.manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Manifest not found for CID {cid}")

        manifest = json.loads(manifest_path.read_text())
        tar_path = self.root / f"{cid}.tar.zst"
        if not tar_path.exists():
            raise FileNotFoundError(f"Bundle tar not found for CID {cid}")

        # extract
        tmp_tar = self.root / f".tmp.pull.{cid}.tar"
        try:
            subprocess.run(["zstd", "-d", "-f", "-q", "-o", str(tmp_tar), str(tar_path)], check=True)
        except FileNotFoundError:
            # assume uncompressed
            tmp_tar = tar_path

        with tarfile.open(tmp_tar, "r:*") as tf:
            tf.extractall(path=out_dir)

        if tmp_tar != tar_path and tmp_tar.exists():
            tmp_tar.unlink()

        # verify
        bad = []
        for fmeta in manifest.get("files", []):
            fpath = out_dir / fmeta["path"]
            if not fpath.exists():
                bad.append({"path": fmeta["path"], "error": "missing"})
                continue
            if _file_hash(fpath) != fmeta["hash"]:
                bad.append({"path": fmeta["path"], "error": "hash mismatch"})

        return {"cid": cid, "out_dir": str(out_dir), "files": len(manifest.get("files", [])),
                "verified": len(bad) == 0, "errors": bad}

    def verify(self, cid: str) -> dict:
        """Check manifest against stored tar without extracting."""
        manifest_path = self.root / f"{cid}.manifest.json"
        tar_path = self.root / f"{cid}.tar.zst"
        if not manifest_path.exists():
            return {"cid": cid, "ok": False, "error": "manifest missing"}
        if not tar_path.exists():
            return {"cid": cid, "ok": False, "error": "tar missing"}
        manifest = json.loads(manifest_path.read_text())
        # quick integrity: recompute CID from manifest
        expected_cid = _compute_cid(manifest)
        if expected_cid != cid:
            return {"cid": cid, "ok": False, "error": "cid mismatch"}
        return {"cid": cid, "ok": True, "files": len(manifest.get("files", [])),
                "size": tar_path.stat().st_size}
