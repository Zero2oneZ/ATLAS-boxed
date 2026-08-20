//! nixstring_renderer — deterministic SVG stack renderer.
//!
//! Core rules:
//!   - Fixed 1080x1080 square canvas.
//!   - Center pixel is (540, 540).
//!   - Black (#000000) and white (#FFFFFF) dots start at center.
//!   - Mouse position determines a mirrored position through center.
//!   - Distance between mouse and mirror is quantized to pixels.
//!   - Each pixel of distance produces one hex transition value.
//!   - When distance reaches max (mouse at corner → mirror at opposite corner),
//!     all hex values are locked and SVG 1 is at max expansion.
//!   - After lock, each render loop creates a new SVG layer with embedded XML.
//!   - A Bezier spline traverses the array of SVGs.
//!   - At 50% arc length we confirm array stability and uniform spacing.
//!   - The distance between SVGs becomes a 3D unit.
//!   - That 3D unit can receive a shader.
//!
//! No randomness. No external models. Deterministic math only.

use serde::{Deserialize, Serialize};
use std::collections::VecDeque;

pub const CANVAS_SIZE: f64 = 1080.0;
pub const CENTER: f64 = CANVAS_SIZE / 2.0;
pub const MAX_MOUSE_MIRROR_DISTANCE: f64 = 1527.049_871_383_657_3; // CANVAS_SIZE * sqrt(2)

// SVG stack garbage collection bounds.
// Layers are minted at a specific mouse-mirror distance (= hex-index / spherical shell).
// They remain rendered while the current expansion radius is at least their own radius.
// Old shells dissipate by age; the hard cap evicts the oldest layers first.
pub const MAX_SVG_LAYERS: usize = 64;
pub const MAX_LAYER_AGE_CYCLES: u64 = 300; // ~5 s at 60 fps
pub const MAX_LAYER_DISTANCE_DRIFT_PX: usize = 256;

// Coil experiment constants.
pub const FIB_GOLDEN_ANGLE: f64 = 2.399_963_229_728_653_32; // radians
pub const COIL_BASE_TURNS: f64 = 3.0;
pub const COIL_MAX_ARMS: usize = 13;
pub const COIL_LAYER_LIFETIME_CYCLES: u64 = 600; // ~10 s at 60 fps

// Fluid sphere experiment constants.
pub const FLUID_MORPH_SECONDS: f64 = 4.0;
pub const FLUID_SPHERE_VERTICES: usize = 96;

/// A single hex transition value.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct HexValue {
    pub r: u8,
    pub g: u8,
    pub b: u8,
}

impl HexValue {
    pub fn black() -> Self { Self { r: 0, g: 0, b: 0 } }
    pub fn white() -> Self { Self { r: 255, g: 255, b: 255 } }

    pub fn to_hex_string(&self) -> String {
        format!("#{:02x}{:02x}{:02x}", self.r, self.g, self.b)
    }

    /// Interpolate between black and white by t in [0.0, 1.0].
    pub fn from_distance_t(t: f64) -> Self {
        let t = t.clamp(0.0, 1.0);
        let c = (t * 255.0).round() as u8;
        Self { r: c, g: c, b: c }
    }
}

/// 2D point.
#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct Point {
    pub x: f64,
    pub y: f64,
}

impl Point {
    pub fn new(x: f64, y: f64) -> Self { Self { x, y } }
    pub fn distance(&self, other: Point) -> f64 {
        ((self.x - other.x).powi(2) + (self.y - other.y).powi(2)).sqrt()
    }
    pub fn mirror_through(&self, center: Point) -> Point {
        Point::new(2.0 * center.x - self.x, 2.0 * center.y - self.y)
    }
}

/// The state of the first SVG: black/white dots expanding from center.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Svg1State {
    pub mouse: Point,
    pub mirror: Point,
    pub center: Point,
    pub distance_px: usize,
    pub max_distance_px: usize,
    pub transition_values: Vec<HexValue>,
    pub locked: bool,
    pub black: Point,
    pub white: Point,
}

impl Svg1State {
    pub fn new() -> Self {
        let center = Point::new(CENTER, CENTER);
        Self {
            mouse: center,
            mirror: center,
            center,
            distance_px: 0,
            max_distance_px: MAX_MOUSE_MIRROR_DISTANCE.ceil() as usize,
            transition_values: Vec::new(),
            locked: false,
            black: center,
            white: center,
        }
    }

