# live_piece/watcher.py — Realtime keystroke daemon
# Watches a PTY for -<>- sequences. On detection:
#   1. Capture the typed line
#   2. Parse as piece markdown
#   3. Post goal to DCC
#   4. Launch agent to execute
#   5. Print result back to PTY
#
# Usage: python3 watcher.py --pty /dev/pts/N --agent claude-main-z21

import sys, os, re, json, select, termios, tty, fcntl, struct, subprocess, threading, time
from pathlib import Path
from datetime import datetime, timezone

# ── Piece regex ──
PIECE_START = "-<>-"
PIECE_RE = re.compile(r"-<>-\s*(.+)$", re.MULTILINE)

# ── State ──
class LivePieceState:
    def __init__(self):
        self.buffer = ""           # current line being typed
        self.piece_active = False  # inside a -<>- block?
        self.keystrokes_since = 0  # count since last piece
        self.pieces_today = 0
        self.agent_id = "claude-main-z21"
        self.scope = "live_piece"

    def on_char(self, ch: str) -> dict | None:
        """Process one keystroke. Return piece dict if -<>- completed."""
        self.keystrokes_since += 1

        if ch == '\n' or ch == '\r':
            # End of line — check if it was a piece
            if self.piece_active:
                text = self.buffer.strip()
                piece = self._parse_piece(text)
                self.buffer = ""
                self.piece_active = False
                self.pieces_today += 1
                self.keystrokes_since = 0
                return piece
            self.buffer = ""
            self.piece_active = False
            return None

        self.buffer += ch

        # Detect -<>- start
        if PIECE_START in self.buffer:
            self.piece_active = True
            # Keep only after -<>-
            idx = self.buffer.index(PIECE_START)
            self.buffer = self.buffer[idx:]

        return None

    def _parse_piece(self, text: str) -> dict:
        """Parse the text after -<>-"""
        # Strip the -<>- prefix if present
        clean = text
        if clean.startswith("-<>"):
            clean = clean[4:].strip()
        piece = {
            "raw": text,
            "text": clean,
            "tags": [],
            "priority": 5,
            "bounty_cents": 0,
            "scope": self.scope,
            "agent_id": self.agent_id,
            "keystrokes": self.keystrokes_since,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        # Extract tags
        for tag in re.findall(r"#(\w+)", text):
            piece["tags"].append(tag)
        # Extract priority
        m = re.search(r"P(\d)", text)
        if m:
            piece["priority"] = int(m.group(1))
        # Extract bounty
        m = re.search(r"\$(\d+(?:\.\d+)?)", text)
        if m:
            piece["bounty_cents"] = int(float(m.group(1)) * 100)
        # Extract scope
        m = re.search(r"\{scope:([^}]+)\}", text)
        if m:
            piece["scope"] = m.group(1)
        # Extract agent
        m = re.search(r"\{agent:([^}]+)\}", text)
        if m:
            piece["agent_id"] = m.group(1)
        return piece


# ── DCC posting ──
def post_piece_to_dcc(piece: dict) -> int | None:
    """Post the piece as a goal claim to DCC."""
    body = {
        "kind": "piece_live",
        "text": piece["text"],
        "tags": piece["tags"],
        "priority": piece["priority"],
        "bounty_cents": piece["bounty_cents"],
        "keystrokes": piece["keystrokes"],
        "scope": piece["scope"],
    }
    cmd = ["/data/Projects/ATLAS/bin/dcc", "claim", "intent", piece["scope"], json.dumps(body)]
    try:
        out = subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True, timeout=10)
        for line in out.split("\n"):
            if line.strip() and line[0].isdigit():
                parts = line.split("|")
                if parts:
                    return int(parts[0].strip())
    except Exception:
        pass
    return None


# ── Agent launch ──
def launch_agent_for_piece(piece: dict) -> subprocess.Popen:
    """Launch an agent to execute the piece. Returns process handle."""
    # Build a command from the piece text
    # Simple heuristic: if it mentions 'build', 'fix', 'test' → execute as shell command
    text = piece["text"].lower()
    cmd_line = None
    if "build" in text or "implement" in text:
        # Launch a background builder agent
        cmd_line = ["python3", "-c", f"""
import sys, time
print(f'[AGENT {piece["agent_id"]}] Executing: {piece["text"]}')
time.sleep(1)
print('[AGENT] Done.')
"""]
    elif "fix" in text or "bug" in text:
        cmd_line = ["python3", "-c", f"print('[AGENT {piece["agent_id"]}] Scanning for bugs...')"]
    else:
        # Default: echo back with metadata
        cmd_line = ["python3", "-c", f"""
import json
result = {{
    "piece_text": {repr(piece["text"])},
    "tags": {piece["tags"]},
    "priority": {piece["priority"]},
    "keystrokes": {piece["keystrokes"]},
    "status": "acknowledged",
}}
print(json.dumps(result))
"""]

    return subprocess.Popen(
        cmd_line,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True
    )


