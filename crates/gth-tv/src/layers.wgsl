// One layer: a picture drawn into a rectangle of the canvas, the canvas turned onto the panel.

struct Layer {
    // On the canvas, in pixels: x, y, width, height.
    rect: vec4f,
    canvas: vec2f,
    // Quarter turns clockwise.
    quarters: u32,
    unused: u32,
}

@group(0) @binding(0) var<uniform> layer: Layer;
@group(0) @binding(1) var picture: texture_2d<f32>;
@group(0) @binding(2) var linear: sampler;

struct Corner {
    @builtin(position) position: vec4f,
    // In the picture's own pixels.
    @location(0) texel: vec2f,
}

@vertex
fn vertex(@builtin(vertex_index) index: u32) -> Corner {
    let corner = vec2f(f32(index & 1u), f32(index >> 1u));
    // 0 to 1 across the canvas, y down; then across the panel.
    let at = (layer.rect.xy + corner * layer.rect.zw) / layer.canvas;
    var panel = at;
    switch layer.quarters {
        case 1u: { panel = vec2f(1.0 - at.y, at.x); }
        case 2u: { panel = vec2f(1.0 - at.x, 1.0 - at.y); }
        case 3u: { panel = vec2f(at.y, 1.0 - at.x); }
        default: {}
    }
    var out: Corner;
    out.position = vec4f(panel.x * 2.0 - 1.0, 1.0 - panel.y * 2.0, 0.0, 1.0);
    out.texel = corner * vec2f(textureDimensions(picture));
    return out;
}

// Sharp at any scale: each of the picture's pixels is one flat block, and only a screen pixel
// that straddles two blocks mixes them. At a whole scale none does, so it's exact.
@fragment
fn fragment(in: Corner) -> @location(0) vec4f {
    let size = vec2f(textureDimensions(picture));
    let scale = layer.rect.zw / size;
    let seam = floor(in.texel + 0.5);
    let at = seam + clamp((in.texel - seam) * scale, vec2f(-0.5), vec2f(0.5));
    return textureSampleLevel(picture, linear, at / size, 0.0);
}