    /// Update mouse position and recompute all derived values deterministically.
    pub fn update_mouse(&mut self, mouse: Point) {
        if self.locked {
            return;
        }
        self.mouse = mouse;
        self.mirror = mouse.mirror_through(self.center);
        let d = self.mouse.distance(self.mirror);
        self.distance_px = d.ceil() as usize;
        if self.distance_px > self.max_distance_px {
            self.distance_px = self.max_distance_px;
        }

        // Rebuild transition array: one hex value per pixel of distance.
        self.transition_values.clear();
        for i in 0..=self.distance_px {
            let t = i as f64 / self.max_distance_px as f64;
            self.transition_values.push(HexValue::from_distance_t(t));
        }

        // Lock when we have generated every value up to max distance.
        if self.distance_px >= self.max_distance_px {
            self.locked = true;
        }

        // Black and white dots separate along the mouse-center-mirror vector.
        let dir_x = self.mouse.x - self.center.x;
        let dir_y = self.mouse.y - self.center.y;
        let len = (dir_x.powi(2) + dir_y.powi(2)).sqrt();
        let (nx, ny) = if len > 0.0 {
            (dir_x / len, dir_y / len)
        } else {
            (0.0, 0.0)
        };

        let separation = d / 2.0; // each dot moves half the mouse-mirror distance
        self.black = Point::new(
            self.center.x - nx * separation,
            self.center.y - ny * separation,
        );
        self.white = Point::new(
            self.center.x + nx * separation,
            self.center.y + ny * separation,
        );
    }
}

/// Embedded XML data for one SVG layer.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SvgLayerXml {
    pub id: usize,
    pub cycle_created: u64,
    pub t: f64,
    pub mouse_x: f64,
    pub mouse_y: f64,
    pub mirror_x: f64,
    pub mirror_y: f64,
    pub distance_px: usize,
    pub depth: f64,
    pub volume: f64,
    pub growth: f64,
    pub density: f64,
    pub decay: f64,
    pub black_hex: String,
    pub white_hex: String,
    // Coil experiment cumulative payload.
    pub coil_generation: usize,
    pub coil_depth_sum: f64,
    pub coil_travel_sum: f64,
    pub coil_count: usize,
    pub coil_hex_index: usize,
}

/// Embedded lifecycle data carried forward into each new SVG.
/// This is the "100% of its lifecycle" payload that gets richer every generation.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CoilPayload {
    pub birth_cycle: u64,
    pub inherited_depth_sum: f64,
    pub inherited_travel_sum: f64,
    pub inherited_count: usize,
    pub generation: usize,
    pub hex_index: usize,
}

/// One SVG layer in the stack.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SvgLayer {
    pub id: usize,
    pub xml: SvgLayerXml,
    pub svg_string: String,
}

/// The full renderer state.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Renderer {
    pub svg1: Svg1State,
    pub layers: VecDeque<SvgLayer>,
    pub cycle: u64,
    pub next_layer_id: usize,
    pub confirmed: bool,
    pub shader_3d_unit: Option<f64>,
}

impl Renderer {
    pub fn new() -> Self {
        Self {
            svg1: Svg1State::new(),
            layers: VecDeque::new(),
            cycle: 0,
            next_layer_id: 1,
            confirmed: false,
            shader_3d_unit: None,
        }
    }

    /// Tick the renderer. Call this every render loop frame.
    /// After SVG 1 is locked, a new layer is added each tick.
    pub fn tick(&mut self, mouse: Point) -> RenderOutput {
        self.tick_classic(mouse)
    }

