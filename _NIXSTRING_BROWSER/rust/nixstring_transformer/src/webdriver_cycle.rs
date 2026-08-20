//! WebDriver cycle integration.
//!
//! Talks to the Electron shell's verb bridge (:7799) and CDP endpoints
//! to inject SVG overlays, capture DOM snapshots, and collect training data.

use anyhow::{anyhow, Result};
use reqwest;
use serde::{Deserialize, Serialize};
use serde_json::json;
use sha2::Digest;
use std::time::Duration;

const VERB_BRIDGE: &str = "http://127.0.0.1:7799";
const CLAW_TOKEN: &str = "NIXI_TRANSFORMER";

pub struct WebDriverCycle {
    client: reqwest::Client,
}

impl WebDriverCycle {
    pub fn new() -> Self {
        Self {
            client: reqwest::Client::builder()
                .timeout(Duration::from_secs(30))
                .build()
                .expect("http client"),
        }
    }

    /// Inject an SVG overlay into the active tab via CDP Runtime.evaluate.
    pub async fn inject_svg_overlay(&self, _tab_id: &str, svg: &str) -> Result<()> {
        let escaped = svg.replace('\\', "\\\\").replace('"', "\\\"").replace('\n', "");
        let expr = format!(
            r#"(() => {{
                const ns = 'http://www.w3.org/2000/svg';
                const div = document.createElement('div');
                div.id = '__nixi_overlay';
                div.style.cssText = 'position:fixed;top:0;left:0;width:100vw;height:100vh;pointer-events:none;z-index:9998;';
                div.innerHTML = '{}';
                const old = document.getElementById('__nixi_overlay');
                if (old) old.remove();
                document.body.appendChild(div);
                return {{ ok: true }};
            }})()"#,
            escaped
        );

        let payload = json!({
            "verb": "eval.js",
            "args": { "expr": expr, "await_promise": false }
        });

        let resp = self.client
            .post(format!("{}/verb", VERB_BRIDGE))
            .header("x-claw-token", CLAW_TOKEN)
            .json(&payload)
            .send()
            .await?;

        if !resp.status().is_success() {
            return Err(anyhow!("verb bridge error: {}", resp.status()));
        }
        Ok(())
    }

    /// Capture a training sample: DOM snapshot + screenshot hash + network log summary.
    pub async fn capture_sample(&self, tab_id: &str) -> Result<crate::trainer::TrainSample> {
        // 1. DOM snapshot
        let dom_payload = json!({
            "verb": "dom.snapshot",
            "args": { "tab_id": tab_id, "mode": "outer" }
        });
        let dom_resp = self.client
            .post(format!("{}/verb", VERB_BRIDGE))
            .header("x-claw-token", CLAW_TOKEN)
            .json(&dom_payload)
            .send()
            .await?;
        let dom_json: serde_json::Value = dom_resp.json().await.unwrap_or_default();
        let dom_text = dom_json["result"]["dom"].as_str().unwrap_or("").to_string();
        let dom_hash = format!("{:x}", sha2::Sha256::digest(&dom_text));

        // 2. Screenshot
        let shot_payload = json!({
            "verb": "capture.screenshot",
            "args": { "tab_id": tab_id, "full_page": false }
        });
        let shot_resp = self.client
            .post(format!("{}/verb", VERB_BRIDGE))
            .header("x-claw-token", CLAW_TOKEN)
            .json(&shot_payload)
            .send()
            .await?;
        let shot_json: serde_json::Value = shot_resp.json().await.unwrap_or_default();
        let png_b64 = shot_json["result"]["png_base64"].as_str().unwrap_or("").to_string();

        Ok(crate::trainer::TrainSample {
            tab_id: tab_id.to_string(),
            dom_hash,
            png_base64: png_b64,
            dom_len: dom_text.len(),
            ts_ms: chrono::Utc::now().timestamp_millis() as u64,
            ..Default::default()
        })
    }

    /// Query the verb bridge for live tabs.
    pub async fn list_tabs(&self) -> Result<Vec<TabInfo>> {
        let resp = self.client
            .get(format!("{}/state", VERB_BRIDGE))
            .header("x-claw-token", CLAW_TOKEN)
            .send()
            .await?;
        let json: serde_json::Value = resp.json().await?;
        let mut tabs = Vec::new();
        if let Some(wins) = json["windows"].as_array() {
            for w in wins {
                if let Some(tabs_arr) = w["tabs"].as_array() {
                    for t in tabs_arr {
                        tabs.push(TabInfo {
                            id: t["id"].as_str().unwrap_or("").to_string(),
                            url: t["url"].as_str().unwrap_or("").to_string(),
                            title: t["title"].as_str().unwrap_or("").to_string(),
                            active: t["active"].as_bool().unwrap_or(false),
                        });
                    }
                }
            }
        }
        Ok(tabs)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TabInfo {
    pub id: String,
    pub url: String,
    pub title: String,
    pub active: bool,
}
