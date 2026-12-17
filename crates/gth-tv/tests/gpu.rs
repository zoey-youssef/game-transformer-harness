//! The GPU's picture against one worked out here, pixel by pixel, for every turn and size
//! (docs/tv.md, "Tests"). wgpu's validation is on, and an error in it panics.
//!
//! Without a GPU these tests pass without running, unless `GTH_TV_REQUIRE_GPU` is set, as it
//! is in CI.

use gth_tv::gpu::{Gpu, ready};
use gth_tv::picture::{Picture, Size, Turn, place};

const FORMAT: wgpu::TextureFormat = wgpu::TextureFormat::Bgra8Unorm;

fn gpu() -> Option<Gpu> {
    let mut descriptor = wgpu::InstanceDescriptor::new_without_display_handle();
    descriptor.flags = wgpu::InstanceFlags::VALIDATION | wgpu::InstanceFlags::DEBUG;
    let instance = wgpu::Instance::new(descriptor);
    let adapter = ready(instance.request_adapter(&Default::default()));
    match adapter {
        Ok(adapter) => {
            println!("{:?}", adapter.get_info());
            Some(ready(Gpu::new(&adapter, FORMAT)).unwrap())
        }
        Err(error) => {
            assert!(
                std::env::var_os("GTH_TV_REQUIRE_GPU").is_none(),
                "no GPU: {error}"
            );
            eprintln!("skipped: no GPU ({error})");
            None
        }
    }
}

/// Draws on a `panel` and reads it back as RGB, rows from the top.
fn drawn(gpu: &Gpu, panel: (u32, u32), turn: Turn, size: Size) -> Vec<[u8; 3]> {
    let extent = wgpu::Extent3d {
        width: panel.0,
        height: panel.1,
        depth_or_array_layers: 1,
    };
    let texture = gpu.device().create_texture(&wgpu::TextureDescriptor {
        label: Some("panel"),
        size: extent,
        mip_level_count: 1,
        sample_count: 1,
        dimension: wgpu::TextureDimension::D2,
        format: FORMAT,
        usage: wgpu::TextureUsages::RENDER_ATTACHMENT | wgpu::TextureUsages::COPY_SRC,
        view_formats: &[],
    });
    gpu.draw(&texture.create_view(&Default::default()), panel, turn, size);
    let row = (panel.0 * 4).next_multiple_of(wgpu::COPY_BYTES_PER_ROW_ALIGNMENT);
    let buffer = gpu.device().create_buffer(&wgpu::BufferDescriptor {
        label: Some("read back"),
        size: u64::from(row * panel.1),
        usage: wgpu::BufferUsages::COPY_DST | wgpu::BufferUsages::MAP_READ,
        mapped_at_creation: false,
    });
    let mut encoder = gpu.device().create_command_encoder(&Default::default());
    encoder.copy_texture_to_buffer(
        texture.as_image_copy(),
        wgpu::TexelCopyBufferInfo {
            buffer: &buffer,
            layout: wgpu::TexelCopyBufferLayout {
                offset: 0,
                bytes_per_row: Some(row),
                rows_per_image: None,
            },
        },
        extent,
    );
    gpu.queue().submit([encoder.finish()]);
    buffer.map_async(wgpu::MapMode::Read, .., |mapped| mapped.unwrap());
    (gpu.device().poll(wgpu::PollType::wait_indefinitely())).unwrap();
    let bytes = buffer.get_mapped_range(..).unwrap();
    (0..panel.1)
        .flat_map(|y| (0..panel.0).map(move |x| (y * row + x * 4) as usize))
        .map(|at| [bytes[at + 2], bytes[at + 1], bytes[at]])
        .collect()
}

/// A picture whose every pixel differs from its neighbours and from its mirror images.
fn game(width: u32, height: u32) -> Vec<u8> {
    (0..height)
        .flat_map(|y| (0..width).map(move |x| (x, y)))
        .flat_map(|(x, y)| {
            [
                (x * 37 % 251) as u8,
                (y * 53 % 241) as u8,
                ((x + 2 * y) % 2 * 255) as u8,
            ]
        })
        .collect()
}

/// The canvas pixel shown at the panel's (`x`, `y`): turning the canvas clockwise, undone.
fn on_canvas(panel: (u32, u32), turn: Turn, x: u32, y: u32) -> (u32, u32) {
    match turn {
        Turn::None => (x, y),
        Turn::Right => (y, panel.0 - 1 - x),
        Turn::Half => (panel.0 - 1 - x, panel.1 - 1 - y),
        Turn::Left => (panel.1 - 1 - y, x),
    }
}