    /// Classic deterministic SVG1 → spherical shell renderer.
    pub fn tick_classic(&mut self, mouse: Point) -> RenderOutput {
        self.cycle += 1;

        // Phase 1: SVG 1 expansion.
        if !self.svg1.locked {
            self.svg1.update_mouse(mouse);
            return RenderOutput {
                phase: "svg1".to_string(),
                svg_stack: vec![self.render_svg1()],
                locked: self.svg1.locked,
                confirmed: false,
                shader_3d_unit: None,
                cycle: self.cycle,
                gc_culled: 0,
                gc_kept: 0,
            };
        }

        // Phase 2: mint a new SVG layer only when the mouse crosses a new hex-index shell
        // or a new angular sector. This keeps each layer tied to a discrete spherical cell
        // instead of piling up identical frames at 60 fps.
        let current_distance_px = mouse.distance(mouse.mirror_through(self.svg1.center)).ceil() as usize;
        let current_angle = f64::atan2(mouse.y - self.svg1.center.y, mouse.x - self.svg1.center.x);
        let should_mint = match self.layers.back() {
            None => true,
            Some(last) => {
                let last_angle = f64::atan2(
                    last.xml.mouse_y - self.svg1.center.y,
                    last.xml.mouse_x - self.svg1.center.x,
                );
                let mut angle_drift = (current_angle - last_angle).abs();
                if angle_drift > std::f64::consts::PI {
                    angle_drift = std::f64::consts::TAU - angle_drift;
                }
                current_distance_px != last.xml.distance_px || angle_drift > std::f64::consts::PI / 12.0
            }
        };
        if should_mint {
            let layer_id = self.next_layer_id;
            self.next_layer_id += 1;
            let layer = self.create_layer(layer_id, mouse);
            self.layers.push_back(layer);
        }

        // Phase 3: garbage collect layers that drifted off the active shell/vector.
        let gc_before = self.layers.len();
        self.gc(mouse);
        let gc_kept = self.layers.len();
        let gc_culled = gc_before - gc_kept;

        // Phase 4: confirm at 50% arc length and compute 3D unit.
        if self.layers.len() >= 2 {
            self.confirm();
        }

        let mut svg_stack: Vec<String> = Vec::with_capacity(self.layers.len() + 1);
        svg_stack.push(self.render_svg1());
        for layer in &self.layers {
            svg_stack.push(layer.svg_string.clone());
        }

        RenderOutput {
            phase: "stack".to_string(),
            svg_stack,
            locked: true,
            confirmed: self.confirmed,
            shader_3d_unit: self.shader_3d_unit,
            cycle: self.cycle,
            gc_culled,
            gc_kept,
        }
    }

    /// Experiment 1: Fibonacci/Bezier coil renderer.
    ///
    /// The mouse has a mirror twin through center. The distance between them (vector D)
    /// determines how many hex transition values exist. Every minted SVG carries forward
    /// the full lifecycle payload of its predecessors, so each new layer is born with
    /// more data. The number of produced SVGs divided by the vector length D gives a
    /// percentage of space over time (depth = count / 100).
    ///
    /// Coils emerge from the mouse position. Far from center they widen and slow;
    /// near center they tighten and shrink.
    pub fn tick_coil(&mut self, mouse: Point) -> RenderOutput {
        self.cycle += 1;

        let center = Point::new(CENTER, CENTER);
        let mirror = mouse.mirror_through(center);
        let vector_d = mouse.distance(mirror);
        let max_d = MAX_MOUSE_MIRROR_DISTANCE;
        let depth_ratio = (vector_d / max_d).clamp(0.0, 1.0);

        // Keep the root black/white dots following the mouse in coil mode.
        self.svg1.locked = false;
        self.svg1.update_mouse(mouse);

        // SVG1 carries the locked root state plus the coil experiment context.
        let svg1 = self.render_coil_svg1(mouse, mirror, vector_d);

        // Mint a new coil layer when the mouse crosses a new distance shell or angular sector.
        let current_distance_px = vector_d.ceil() as usize;
        let current_angle = f64::atan2(mouse.y - center.y, mouse.x - center.x);
        let should_mint = match self.layers.back() {
            None => true,
            Some(last) => {
                let last_angle = f64::atan2(last.xml.mouse_y - center.y, last.xml.mouse_x - center.x);
                let mut angle_drift = (current_angle - last_angle).abs();
                if angle_drift > std::f64::consts::PI {
                    angle_drift = std::f64::consts::TAU - angle_drift;
                }
                current_distance_px != last.xml.distance_px || angle_drift > std::f64::consts::PI / 12.0
            }
        };

        if should_mint {
            let layer_id = self.next_layer_id;
            self.next_layer_id += 1;
            let layer = self.create_coil_layer(layer_id, mouse, mirror, vector_d);
            self.layers.push_back(layer);
        }

        // GC by age and cap.
        let gc_before = self.layers.len();
        self.gc_coil();
        let gc_kept = self.layers.len();
        let gc_culled = gc_before - gc_kept;

        // Depth-over-time = number of produced SVGs divided by vector D, scaled by 100.
        let depth_over_time = if vector_d > 0.0 {
            Some((self.layers.len() as f64 / vector_d) * 100.0)
        } else {
            None
        };

        let mut svg_stack: Vec<String> = Vec::with_capacity(self.layers.len() + 1);
        svg_stack.push(svg1);
        for layer in &self.layers {
            svg_stack.push(layer.svg_string.clone());
        }

        RenderOutput {
            phase: "coil".to_string(),
            svg_stack,
            locked: depth_ratio >= 1.0,
            confirmed: self.layers.len() >= 4,
            shader_3d_unit: depth_over_time,
            cycle: self.cycle,
            gc_culled,
            gc_kept,
        }
    }

