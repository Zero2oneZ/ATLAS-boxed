//! nixstring-core — the sovereign client core.
//!
//! The trust-critical layer that runs on every client (desktop sidecar,
//! Android via UniFFI, iOS via UniFFI, web via WASM). Composes the gently
//! chain/vault crates; owns the JOURNAL FORMAT contract that the Python
//! reference implementation (ATLAS BACKEND/logic/secrets_vault) also writes.
//!
//! The journal is the compat contract: both languages must fold a journal
//! byte-identically. tests/roundtrip.rs is the gate.

pub mod journal;

pub use journal::{Entry, Fold, Journal, Quarantine, SlotMeta};
