//! Drawing on the GPU (docs/tv.md, "Drawing"): the game's picture and the menu over it, both
//! turned onto the panel. It draws into any texture view, so the tests read back what the
//! window would show.

use wgpu::util::DeviceExt as _;

use crate::picture::{Picture, Rect, Size, Turn, place};

/// The result of one of wgpu's futures. Off the web they are done when made, so this needs no
/// executor.
pub fn ready<T>(future: impl Future<Output = T>) -> T {
    let mut future = std::pin::pin!(future);
    let mut context = std::task::Context::from_waker(std::task::Waker::noop());
    loop {
        if let std::task::Poll::Ready(value) = future.as_mut().poll(&mut context) {
            return value;
        }
        std::thread::yield_now();
    }
}

/// The bytes of `Layer` in layers.wgsl.
const UNIFORM_BYTES: usize = 32;

/// One picture and where it goes.
struct Layer {
    uniforms: wgpu::Buffer,
    /// The texture, what binds it, and its size; `None` until there is a picture.
    picture: Option<(wgpu::Texture, wgpu::BindGroup, (u32, u32))>,
}

impl Layer {
    /// Shows `rgba`, a picture of `size`, from now on.
    fn show(&mut self, shared: &Shared, size: (u32, u32), rgba: &[u8]) {
        if !matches!(&self.picture, Some((_, _, now)) if *now == size) {
            self.picture = Some(self.texture(shared, size));
        }
        let Some((texture, _, _)) = &self.picture else {
            return;
        };
        shared.queue.write_texture(
            texture.as_image_copy(),
            rgba,
            wgpu::TexelCopyBufferLayout {
                offset: 0,
                bytes_per_row: Some(size.0 * 4),
                rows_per_image: None,
            },
            texture.size(),
        );
    }

    fn texture(
        &self,
        shared: &Shared,
        size: (u32, u32),
    ) -> (wgpu::Texture, wgpu::BindGroup, (u32, u32)) {
        let texture = shared.device.create_texture(&wgpu::TextureDescriptor {
            label: Some("picture"),
            size: wgpu::Extent3d {
                width: size.0,
                height: size.1,
                depth_or_array_layers: 1,
            },
            mip_level_count: 1,
            sample_count: 1,
            dimension: wgpu::TextureDimension::D2,
            format: wgpu::TextureFormat::Rgba8Unorm,
            usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST,
            view_formats: &[],
        });
        let view = texture.create_view(&Default::default());
        let group = shared.device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("layer"),
            layout: &shared.bindings,
            entries: &[
                wgpu::BindGroupEntry {
                    binding: 0,
                    resource: self.uniforms.as_entire_binding(),
                },
                wgpu::BindGroupEntry {
                    binding: 1,
                    resource: wgpu::BindingResource::TextureView(&view),
                },
                wgpu::BindGroupEntry {
                    binding: 2,
                    resource: wgpu::BindingResource::Sampler(&shared.sampler),
                },
            ],
        });
        (texture, group, size)
    }
}

/// What making a layer's texture needs.
struct Shared {
    device: wgpu::Device,
    queue: wgpu::Queue,
    bindings: wgpu::BindGroupLayout,
    sampler: wgpu::Sampler,
}

/// Draws the game and the menu.
pub struct Gpu {
    shared: Shared,
    pipeline: wgpu::RenderPipeline,
    game: Layer,
    menu: Layer,
    /// The game's last picture as RGBA, kept to reuse its memory.
    rgba: Vec<u8>,
}