    fn gc_coil(&mut self) {
        self.layers.retain(|layer| {
            let age = self.cycle.saturating_sub(layer.xml.cycle_created);
            age <= COIL_LAYER_LIFETIME_CYCLES
        });
        while self.layers.len() > MAX_SVG_LAYERS {
            self.layers.pop_front();
        }
    }

    fn create_coil_layer(&self, id: usize, mouse: Point, mirror: Point, vector_d: f64,
    ) -> SvgLayer {
        let center = Point::new(CENTER, CENTER);
        let max_d = MAX_MOUSE_MIRROR_DISTANCE;
        let depth_ratio = (vector_d / max_d).clamp(0.0, 1.0);

        // Inherit payload from previous layer if any.
        let (generation, inherited_depth_sum, inherited_travel_sum, inherited_count) =
            match self.layers.back() {
                Some(last) => (
                    last.xml.coil_generation + 1,
                    last.xml.coil_depth_sum + depth_ratio,
                    last.xml.coil_travel_sum + vector_d,
                    last.xml.coil_count + 1,
                ),
                None => (1, depth_ratio, vector_d, 1),
            };


        // Single 3D wireframe spring line attached to mouse and mirror.
        // Sample a helix along the mouse→mirror axis. Near side (mouse) keeps
        // large amplitude and tight curls; far side (mirror) attenuates so it
        // stretches away. The phase flips at the midpoint so the coil loops
        // around itself like a spring.
        let pull_ratio = depth_ratio;
        let radial_dir = f64::atan2(mouse.y - center.y, mouse.x - center.x);
        let perp_x = -radial_dir.sin();
        let perp_y = radial_dir.cos();
        let coil_r = 8.0 + pull_ratio.powi(2) * 160.0 + (inherited_count as f64).sqrt();
        let turns = 2.0 + pull_ratio * 6.0;
        let segments: usize = 32;

        let mut path_d = format!("M {} {}", mouse.x, mouse.y);
        for i in 1..=segments {
            let t = i as f64 / segments as f64;
            let base_x = mouse.x + t * (mirror.x - mouse.x);
            let base_y = mouse.y + t * (mirror.y - mouse.y);
            // Amplitude large near mouse, smaller near mirror.
            let amp = coil_r * (1.0 - 0.65 * t);
            // Phase: starts at 0 at mouse, flips to negative after center so far side coils inverse.
            let phase = if t <= 0.5 {
                t * turns * std::f64::consts::TAU
            } else {
                -(t - 0.5) * turns * std::f64::consts::TAU
            };
            let off_x = amp * phase.cos() * perp_x;
            let off_y = amp * phase.cos() * perp_y;
            path_d.push_str(&format!(" L {} {}", base_x + off_x, base_y + off_y));
        }

        // Hex index = position along the vector D from 0..distance_px.
        let hex_index = vector_d.ceil() as usize;
        let hex_t = (hex_index as f64 / max_d).clamp(0.0, 1.0);
        let hex_value = HexValue::from_distance_t(hex_t);

        // Compute depth-over-time for this generation.
        let depth_over_time = if vector_d > 0.0 {
            (inherited_count as f64 / vector_d) * 100.0
        } else {
            0.0
        };

        let xml = SvgLayerXml {
            id,
            cycle_created: self.cycle,
            t: self.cycle as f64 * 0.016_667,
            mouse_x: mouse.x,
            mouse_y: mouse.y,
            mirror_x: mirror.x,
            mirror_y: mirror.y,
            distance_px: vector_d.ceil() as usize,
            depth: depth_ratio,
            volume: pull_ratio * pull_ratio * pull_ratio,
            growth: 1.0 + depth_ratio,
            density: inherited_count as f64,
            decay: 1.0 / (inherited_count as f64),
            black_hex: HexValue::black().to_hex_string(),
            white_hex: hex_value.to_hex_string(),
            coil_generation: generation,
            coil_depth_sum: inherited_depth_sum,
            coil_travel_sum: inherited_travel_sum,
            coil_count: inherited_count,
            coil_hex_index: hex_index,
        };

        let svg_string = self.render_coil_layer_svg(
            &xml,
            generation,
            inherited_depth_sum,
            inherited_travel_sum,
            inherited_count,
            hex_index,
            depth_over_time,
            &path_d,
            coil_r,
        );

        SvgLayer { id, xml, svg_string }
    }

