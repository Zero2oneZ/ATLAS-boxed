"""cascade_drive.claude_spawner — Spawn and monitor Claude Code CLI sessions.

Non-interactive execution of the `claude` CLI (Anthropic's Claude Code),
with process group tracking, concurrency limits, git branch safety,
and structured log storage.

Rules:
- Max 3 concurrent claude processes (env CLAUDE_MAX_CONCURRENT, default 3).
- Every session gets its own git branch: cascade/{task_id}.
- Never touches main. Merge is human-gated.
- 10-minute default timeout. SIGTERM → SIGKILL after 30s grace.
- stdout/stderr written to stores/claude_sessions/{task_id}/.
"""
from __future__ import annotations
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
STORE = ATLAS / "stores" / "claude_sessions"
CLAUDE_BIN = os.environ.get("CLAUDE_BIN", "/home/tom/.local/bin/claude")
MAX_CONCURRENT = int(os.environ.get("CLAUDE_MAX_CONCURRENT", "3"))
DEFAULT_TIMEOUT = int(os.environ.get("CLAUDE_TIMEOUT", "600"))  # seconds
KILL_GRACE = 30

# Import drive.index for session tracking
from . import index


def _ts() -> str:
    return str(int(time.time()))


def _session_dir(task_id: str) -> Path:
    d = STORE / task_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _git_branch_exists(branch: str, cwd: Path) -> bool:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", branch],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result.returncode == 0
    except Exception:
        return False


def _git_ensure_branch(task_id: str, cwd: Path) -> str:
    """Ensure cascade/{task_id} branch exists and is checked out.
    Returns the branch name."""
    branch = f"cascade/{task_id}"
    # Check if we're in a git repo
    git_dir = cwd / ".git"
    if not git_dir.exists():
        return branch  # no git safety possible; caller logs warning

    # Stash any uncommitted changes on current branch before switching
    subprocess.run(
        ["git", "stash", "push", "-m", f"cascade-auto-stash-{task_id}"],
        cwd=str(cwd),
        capture_output=True,
        timeout=10,
    )

    if not _git_branch_exists(branch, cwd):
        subprocess.run(
            ["git", "checkout", "-b", branch],
            cwd=str(cwd),
            capture_output=True,
            timeout=10,
        )
    else:
        subprocess.run(
            ["git", "checkout", branch],
            cwd=str(cwd),
            capture_output=True,
            timeout=10,
        )
    return branch


