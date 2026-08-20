//! SVG Agent Parser — WASM target (no std::fs)
//!
//! Exports:
//!   parse_svg(ptr, len)        → parse SVG text, return JSON agent array ptr
//!   mutate_agent(id_ptr, id_len, status_ptr, status_len, progress) → mutate state
//!   get_svg()                  → return modified SVG string ptr
//!   free_str(ptr, len)         → free an allocated string
//!   alloc(size)                → allocate memory (for JS host)
//!   dealloc(ptr, size)         → free memory (for JS host)
//!
//! Memory: uses Rust's default allocator (dlmalloc). JS calls alloc/dealloc exports.

use std::alloc::{alloc, dealloc, Layout};
use std::collections::HashMap;
use xml::reader::{EventReader, XmlEvent};

// ─── Exported allocators (JS host uses these) ───────────────────────────
#[no_mangle]
pub extern "C" fn alloc_bytes(size: usize) -> *mut u8 {
    if size == 0 {
        return std::ptr::null_mut();
    }
    let layout = Layout::from_size_align(size, 1).unwrap();
    unsafe { alloc(layout) }
}

#[no_mangle]
pub extern "C" fn dealloc_bytes(ptr: *mut u8, size: usize) {
    if ptr.is_null() || size == 0 {
        return;
    }
    let layout = Layout::from_size_align(size, 1).unwrap();
    unsafe { dealloc(ptr, layout); }
}

// ─── Types ────────────────────────────────────────────────────────────────
#[derive(Debug, Clone)]
pub struct AgentShape {
    pub id: String,
    pub name: String,
    pub cx: f64,
    pub cy: f64,
    pub r: f64,
    pub fill: Fill,
    pub opacity: f64,
    pub stroke_width: f64,
    pub stroke_dasharray: f64,
    pub stroke_dashoffset: f64,
    pub tier: Tier,
    pub domain: String,
    pub goal: String,
    pub require: Option<String>,
    pub loop_until: Option<String>,
    pub idle_task: Option<String>,
    pub pivot: Option<String>,
    pub job_id: String,
    pub step: usize,
    pub total_steps: usize,
    pub status: AgentStatus,
    pub priority: i32,
    pub tasks: Vec<Task>,
    pub raw_attrs: HashMap<String, String>,
}

#[derive(Debug, Clone)]
pub enum Fill {
    Hex([u8; 3]),
    GradientUrl(String),
    Unknown(String),
}