    fn render_coil_svg1(
        &self, mouse: Point, mirror: Point, vector_d: f64,
    ) -> String {
        let black = &self.svg1.black;
        let white = &self.svg1.white;
        let black_hex = HexValue::black().to_hex_string();
        let white_hex = HexValue::white().to_hex_string();
        let depth_over_time = if vector_d > 0.0 {
            (self.layers.len() as f64 / vector_d) * 100.0
        } else {
            0.0
        };

        format!(r##"<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1080" viewBox="0 0 1080 1080">
  <rect width="100%" height="100%" fill="#08050a"/>
  <metadata>
    <nixstring:svg1 xmlns:nixstring="http://nixstring.local/ns"
      mode="coil"
      distance_px="{}"
      max_distance_px="{}"
      transition_values="{}"
      depth_over_time="{}"
      center_x="{}"
      center_y="{}"
    />
  </metadata>
  <line x1="{}" y1="{}" x2="{}" y2="{}" stroke="#333" stroke-width="0.5" opacity="0.3"/>
  <circle cx="{}" cy="{}" r="4" fill="{}"/>
  <circle cx="{}" cy="{}" r="4" fill="{}"/>
</svg>"##,
            self.svg1.distance_px,
            self.svg1.max_distance_px,
            self.svg1.transition_values.len(),
            depth_over_time,
            self.svg1.center.x,
            self.svg1.center.y,
            mouse.x, mouse.y, mirror.x, mirror.y,
            black.x, black.y, black_hex,
            white.x, white.y, white_hex,
        )
    }

    /// Render the sampled spring path as a single SVG line.
    fn render_coil_layer_svg(
        &self,
        xml: &SvgLayerXml,
        generation: usize,
        inherited_depth_sum: f64,
        inherited_travel_sum: f64,
        inherited_count: usize,
        hex_index: usize,
        depth_over_time: f64,
        path_d: &str,
        coil_r: f64,
    ) -> String {
        format!(r##"<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1080" viewBox="0 0 1080 1080" opacity="0.75">
  <metadata>
    <nixstring:layer xmlns:nixstring="http://nixstring.local/ns"
      id="{}"
      mode="coil"
      cycle_created="{}"
      t="{}"
      mouse_x="{}"
      mouse_y="{}"
      mirror_x="{}"
      mirror_y="{}"
      distance_px="{}"
      depth="{}"
      volume="{}"
      growth="{}"
      density="{}"
      decay="{}"
      black_hex="{}"
      white_hex="{}"
      generation="{}"
      inherited_depth_sum="{}"
      inherited_travel_sum="{}"
      inherited_count="{}"
      hex_index="{}"
      depth_over_time="{}"
      coil_r="{}"
    />
  </metadata>
  <path d="{}" fill="none" stroke="{}" stroke-width="{}" stroke-linecap="round" stroke-linejoin="round"/>
</svg>"##,
            xml.id,
            xml.cycle_created,
            xml.t,
            xml.mouse_x, xml.mouse_y,
            xml.mirror_x, xml.mirror_y,
            xml.distance_px,
            xml.depth,
            xml.volume,
            xml.growth,
            xml.density,
            xml.decay,
            xml.black_hex,
            xml.white_hex,
            generation,
            inherited_depth_sum,
            inherited_travel_sum,
            inherited_count,
            hex_index,
            depth_over_time,
            coil_r,
            path_d,
            xml.white_hex,
            0.5 + xml.depth * 3.0,
        )
    }

