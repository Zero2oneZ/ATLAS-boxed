//! nixstring_renderer binary
//!
//! Serves the deterministic SVG stack over HTTP and can also run headless.
//!
//! Usage:
//!   cargo run -- serve          # start HTTP server on :7810
//!   cargo run -- once           # run one tick and print output JSON
//!   cargo run -- status          # print current stats

use axum::{
    routing::{get, post},
    Json, Router,
};
use nixstring_renderer::{Point, Renderer};
use serde::{Deserialize, Serialize};
use std::net::SocketAddr;
use std::sync::{Arc, Mutex};
use tower_http::cors::CorsLayer;

const PORT: u16 = 7810;

#[derive(Clone)]
struct AppState {
    renderer: Arc<Mutex<Renderer>>,
}

#[derive(Debug, Serialize)]
struct Health {
    ok: bool,
    port: u16,
    version: &'static str,
}

#[derive(Debug, Deserialize)]
struct MouseInput {
    x: f64,
    y: f64,
}

#[derive(Debug, Deserialize)]
struct FluidInput {
    mouse_x: f64,
    mouse_y: f64,
    light3_x: f64,
    light3_y: f64,
    started: bool,
    elapsed: f64,
}

#[derive(Debug, Serialize)]
struct TickResponse {
    phase: String,
    locked: bool,
    confirmed: bool,
    cycle: u64,
    shader_3d_unit: Option<f64>,
    svg_count: usize,
    gc_culled: usize,
    gc_kept: usize,
    svg_stack: Vec<String>,
}

async fn health() -> Json<Health> {
    Json(Health {
        ok: true,
        port: PORT,
        version: "0.1.0",
    })
}

async fn tick(state: axum::extract::State<AppState>, Json(input): Json<MouseInput>) -> Json<TickResponse> {
    let mouse = Point::new(input.x.clamp(0.0, 1080.0), input.y.clamp(0.0, 1080.0));
    let out = {
        let mut r = state.renderer.lock().unwrap();
        r.tick_classic(mouse)
    };
    Json(TickResponse {
        phase: out.phase,
        locked: out.locked,
        confirmed: out.confirmed,
        cycle: out.cycle,
        shader_3d_unit: out.shader_3d_unit,
        svg_count: out.svg_stack.len(),
        gc_culled: out.gc_culled,
        gc_kept: out.gc_kept,
        svg_stack: out.svg_stack,
    })
}

async fn tick_coil(state: axum::extract::State<AppState>, Json(input): Json<MouseInput>) -> Json<TickResponse> {
    let mouse = Point::new(input.x.clamp(0.0, 1080.0), input.y.clamp(0.0, 1080.0));
    let out = {
        let mut r = state.renderer.lock().unwrap();
        r.tick_coil(mouse)
    };
    Json(TickResponse {
        phase: out.phase,
        locked: out.locked,
        confirmed: out.confirmed,
        cycle: out.cycle,
        shader_3d_unit: out.shader_3d_unit,
        svg_count: out.svg_stack.len(),
        gc_culled: out.gc_culled,
        gc_kept: out.gc_kept,
        svg_stack: out.svg_stack,
    })
}

async fn tick_fluid(state: axum::extract::State<AppState>, Json(input): Json<FluidInput>) -> Json<TickResponse> {
    let mouse = Point::new(input.mouse_x.clamp(0.0, 1080.0), input.mouse_y.clamp(0.0, 1080.0));
    let light3 = Point::new(input.light3_x.clamp(0.0, 1080.0), input.light3_y.clamp(0.0, 1080.0));
    let out = {
        let mut r = state.renderer.lock().unwrap();
        r.tick_fluid(mouse, light3, input.started, input.elapsed)
    };
    Json(TickResponse {
        phase: out.phase,
        locked: out.locked,
        confirmed: out.confirmed,
        cycle: out.cycle,
        shader_3d_unit: out.shader_3d_unit,
        svg_count: out.svg_stack.len(),
        gc_culled: out.gc_culled,
        gc_kept: out.gc_kept,
        svg_stack: out.svg_stack,
    })
}

async fn reset(state: axum::extract::State<AppState>) -> Json<Health> {
    let mut r = state.renderer.lock().unwrap();
    *r = Renderer::new();
    Json(Health {
        ok: true,
        port: PORT,
        version: "0.1.0",
    })
}

#[tokio::main]
async fn main() {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(|s| s.as_str()) {
        Some("serve") => serve().await,
        Some("once") => once_tick().await,
        Some("status") => status().await,
        _ => print_help(),
    }
}

async fn serve() {
    let state = AppState {
        renderer: Arc::new(Mutex::new(Renderer::new())),
    };

    let app = Router::new()
        .route("/", get(health))
        .route("/health", get(health))
        .route("/tick", post(tick))
        .route("/tick/coil", post(tick_coil))
        .route("/tick/fluid", post(tick_fluid))
        .route("/reset", post(reset))
        .layer(CorsLayer::permissive())
        .with_state(state);

    let addr: SocketAddr = ([127, 0, 0, 1], PORT).into();
    println!("[nixstring_renderer] serving http://{}/", addr);
    let listener = tokio::net::TcpListener::bind(addr).await.unwrap();
    axum::serve(listener, app).await.unwrap();
}

async fn once_tick() {
    let mut r = Renderer::new();
    let out = r.tick(Point::new(0.0, 0.0));
    let json = serde_json::to_string_pretty(&out).unwrap();
    println!("{}", json);
}

async fn status() {
    println!("[nixstring_renderer] use `cargo run -- serve` to start daemon");
}

fn print_help() {
    println!(
        r#"nixstring_renderer — deterministic SVG stack renderer

Usage:
  cargo run -- serve          Start HTTP server on :7810
  cargo run -- once          Run one tick with mouse at (0,0) and print JSON
  cargo run -- status       Show help
"#
    );
}
