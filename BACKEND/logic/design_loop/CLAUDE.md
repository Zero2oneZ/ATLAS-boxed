# design_loop — module instructions
*Owner: Tom Lee (Zero2oneZ) · IP Confidential*

## One sentence

`design_loop` is the local-model self-iterating design engine: agents push requests to a JSONL array, the loop ingests ATLAS, calls ollama, and writes HTML/CSS/XML to `FRONTEND/design_loop/`.

## Public gate

```bash
# from ATLAS root
./launch design_loop init
./launch design_loop push "target name" "design prompt"
./launch design_loop update "target name" "improvement prompt"
./launch design_loop run        # one item
./launch design_loop loop       # daemon
./launch design_loop serve-api  # HTTP API on :7998
```

## HTTP API

- `POST /api/design_loop/push` — push request JSON
- `GET  /api/design_loop/list` — list queue
- `GET  /api/design_loop/status` — queue counts
- `POST /api/design_loop/run` — process next pending item
- `GET  /` — gallery index

## Files

| File | Role |
|------|------|
| `store.py` | JSONL request array (push/list/update) |
| `ingest.py` | Collect ATLAS proxy registry, layout, DCC, git, file tree |
| `prompts.py` | Build local-model prompts; parse html/css/xml blocks |
| `render.py` | Save artifacts + rewrite gallery `index.html` |
| `loop.py` | `tick()` / `run_loop()`; calls ollama via curl |

## Data ingested per request

- `BACKEND/registry/proxy_matrix_registry.json`
- `FRONTEND/navigator/layout_proposal_v3.json`
- `bin/dcc --json status|agents|claims|conflicts`
- `git status --porcelain`
- `git ls-files` (first 200)
- `stores/agent_identities/*.xml` list

## Output layout

`FRONTEND/design_loop/`
- `html/*.html` — full pages linking CSS
- `css/*.css` — companion styles
- `xml/*.xml` — design manifests
- `index.html` — auto-generated gallery

## Environment

```bash
export OLLAMA_URL=http://localhost:11434
export DESIGN_LOOP_MODEL=qwen3.5:0.8b
```

## Rule

If a design surface already exists in `FRONTEND/design_loop/` for a target, an `update` request loads the latest HTML/CSS and prompts the model to **improve** it, not replace it.
