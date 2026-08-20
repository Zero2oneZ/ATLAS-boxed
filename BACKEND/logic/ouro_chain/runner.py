# ouro_chain/runner.py — Inverted agent→piece flow
# 1. Define agent + jurisdiction + job
# 2. Agent runs, edits files, produces output
# 3. Every change becomes a -<>- piece
# 4. Compiled into historical -<>-<>-<>- chain

import os, sys, json, subprocess, hashlib, difflib, time
from pathlib import Path
from datetime import datetime, timezone
from dataclasses import dataclass, field
from typing import List

CWD = Path("/data/Projects/ATLAS")
CHAINS_DIR = CWD / "stores" / "ouro_chains"

@dataclass
class AgentJob:
    agent_id: str
    jurisdiction: str        # e.g. "BACKEND/logic/guild_hub"
    task: str                # what to do
    model: str = "qwen3.5:0.8b"
    started_at: str = ""
    ended_at: str = ""
    pieces: List[dict] = field(default_factory=list)

@dataclass
class FileSnapshot:
    path: str
    content: str
    mtime: float
    sha256: str

class OuroRunner:
    def __init__(self, job: AgentJob):
        self.job = job
        if not self.job.started_at:
            self.job.started_at = datetime.now(timezone.utc).isoformat()
        self.before_snapshots = {}
        self.after_snapshots = {}
        CHAINS_DIR.mkdir(parents=True, exist_ok=True)

    def _snapshot_dir(self, dir_path: Path) -> dict[str, FileSnapshot]:
        snaps = {}
        if not dir_path.exists():
            return snaps
        for f in dir_path.rglob("*"):
            if f.is_file() and not any(part.startswith(".") for part in f.parts):
                try:
                    text = f.read_text(errors="replace")
                    h = hashlib.sha256(text.encode()).hexdigest()
                    snaps[str(f.relative_to(CWD))] = FileSnapshot(
                        path=str(f.relative_to(CWD)),
                        content=text,
                        mtime=f.stat().st_mtime,
                        sha256=h
                    )
                except Exception:
                    pass
        return snaps

    def capture_before(self):
        target = CWD / self.job.jurisdiction
        self.before_snapshots = self._snapshot_dir(target)
        print(f"[ouro] Captured {len(self.before_snapshots)} files before run")

    def capture_after(self):
        target = CWD / self.job.jurisdiction
        self.after_snapshots = self._snapshot_dir(target)
        print(f"[ouro] Captured {len(self.after_snapshots)} files after run")

    def diff_to_pieces(self) -> List[dict]:
        pieces = []
        all_paths = set(self.before_snapshots.keys()) | set(self.after_snapshots.keys())

        for path in sorted(all_paths):
            before = self.before_snapshots.get(path)
            after = self.after_snapshots.get(path)

            if not before and after:
                # CREATED
                lines = after.content.splitlines()
                context = "\n".join(lines[:5]) + ("\n..." if len(lines) > 5 else "")
                pieces.append({
                    "kind": "created",
                    "file": path,
                    "sha256": after.sha256,
                    "lines": len(lines),
                    "context": context,
                })

            elif before and not after:
                # DELETED
                pieces.append({
                    "kind": "deleted",
                    "file": path,
                    "sha256_before": before.sha256,
                    "lines_before": len(before.content.splitlines()),
                })

            elif before and after and before.sha256 != after.sha256:
                # MODIFIED — compute unified diff
                before_lines = before.content.splitlines()
                after_lines = after.content.splitlines()
                diff = list(difflib.unified_diff(
                    before_lines, after_lines,
                    fromfile=f"a/{path}", tofile=f"b/{path}",
                    lineterm=""
                ))
                pieces.append({
                    "kind": "modified",
                    "file": path,
                    "sha256_before": before.sha256,
                    "sha256_after": after.sha256,
                    "lines_added": len([l for l in diff if l.startswith("+") and not l.startswith("+++")]),
                    "lines_removed": len([l for l in diff if l.startswith("-") and not l.startswith("---")]),
                    "diff": "\n".join(diff[:20]) + ("\n..." if len(diff) > 20 else ""),
                })

        return pieces

    def run(self, command: List[str]) -> subprocess.CompletedProcess:
        """Run the agent command, streaming output into pieces."""
        print(f"[ouro] Running: {' '.join(command)}")
        start = time.time()

        proc = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            cwd=str(CWD)
        )

        stdout_lines = []
        for line in proc.stdout:
            line_stripped = line.rstrip()
            if line_stripped:
                stdout_lines.append(line_stripped)
                print(f"  [AGENT] {line_stripped}")

        proc.wait()
        elapsed = time.time() - start

        self.job.ended_at = datetime.now(timezone.utc).isoformat()

        # Capture file changes
        self.capture_after()
        file_pieces = self.diff_to_pieces()

        # Build the job pieces
        self.job.pieces = [
            {
                "kind": "job_start",
                "agent_id": self.job.agent_id,
                "jurisdiction": self.job.jurisdiction,
                "task": self.job.task,
                "model": self.job.model,
                "started_at": self.job.started_at,
            },
            {
                "kind": "stdout",
                "lines": len(stdout_lines),
                "output": "\n".join(stdout_lines[-50:]),  # last 50 lines
                "exit_code": proc.returncode,
                "elapsed_seconds": round(elapsed, 2),
            },
            *file_pieces,
            {
                "kind": "job_end",
                "ended_at": self.job.ended_at,
                "files_changed": len(file_pieces),
                "exit_code": proc.returncode,
            },
        ]

        return proc

    def compile_chain(self) -> str:
        """Render the job as -<>-<>-<>- historical markdown."""
        lines = [
            f"# Ouro Chain — {self.job.agent_id}",
            f"",
            f"**Jurisdiction:** `{self.job.jurisdiction}`  ",
            f"**Task:** {self.job.task}  ",
            f"**Model:** {self.job.model}  ",
            f"**Started:** {self.job.started_at}  ",
            f"**Ended:** {self.job.ended_at}  ",
            f"",
            f"---",
            f"",
        ]

        for i, piece in enumerate(self.job.pieces, 1):
            lines.append(f"-<>- Piece {i} — {piece['kind'].upper()}")
            lines.append("")

            if piece["kind"] == "job_start":
                lines.append(f"```yaml")
                lines.append(f"agent: {piece['agent_id']}")
                lines.append(f"jurisdiction: {piece['jurisdiction']}")
                lines.append(f"task: {piece['task']}")
                lines.append(f"model: {piece['model']}")
                lines.append(f"```")

            elif piece["kind"] == "stdout":
                lines.append(f"```")
                lines.append(piece["output"])
                lines.append(f"```")
                lines.append(f"_Exit code: {piece['exit_code']} | Lines: {piece['lines']} | Elapsed: {piece['elapsed_seconds']}s_")

            elif piece["kind"] == "created":
                lines.append(f"**Created:** `{piece['file']}`")
                lines.append(f"- Lines: {piece['lines']}")
                lines.append(f"- SHA256: `{piece['sha256'][:16]}`")
                lines.append(f"```")
                lines.append(piece["context"])
                lines.append(f"```")

            elif piece["kind"] == "deleted":
                lines.append(f"**Deleted:** `{piece['file']}`")
                lines.append(f"- Was {piece['lines_before']} lines")
                lines.append(f"- SHA256: `{piece['sha256_before'][:16]}`")

            elif piece["kind"] == "modified":
                lines.append(f"**Modified:** `{piece['file']}`")
                lines.append(f"- +{piece['lines_added']} / -{piece['lines_removed']} lines")
                lines.append(f"- SHA256: `{piece['sha256_before'][:16]}` → `{piece['sha256_after'][:16]}`")
                lines.append(f"```diff")
                lines.append(piece["diff"])
                lines.append(f"```")

            elif piece["kind"] == "job_end":
                lines.append(f"**Job complete.**")
                lines.append(f"- Files changed: {piece['files_changed']}")
                lines.append(f"- Exit code: {piece['exit_code']}")

            lines.append("")
            lines.append("---")
            lines.append("")

        return "\n".join(lines)

    def compile_svg(self) -> str:
        """Render the job as SVG·.bb typed-layer document."""
        try:
            from svg_emit import emit_interactive_svg
        except ImportError:
            sys.path.insert(0, str(Path(__file__).parent))
            from svg_emit import emit_interactive_svg
        return emit_interactive_svg(self.job.pieces, chain_id=self.job.agent_id)

    def save_svg(self) -> Path:
        """Save the SVG chain to stores/ouro_chains/."""
        svg = self.compile_svg()
        ts = self.job.started_at.replace(":", "-").replace(".", "-")
        fname = f"{self.job.agent_id}_{ts}_ouro_chain.svg"
        fpath = CHAINS_DIR / fname
        fpath.write_text(svg)
        return fpath

    def save_chain(self) -> Path:
        """Save the compiled chain to stores/ouro_chains/."""
        md = self.compile_chain()
        ts = self.job.started_at.replace(":", "-").replace(".", "-")
        fname = f"{self.job.agent_id}_{ts}_ouro_chain.md"
        fpath = CHAINS_DIR / fname
        fpath.write_text(md)
        return fpath


def launch_job(agent_id: str, jurisdiction: str, task: str, command: List[str], model: str = "qwen3.5:0.8b") -> Path:
    """One-shot: define job → run → capture → save chain."""
    job = AgentJob(agent_id=agent_id, jurisdiction=jurisdiction, task=task, model=model)
    runner = OuroRunner(job)
    runner.capture_before()
    runner.run(command)
    path = runner.save_chain()
    print(f"[ouro] Chain saved: {path}")
    return path
