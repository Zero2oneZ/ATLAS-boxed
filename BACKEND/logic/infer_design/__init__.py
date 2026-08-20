"""infer_design — the one inference→design backend.

All LLM→design/GUI generation in ATLAS routes through here:
  - template instantiate overview writer (bin/server.py)
  - research editor section inference (bin/server.py /api/research/section/infer)
  - design_loop (BACKEND/logic/design_loop/loop.py)
  - gui_behavior suggest (BACKEND/logic/gui_behavior/suggest.py)

Transport note (deliberate): calls go DIRECT to the ollama daemon's
/api/generate. The GPU governor (:11430/route) cannot express system prompts,
format:"json", think:false, or num_predict — every existing consumer already
talks to the daemon directly for exactly this reason. Set
INFER_DESIGN_GOVERNOR=1 to try the governor first for plain text calls.

Free-local default: no cloud providers here. Cloud stays behind server.py's
llm()/keychain path, untouched.
"""
from . import gateway, jobs, adapters  # noqa: F401
