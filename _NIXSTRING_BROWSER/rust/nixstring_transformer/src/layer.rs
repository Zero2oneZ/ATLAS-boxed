//! Layer compositor for SVG/XML animation.
//!
//! Each Layer carries an SVG fragment, an opacity value (0..1), a blend mode,
//! and a z-index. The compositor stacks layers into a single SVG document.

use serde::{Deserialize, Serialize};
use usvg::TreeParsing;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Layer {
    pub id: String,
    pub svg_fragment: String,
    pub opacity: f32,
    pub blend_mode: BlendMode,
    pub z_index: i32,
    pub transform: Transform,
    pub visible: bool,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub enum BlendMode {
    Normal,
    Multiply,
    Screen,
    Overlay,
    Difference,
}

impl Default for BlendMode {
    fn default() -> Self { BlendMode::Normal }
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, Default)]
pub struct Transform {
    pub tx: f32,
    pub ty: f32,
    pub rotate_deg: f32,
    pub scale_x: f32,
    pub scale_y: f32,
}

impl Transform {
    pub fn identity() -> Self {
        Self { tx: 0.0, ty: 0.0, rotate_deg: 0.0, scale_x: 1.0, scale_y: 1.0 }
    }

    pub fn to_svg_attr(&self) -> String {
        format!(
            "translate({},{}) rotate({}) scale({},{})",
            self.tx, self.ty, self.rotate_deg, self.scale_x, self.scale_y
        )
    }
}

impl Layer {
    pub fn new(id: impl Into<String>, svg: impl Into<String>) -> Self {
        Self {
            id: id.into(),
            svg_fragment: svg.into(),
            opacity: 1.0,
            blend_mode: BlendMode::Normal,
            z_index: 0,
            transform: Transform::identity(),
            visible: true,
        }
    }

    /// Wrap this layer's fragment in a <g> with opacity + transform.
    pub fn render(&self) -> String {
        if !self.visible {
            return String::new();
        }
        let blend = match self.blend_mode {
            BlendMode::Normal => "normal",
            BlendMode::Multiply => "multiply",
            BlendMode::Screen => "screen",
            BlendMode::Overlay => "overlay",
            BlendMode::Difference => "difference",
        };
        format!(
            r#"<g id="{}" opacity="{:.3}" style="mix-blend-mode:{}" transform="{}">
  {}
</g>"#,
            self.id,
            self.opacity,
            blend,
            self.transform.to_svg_attr(),
            self.svg_fragment
        )
    }
}

/// Stack of layers sorted by z-index.
#[derive(Debug, Default, Clone, Serialize, Deserialize)]
pub struct LayerStack {
    layers: Vec<Layer>,
    width: u32,
    height: u32,
    viewbox: String,
}

impl LayerStack {
    pub fn new(width: u32, height: u32) -> Self {
        Self {
            layers: Vec::new(),
            width,
            height,
            viewbox: format!("0 0 {} {}", width, height),
        }
    }

    pub fn push(&mut self, layer: Layer) {
        self.layers.push(layer);
        self.layers.sort_by_key(|l| l.z_index);
    }

    pub fn remove(&mut self, id: &str) {
        self.layers.retain(|l| l.id != id);
    }

    /// Compose all layers into a single SVG document string.
    pub fn compose(&self) -> String {
        let body: String = self.layers.iter().map(|l| l.render()).collect::<Vec<_>>().join("\n");
        format!(
            r#"<svg xmlns="http://www.w3.org/2000/svg" width="{}" height="{}" viewBox="{}">
<defs>
  <filter id="pixelate">
    <feFlood x="0" y="0" width="4" height="4" flood-color="black" result="flood"/>
    <feComposite in="SourceGraphic" in2="flood" operator="in" result="composite1"/>
    <feTile in="composite1" result="tile1"/>
    <feComposite in="SourceGraphic" in2="tile1" operator="in" result="composite2"/>
  </filter>
</defs>
{}
</svg>"#,
            self.width, self.height, self.viewbox, body
        )
    }

    /// Rasterize to PNG bytes (requires resvg + tiny-skia).
    pub fn rasterize(&self) -> anyhow::Result<Vec<u8>> {
        let svg_text = self.compose();
        let opt = usvg::Options::default();
        let tree = usvg::Tree::from_str(&svg_text, &opt)?;
        let pixmap_size = tree.size.to_int_size();
        let mut pixmap = tiny_skia::Pixmap::new(pixmap_size.width(), pixmap_size.height())
            .ok_or_else(|| anyhow::anyhow!("failed to create pixmap"))?;
        resvg::render(
            &tree,
            tiny_skia::Transform::identity(),
            &mut pixmap.as_mut(),
        );
        Ok(pixmap.encode_png()?)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn layer_render() {
        let l = Layer::new("test", "<rect width='10' height='10'/>")
            .opacity(0.5)
            .blend_mode(BlendMode::Overlay);
        let r = l.render();
        assert!(r.contains("opacity=\"0.500\""));
        assert!(r.contains("mix-blend-mode:overlay"));
    }
}

// Builder helper
impl Layer {
    pub fn opacity(mut self, v: f32) -> Self { self.opacity = v.clamp(0.0, 1.0); self }
    pub fn blend_mode(mut self, m: BlendMode) -> Self { self.blend_mode = m; self }
    pub fn z_index(mut self, z: i32) -> Self { self.z_index = z; self }
    pub fn transform(mut self, t: Transform) -> Self { self.transform = t; self }
    pub fn visible(mut self, v: bool) -> Self { self.visible = v; self }
}