    /// Experiment 2: fluid morphing sphere lit by three lights.
    ///
    /// Lights:
    ///   1. center_light — midpoint between mouse and mirror mouse (the fixed 0 reference).
    ///   2. mirror_light — the mirror mouse position.
    ///   3. light3 — user-placeable; defaults to screen center until dragged.
    ///
    /// The sphere is drawn as a soft mesh of small circles. Color and opacity come from
    /// the embedding math (depth = svg_count / vector_d * 100, hex transition values).
    /// Clicking starts a slow morph from placement to the dragged-away shape.
    pub fn tick_fluid(
        &mut self,
        mouse: Point,
        light3: Point,
        started: bool,
        elapsed: f64,
    ) -> RenderOutput {
        self.cycle += 1;

        let center = Point::new(CENTER, CENTER);
        let mirror = mouse.mirror_through(center);
        let vector_d = mouse.distance(mirror);
        let max_d = MAX_MOUSE_MIRROR_DISTANCE;
        let depth_ratio = (vector_d / max_d).clamp(0.0, 1.0);

        // Center light is the midpoint of the mouse-mirror line (always 0 reference).
        let center_light = Point::new(
            (mouse.x + mirror.x) / 2.0,
            (mouse.y + mirror.y) / 2.0,
        );

        // Embedding depth: number of produced layers divided by vector_d * 100.
        let depth_over_time = if vector_d > 0.0 {
            (self.layers.len() as f64 / vector_d) * 100.0
        } else {
            0.0
        };
        let hex_index = (depth_over_time as usize).min(255);
        let _base_hex = HexValue::from_distance_t(hex_index as f64 / 255.0);

        // Smooth morph progress: click starts; full morph over FLUID_MORPH_SECONDS.
        let morph = if started {
            (elapsed / FLUID_MORPH_SECONDS).clamp(0.0, 1.0)
        } else {
            0.0
        };
        let eased = morph * morph * (3.0 - 2.0 * morph); // smoothstep

        // Sphere center: starts at mouse when not started, morphs toward center_light as it grows.
        let sphere_cx = mouse.x + eased * (center_light.x - mouse.x);
        let sphere_cy = mouse.y + eased * (center_light.y - mouse.y);

        // Sphere radius: starts tiny, grows with depth_ratio and morph.
        let base_radius = 10.0 + depth_ratio * 160.0 + eased * 80.0;

        // Build soft sphere mesh.
        let mut circles = String::new();
        let n = FLUID_SPHERE_VERTICES;
        for i in 0..n {
            let theta = i as f64 / n as f64 * std::f64::consts::TAU;
            // Add a second harmonic so it is not a perfect circle.
            let r = base_radius * (1.0 + 0.12 * (theta * 3.0).sin() * eased);
            let vx = sphere_cx + r * theta.cos();
            let vy = sphere_cy + r * theta.sin();

            // Light contribution from each of the 3 lights.
            let d1 = 1.0 / (1.0 + Point::new(vx, vy).distance(center_light));
            let d2 = 1.0 / (1.0 + Point::new(vx, vy).distance(mirror));
            let d3 = 1.0 / (1.0 + Point::new(vx, vy).distance(light3));
            let total = d1 + d2 + d3;

            // Color shifts by light position using hex wheel.
            let light_t = (total / 0.03).clamp(0.0, 1.0);
            let lit_hex = HexValue::from_distance_t((depth_ratio + light_t * (1.0 - depth_ratio)).clamp(0.0, 1.0));
            let color = lit_hex.to_hex_string();
            let alpha = (0.15 + total * 3.0).clamp(0.1, 0.85);
            let radius = 2.0 + 5.0 * total;

            circles.push_str(
                &format!(
                    r#"<circle cx="{}" cy="{}" r="{}" fill="{}" opacity="{}"/>"#,
                    vx, vy, radius, color, alpha
                )
            );
        }

        // Base SVG1 with the three light markers.
        let svg1 = self.render_fluid_svg1(mouse, mirror, center_light, light3, depth_over_time);

        let svg_string = format!(
            r##"<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1080" viewBox="0 0 1080 1080" opacity="0.9">
  <metadata>
    <nixstring:fluid xmlns:nixstring="http://nixstring.local/ns"
      mode="fluid"
      distance_px="{}"
      depth_over_time="{}"
      morph="{}"
      started="{}"
      center_light_x="{}"
      center_light_y="{}"
      mirror_light_x="{}"
      mirror_light_y="{}"
      light3_x="{}"
      light3_y="{}"
    />
  </metadata>
  {}
</svg>"##,
            vector_d.ceil() as usize,
            depth_over_time,
            eased,
            started,
            center_light.x, center_light.y,
            mirror.x, mirror.y,
            light3.x, light3.y,
            circles
        );

        RenderOutput {
            phase: "fluid".to_string(),
            svg_stack: vec![svg1, svg_string],
            locked: depth_ratio >= 1.0,
            confirmed: started && eased >= 1.0,
            shader_3d_unit: Some(depth_over_time),
            cycle: self.cycle,
            gc_culled: 0,
            gc_kept: self.layers.len(),
        }
    }

