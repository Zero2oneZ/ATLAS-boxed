//! nixstring_transformer binary
//!
//! CLI entry point for the transformer. Supports:
//!   serve    — start the continuous WebDriver cycle
//!   once     — run N cycles and emit a dataset
//!   status   — print current stats
//!
//! Usage:
//!   cargo run -- serve
//!   cargo run -- once --cycles 1000
//!   cargo run -- status

use nixstring_transformer::{run_training_pass, Transformer};
use std::env;

#[tokio::main]
async fn main() {
    let args: Vec<String> = env::args().collect();
    match args.get(1).map(|s| s.as_str()) {
        Some("serve") => cmd_serve().await,
        Some("once") => {
            let cycles = args
                .iter()
                .position(|a| a == "--cycles")
                .and_then(|i| args.get(i + 1))
                .and_then(|s| s.parse().ok())
                .unwrap_or(100usize);
            cmd_once(cycles).await;
        }
        Some("status") => cmd_status().await,
        _ => print_help(),
    }
}

async fn cmd_serve() {
    println!("[nixstring_transformer] starting continuous WebDriver cycle…");
    let t = Transformer::new();
    t.start();

    // Block forever, printing stats every 5s
    loop {
        tokio::time::sleep(tokio::time::Duration::from_secs(5)).await;
        let stats = t.stats();
        println!(
            "[status] active={} cycles={} tabs={} error={:?}",
            stats.active, stats.cycle_count, stats.sandbox_tab_count, stats.last_error
        );
    }
}

async fn cmd_once(cycles: usize) {
    println!("[nixstring_transformer] running {} cycles…", cycles);
    match run_training_pass(cycles).await {
        Ok(ds) => {
            let jsonl = nixstring_transformer::trainer::dataset_to_jsonl(&ds);
            println!("{}", jsonl);
        }
        Err(e) => eprintln!("[error] {}", e),
    }
}

async fn cmd_status() {
    // In a real deployment this would query a shared state file or port.
    println!("[nixstring_transformer] status: no persistent daemon running");
}

fn print_help() {
    println!(
        r#"nixstring_transformer — SVG/WebDriver transformer for ATLAS

Usage:
  cargo run -- serve              Start continuous cycle
  cargo run -- once --cycles N   Run N cycles and emit dataset
  cargo run -- status            Show current status
"#
    );
}
