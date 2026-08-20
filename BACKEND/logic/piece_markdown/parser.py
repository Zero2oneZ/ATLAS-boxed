# piece_markdown/parser.py — The `-<>-` task builder markdown
# Every `-<>-` line is a portable thought-chunk that becomes a DCC claim.
# No GUI. Just markdown → DCC.

import re, json, hashlib
from pathlib import Path
from datetime import datetime, timezone

# ── Regex for -<>- syntax ──
PIECE_RE = re.compile(r"^\s*-<>-\s*(.+)$", re.MULTILINE)
META_RE = re.compile(r"\{([^}]+)\}")  # {key:value} inline metadata
TAG_RE = re.compile(r"#(\w+)")       # #tag inline tags
BOUNTY_RE = re.compile(r"\$(\d+(?:\.\d+)?)")  # $5.00 bounty
PRIORITY_RE = re.compile(r"P(\d)")   # P1-P9 priority


def parse_piece_line(line: str) -> dict:
    """Parse a single `-<>-` line into a structured piece."""
    # Strip the -<>- prefix
    text = line.strip()
    if text.startswith("-<>-"):
        text = text[4:].strip()

    piece = {
        "text": text,
        "tags": [],
        "meta": {},
        "bounty_cents": 0,
        "priority": 5,
        "kind": "goal",  # goal | contradiction | pattern | bounty | note
        "scope": "",
        "agent_id": "",
    }

    # Extract #tags
    for tag in TAG_RE.findall(text):
        piece["tags"].append(tag)
    text = TAG_RE.sub("", text).strip()

    # Extract {key:value} metadata
    for meta in META_RE.findall(text):
        if ":" in meta:
            k, v = meta.split(":", 1)
            piece["meta"][k.strip()] = v.strip()
        else:
            piece["meta"][meta.strip()] = True
    text = META_RE.sub("", text).strip()

    # Extract $bounty
    for b in BOUNTY_RE.findall(text):
        piece["bounty_cents"] = int(float(b) * 100)
    text = BOUNTY_RE.sub("", text).strip()

    # Extract P1-P9 priority
    for p in PRIORITY_RE.findall(text):
        piece["priority"] = int(p)
    text = PRIORITY_RE.sub("", text).strip()

    # Determine kind from meta or text cues
    if "conflict" in piece["meta"] or "vs" in text.lower() or "contradiction" in text.lower():
        piece["kind"] = "contradiction"
    elif "pattern" in piece["meta"] or "standard" in text.lower():
        piece["kind"] = "pattern"
    elif "bounty" in piece["meta"] or piece["bounty_cents"] > 0:
        piece["kind"] = "bounty"
    elif "note" in piece["meta"] or "—" in text:
        piece["kind"] = "note"

    # Scope from meta or tags
    piece["scope"] = piece["meta"].get("scope", piece["meta"].get("s", ""))
    piece["agent_id"] = piece["meta"].get("agent", piece["meta"].get("a", ""))

    # Clean text
    piece["text"] = text
    return piece


def parse_markdown(md_text: str) -> list[dict]:
    """Parse a full markdown document, extract all -<>- pieces."""
    pieces = []
    for match in PIECE_RE.finditer(md_text):
        piece = parse_piece_line(match.group(0))
        piece["line_no"] = md_text[:match.start()].count("\n") + 1
        piece["hash"] = hashlib.sha256(match.group(1).encode()).hexdigest()[:12]
        pieces.append(piece)
    return pieces


def parse_file(path: Path | str) -> list[dict]:
    """Read a .md file and parse all -<>- pieces."""
    p = Path(path)
    if not p.exists():
        return []
    return parse_markdown(p.read_text())


def pieces_to_goals(pieces: list[dict], default_agent: str = "claude-main-z21") -> list[dict]:
    """Convert parsed pieces to agent_goals format."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent / "agent_goals"))
    import store

    goals = []
    for piece in pieces:
        if piece["kind"] == "goal":
            gid = store.post_goal(
                agent_id=piece.get("agent_id") or default_agent,
                title=piece["text"],
                description=f"From piece markdown line {piece['line_no']} hash {piece['hash']}",
                tags=piece["tags"],
                scope=piece["scope"] or "piece_markdown",
                priority=piece["priority"],
                bounty_cents=piece["bounty_cents"]
            )
            goals.append({"goal_id": gid, "piece": piece})
        elif piece["kind"] == "contradiction":
            # Post as a goal with contradiction tag — expansion_scan will catch it
            gid = store.post_goal(
                agent_id=piece.get("agent_id") or default_agent,
                title=f"[CONFLICT] {piece['text']}",
                description=f"Contradiction piece from markdown",
                tags=piece["tags"] + ["contradiction"],
                scope=piece["scope"] or "piece_markdown",
                priority=max(1, piece["priority"] - 2),
                bounty_cents=piece["bounty_cents"] or 500
            )
            goals.append({"goal_id": gid, "piece": piece, "kind": "contradiction"})
    return goals


def compile_pieces_to_md(pieces: list[dict]) -> str:
    """Reverse: render pieces back to canonical markdown."""
    lines = ["# Piece Markdown — Agent Task Builder", ""]
    for p in pieces:
        line = "-<>- " + p["text"]
        if p["tags"]:
            line += " " + " ".join(f"#{t}" for t in p["tags"])
        if p["bounty_cents"]:
            line += f" ${p['bounty_cents']/100:.2f}"
        if p["priority"] != 5:
            line += f" P{p['priority']}"
        if p["meta"]:
            for k, v in p["meta"].items():
                line += f" {{{k}:{v}}}"
        lines.append(line)
    lines.append("")
    lines.append(f"_Generated: {datetime.now(timezone.utc).isoformat()}_")
    return "\n".join(lines)


def scan_piece_directory(dir_path: Path | str = "/data/Projects/ATLAS/PIECES") -> list[dict]:
    """Scan a directory for .piece.md files and parse all pieces."""
    d = Path(dir_path)
    if not d.exists():
        d.mkdir(parents=True, exist_ok=True)
    all_pieces = []
    for f in sorted(d.glob("*.piece.md")):
        pieces = parse_file(f)
        for p in pieces:
            p["source_file"] = str(f.name)
        all_pieces.extend(pieces)
    return all_pieces