    fn render_fluid_svg1(
        &self, mouse: Point, mirror: Point, center_light: Point, light3: Point, depth_over_time: f64,
    ) -> String {
        format!(r##"<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1080" viewBox="0 0 1080 1080">
  <rect width="100%" height="100%" fill="#08050a"/>
  <metadata>
    <nixstring:svg1 xmlns:nixstring="http://nixstring.local/ns"
      mode="fluid"
      distance_px="{}"
      max_distance_px="{}"
      transition_values="{}"
      depth_over_time="{}"
      center_x="{}"
      center_y="{}"
    />
  </metadata>
  <line x1="{}" y1="{}" x2="{}" y2="{}" stroke="#333" stroke-width="0.5" opacity="0.3"/>
  <circle cx="{}" cy="{}" r="4" fill="#00ffcc" opacity="0.8"/>
  <circle cx="{}" cy="{}" r="4" fill="#ffffff" opacity="0.8"/>
  <circle cx="{}" cy="{}" r="6" fill="none" stroke="#00ffcc" stroke-width="1.5" opacity="0.6"/>
  <circle cx="{}" cy="{}" r="6" fill="none" stroke="#ff00aa" stroke-width="1.5" opacity="0.6"/>
</svg>"##,
            self.svg1.distance_px,
            self.svg1.max_distance_px,
            self.svg1.transition_values.len(),
            depth_over_time,
            self.svg1.center.x,
            self.svg1.center.y,
            mouse.x, mouse.y, mirror.x, mirror.y,
            mouse.x, mouse.y,
            mirror.x, mirror.y,
            center_light.x, center_light.y,
            light3.x, light3.y,
        )
    }

    /// Deterministic garbage collection.
    /// A layer survives only if it stays within the active spherical shell and vector course.
    fn gc(&mut self, _mouse: Point) {
        let active_distance_px = self.svg1.distance_px;

        self.layers.retain(|layer| {
            let age = self.cycle.saturating_sub(layer.xml.cycle_created);
            if age > MAX_LAYER_AGE_CYCLES {
                return false;
            }

            // Spherical expansion rule: a layer at radius R persists while the current
            // expansion radius is at least R. Shells beyond the current front dissipate.
            // All angles around the active shell are retained so the stack forms a sphere
            // cross-section rather than a thin vector beam.
            if layer.xml.distance_px > active_distance_px + MAX_LAYER_DISTANCE_DRIFT_PX {
                return false;
            }

            true
        });

        // Hard cap: evict oldest layers when the stack still exceeds the budget.
        while self.layers.len() > MAX_SVG_LAYERS {
            self.layers.pop_front();
        }
    }

    fn create_layer(&self, id: usize, mouse: Point) -> SvgLayer {
        let mirror = mouse.mirror_through(self.svg1.center);
        let distance = mouse.distance(mirror);
        let depth = distance / MAX_MOUSE_MIRROR_DISTANCE;
        let volume = depth * depth * depth; // unit cube scaling
        let growth = 1.0 + depth;
        let density = self.layers.len() as f64 + 1.0;
        let decay = 1.0 / density;

        let last_hex = self.svg1.transition_values.last()
            .copied()
            .unwrap_or_else(HexValue::white);

        let xml = SvgLayerXml {
            id,
            cycle_created: self.cycle,
            t: self.cycle as f64 * 0.016_667, // 60 fps assumed
            mouse_x: mouse.x,
            mouse_y: mouse.y,
            mirror_x: mirror.x,
            mirror_y: mirror.y,
            distance_px: distance.ceil() as usize,
            depth,
            volume,
            growth,
            density,
            decay,
            black_hex: HexValue::black().to_hex_string(),
            white_hex: last_hex.to_hex_string(),
            coil_generation: 0,
            coil_depth_sum: 0.0,
            coil_travel_sum: 0.0,
            coil_count: 0,
            coil_hex_index: 0,
        };

        let svg_string = self.render_layer_svg(&xml);
        SvgLayer { id, xml, svg_string }
    }

    /// Confirm array stability at 50% arc length and compute 3D unit.
    /// Once confirmed, the unit stays locked until the stack drops below minimum size.
    fn confirm(&mut self) {
        if self.layers.len() < 4 {
            // Drop confirmation only if we no longer have enough layers to measure a unit.
            if self.layers.len() < 2 {
                self.confirmed = false;
                self.shader_3d_unit = None;
            }
            return;
        }

        // Compute cumulative Bezier arc length.
        let mut total_length = 0.0;
        let mut segments = Vec::new();
        for i in 0..self.layers.len() - 1 {
            let a = Point::new(self.layers[i].xml.mouse_x, self.layers[i].xml.mouse_y);
            let b = Point::new(self.layers[i + 1].xml.mouse_x, self.layers[i + 1].xml.mouse_y);
            let d = a.distance(b);
            total_length += d;
            segments.push(d);
        }

        // Find distance at 50%.
        let half = total_length / 2.0;
        let mut acc = 0.0;
        let mut stable = true;
        let first_seg = segments[0];
        for d in &segments {
            // Uniform spacing if every segment is within 1px of the first.
            if (d - first_seg).abs() > 1.0 {
                stable = false;
                break;
            }
            acc += d;
            if acc >= half {
                break;
            }
        }

        if stable {
            self.confirmed = true;
            // 3D unit = average distance between SVGs.
            self.shader_3d_unit = Some(total_length / segments.len() as f64);
        }
    }