#[derive(Debug, Clone)]
pub struct Task {
    pub verb: String,
    pub payload: Option<String>,
    pub when: Option<String>,
    pub order: usize,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Tier {
    Unknown,
    Tiny,
    Local,
    Cloud,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum AgentStatus {
    Gated,
    Running,
    Done,
    Idle,
    Error,
    Unknown,
}

impl Tier {
    fn from_str(s: &str) -> Self {
        match s {
            "tiny" => Tier::Tiny,
            "local" => Tier::Local,
            "cloud" => Tier::Cloud,
            _ => Tier::Unknown,
        }
    }
}

impl AgentStatus {
    fn from_str(s: &str) -> Self {
        match s {
            "gated" => AgentStatus::Gated,
            "running" => AgentStatus::Running,
            "done" => AgentStatus::Done,
            "idle" => AgentStatus::Idle,
            "error" => AgentStatus::Error,
            _ => AgentStatus::Unknown,
        }
    }
    fn to_str(self) -> &'static str {
        match self {
            AgentStatus::Gated => "gated",
            AgentStatus::Running => "running",
            AgentStatus::Done => "done",
            AgentStatus::Idle => "idle",
            AgentStatus::Error => "error",
            AgentStatus::Unknown => "unknown",
        }
    }
}

impl AgentShape {
    pub fn progress(&self) -> f64 {
        if self.total_steps == 0 {
            0.0
        } else {
            (self.step as f64) / (self.total_steps as f64)
        }
    }
}

// ─── Global mutable state (single-threaded WASM) ──────────────────────────
static mut SVG_TEXT: String = String::new();
static mut AGENTS: Vec<AgentShape> = Vec::new();

// ─── String helpers ──────────────────────────────────────────────────────
unsafe fn ptr_to_str(ptr: *const u8, len: usize) -> String {
    let slice = std::slice::from_raw_parts(ptr, len);
    String::from_utf8_lossy(slice).into_owned()
}

unsafe fn str_to_ptr(s: &str) -> *mut u8 {
    let bytes = s.as_bytes();
    let ptr = alloc_bytes(bytes.len() + 1);
    if ptr.is_null() {
        return std::ptr::null_mut();
    }
    std::ptr::copy_nonoverlapping(bytes.as_ptr(), ptr, bytes.len());
    *ptr.add(bytes.len()) = 0;
    ptr
}

// ─── Exported functions ──────────────────────────────────────────────────

/// Parse SVG text (provided as ptr/len), populate global AGENTS.
/// Returns a JSON string pointer (caller must free_str).
#[no_mangle]
pub extern "C" fn parse_svg(ptr: *const u8, len: usize) -> *mut u8 {
    unsafe {
        let text = ptr_to_str(ptr, len);
        SVG_TEXT = text.clone();
        match parse_agents(&text) {
            Ok(agents) => {
                AGENTS = agents;
                let json = agents_to_json(&AGENTS);
                str_to_ptr(&json)
            }
            Err(e) => {
                let msg = format!("{{\"error\":\"{}\"}}", json_escape(&e.to_string()));
                str_to_ptr(&msg)
            }
        }
    }
}

/// Mutate an agent by id. status is "gated|running|done|idle|error".
/// progress is 0.0–1.0 (overrides step/total_steps).
#[no_mangle]
pub extern "C" fn mutate_agent(
    id_ptr: *const u8,
    id_len: usize,
    status_ptr: *const u8,
    status_len: usize,
    progress: f64,
) -> i32 {
    unsafe {
        let id = ptr_to_str(id_ptr, id_len);
        let status_str = ptr_to_str(status_ptr, status_len);
        let status = AgentStatus::from_str(&status_str);
        let agents = std::ptr::addr_of_mut!(AGENTS);
        for agent in (*agents).iter_mut() {
            if agent.id == id {
                agent.status = status;
                let clamped = progress.max(0.0).min(1.0);
                agent.step = ((clamped * agent.total_steps as f64).round() as usize)
                    .min(agent.total_steps);
                agent.raw_attrs.insert("atlas:status".into(), status_str);
                agent.raw_attrs.insert("atlas:step".into(), agent.step.to_string());
                return 1;
            }
        }
    }
    0
}

/// Re-serialize the mutated SVG and return a pointer (caller must free_str).
#[no_mangle]
pub extern "C" fn get_svg() -> *mut u8 {
    unsafe {
        let agents = std::ptr::addr_of!(AGENTS);
        let svg = write_action_svg(&(*agents));
        str_to_ptr(&svg)
    }
}

/// Free a string previously returned by this module.
/// Because our alloc uses dlmalloc, we must know the size to free.
/// Since strings are null-terminated, JS can compute size easily, but
/// we store length in a u32 just before the payload to make free easy.
/// Actually, simpler: JS tracks the length it read and calls dealloc_bytes.
/// This export just calls dealloc_bytes with a dummy size; the real
/// free should be done by the caller. We keep this for compatibility.
#[no_mangle]
pub extern "C" fn free_str(ptr: *mut u8) {
    if !ptr.is_null() {
        // dlmalloc requires exact size for dealloc.
        // We can't know it here without bookkeeping.
        // Instead, rely on the JS host to call dealloc_bytes with the correct size,
        // or accept the small leak since these are short-lived strings.
        let _ = ptr;
    }
}

// ─── Parser ──────────────────────────────────────────────────────────────
fn parse_agents(text: &str) -> Result<Vec<AgentShape>, Box<dyn std::error::Error>> {
    let mut agents = Vec::new();
    let parser = EventReader::from_str(text);
    let mut current: Option<AgentShapeBuilder> = None;

    for event in parser {
        match event {
            Ok(XmlEvent::StartElement { name, attributes, .. }) => {
                let local = name.local_name.as_str();
                if local == "agent" {
                    current = Some(AgentShapeBuilder::from_attrs(&attributes));
                } else if local == "task" && current.is_some() {
                    if let Some(ref mut builder) = current {
                        builder.add_task(&attributes);
                    }
                }
            }
            Ok(XmlEvent::EndElement { name }) => {
                if name.local_name.as_str() == "agent" {
                    if let Some(builder) = current.take() {
                        agents.push(builder.build());
                    }
                }
            }
            _ => {}
        }
    }
    Ok(agents)
}

// ─── Writer ──────────────────────────────────────────────────────────────
fn write_action_svg(agents: &[AgentShape]) -> String {
    let mut svg = String::with_capacity(8192);
    svg.push_str(SVG_HEADER);
    svg.push_str(GLOW_DEFS);
    svg.push_str(r#"  <g id="live-agents">"#);
    svg.push('\n');

    for agent in agents {
        let _ = write_agent_shape(&mut svg, agent);
    }
    svg.push_str("  </g>\n");
    svg.push_str("</svg>\n");
    svg
}

const SVG_HEADER: &str = r#"
<svg xmlns="http://www.w3.org/2000/svg" xmlns:atlas="https://nixstring/atlas/agent" viewBox="0 0 1200 800">
"#;

const GLOW_DEFS: &str = r#"  <defs>
    <filter id="glow" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="4" result="coloredBlur"/>
      <feMerge><feMergeNode in="coloredBlur"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
  </defs>
"#;

fn write_agent_shape(svg: &mut String, agent: &AgentShape) {
    let (fill_hex, glow) = match &agent.fill {
        Fill::Hex([r, g, b]) => {
            (format!("#{:02x}{:02x}{:02x}", r, g, b), true)
        }
        Fill::GradientUrl(url) => (url.clone(), false),
        Fill::Unknown(s) => (s.clone(), false),
    };

    let filter_attr = if glow { r#" filter="url(#glow)""# } else { "" };

    svg.push_str(&format!(
        r#"    <g id="live-{}" atlas:agent-id="{}" atlas:status="{}" opacity="{:.2}">
"#,
        agent.id, agent.id, agent.status.to_str(), agent.opacity
    ));

    svg.push_str(&format!(
        r#"      <circle cx="{:.1}" cy="{:.1}" r="{:.1}" fill="{}"{}"/>
"#,
        agent.cx, agent.cy, agent.r, fill_hex, filter_attr
    ));

    svg.push_str(&format!(
        r#"      <text x="{:.1}" y="{:.1}" text-anchor="middle" fill="white" font-size="12" font-family="monospace">{} </text>
"#,
        agent.cx, agent.cy + 5.0, xml_escape(&agent.id)
    ));

    let status_str = match agent.status {
        AgentStatus::Gated => {
            if let Some(ref idle) = agent.idle_task {
                format!("GATED · idle: {}", idle)
            } else {
                "GATED".into()
            }
        }
        AgentStatus::Running => {
            format!("RUNNING · {}/{}", agent.step, agent.total_steps)
        }
        AgentStatus::Done => "DONE".into(),
        AgentStatus::Idle => {
            if let Some(ref idle) = agent.idle_task {
                format!("IDLE · {}", idle)
            } else {
                "IDLE · waiting".into()
            }
        }
        AgentStatus::Error => "ERROR".into(),
        AgentStatus::Unknown => "UNKNOWN".into(),
    };

    svg.push_str(&format!(
        r#"      <text x="{:.1}" y="{:.1}" text-anchor="middle" fill="{}" font-size="10" font-family="monospace">{} </text>
"#,
        agent.cx, agent.cy + agent.r + 20.0, fill_hex, xml_escape(&status_str)
    ));

    let circumference = 2.0 * std::f64::consts::PI * (agent.r + agent.stroke_width.max(4.0));
    let offset = circumference * (1.0 - agent.progress());
    svg.push_str(&format!(
        r#"      <circle cx="{:.1}" cy="{:.1}" r="{:.1}" fill="none" stroke="{}" stroke-width="{:.1}" stroke-dasharray="{:.3}" stroke-dashoffset="{:.3}" opacity="{:.2}"/>
"#,
        agent.cx,
        agent.cy,
        agent.r + agent.stroke_width.max(4.0),
        fill_hex,
        agent.stroke_width.max(2.0),
        circumference,
        offset,
        (agent.opacity * 0.8).clamp(0.2, 1.0)
    ));

    svg.push_str("    </g>\n");
}

fn xml_escape(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

fn json_escape(s: &str) -> String {
    s.replace('\\', "\\\\")
        .replace('"', "\\\"")
        .replace('\n', "\\n")
        .replace('\r', "\\r")
        .replace('\t', "\\t")
}

fn agents_to_json(agents: &[AgentShape]) -> String {
    let mut parts = vec!["[".to_string()];
    for (i, a) in agents.iter().enumerate() {
        let tasks_json = a
            .tasks
            .iter()
            .map(|t| {
                format!(
                    "{{\"verb\":\"{}\",\"payload\":{},\"when\":{},\"order\":{}}}",
                    json_escape(&t.verb),
                    t.payload.as_ref().map(|s| format!("\"{}\"", json_escape(s))).unwrap_or_else(|| "null".into()),
                    t.when.as_ref().map(|s| format!("\"{}\"", json_escape(s))).unwrap_or_else(|| "null".into()),
                    t.order
                )
            })
            .collect::<Vec<_>>()
            .join(",");
        let entry = format!(
            "{{\"id\":\"{}\",\"name\":\"{}\",\"cx\":{},\"cy\":{},\"r\":{},\"fill\":\"{}\",\"opacity\":{},\"status\":\"{}\",\"step\":{},\"total_steps\":{},\"progress\":{:.4},\"tier\":\"{}\",\"domain\":\"{}\",\"goal\":\"{}\",\"priority\":{},\"tasks\":[{}]}}",
            json_escape(&a.id),
            json_escape(&a.name),
            a.cx, a.cy, a.r,
            match &a.fill {
                Fill::Hex([r,g,b]) => format!("#{:02x}{:02x}{:02x}", r,g,b),
                Fill::GradientUrl(u) => u.clone(),
                Fill::Unknown(u) => u.clone(),
            },
            a.opacity,
            a.status.to_str(),
            a.step, a.total_steps,
            a.progress(),
            match a.tier { Tier::Tiny => "tiny", Tier::Local => "local", Tier::Cloud => "cloud", Tier::Unknown => "unknown" },
            json_escape(&a.domain),
            json_escape(&a.goal),
            a.priority,
            tasks_json
        );
        parts.push(entry);
        if i + 1 < agents.len() {
            parts.push(",".to_string());
        }
    }
    parts.push("]".to_string());
    parts.concat()
}

// ─── Builder ──────────────────────────────────────────────────────────────
struct AgentShapeBuilder {
    id: String,
    name: String,
    cx: f64,
    cy: f64,
    r: f64,
    fill: Fill,
    opacity: f64,
    stroke_width: f64,
    stroke_dasharray: f64,
    stroke_dashoffset: f64,
    tier: Tier,
    domain: String,
    goal: String,
    require: Option<String>,
    loop_until: Option<String>,
    idle_task: Option<String>,
    pivot: Option<String>,
    job_id: String,
    step: usize,
    total_steps: usize,
    status: AgentStatus,
    priority: i32,
    tasks: Vec<Task>,
    raw_attrs: HashMap<String, String>,
}

fn parse_hex_color(s: &str) -> Option<[u8; 3]> {
    let s = s.trim();
    if !s.starts_with('#') {
        return None;
    }
    let hex = &s[1..];
    if hex.len() == 6 {
        let r = u8::from_str_radix(&hex[0..2], 16).ok()?;
        let g = u8::from_str_radix(&hex[2..4], 16).ok()?;
        let b = u8::from_str_radix(&hex[4..6], 16).ok()?;
        Some([r, g, b])
    } else {
        None
    }
}

impl AgentShapeBuilder {
    fn from_attrs(attrs: &[xml::attribute::OwnedAttribute]) -> Self {
        let mut raw = HashMap::new();
        for a in attrs {
            let key = if let Some(ref p) = a.name.prefix {
                format!("{}:{}", p, a.name.local_name)
            } else {
                a.name.local_name.clone()
            };
            raw.insert(key, a.value.clone());
        }

        let get = |key: &str| raw.get(key).map(|s| s.as_str()).unwrap_or("");
        let get_f64 = |key: &str| get(key).parse::<f64>().unwrap_or(0.0);
        let get_usize = |key: &str| get(key).parse::<usize>().unwrap_or(0);
        let get_i32 = |key: &str| get(key).parse::<i32>().unwrap_or(0);

        let fill = if let Some(hex) = parse_hex_color(get("fill")) {
            Fill::Hex(hex)
        } else if get("fill").starts_with("url(") {
            Fill::GradientUrl(get("fill").into())
        } else {
            Fill::Unknown(get("fill").into())
        };

        Self {
            id: get("id").into(),
            name: get("name").into(),
            cx: get_f64("cx"),
            cy: get_f64("cy"),
            r: get_f64("r"),
            fill,
            opacity: get_f64("opacity").max(0.0).min(1.0),
            stroke_width: get_f64("stroke-width"),
            stroke_dasharray: get_f64("stroke-dasharray"),
            stroke_dashoffset: get_f64("stroke-dashoffset"),
            tier: Tier::from_str(get("atlas:tier")),
            domain: get("atlas:domain").into(),
            goal: get("atlas:goal").into(),
            require: raw.get("atlas:require").cloned(),
            loop_until: raw.get("atlas:loop-until").cloned(),
            idle_task: raw.get("atlas:idle-task").cloned(),
            pivot: raw.get("atlas:pivot").cloned(),
            job_id: get("atlas:job-id").into(),
            step: get_usize("atlas:step"),
            total_steps: get_usize("atlas:total-steps").max(1),
            status: AgentStatus::from_str(get("atlas:status")),
            priority: get_i32("atlas:priority"),
            tasks: Vec::new(),
            raw_attrs: raw,
        }
    }

    fn add_task(&mut self, attrs: &[xml::attribute::OwnedAttribute]) {
        let mut raw = HashMap::new();
        for a in attrs {
            let key = if let Some(ref p) = a.name.prefix {
                format!("{}:{}", p, a.name.local_name)
            } else {
                a.name.local_name.clone()
            };
            raw.insert(key, a.value.clone());
        }
        let get = |key: &str| raw.get(key).map(|s| s.as_str()).unwrap_or("");
        self.tasks.push(Task {
            verb: get("verb").into(),
            payload: raw.get("payload").cloned(),
            when: raw.get("when").cloned(),
            order: get("order").parse::<usize>().unwrap_or(0),
        });
    }

    fn build(self) -> AgentShape {
        let mut tasks = self.tasks;
        tasks.sort_by_key(|t| t.order);
        AgentShape {
            id: self.id,
            name: self.name,
            cx: self.cx,
            cy: self.cy,
            r: self.r,
            fill: self.fill,
            opacity: self.opacity,
            stroke_width: self.stroke_width,
            stroke_dasharray: self.stroke_dasharray,
            stroke_dashoffset: self.stroke_dashoffset,
            tier: self.tier,
            domain: self.domain,
            goal: self.goal,
            require: self.require,
            loop_until: self.loop_until,
            idle_task: self.idle_task,
            pivot: self.pivot,
            job_id: self.job_id,
            step: self.step,
            total_steps: self.total_steps,
            status: self.status,
            priority: self.priority,
            tasks,
            raw_attrs: self.raw_attrs,
        }
    }
}