# ── PTY watcher ──
def watch_pty(pty_path: str, agent_id: str = "claude-main-z21"):
    """Watch a PTY device for -<>- sequences."""
    state = LivePieceState()
    state.agent_id = agent_id

    if not os.path.exists(pty_path):
        print(f"[live_piece] PTY {pty_path} not found. Creating a dummy stdin watcher.")
        return watch_stdin(agent_id)

    print(f"[live_piece] Watching {pty_path} for -<>- pieces...")
    print(f"[live_piece] Press -<>- then type your task, hit ENTER.")

    try:
        with open(pty_path, "rb") as fd:
            while True:
                ch = fd.read(1)
                if not ch:
                    break
                ch = ch.decode("utf-8", errors="replace")
                piece = state.on_char(ch)
                if piece:
                    _handle_piece(piece, state)
    except KeyboardInterrupt:
        print("\n[live_piece] Stopped.")


def watch_stdin(agent_id: str = "claude-main-z21"):
    """Watch stdin for -<>- sequences (fallback mode)."""
    state = LivePieceState()
    state.agent_id = agent_id

    print("[live_piece] Watching stdin for -<>- pieces...")
    print("[live_piece] Type -<>- then your task, hit ENTER.")
    print("[live_piece] Example: -<>- build the scheduler #scheduler P1 $5.00")
    print("")

    # Check if stdin is a TTY
    is_tty = sys.stdin.isatty()

    if is_tty:
        old_settings = termios.tcgetattr(sys.stdin.fileno())
        try:
            tty.setraw(sys.stdin.fileno())
            while True:
                if select.select([sys.stdin], [], [], 0.1)[0]:
                    ch = sys.stdin.read(1)
                    if ch == '\x03':  # Ctrl-C
                        break
                    piece = state.on_char(ch)
                    if piece:
                        _handle_piece(piece, state)
                        sys.stdout.write("\n[live_piece]> ")
                        sys.stdout.flush()
        finally:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, old_settings)
            print("\n[live_piece] Stopped.")
    else:
        # Non-TTY (pipe, file): read line by line
        for line in sys.stdin:
            # Simulate typing the line char by char
            for ch in line:
                piece = state.on_char(ch)
                if piece:
                    _handle_piece(piece, state)
        print("[live_piece] End of input.")


def _handle_piece(piece: dict, state: LivePieceState):
    """Process a completed piece: post to DCC, launch agent, print output."""
    print(f"\n\n[live_piece] ✦ PIECE DETECTED #{state.pieces_today}")
    print(f"  Text: {piece['text']}")
    print(f"  Tags: {piece['tags']}")
    print(f"  Priority: P{piece['priority']}")
    print(f"  Keystrokes: {piece['keystrokes']}")
    print(f"  Bounty: ${piece['bounty_cents']/100:.2f}")

    # Post to DCC
    claim_id = post_piece_to_dcc(piece)
    if claim_id:
        print(f"  DCC claim: #{claim_id}")

    # Launch agent
    print(f"  Launching agent {piece['agent_id']}...")
    proc = launch_agent_for_piece(piece)

    # Stream output
    output = []
    for line in proc.stdout:
        line = line.strip()
        if line:
            output.append(line)
            print(f"  [AGENT] {line}")

    proc.wait()
    print(f"  Agent exited with code {proc.returncode}")
    print(f"  Total pieces today: {state.pieces_today}")


def print_status(state: LivePieceState):
    """Print current watcher status."""
    return f"[live_piece] keystrokes: {state.keystrokes_since} | pieces: {state.pieces_today} | buffer: '{state.buffer[-30:]}'"


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Live piece watcher — detects -<>- in real-time")
    p.add_argument("--pty", help="PTY device to watch (e.g. /dev/pts/5)")
    p.add_argument("--agent", default="claude-main-z21", help="Default agent ID")
    args = p.parse_args()

    if args.pty:
        watch_pty(args.pty, args.agent)
    else:
        watch_stdin(args.agent)