#[test]
fn every_turn_shows_every_pixel_where_it_belongs() {
    let Some(mut gpu) = gpu() else { return };
    for (w, h) in [(7, 5), (24, 32), (5, 11)] {
        let rgb = game(w, h);
        gpu.set_game(w, h, &rgb);
        // Landscape, portrait, odd sizes, and one the picture doesn't fit on.
        for panel in [(192, 108), (90, 160), (101, 67), (20, 20)] {
            for turn in Turn::ALL {
                let canvas = turn.canvas(panel);
                let at = place((w, h), canvas, Size::Whole);
                let shown = drawn(&gpu, panel, turn, Size::Whole);
                for y in 0..panel.1 {
                    for x in 0..panel.0 {
                        let (cx, cy) = on_canvas(panel, turn, x, y);
                        let (dx, dy) = (cx as i32 - at.x, cy as i32 - at.y);
                        let inside = (0..at.width as i32).contains(&dx)
                            && (0..at.height as i32).contains(&dy);
                        let expected = if inside {
                            let (px, py) = (dx as u32 * w / at.width, dy as u32 * h / at.height);
                            let i = ((py * w + px) * 3) as usize;
                            [rgb[i], rgb[i + 1], rgb[i + 2]]
                        } else {
                            [0; 3]
                        };
                        assert_eq!(
                            shown[(y * panel.0 + x) as usize],
                            expected,
                            "{w}x{h} on {panel:?} turned {turn:?}, at ({x}, {y})"
                        );
                    }
                }
            }
        }
    }
}

/// Filling the screen draws each of the game's pixels as a block, mixing only where two meet.
#[test]
fn filling_keeps_pixels_flat() {
    let Some(mut gpu) = gpu() else { return };
    let (w, h) = (4, 3);
    let rgb = game(w, h);
    gpu.set_game(w, h, &rgb);
    let panel = (101, 75); // 25 times, less than one pixel over
    let at = place((w, h), panel, Size::Fill);
    let shown = drawn(&gpu, panel, Turn::None, Size::Fill);
    for py in 0..h {
        for px in 0..w {
            let i = ((py * w + px) * 3) as usize;
            // All of the block but its outermost pixels.
            for (fx, fy) in [(0.1, 0.1), (0.5, 0.5), (0.9, 0.9)] {
                let x = at.x + ((f64::from(px) + fx) * f64::from(at.width) / f64::from(w)) as i32;
                let y = at.y + ((f64::from(py) + fy) * f64::from(at.height) / f64::from(h)) as i32;
                let pixel = shown[(y as u32 * panel.0 + x as u32) as usize];
                assert_eq!(pixel, rgb[i..i + 3], "block ({px}, {py}) at ({x}, {y})");
            }
        }
    }
}

#[test]
fn the_menu_lies_over_the_game_and_turns_with_it() {
    let Some(mut gpu) = gpu() else { return };
    gpu.set_game(2, 2, &[200; 12]);
    let panel = (64, 36);
    for turn in Turn::ALL {
        let canvas = turn.canvas(panel);
        // Half dark all over, with one white pixel near the canvas's top left.
        let mut menu = Picture::new(canvas.0, canvas.1, [0, 0, 0, 128]);
        let dot = (3, 5);
        let i = ((dot.1 * canvas.0 + dot.0) * 4) as usize;
        menu.rgba[i..i + 4].copy_from_slice(&[255; 4]);
        gpu.set_menu(Some(&menu));
        let shown = drawn(&gpu, panel, turn, Size::Whole);
        let at = place((2, 2), canvas, Size::Whole);
        for y in 0..panel.1 {
            for x in 0..panel.0 {
                let (cx, cy) = on_canvas(panel, turn, x, y);
                let [r, g, b] = shown[(y * panel.0 + x) as usize];
                assert!(r == g && g == b);
                let inside = (at.x..at.x + at.width as i32).contains(&(cx as i32))
                    && (at.y..at.y + at.height as i32).contains(&(cy as i32));
                let expected = match ((cx, cy) == dot, inside) {
                    (true, _) => 255,
                    (_, true) => 100, // 200 * (1 - 128 / 255) is 99.6
                    _ => 0,
                };
                assert!(
                    r.abs_diff(expected) <= 1,
                    "{turn:?} ({x}, {y}): {r}, not {expected}"
                );
            }
        }
    }
    gpu.set_menu(None);
    let shown = drawn(&gpu, panel, Turn::None, Size::Whole);
    assert_eq!(
        shown[(18 * 64 + 32) as usize],
        [200; 3],
        "no menu, no shade"
    );
}