def _count_running() -> int:
    """Count currently running claude processes by polling session records."""
    rows = index.query_sessions(status="running")
    alive = 0
    for row in rows:
        pid = row.get("pid")
        if pid and _is_alive(int(pid)):
            alive += 1
        else:
            # Stale record
            index.update_session_status(row["session_id"], "unknown", note="pid died unseen")
    return alive


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def spawn(task_id: str, prompt: str, cwd: str | None = None,
          model: str | None = None, branch: str | None = None,
          max_tokens: int = 128000, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Spawn a claude CLI session for a task.

    Returns immediately with session metadata. The process runs in background.
    Caller should poll list_sessions() or read the log files.

    Model (2026-08-02): explicit arg → CLAUDE_SPAWN_MODEL env →
    "claude-sonnet-5". An ollama-style model id (contains ":", e.g.
    kimi-k2.6:cloud) routes through the local ollama daemon's Anthropic shim
    (http://localhost:11434/v1/messages) via ANTHROPIC_* env — the daemon
    holds the ollama-cloud key, so the shim token is a formality.
    """
    model = model or os.environ.get("CLAUDE_SPAWN_MODEL") or "claude-sonnet-5"
    workdir = Path(cwd) if cwd else ATLAS
    session_dir = _session_dir(task_id)
    stdout_path = session_dir / "stdout.log"
    stderr_path = session_dir / "stderr.log"
    meta_path = session_dir / "meta.json"

    # Git branch safety
    actual_branch = branch or _git_ensure_branch(task_id, workdir)

    # Concurrency gate: if at max, block with FIFO (simple loop)
    waited = 0
    while _count_running() >= MAX_CONCURRENT:
        time.sleep(1)
        waited += 1
        if waited > 300:  # cap wait at 5 minutes
            return {
                "ok": False,
                "error": f"Concurrency gate timeout: {MAX_CONCURRENT} claude sessions already running for >5min",
                "task_id": task_id,
            }

    # Build command
    # claude --print -p "prompt" --model MODEL --allow-dangerously-skip-permissions
    # Note: --print outputs to stdout. -p is the prompt flag.
    # We use --print for non-interactive mode.
    cmd = [
        CLAUDE_BIN,
        "--print",
        "-p", prompt,
        "--model", model,
        "--allow-dangerously-skip-permissions",
    ]

    # Add allowed directories (cwd and ATLAS)
    cmd += ["--add-dir", str(workdir), "--add-dir", str(ATLAS)]

    # Write meta before spawn
    meta = {
        "task_id": task_id,
        "model": model,
        "branch": actual_branch,
        "cwd": str(workdir),
        "started_at": _ts(),
        "cmd": cmd,
    }
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)

    # ollama-style model ids ride the daemon's Anthropic shim; real Anthropic
    # models keep the default environment (and its real keys).
    env = None
    if ":" in model:
        env = {**os.environ,
               "ANTHROPIC_BASE_URL": os.environ.get("OLLAMA_SHIM_URL", "http://localhost:11434"),
               "ANTHROPIC_AUTH_TOKEN": os.environ.get("OLLAMA_SHIM_TOKEN", "ollama-local"),
               "ANTHROPIC_MODEL": model}

    # Spawn with process group so we can kill the whole tree
    try:
        with open(stdout_path, "w", encoding="utf-8") as out_f:
            with open(stderr_path, "w", encoding="utf-8") as err_f:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(workdir),
                    env=env,
                    stdout=out_f,
                    stderr=err_f,
                    start_new_session=True,  # new process group for clean kill
                )
    except Exception as e:
        index.upsert_session(task_id, pid=0, model=model, status="error",
                             branch=actual_branch, log_path=str(session_dir),
                             started_at=meta["started_at"])
        return {"ok": False, "error": str(e), "task_id": task_id}

    pid = proc.pid
    index.upsert_session(task_id, pid=pid, model=model, status="running",
                         branch=actual_branch, log_path=str(session_dir),
                         started_at=meta["started_at"])

    # Best-effort DCC claim
    try:
        import subprocess as sp
        body = json.dumps({"task_id": task_id, "model": model, "branch": actual_branch, "pid": pid})
        sp.run(
            ["bin/dcc", "claim", "intent", f"cascade/{task_id}", body],
            cwd=str(ATLAS),
            capture_output=True,
            timeout=10,
        )
    except Exception:
        pass

    # Start a lightweight watcher thread (non-blocking) to reap the process
    import threading
    def _watcher():
        try:
            proc.wait(timeout=timeout)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            # SIGTERM the process group
            try:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
            except Exception:
                pass
            try:
                proc.wait(timeout=KILL_GRACE)
                rc = proc.returncode
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
                except Exception:
                    pass
                rc = -9
        # Update index
        finished = _ts()
        status = "done" if rc == 0 else "error"
        index.update_session_status(task_id, status, note=f"exit_code={rc}")
        # Write exit meta
        meta["finished_at"] = finished
        meta["exit_code"] = rc
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)

    threading.Thread(target=_watcher, daemon=True).start()

    return {
        "ok": True,
        "task_id": task_id,
        "pid": pid,
        "model": model,
        "branch": actual_branch,
        "log_dir": str(session_dir),
        "stdout": str(stdout_path),
        "stderr": str(stderr_path),
        "status": "running",
    }


def list_sessions(active_only: bool = True) -> list[dict[str, Any]]:
    """Return session records from index + live pid check."""
    rows = index.query_sessions(status="running" if active_only else None)
    out: list[dict] = []
    for row in rows:
        pid = row.get("pid")
        alive = bool(pid and _is_alive(int(pid)))
        d = dict(row)
        d["alive"] = alive
        # If index says running but pid is dead, mark discrepancy
        if d.get("status") == "running" and not alive:
            d["status"] = "unknown"
        out.append(d)
    return out


def kill_session(task_id: str) -> bool:
    """SIGTERM a running session. Returns True if signal sent."""
    rows = index.query_sessions(status="running")
    target = None
    for r in rows:
        if r["session_id"] == task_id:
            target = r
            break
    if not target:
        return False
    pid = target.get("pid")
    if not pid:
        return False
    try:
        os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
        index.update_session_status(task_id, "killed", note="SIGTERM from kill_session")
        return True
    except Exception:
        return False


def read_output(task_id: str, tail_lines: int = 200) -> dict[str, Any]:
    """Read stdout/stderr for a session."""
    session_dir = _session_dir(task_id)
    stdout_path = session_dir / "stdout.log"
    stderr_path = session_dir / "stderr.log"
    meta_path = session_dir / "meta.json"
    out: dict[str, Any] = {"task_id": task_id, "stdout": "", "stderr": "", "meta": {}}
    if stdout_path.exists():
        lines = stdout_path.read_text(encoding="utf-8", errors="replace").splitlines()
        out["stdout"] = "\n".join(lines[-tail_lines:])
        out["stdout_lines"] = len(lines)
    if stderr_path.exists():
        lines = stderr_path.read_text(encoding="utf-8", errors="replace").splitlines()
        out["stderr"] = "\n".join(lines[-tail_lines:])
        out["stderr_lines"] = len(lines)
    if meta_path.exists():
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                out["meta"] = json.load(f)
        except Exception:
            pass
    return out


def wait_for_session(task_id: str, timeout: int = DEFAULT_TIMEOUT, poll_interval: float = 2.0) -> dict[str, Any]:
    """Block until a session finishes or timeout expires.
    Returns the final output dict."""
    start = time.time()
    while True:
        elapsed = time.time() - start
        if elapsed > timeout:
            # Timeout — try to kill
            kill_session(task_id)
            return {"ok": False, "error": f"timeout after {timeout}s", "task_id": task_id}
        # Check index status
        rows = index.query_sessions(status=None, limit=1)
        row = None
        for r in rows:
            if r["session_id"] == task_id:
                row = r
                break
        if row and row.get("status") in ("done", "error", "killed"):
            out = read_output(task_id)
            out["ok"] = row["status"] == "done"
            out["status"] = row["status"]
            return out
        time.sleep(poll_interval)
