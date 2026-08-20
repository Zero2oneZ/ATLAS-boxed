//! Sandbox tab manager.
//!
//! Opens new Electron sandbox tabs and duplicates existing ones via the
//! verb bridge. Tracks the tab pool for cleanup.

use anyhow::{anyhow, Result};
use parking_lot::Mutex;
use serde_json::json;
use std::sync::Arc;

const VERB_BRIDGE: &str = "http://127.0.0.1:7799";
const CLAW_TOKEN: &str = "NIXI_TRANSFORMER";

pub struct SandboxManager {
    tabs: Arc<Mutex<Vec<TabHandle>>>,
    client: reqwest::Client,
}

#[derive(Debug, Clone)]
struct TabHandle {
    id: String,
    url: String,
    opened_at: u64,
}

impl SandboxManager {
    pub fn new() -> Self {
        Self {
            tabs: Arc::new(Mutex::new(Vec::new())),
            client: reqwest::Client::builder()
                .timeout(std::time::Duration::from_secs(15))
                .build()
                .expect("http client"),
        }
    }

    /// Open a new sandbox tab on the engine home page.
    pub async fn open_sandbox_tab(&self) -> Result<String> {
        let payload = json!({
            "verb": "tabs.new",
            "args": { "url": "http://127.0.0.1:7900/sandbox" }
        });
        let resp = self.client
            .post(format!("{}/verb", VERB_BRIDGE))
            .header("x-claw-token", CLAW_TOKEN)
            .json(&payload)
            .send()
            .await?;
        let json: serde_json::Value = resp.json().await?;
        let tab_id = json["result"]["tab_id"]
            .as_str()
            .ok_or_else(|| anyhow!("no tab_id in response"))?
            .to_string();
        self.tabs.lock().push(TabHandle {
            id: tab_id.clone(),
            url: "http://127.0.0.1:7900/sandbox".into(),
            opened_at: now_ms(),
        });
        Ok(tab_id)
    }

    /// Duplicate the most recently opened tab.
    pub async fn duplicate_last_tab(&self) -> Result<String> {
        let last = {
            let tabs = self.tabs.lock();
            tabs.last()
                .cloned()
                .ok_or_else(|| anyhow!("no tabs to duplicate"))?
        };

        let payload = json!({
            "verb": "tabs.new",
            "args": { "url": last.url }
        });
        let resp = self.client
            .post(format!("{}/verb", VERB_BRIDGE))
            .header("x-claw-token", CLAW_TOKEN)
            .json(&payload)
            .send()
            .await?;
        let json: serde_json::Value = resp.json().await?;
        let tab_id = json["result"]["tab_id"]
            .as_str()
            .ok_or_else(|| anyhow!("no tab_id in duplicate response"))?
            .to_string();
        self.tabs.lock().push(TabHandle {
            id: tab_id.clone(),
            url: last.url,
            opened_at: now_ms(),
        });
        Ok(tab_id)
    }

    pub fn tab_count(&self) -> usize {
        self.tabs.lock().len()
    }

    /// Close all tracked tabs.
    pub async fn close_all(&self) -> Result<()> {
        let ids: Vec<String> = self.tabs.lock().iter().map(|t| t.id.clone()).collect();
        for id in ids {
            let payload = json!({
                "verb": "tabs.close",
                "args": { "tab_id": id }
            });
            let _ = self.client
                .post(format!("{}/verb", VERB_BRIDGE))
                .header("x-claw-token", CLAW_TOKEN)
                .json(&payload)
                .send()
                .await;
        }
        self.tabs.lock().clear();
        Ok(())
    }
}

fn now_ms() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}
