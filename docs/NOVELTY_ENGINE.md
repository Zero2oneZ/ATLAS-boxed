# THE NOVELTY ENGINE — similarity × cryptography × credit
*2026-08-19 · Tom: "similarity should be measurable against novelty — good creators get credit, knowledge is passed and accessible to all, but an encouraging environment to build. RAG meets cryptography meets security meets creator economy meets watermarking. The answer lies in the tau harness — the way chats and work hash into JSONL."*

---

## 0. The one idea

**Because every work is hashed into the append-only journal, novelty is a
measurement, not a judgment.** A new work's embedding is compared against the
embedded corpus of everything already chained. The distance IS the novelty
score. Credit flows to originators because copies are detectable; knowledge
stays open because reading isn't copying.

This completes the BitwizeX whitepaper's oldest claim — *"Proof-of-Novelty
replaces proof-of-work. A determined outcome is a bitflip, cached, H=0"* —
with the actual instrument.

## 1. The pipeline (every work, on entry)

```
work lands (artifact, .bb program, media, text)
  → hash     (genesis chain — provenance, the "when/who")
  → embed    (nomic-embed, local — the "what it is")
  → watermark (artifact layer — the "prove it's yours")
  → novelty  = 1 − max cosine similarity to the existing corpus
```

Four stores, four jobs, one entry:

| store | tech | job |
|---|---|---|
| chain | genesis_chain / STATE.bb | provenance: who, when, derived-from |
| vectors | nomic-embed (local ollama, already running) | similarity: what it resembles |
| artifact | pluggable SVG layer | watermark: proof of ownership |
| ledger | droplet mirror | the public record of novelty scores |

## 2. Novelty is measurable because the corpus is a chain

The tau insight, applied: the harness showed every work session as hashed JSONL.
Our version — every artifact, every .bb program, every media output lands in
STATE.bb lanes. So the corpus isn't a scrape; it's the platform's own memory.

- `novelty(w) = 1 − max_sim(embedding(w), corpus)` — *amended by §2a: this is
  the semantic axis only. The composite score is per-axis (semantic ·
  structural · purpose); root similarity (language/medium/format) carries
  ~zero weight. A copy is only a copy when EVERY axis matches.*
- A re-upload of someone's artifact: similarity ≈ 1.0 → novelty ≈ 0 → no
  credit, and the chain shows the original's earlier timestamp.
- A genuine fork that adds: similarity 0.6–0.8 → partial novelty, and the
  chain records the derivation edge (credit splits toward the origin).
- A new thing: similarity < 0.5 → high novelty → full credit.

**Derivation is honored, not punished** — the chain records "came from X,"
and the novelty score is the *delta*, not the clone-penalty. Building on
others is the encouraged path; copying without delta is the dead one.

## 2a. Rooted-similar is NOT the verdict (2026-08-19 amendment)

**A todo app is not PyTorch. Both are Python.** Sharing a root — the language,
the medium, the format, the toolchain — never destroys a work's claim to
novelty. The engine must not collapse "built with the same stuff" into "the
same work."

| root similarity (weak signal) | individual difference (strong signal) |
|---|---|
| both Python | what the program DOES |
| both bitmaps | what the image SHOWS |
| both whitepapers | what the paper ARGUES |
| both HTML animations | what the animation IS |
| both .bb DAGs with similar shape | the problem the build SOLVES |

So the engine judges **individuals**, on axes, never on root alone:

1. **Root is context, not evidence.** Medium/format/language/toolchain are
   recorded (they're provenance facts) but carry ~zero novelty weight. Two
   whitepapers on AI are not the same paper; two bitmaps are not the same
   picture.
2. **Novelty is judged per-axis, then composed.** Semantic (what it says),
   structural (how it's built), and *purpose* (what it's FOR — the problem it
   solves, the audience it serves) are separate axes. A work that shares root
   AND shape can still be maximally novel on purpose. Todo-app vs PyTorch is a
   purpose-axis blowout regardless of shared Python.
3. **The floor case:** only a work similar on EVERY axis — same purpose, same
   content, same structure — reads as a copy. And even then the chain checks
   provenance before credit moves (the re-upload of your own work is not
   plagiarism; timestamp is the tiebreak).
4. **Anti-gaming by construction:** because root doesn't count, nobody can
   farm novelty by re-skinning (new format ≠ new work), and nobody loses
   novelty for using the same tools as a giant.

*Amendment rationale (Tom): "python maybe python but a todo app isn't pytorch —
a picture or an HTML animation or a whitepaper on AI may be just a paper or a
bitmap, but these need the ability to be judged as individuals."*

## 3. Moderation (the keep-them-off-my-shit layer)

Hard line, built into the same rails:

- **Reports are chain events.** A flag lands as a signed claim; governance
  (BWZX vote, per GOVERNANCE_FRAME) reviews; a freeze is a ratchet-logged
  governance action. No silent deletions — the chain shows what was frozen
  and why.
- **Similarity aids safety**: known-bad content hashes + embeddings form a
  denylist corpus; near-matches auto-flag for review before publication.
  CSAM-class material is hash-matched (PhotoDNA-style), reported to NCMEC,
  and never touches the ledger — it is refused at the gate, not stored.
- **Device identity is real**: the genesis chain binds accounts to hardware
  histories, so ban-evasion by fresh-account costs a fresh *chain*, and
  chain-age is a trust signal moderators can weigh.

## 4. The .bb angle (decentralized build structure)

Builds are .bb programs — and .bb programs are comparable structurally, not
just by embedding: same DAG shape = same build. So similarity has two axes:
semantic (embedding) and structural (graph hash of the .bb). A build that
repackages someone's DAG with renamed labels trips the structural axis even
if the text is rewritten.

"People get the compute and options they deserve" — the router (droplet
compute) can weight by this: high-novelty builders earn routing priority;
that's the attention-allocation claim from the whitepaper made mechanical.

## 5. What this makes true

1. **Good creators get credit** — novelty score + chain timestamp = provable
   primacy; derivation edges share credit backward.
2. **Knowledge is passed and accessible** — the corpus is queryable by
   everyone (RAG over the platform's own work); reading costs nothing.
3. **Copying is worthless** — copies score ~0 novelty and route credit to
   the origin instead.
4. **Bad actors are kept off** — denylist matching at the gate, chain-bound
   identity against evasion, governance-visible moderation.

## 6. What exists vs what's new

| piece | state |
|---|---|
| embedding model (nomic-embed) | **running** in the fleet (ollama) |
| the chain | **built** (genesis_chain, tested) |
| artifact watermark layer | **spec'd** (pluggable SVG) |
| the corpus to compare against | **accumulating** (STATE.bb lanes, recordings, media) |
| novelty scoring pass | **new** — `BACKEND/logic/novelty/score.py` |
| structural .bb compare | **new** — graph-hash over the DAG |
| denylist gate at publish | **new** — moderation pre-check |
| governance freeze action | **new** — BWZX governance event on the ledger |

## 7. Build order

1. `novelty/score.py` — embed on entry, cosine vs corpus, write score to the
   artifact's ledger link (small, local, testable)
2. publish-gate denylist check (hash match first, embedding near-match second)
3. derivation edges in the chain (fork-of recorded at mint)
4. router priority weighting by novelty history
5. governance freeze wiring

*The chain remembers who was first. The embedding remembers what's similar.
Novelty is the difference between them, measured.*
