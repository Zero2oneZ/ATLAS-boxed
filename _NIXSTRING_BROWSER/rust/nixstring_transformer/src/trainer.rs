//! Training data pipeline.
//!
//! Collects DOM snapshots, screenshot hashes, and network metadata from
//! the WebDriver cycle. Emits a dataset that can be used to accelerate
//! the renderer via learned transformation priors.

use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct TrainSample {
    pub tab_id: String,
    pub dom_hash: String,
    pub dom_len: usize,
    pub png_base64: String,
    pub ts_ms: u64,
    pub cycle: u64,
    pub phase: bool,
    pub layer_count: usize,
    pub opacity_profile: Vec<f32>,
    pub transform_profile: Vec<(f32, f32, f32)>, // (tx, ty, rot)
    pub blend_mode_distribution: HashMap<String, usize>,
}

pub struct Trainer {
    buffer: Vec<TrainSample>,
}

impl Trainer {
    pub fn new() -> Self {
        Self { buffer: Vec::new() }
    }

    /// Ingest a single sample. Keeps only the last 10K in memory.
    pub async fn ingest(&self, sample: TrainSample) {
        // In a real implementation this would write to disk / DB asynchronously.
        // For now we just print a summary.
        println!(
            "[trainer] ingest tab={} dom_hash={}.. len={} cycle={}",
            sample.tab_id,
            &sample.dom_hash[..8.min(sample.dom_hash.len())],
            sample.dom_len,
            sample.cycle,
        );
    }

    /// Flush current buffer to a Dataset structure.
    pub async fn flush_dataset(&self) -> Dataset {
        Dataset {
            version: 1,
            samples: self.buffer.clone(),
            stats: DatasetStats {
                total_samples: self.buffer.len(),
                avg_dom_len: if !self.buffer.is_empty() {
                    self.buffer.iter().map(|s| s.dom_len).sum::<usize>() / self.buffer.len()
                } else { 0 },
                phase_distribution: self.phase_distribution(),
            },
        }
    }

    fn phase_distribution(&self) -> (usize, usize) {
        let t = self.buffer.iter().filter(|s| s.phase).count();
        let f = self.buffer.iter().filter(|s| !s.phase).count();
        (t, f)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Dataset {
    pub version: u32,
    pub samples: Vec<TrainSample>,
    pub stats: DatasetStats,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct DatasetStats {
    pub total_samples: usize,
    pub avg_dom_len: usize,
    pub phase_distribution: (usize, usize),
}

/// Serialize dataset to JSONL.
pub fn dataset_to_jsonl(ds: &Dataset) -> String {
    ds.samples
        .iter()
        .map(|s| serde_json::to_string(s).unwrap_or_default())
        .collect::<Vec<_>>()
        .join("\n")
}
