//! nixstring_transformer
//!
//! SVG/XML animation transformer that drives the ATLAS WebDriver cycle.
//! Owns sandbox tabs, duplicates them, rotates boolean state recursively,
//! and produces training data for the renderer acceleration pipeline.
//!
//! Architecture:
//!   Orchestrator → WebDriverCycle → SandboxManager → TabPool
//!                            ↓
//!                    SvgAnimator → LayerCompositor
//!                            ↓
//!                      Trainer → DatasetEmitter

pub mod svg_animator;
pub mod webdriver_cycle;
pub mod sandbox;
pub mod trainer;
pub mod layer;
pub mod bool_rotator;

use anyhow::Result;
use parking_lot::Mutex;
use std::sync::Arc;

/// Emit a structured tag for the nixi_div layer.
/// Prints JSON to stderr; captured by the smart browser store as `chunk_type: 'rust_event'`.
fn emit_tag(name: &str, payload: &serde_json::Value) {
    eprintln!("[nixstring-tag] {}", serde_json::json!({"tag": name, "payload": payload}));
}

/// Global transformer handle. Thread-safe, clonable.
#[derive(Clone)]
pub struct Transformer {
    inner: Arc<Mutex<TransformerState>>,
}

#[derive(Default)]
struct TransformerState {
    active: bool,
    cycle_count: u64,
    sandbox_tab_count: usize,
    last_error: Option<String>,
}

impl Transformer {
    pub fn new() -> Self {
        Self {
            inner: Arc::new(Mutex::new(TransformerState::default())),
        }
    }

    /// Start the recursive boolean rotation + WebDriver cycle.
    pub fn start(&self) {
        let mut st = self.inner.lock();
        st.active = true;
        st.cycle_count = 0;
        drop(st);

        let clone = self.clone();
        std::thread::spawn(move || {
            let rt = tokio::runtime::Runtime::new().expect("tokio runtime");
            rt.block_on(async {
                clone.run_cycle().await;
            });
        });
    }

    pub fn stop(&self) {
        self.inner.lock().active = false;
    }

    pub fn is_active(&self) -> bool {
        self.inner.lock().active
    }

    pub fn stats(&self) -> TransformerStats {
        let st = self.inner.lock();
        TransformerStats {
            active: st.active,
            cycle_count: st.cycle_count,
            sandbox_tab_count: st.sandbox_tab_count,
            last_error: st.last_error.clone(),
        }
    }

    async fn run_cycle(&self) {
        let animator = svg_animator::SvgAnimator::new();
        let mut rotator = bool_rotator::BoolRotator::new(true);
        let out_path = "/data/Projects/ATLAS/EXPERIMENTAL_WEBBROSWSER/shell/renderer/tornado.svg";

        loop {
            if !self.is_active() {
                break;
            }

            // Recursive boolean rotation until stop signal
            rotator.rotate();
            let phase = rotator.current();
            let cycle_count = self.inner.lock().cycle_count;

            // Build and write SVG — the ONLY output. No tabs. No bridge.
            let svg = animator.build_frame(phase, cycle_count);
            let svg_bytes = svg.len();
            match tokio::fs::write(out_path, &svg).await {
                Ok(_) => {
                    emit_tag("rust.svg.generated", &serde_json::json!({
                        "path": out_path,
                        "bytes": svg_bytes,
                        "cycle": cycle_count,
                        "phase": phase
                    }));
                }
                Err(e) => {
                    emit_tag("rust.error.svg_write", &serde_json::json!({"path": out_path, "reason": e.to_string()}));
                    self.inner.lock().last_error = Some(format!("svg write: {}", e));
                }
            }

            // Update stats
            {
                let mut st = self.inner.lock();
                st.cycle_count += 1;
                emit_tag("rust.cycle.complete", &serde_json::json!({
                    "cycle": st.cycle_count,
                    "phase": phase,
                    "tab_count": 0
                }));
            }

            let sleep_ms = if self.inner.lock().last_error.is_some() { 2000 } else { 400 };
            tokio::time::sleep(std::time::Duration::from_millis(sleep_ms)).await;
        }
    }
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct TransformerStats {
    pub active: bool,
    pub cycle_count: u64,
    pub sandbox_tab_count: usize,
    pub last_error: Option<String>,
}

/// Convenience one-shot: open the transformer, run N cycles, emit dataset.
pub async fn run_training_pass(cycles: usize) -> Result<trainer::Dataset> {
    let t = Transformer::new();
    t.start();

    let mut completed = 0u64;
    while completed < cycles as u64 {
        tokio::time::sleep(std::time::Duration::from_millis(300)).await;
        let stats = t.stats();
        completed = stats.cycle_count;
        if stats.last_error.is_some() {
            eprintln!("[transformer] error: {:?}", stats.last_error);
        }
    }

    t.stop();
    Ok(trainer::Trainer::new().flush_dataset().await)
}
