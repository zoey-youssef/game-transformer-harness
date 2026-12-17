//! The window's surface: what is drawn on it and how it is presented (docs/tv.md, "Input
//! lag").

use gth_tv::app::App;
use gth_tv::gpu::{Gpu, ready};
use gth_tv::paint::Painter;
use gth_tv::picture::{Size, Turn};
use gth_tv::view::View;
use wgpu::CurrentSurfaceTexture as Current;

use crate::system;

/// Two frames may wait besides the one on the screen, which makes three pictures: with the
/// newest shown at each refresh, presenting never waits for one.
const FRAMES_WAITING: u32 = 2;

/// What is on the menu layer.
#[derive(PartialEq)]
struct Painted {
    view: Option<View>,
    canvas: (u32, u32),
}

pub struct Screen {
    surface: wgpu::Surface<'static>,
    config: wgpu::SurfaceConfiguration,
    gpu: Gpu,
    painter: Painter,
    painted: Painted,
    /// What the last picture was drawn with, besides the menu.
    drawn: Option<(Turn, Size, (u32, u32))>,
    /// Presents so far, where the system doesn't count them.
    presents: u64,
}

/// An instance for the backend of this system.
pub fn instance() -> wgpu::Instance {
    let mut descriptor = wgpu::InstanceDescriptor::new_without_display_handle();
    descriptor.backends = wgpu::Backends::DX12 | wgpu::Backends::METAL;
    // Asking for the next picture never waits: the pacer decides when a frame starts.
    descriptor.backend_options.dx12.latency_waitable_object =
        wgpu::Dx12UseFrameLatencyWaitableObject::DontWait;
    wgpu::Instance::new(descriptor)
}

impl Screen {
    pub fn new(
        instance: &wgpu::Instance,
        surface: wgpu::Surface<'static>,
        size: (u32, u32),
    ) -> Result<Screen, String> {
        let adapter = ready(instance.request_adapter(&wgpu::RequestAdapterOptions {
            power_preference: wgpu::PowerPreference::HighPerformance,
            compatible_surface: Some(&surface),
            ..Default::default()
        }))
        .map_err(|error| format!("no GPU: {error}"))?;
        let has = surface.get_capabilities(&adapter);
        let format = [
            wgpu::TextureFormat::Bgra8Unorm,
            wgpu::TextureFormat::Rgba8Unorm,
        ]
        .into_iter()
        .find(|format| has.formats.contains(format))
        .ok_or_else(|| format!("no plain 8-bit colour: {:?}", has.formats))?;
        // The newest picture at each refresh, without waiting and without tearing. Metal has
        // none such.
        let present_mode = [wgpu::PresentMode::Mailbox, wgpu::PresentMode::Fifo]
            .into_iter()
            .find(|mode| has.present_modes.contains(mode))
            .ok_or("no way to present")?;
        let config = wgpu::SurfaceConfiguration {
            usage: wgpu::TextureUsages::RENDER_ATTACHMENT,
            format,
            color_space: Default::default(),
            width: size.0.max(1),
            height: size.1.max(1),
            present_mode,
            desired_maximum_frame_latency: FRAMES_WAITING,
            alpha_mode: wgpu::CompositeAlphaMode::Opaque,
            view_formats: vec![],
        };
        let gpu = ready(Gpu::new(&adapter, format))?;
        crate::log(&format!(
            "{:?}, {format:?}, {present_mode:?}",
            adapter.get_info()
        ));
        surface.configure(gpu.device(), &config);
        Ok(Screen {
            surface,
            config,
            gpu,
            painter: Painter::default(),
            painted: Painted {
                view: None,
                canvas: (0, 0),
            },
            drawn: None,
            presents: 0,
        })
    }

    pub fn surface(&self) -> &wgpu::Surface<'static> {
        &self.surface
    }

    pub fn size(&self) -> (u32, u32) {
        (self.config.width, self.config.height)
    }

    pub fn present_mode(&self) -> wgpu::PresentMode {
        self.config.present_mode
    }

    pub fn resize(&mut self, size: (u32, u32)) {
        // Nothing while minimised.
        if size != self.size() && size.0 > 0 && size.1 > 0 {
            (self.config.width, self.config.height) = size;
            self.configure();
        }
    }

    fn configure(&mut self) {
        self.surface.configure(self.gpu.device(), &self.config);
        self.drawn = None;
    }

    /// Shows the player's picture and menu; `new` when there is a new picture of the game.
    /// Returns the present's number, or `None` if nothing had changed or the window couldn't
    /// be drawn on.
    pub fn show(&mut self, app: &App, new: bool) -> Option<u64> {
        if new && let Some((width, height, rgb)) = app.picture() {
            self.gpu.set_game(width as u32, height as u32, rgb);
        }
        let behind = app.picture().is_some();
        self.show_view(app.view(), (app.turn(), app.size()), behind, new)
    }

    /// Shows a menu alone.
    pub fn show_menu(&mut self, view: View) {
        self.show_view(Some(view), (Turn::None, Size::Whole), false, false);
    }

    fn show_view(
        &mut self,
        view: Option<View>,
        (turn, size): (Turn, Size),
        game: bool,
        new: bool,
    ) -> Option<u64> {
        let canvas = turn.canvas(self.size());
        let painted = Painted { view, canvas };
        let drawn = Some((turn, size, self.size()));
        if !new && painted == self.painted && drawn == self.drawn {
            return None;
        }
        if painted != self.painted {
            let picture = (painted.view.as_ref()).map(|view| self.painter.paint(view, canvas));
            self.gpu.set_menu(picture.as_ref());
            self.painted = painted;
        }
        if !game {
            self.gpu.hide_game();
        }
        let texture = match self.surface.get_current_texture() {
            Current::Success(texture) | Current::Suboptimal(texture) => texture,
            Current::Outdated | Current::Lost => {
                // Drawn again at the next call.
                self.configure();
                return None;
            }
            Current::Timeout | Current::Occluded => return None,
            other => {
                crate::log(&format!("cannot draw: {other:?}"));
                return None;
            }
        };
        let target = texture.texture.create_view(&Default::default());
        self.gpu.draw(&target, self.size(), turn, size);
        self.gpu.queue().present(texture);
        self.drawn = drawn;
        self.presents += 1;
        Some(system::last_present(&self.surface).unwrap_or(self.presents))
    }
}