impl Gpu {
    /// Opens `adapter`'s device and prepares to draw on targets of `format`, which must not be
    /// an sRGB one: the games' bytes go to the screen as they are.
    pub async fn new(adapter: &wgpu::Adapter, format: wgpu::TextureFormat) -> Result<Gpu, String> {
        if format.is_srgb() {
            return Err(format!("{format:?} would change the games' colours"));
        }
        let (device, queue) = (adapter.request_device(&wgpu::DeviceDescriptor {
            label: Some("gth-tv"),
            // What the adapter has: a menu picture is as large as the screen, over the
            // defaults' 8192 on none today but not worth a limit of ours.
            required_limits: adapter.limits(),
            ..Default::default()
        }))
        .await
        .map_err(|error| format!("cannot open the GPU: {error}"))?;
        let shader = device.create_shader_module(wgpu::include_wgsl!("layers.wgsl"));
        let visible = wgpu::ShaderStages::VERTEX_FRAGMENT;
        let binding = |binding, visibility, ty| wgpu::BindGroupLayoutEntry {
            binding,
            visibility,
            ty,
            count: None,
        };
        let bindings = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("layer"),
            entries: &[
                binding(
                    0,
                    visible,
                    wgpu::BindingType::Buffer {
                        ty: wgpu::BufferBindingType::Uniform,
                        has_dynamic_offset: false,
                        min_binding_size: std::num::NonZeroU64::new(UNIFORM_BYTES as u64),
                    },
                ),
                binding(
                    1,
                    visible,
                    wgpu::BindingType::Texture {
                        sample_type: wgpu::TextureSampleType::Float { filterable: true },
                        view_dimension: wgpu::TextureViewDimension::D2,
                        multisampled: false,
                    },
                ),
                binding(
                    2,
                    wgpu::ShaderStages::FRAGMENT,
                    wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering),
                ),
            ],
        });
        let layout = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("layer"),
            bind_group_layouts: &[Some(&bindings)],
            immediate_size: 0,
        });
        let pipeline = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("layer"),
            layout: Some(&layout),
            vertex: wgpu::VertexState {
                module: &shader,
                entry_point: Some("vertex"),
                compilation_options: Default::default(),
                buffers: &[],
            },
            primitive: wgpu::PrimitiveState {
                topology: wgpu::PrimitiveTopology::TriangleStrip,
                ..Default::default()
            },
            depth_stencil: None,
            multisample: Default::default(),
            fragment: Some(wgpu::FragmentState {
                module: &shader,
                entry_point: Some("fragment"),
                compilation_options: Default::default(),
                targets: &[Some(wgpu::ColorTargetState {
                    format,
                    blend: Some(wgpu::BlendState::PREMULTIPLIED_ALPHA_BLENDING),
                    write_mask: wgpu::ColorWrites::ALL,
                })],
            }),
            multiview_mask: None,
            cache: None,
        });
        let sampler = device.create_sampler(&wgpu::SamplerDescriptor {
            label: Some("linear"),
            mag_filter: wgpu::FilterMode::Linear,
            min_filter: wgpu::FilterMode::Linear,
            ..Default::default()
        });
        let layer = |label| Layer {
            uniforms: device.create_buffer_init(&wgpu::util::BufferInitDescriptor {
                label: Some(label),
                contents: &[0; UNIFORM_BYTES],
                usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST,
            }),
            picture: None,
        };
        Ok(Gpu {
            game: layer("game"),
            menu: layer("menu"),
            shared: Shared {
                device,
                queue,
                bindings,
                sampler,
            },
            pipeline,
            rgba: Vec::new(),
        })
    }

    pub fn device(&self) -> &wgpu::Device {
        &self.shared.device
    }

    pub fn queue(&self) -> &wgpu::Queue {
        &self.shared.queue
    }

    /// The game's new picture: `width` x `height` RGB, 8 bits each.
    pub fn set_game(&mut self, width: u32, height: u32, rgb: &[u8]) {
        assert_eq!(rgb.len(), width as usize * height as usize * 3);
        self.rgba.clear();
        for &[r, g, b] in rgb.as_chunks::<3>().0 {
            self.rgba.extend_from_slice(&[r, g, b, 255]);
        }
        self.game.show(&self.shared, (width, height), &self.rgba);
    }

    /// No game behind the menu.
    pub fn hide_game(&mut self) {
        self.game.picture = None;
    }

    /// The menu's new picture, as large as the canvas, or no menu.
    pub fn set_menu(&mut self, menu: Option<&Picture>) {
        match menu {
            Some(menu) => {
                let size = (menu.width, menu.height);
                self.menu.show(&self.shared, size, &menu.rgba);
            }
            None => self.menu.picture = None,
        }
    }

    /// Draws the game and the menu on `target`, a view of `panel` (width, height) pixels, on
    /// black, and submits it.
    pub fn draw(&self, target: &wgpu::TextureView, panel: (u32, u32), turn: Turn, size: Size) {
        let canvas = turn.canvas(panel);
        let placed = |layer: &Layer, rect: Rect| {
            let mut bytes = [0; UNIFORM_BYTES];
            let floats = [
                rect.x as f32,
                rect.y as f32,
                rect.width as f32,
                rect.height as f32,
                canvas.0 as f32,
                canvas.1 as f32,
            ];
            for (out, value) in bytes.as_chunks_mut::<4>().0.iter_mut().zip(floats) {
                *out = value.to_le_bytes();
            }
            bytes[24..28].copy_from_slice(&u32::from(turn.quarters()).to_le_bytes());
            self.shared.queue.write_buffer(&layer.uniforms, 0, &bytes);
        };
        if let Some((_, _, picture)) = &self.game.picture {
            placed(&self.game, place(*picture, canvas, size));
        }
        if let Some((_, _, picture)) = &self.menu.picture {
            placed(&self.menu, place(*picture, canvas, Size::Fill));
        }
        let mut encoder = self
            .shared
            .device
            .create_command_encoder(&Default::default());
        {
            let mut pass = encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("layers"),
                color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                    view: target,
                    depth_slice: None,
                    resolve_target: None,
                    ops: wgpu::Operations {
                        load: wgpu::LoadOp::Clear(wgpu::Color::BLACK),
                        store: wgpu::StoreOp::Store,
                    },
                })],
                ..Default::default()
            });
            pass.set_pipeline(&self.pipeline);
            for layer in [&self.game, &self.menu] {
                if let Some((_, group, _)) = &layer.picture {
                    pass.set_bind_group(0, group, &[]);
                    pass.draw(0..4, 0..1);
                }
            }
        }
        self.shared.queue.submit([encoder.finish()]);
    }
}
