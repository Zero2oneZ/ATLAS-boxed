//! journal.rs — the append-only JSONL contract.
//!
//! Format of record: BACKEND/logic/secrets_vault/store.py (Python reference).
//! Both implementations MUST fold a journal byte-identically — the roundtrip
//! test is the gate.
//!
//! Rules (ported from the Python docstring):
//!   - one canonical-JSON object per line; canonical = sorted keys, separators (",", ":")
//!   - every entry: { id, parent_id, ts, type, prev_hash, ...type-specific }
//!   - prev_hash = sha256hex(canonical(previous entry)); genesis = "0"*64
//!   - read with split('\n'), NEVER splitlines() (U+2028 lives in JSON strings)
//!   - a torn/garbage/chain-breaking line is QUARANTINED (reported), never fatal
//!   - fold: latest non-revoked `set` per (service, account); labels attach

use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

pub const GENESIS_PREV: &str =
    "0000000000000000000000000000000000000000000000000000000000000000";

/// One journal entry (kept as raw Value so canonical re-serialization is exact).
#[derive(Debug, Clone)]
pub struct Entry {
    pub value: Value,
}

impl Entry {
    pub fn get<'a>(&'a self, k: &str) -> Option<&'a Value> {
        self.value.get(k)
    }
    pub fn type_(&self) -> &str {
        self.get("type").and_then(Value::as_str).unwrap_or("")
    }
    pub fn id(&self) -> &str {
        self.get("id").and_then(Value::as_str).unwrap_or("")
    }
    pub fn hash(&self) -> String {
        hash_value(&self.value)
    }
}

/// Canonical JSON: sorted keys (serde_json's default Map is BTreeMap),
/// compact separators — byte-compatible with Python's
/// json.dumps(obj, sort_keys=True, separators=(",", ":")) for the value shapes
/// this journal carries. NOTE: exotic floats (e.g. 1e-6 vs 1e-06) format
/// differently across the two languages; journal values use plain numbers.
pub fn canonical(v: &Value) -> String {
    // serde_json::to_string on a Value with the default (sorted) Map is already
    // canonical for our shape; walk to be explicit/defensive.
    fn write(v: &Value, out: &mut String) {
        match v {
            Value::Null => out.push_str("null"),
            Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
            Value::Number(n) => out.push_str(&n.to_string()),
            Value::String(s) => out.push_str(&serde_json::to_string(s).unwrap()),
            Value::Array(a) => {
                out.push('[');
                for (i, item) in a.iter().enumerate() {
                    if i > 0 { out.push(','); }
                    write(item, out);
                }
                out.push(']');
            }
            Value::Object(m) => {
                out.push('{');
                let sorted: &Map<String, Value> = m; // BTreeMap-backed by default
                for (i, (k, val)) in sorted.iter().enumerate() {
                    if i > 0 { out.push(','); }
                    out.push_str(&serde_json::to_string(k).unwrap());
                    out.push(':');
                    write(val, out);
                }
                out.push('}');
            }
        }
    }
    let mut s = String::new();
    write(v, &mut s);
    s
}

pub fn hash_value(v: &Value) -> String {
    let mut h = Sha256::new();
    h.update(canonical(v).as_bytes());
    hex(h.finalize())
}

fn hex(b: impl AsRef<[u8]>) -> String {
    b.as_ref().iter().map(|x| format!("{x:02x}")).collect()
}

/// A quarantined line: parse/chain failure, reported, never fatal.
#[derive(Debug, Clone)]
pub struct Quarantine {
    pub line: usize,
    pub error: String,
}

/// One live slot after the fold (metadata only — values stay encrypted).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SlotMeta {
    pub service: String,
    pub account: String,
    pub kind: Option<String>,
    pub label: Option<String>,
}

#[derive(Debug, Default)]
pub struct Fold {
    pub entries: usize,
    pub slots: Vec<SlotMeta>,
    pub quarantined: Vec<Quarantine>,
}

/// The journal reader/folder.
pub struct Journal;

impl Journal {
    /// Read + chain-verify + fold a journal file's text.
    pub fn fold_text(text: &str) -> Fold {
        let mut fold = Fold::default();
        let mut prev_hash = GENESIS_PREV.to_string();
        let mut slots: Map<String, Value> = Map::new(); // "svc\u{1f}acct" -> entry
        let mut labels: Map<String, Value> = Map::new();

        // split('\n'), never splitlines() — U+2028/U+2029 live in JSON strings.
        for (i, line) in text.split('\n').enumerate() {
            if line.trim().is_empty() {
                continue;
            }
            let parsed: Result<Value, _> = serde_json::from_str(line);
            let v = match parsed {
                Ok(v) => v,
                Err(e) => {
                    fold.quarantined.push(Quarantine { line: i + 1, error: e.to_string() });
                    continue;
                }
            };
            let entry = Entry { value: v };
            let claimed = entry.get("prev_hash").and_then(Value::as_str).unwrap_or("");
            if claimed != prev_hash {
                fold.quarantined.push(Quarantine {
                    line: i + 1,
                    error: "prev_hash mismatch".into(),
                });
                continue; // chain position unchanged — next line still anchors to last good
            }
            prev_hash = entry.hash();
            fold.entries += 1;

            match entry.type_() {
                "set" => {
                    let k = slot_key(&entry);
                    if let Some(k) = k { slots.insert(k, entry.value.clone()); }
                }
                "revoke" => {
                    if let Some(k) = slot_key(&entry) { slots.remove(&k); }
                }
                "label" => {
                    if let Some(k) = slot_key(&entry) {
                        let lbl = entry.get("label").cloned().unwrap_or(Value::Null);
                        labels.insert(k, lbl);
                    }
                }
                _ => {} // info, checkpoint — no fold effect
            }
        }

        let mut out: Vec<SlotMeta> = slots.iter().map(|(_k, e)| {
            let svc = e.get("service").and_then(Value::as_str).unwrap_or("").to_string();
            let acct = e.get("account").and_then(Value::as_str).unwrap_or("").to_string();
            let label = labels
                .get(&format!("{svc}\u{1f}{acct}"))
                .and_then(Value::as_str)
                .map(String::from);
            SlotMeta {
                service: svc,
                account: acct,
                kind: e.get("kind").and_then(Value::as_str).map(String::from),
                label,
            }
        }).collect();
        out.sort_by(|a, b| (a.service.as_str(), a.account.as_str()).cmp(&(b.service.as_str(), b.account.as_str())));
        fold.slots = out;
        fold
    }

    pub fn fold_bytes(bytes: &[u8]) -> Fold {
        Self::fold_text(&String::from_utf8_lossy(bytes))
    }
}

fn slot_key(e: &Entry) -> Option<String> {
    let s = e.get("service")?.as_str()?;
    let a = e.get("account")?.as_str()?;
    Some(format!("{s}\u{1f}{a}"))
}