    /// Render SVG 1: black and white dots with embedded XML.
    fn render_svg1(&self) -> String {
        let black = &self.svg1.black;
        let white = &self.svg1.white;
        let black_hex = HexValue::black().to_hex_string();
        let white_hex = HexValue::white().to_hex_string();
        let locked = if self.svg1.locked { "true" } else { "false" };
        let values_count = self.svg1.transition_values.len();

        format!(r##"<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1080" viewBox="0 0 1080 1080">
  <rect width="100%" height="100%" fill="#08050a"/>
  <metadata>
    <nixstring:svg1 xmlns:nixstring="http://nixstring.local/ns"
      locked="{}"
      distance_px="{}"
      max_distance_px="{}"
      transition_values="{}"
      center_x="{}"
      center_y="{}"
    />
  </metadata>
  <line x1="{}" y1="{}" x2="{}" y2="{}" stroke="#333" stroke-width="0.5" opacity="0.3"/>
  <circle cx="{}" cy="{}" r="4" fill="{}"/>
  <circle cx="{}" cy="{}" r="4" fill="{}"/>
</svg>"##,
            locked,
            self.svg1.distance_px,
            self.svg1.max_distance_px,
            values_count,
            self.svg1.center.x,
            self.svg1.center.y,
            self.svg1.mouse.x, self.svg1.mouse.y, self.svg1.mirror.x, self.svg1.mirror.y,
            black.x, black.y, black_hex,
            white.x, white.y, white_hex,
        )
    }

    /// Render a stacked SVG layer with embedded XML.
    fn render_layer_svg(&self, xml: &SvgLayerXml) -> String {
        format!(r##"<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1080" viewBox="0 0 1080 1080" opacity="0.7">
  <metadata>
    <nixstring:layer xmlns:nixstring="http://nixstring.local/ns"
      id="{}"
      cycle_created="{}"
      t="{}"
      mouse_x="{}"
      mouse_y="{}"
      mirror_x="{}"
      mirror_y="{}"
      distance_px="{}"
      depth="{}"
      volume="{}"
      growth="{}"
      density="{}"
      decay="{}"
      black_hex="{}"
      white_hex="{}"
    />
  </metadata>
  <rect x="{}" y="{}" width="{}" height="{}" fill="none" stroke="{}" stroke-width="{}"/>
</svg>"##,
            xml.id,
            xml.cycle_created,
            xml.t,
            xml.mouse_x, xml.mouse_y,
            xml.mirror_x, xml.mirror_y,
            xml.distance_px,
            xml.depth,
            xml.volume,
            xml.growth,
            xml.density,
            xml.decay,
            xml.black_hex,
            xml.white_hex,
            xml.mouse_x - xml.depth * 10.0,
            xml.mouse_y - xml.depth * 10.0,
            xml.depth * 20.0,
            xml.depth * 20.0,
            xml.white_hex,
            0.5 + xml.depth * 2.0,
        )
    }

}/// Output of one render tick.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RenderOutput {
    pub phase: String,
    pub svg_stack: Vec<String>,
    pub locked: bool,
    pub confirmed: bool,
    pub shader_3d_unit: Option<f64>,
    pub cycle: u64,
    pub gc_culled: usize,
    pub gc_kept: usize,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn center_and_max_distance_are_deterministic() {
        assert_eq!(CENTER, 540.0);
        assert!((MAX_MOUSE_MIRROR_DISTANCE - 1527.05).abs() < 0.1);
    }

    #[test]
    fn svg1_locks_at_max_distance() {
        let mut r = Renderer::new();
        let corner = Point::new(0.0, 0.0);
        let out = r.tick(corner);
        assert!(out.locked);
        assert_eq!(r.svg1.transition_values.len(), r.svg1.max_distance_px + 1);
    }

    #[test]
    fn mirrored_point_is_correct() {
        let p = Point::new(100.0, 200.0);
        let c = Point::new(540.0, 540.0);
        let m = p.mirror_through(c);
        assert_eq!(m.x, 980.0);
        assert_eq!(m.y, 880.0);
    }
}
