#!/data/Projects/ATLAS/.venv/bin/python3
"""
Build assets/provenance_v2.jsonl from:
- assets/provenance.jsonl (172 hand-curated rows · highest fidelity)
- assets/MIGRATION.jsonl (3.03M migrated rows · path+ts+cid)
- assets/INDEX.jsonl (3.28M streaming · path+cid+ext+model_guess)

Unified schema:
{
  cid: str,
  source_kind: str,           # medialab|atlas|comfyui|flux|doom|pinterest|nouns|upload|vscode|gently|trollz|nerfstudio|reference|other
  source_path: str,
  first_seen_at: str (ISO),
  model: str|null,
  prompt: str|null,
  parent_cid: str|null,
  provenance_chain: list|null,
}

Also writes assets/provenance_v2.idx.json: {cid: byte_offset}
"""

from __future__ import annotations
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ATLAS = Path('/data/Projects/ATLAS')
V1 = ATLAS / 'assets' / 'provenance.jsonl'   # 172 rows · master
MIGRATION = ATLAS / 'assets' / 'MIGRATION.jsonl'
INDEX = ATLAS / 'assets' / 'INDEX.jsonl'
OUT_JSONL = ATLAS / 'assets' / 'provenance_v2.jsonl'
OUT_IDX = ATLAS / 'assets' / 'provenance_v2.idx.json'

# ---------- source classifier ----------

# Path-prefix based source_kind classifier.
# Order matters · first match wins.
_RULES = (
    # MediaLab outputs (FLUX/ltx-video/etc — most specific first)
    (re.compile(r'/MediaLab/.*flux', re.I),               'flux'),
    (re.compile(r'/MediaLab/.*ltx', re.I),                'ltx-video'),
    (re.compile(r'/MediaLab/.*hunyuan', re.I),            'hunyuan-video'),
    (re.compile(r'/MediaLab/.*kokoro', re.I),             'kokoro'),
    (re.compile(r'/MediaLab/.*trellis', re.I),            'trellis'),
    (re.compile(r'/MediaLab/.*pixal', re.I),              'pixal3d'),
    (re.compile(r'/MediaLab/'),                           'medialab'),

    # FLUX direct
    (re.compile(r'/FLUX\.1-', re.I),                      'flux'),
    (re.compile(r'/flux_', re.I),                         'flux'),

    # ComfyUI
    (re.compile(r'/ComfyUI/', re.I),                      'comfyui'),
    (re.compile(r'/comfy_', re.I),                        'comfyui'),

    # ATLAS generated
    (re.compile(r'/ATLAS/.*i2i', re.I),                   'i2i'),
    (re.compile(r'/ATLAS/.*scene_', re.I),                'atlas-scene'),
    (re.compile(r'/ATLAS/assets/by_'),                    'atlas-rebucket'),
    (re.compile(r'/ATLAS/'),                              'atlas'),

    # DOOM (audit said canonical winner)
    (re.compile(r'/Doom-?H', re.I),                       'doom'),
    (re.compile(r'/doom_', re.I),                         'doom'),

    # Pinterest / nounproject (uploads / references)
    (re.compile(r'pinterest', re.I),                      'pinterest'),
    (re.compile(r'nounproject|noun-project|nouns?_', re.I),'nouns'),
    (re.compile(r'/uploads?/', re.I),                     'upload'),
    (re.compile(r'/import-bucket/', re.I),                'upload'),

    # Substrate projects
    (re.compile(r'/gently/', re.I),                       'gently'),
    (re.compile(r'/TrollzDotFun/', re.I),                 'trollz'),
    (re.compile(r'/trollz/', re.I),                       'trollz'),
    (re.compile(r'/zero2onez/', re.I),                    'zero2onez'),
    (re.compile(r'/claudius-maximus/', re.I),             'claudius-maximus'),
    (re.compile(r'/nerfstudio/', re.I),                   'nerfstudio'),
    (re.compile(r'/rigging/', re.I),                      'rigging'),
    (re.compile(r'/MySpace', re.I),                       'myspace++'),
    (re.compile(r'mspc_', re.I),                          'myspace++'),
    (re.compile(r'/bb-research-development/', re.I),      'bb-research'),

    # Reference assets
    (re.compile(r'/VSCode-', re.I),                       'vscode'),
    (re.compile(r'/WebAppGraveyard/', re.I),              'webapp-graveyard'),
    (re.compile(r'/BusterBrowser/', re.I),                'buster-browser'),
    (re.compile(r'/sdxl-turbo', re.I),                    'sdxl-turbo'),
    (re.compile(r'/cog-musicgen', re.I),                  'musicgen'),
    (re.compile(r'/NFT/', re.I),                          'nft'),
    (re.compile(r'/Defold-', re.I),                       'defold'),
)


def classify(path: str) -> str:
    if not path:
        return 'unknown'
    for rx, kind in _RULES:
        if rx.search(path):
            return kind
    return 'other'


def iso_from_ts(ts: float | int | None) -> str | None:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()
    except Exception:
        return None


