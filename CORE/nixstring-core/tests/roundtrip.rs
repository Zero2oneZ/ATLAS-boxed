//! The contract gate: a journal written by the Python reference store must
//! fold byte-identically in Rust. If this test fails, the two implementations
//! have drifted — do not ship either.

use nixstring_core::{Journal, SlotMeta};

#[test]
fn python_journal_folds_identically() {
    let journal = include_str!("fixtures/python_journal.jsonl");
    let expected: serde_json::Value =
        serde_json::from_str(include_str!("fixtures/expected_fold.json")).unwrap();

    let fold = Journal::fold_text(journal);

    assert_eq!(fold.entries, expected["entries"].as_u64().unwrap() as usize,
               "entry count mismatch");

    let expected_slots: Vec<SlotMeta> = expected["slots"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| SlotMeta {
            service: s["service"].as_str().unwrap().to_string(),
            account: s["account"].as_str().unwrap().to_string(),
            kind: s["kind"].as_str().map(String::from),
            // contract: absent label == empty label (Python emits "", Rust None)
            label: s["label"].as_str().filter(|l| !l.is_empty()).map(String::from),
        })
        .collect();

    assert_eq!(fold.slots, expected_slots, "fold state mismatch");
    assert_eq!(fold.quarantined.len(), expected["quarantined"].as_u64().unwrap() as usize);
}

#[test]
fn tampered_line_quarantines_not_fatals() {
    let journal = include_str!("fixtures/python_journal.jsonl");
    // corrupt the 2nd line's prev_hash — chain breaks exactly there
    let mut lines: Vec<String> = journal.split('\n').map(String::from).collect();
    lines[1] = lines[1].replace("\"prev_hash\":\"", "\"prev_hash\":\"deadbeef");
    let fold = Journal::fold_text(&lines.join("\n"));
    assert!(fold.quarantined.iter().any(|q| q.line == 2));
}