def norm_cid(raw: str | None) -> str | None:
    """Normalize cid · strip 'sha256:' prefix · truncate to 16 hex chars."""
    if not raw:
        return None
    s = raw.split(':', 1)[-1] if ':' in raw else raw
    s = s.strip().lower()
    if len(s) >= 16 and all(c in '0123456789abcdef' for c in s[:16]):
        return s[:16]
    return s or None


# ---------- main builder ----------

def build():
    t0 = time.time()
    records: dict[str, dict] = {}

    # PASS 1 · seed from v1 (highest fidelity · 172 rows · richest schema)
    n_v1 = 0
    with V1.open() as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            cid = norm_cid(row.get('asset_cid'))
            if not cid:
                continue
            origin = row.get('origin') or {}
            params = origin.get('generation_params') or {}
            rec = {
                'cid': cid,
                'source_kind': origin.get('source') or classify(origin.get('original_path') or ''),
                'source_path': origin.get('original_path'),
                'first_seen_at': origin.get('captured_at'),
                'model': params.get('model'),
                'prompt': params.get('prompt'),
                'parent_cid': norm_cid(origin.get('parent_asset_cid')),
                'provenance_chain': [origin.get('chain_id')] if origin.get('chain_id') else None,
                '_origin': 'v1',
            }
            records[cid] = rec
            n_v1 += 1
    print(f'[v2] loaded {n_v1} rows from provenance_v1', file=sys.stderr)

    # PASS 2 · MIGRATION.jsonl (path + ts · 3M rows · DON'T overwrite v1)
    n_mig = 0
    n_mig_new = 0
    with MIGRATION.open() as f:
        for line in f:
            try:
                row = json.loads(line)
            except Exception:
                continue
            n_mig += 1
            cid = norm_cid(row.get('asset_cid'))
            if not cid:
                continue
            old_path = row.get('old_path')
            ts = row.get('ts')
            iso = iso_from_ts(ts)
            if cid in records:
                # keep v1 origin · but adopt earlier first_seen if v1 was null
                existing = records[cid]
                if not existing.get('first_seen_at') and iso:
                    existing['first_seen_at'] = iso
                continue
            records[cid] = {
                'cid': cid,
                'source_kind': classify(old_path or ''),
                'source_path': old_path,
                'first_seen_at': iso,
                'model': None,
                'prompt': None,
                'parent_cid': None,
                'provenance_chain': None,
                '_origin': 'migration',
            }
            n_mig_new += 1
            if n_mig_new % 200_000 == 0:
                print(f'[v2] migration: scanned={n_mig} new_cids={n_mig_new}', file=sys.stderr)
    print(f'[v2] migration done: scanned={n_mig} new_cids={n_mig_new}', file=sys.stderr)

    # PASS 3 · INDEX.jsonl (path + cid + ext + guesses · 3.28M rows · streaming)
    # Only adopt if cid not yet known · DON'T overwrite v1 or migration
    n_idx = 0
    n_idx_new = 0
    with INDEX.open() as f:
        for line in f:
            try:
                row = json.loads(line)
            except Exception:
                continue
            n_idx += 1
            cid = norm_cid(row.get('asset_cid'))
            if not cid or cid in records:
                continue
            orig_path = row.get('orig_path')
            mtime = row.get('mtime')
            guess = row.get('provenance_guess') or ''
            model = row.get('model_guess')
            kind = classify(orig_path or '')
            if kind == 'other' and guess and guess != 'other':
                kind = guess
            records[cid] = {
                'cid': cid,
                'source_kind': kind,
                'source_path': orig_path,
                'first_seen_at': mtime,
                'model': model,
                'prompt': None,
                'parent_cid': None,
                'provenance_chain': None,
                '_origin': 'index',
            }
            n_idx_new += 1
            if n_idx_new % 200_000 == 0:
                print(f'[v2] index: scanned={n_idx} new_cids={n_idx_new}', file=sys.stderr)
    print(f'[v2] index done: scanned={n_idx} new_cids={n_idx_new}', file=sys.stderr)

    # WRITE · build byte-offset index as we stream
    print(f'[v2] writing {len(records)} unified records...', file=sys.stderr)
    idx: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    by_origin: dict[str, int] = {}
    with OUT_JSONL.open('wb') as f:
        for cid, rec in records.items():
            origin_tag = rec.pop('_origin', 'unknown')
            by_origin[origin_tag] = by_origin.get(origin_tag, 0) + 1
            by_kind[rec['source_kind']] = by_kind.get(rec['source_kind'], 0) + 1
            offset = f.tell()
            payload = json.dumps(rec, separators=(',', ':')) + '\n'
            f.write(payload.encode('utf-8'))
            idx[cid] = offset

    # WRITE · idx
    with OUT_IDX.open('w') as f:
        json.dump(idx, f)

    elapsed = time.time() - t0
    summary = {
        'rows': len(records),
        'elapsed_s': round(elapsed, 1),
        'jsonl_bytes': OUT_JSONL.stat().st_size,
        'idx_bytes': OUT_IDX.stat().st_size,
        'by_origin': by_origin,
        'by_kind_top20': dict(sorted(by_kind.items(), key=lambda x: -x[1])[:20]),
    }
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    build()
