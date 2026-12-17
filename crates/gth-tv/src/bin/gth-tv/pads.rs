//! The controllers (docs/tv.md, "Controllers"). On Windows, Xbox-style ones are read through
//! XInput at the moment they're asked for; the rest, and all of them elsewhere, come through
//! gilrs, whose reading on Windows is up to 8 ms old.

use gilrs::ev::AxisOrBtn;
use gilrs::ev::filter::{Filter, Jitter, axis_dpad_to_button};
use gilrs::{Axis, Button, EventType, Gamepad, Gilrs, GilrsBuilder, MappingSource};
use gth_config::RetroButton;
use gth_tv::buttons::Pad;
use gth_tv::pad::{Input, Layout, PadState, layout};

/// gilrs's names for a controller's buttons, where an Xbox controller has them.
const BUTTONS: [(Button, RetroButton); 12] = [
    (Button::South, RetroButton::B),
    (Button::East, RetroButton::A),
    (Button::West, RetroButton::Y),
    (Button::North, RetroButton::X),
    (Button::LeftTrigger, RetroButton::L),
    (Button::RightTrigger, RetroButton::R),
    (Button::LeftTrigger2, RetroButton::L2),
    (Button::RightTrigger2, RetroButton::R2),
    (Button::LeftThumb, RetroButton::L3),
    (Button::RightThumb, RetroButton::R3),
    (Button::Select, RetroButton::Select),
    (Button::Start, RetroButton::Start),
];

const DIRECTIONS: [(Button, RetroButton); 4] = [
    (Button::DPadUp, RetroButton::Up),
    (Button::DPadDown, RetroButton::Down),
    (Button::DPadLeft, RetroButton::Left),
    (Button::DPadRight, RetroButton::Right),
];

/// XInput's controllers have the ids below this.
const XINPUT_SLOTS: usize = 4;

pub struct Pads {
    #[cfg(windows)]
    xinput: xinput::Slots,
    gilrs: Option<(Gilrs, Jitter)>,
    /// The controllers at the last reading.
    pads: Vec<Pad>,
}

impl Pads {
    pub fn new() -> Pads {
        // Without gilrs's own filters, one of which is a dead zone per axis: the layout's
        // round one is to be the only one (as in gth-play).
        let built = GilrsBuilder::new()
            .with_default_filters(false)
            .set_update_state(false)
            .build();
        Pads {
            #[cfg(windows)]
            xinput: xinput::Slots::new(),
            gilrs: match built {
                Ok(gilrs) => Some((gilrs, Jitter::new())),
                Err(error) => {
                    crate::log(&format!("no controllers but XInput's: {error}"));
                    None
                }
            },
            pads: Vec::new(),
        }
    }

    /// Reads them all. `now` in seconds.
    pub fn read(&mut self, now: f64) -> &[Pad] {
        self.pads.clear();
        self.read_gilrs();
        #[cfg(windows)]
        self.xinput.read(now, &mut self.pads);
        #[cfg(not(windows))]
        let _ = now;
        &self.pads
    }

    fn read_gilrs(&mut self) {
        let Some((gilrs, jitter)) = &mut self.gilrs else {
            return;
        };
        while let Some(event) = gilrs.next_event() {
            let Some(event) = (Some(event).filter_ev(&axis_dpad_to_button, gilrs))
                .filter_ev(&*jitter, gilrs)
                .filter(|event| !event.is_dropped())
            else {
                continue;
            };
            gilrs.update(&event);
            let pad = gilrs.gamepad(event.id);
            match event.event {
                EventType::Connected => {
                    let xinput = if through_xinput(&pad) {
                        " (XInput)"
                    } else {
                        ""
                    };
                    crate::log(&format!("controller: {}{xinput}", model(&pad)));
                }
                EventType::Disconnected if !through_xinput(&pad) => {
                    crate::log(&format!("controller gone: {}", model(&pad)));
                }
                _ => {}
            }
        }
        self.pads.extend(
            (gilrs.gamepads())
                .filter(|(_, pad)| !through_xinput(pad))
                .map(|(id, pad)| Pad {
                    id: XINPUT_SLOTS + usize::from(id),
                    model: model(&pad),
                    state: state(&pad),
                    usual: usual(&pad),
                }),
        );
    }
}

/// The name and the USB ids, which tell models apart that share a name.
fn model(pad: &Gamepad) -> String {
    let (vendor, product) = (pad.vendor_id(), pad.product_id());
    format!(
        "{} {:04x}:{:04x}",
        pad.name(),
        vendor.unwrap_or(0),
        product.unwrap_or(0)
    )
}

fn state(pad: &Gamepad) -> PadState {
    let direction = |code| {
        let name = pad.axis_or_btn_name(code);
        DIRECTIONS
            .into_iter()
            .any(|(button, _)| name == Some(AxisOrBtn::Btn(button)))
    };
    let stick = |x, y| (pad.value(x), pad.value(y));
    PadState {
        held: (pad.state().buttons())
            .filter(|(code, button)| button.is_pressed() && !direction(*code))
            .map(|(code, _)| Input::Button(code.into_u32()))
            .collect(),
        directions: (DIRECTIONS.into_iter())
            .filter(|(button, _)| pad.is_pressed(*button))
            .fold(0, |mask, (_, retro)| mask | retro.bit()),
        left: stick(Axis::LeftStickX, Axis::LeftStickY),
        right: stick(Axis::RightStickX, Axis::RightStickY),
    }
}

/// Nothing for a controller that isn't in gilrs's list: the names it has for that one's buttons
/// are a guess from their numbers, and the wrong ones may leave no way to pause.
fn usual(pad: &Gamepad) -> Layout {
    if pad.mapping_source() != MappingSource::SdlMappings {
        return layout([]);
    }
    layout(BUTTONS.into_iter().filter_map(|(button, retro)| {
        Some((retro, Input::Button(pad.button_code(button)?.into_u32())))
    }))
}

/// Whether XInput has this controller too, where it's read sooner. gilrs gives such a one no
/// id of its own on Windows.
fn through_xinput(pad: &Gamepad) -> bool {
    cfg!(windows) && pad.uuid() == [0; 16]
}

#[cfg(windows)]
mod xinput {
    use gth_tv::buttons::Pad;
    use gth_tv::pad::{PadState, xinput};
    use windows::Win32::UI::Input::XboxController::{XINPUT_STATE, XInputGetState};

    /// How long an empty slot is left alone: asking for one takes far longer than reading a
    /// controller.
    const LOOK_AGAIN: f64 = 1.0;

    /// XInput's four controllers.
    pub struct Slots {
        connected: [bool; 4],
        /// The empty slot to ask next, and when.
        next: (u32, f64),
    }

    impl Slots {
        pub fn new() -> Slots {
            let connected = [0, 1, 2, 3].map(|slot| state(slot).is_some());
            crate::log(&format!("XInput's slots: {connected:?}"));
            Slots {
                connected,
                next: (0, 0.0),
            }
        }

        /// Adds the connected ones to `pads`.
        pub fn read(&mut self, now: f64, pads: &mut Vec<Pad>) {
            for (slot, connected) in (0..).zip(&mut self.connected) {
                // One empty slot at a time, so that none of them holds up a frame by much.
                let look = self.next.0 == slot && now >= self.next.1;
                if !*connected && !look {
                    continue;
                }
                let state = state(slot);
                if *connected != state.is_some() {
                    *connected = state.is_some();
                    let now = if *connected { "here" } else { "gone" };
                    crate::log(&format!("XInput's controller {slot} is {now}"));
                }
                pads.extend(state.map(|state| Pad {
                    id: slot as usize,
                    model: "XInput".into(),
                    state,
                    usual: xinput::default_layout(),
                }));
            }
            if now >= self.next.1 {
                self.next = ((self.next.0 + 1) % 4, now + LOOK_AGAIN);
            }
        }
    }

    fn state(slot: u32) -> Option<PadState> {
        let mut state = XINPUT_STATE::default();
        // SAFETY: `state` is valid for the write.
        let error = unsafe { XInputGetState(slot, &mut state) };
        let pad = state.Gamepad;
        (error == 0).then(|| {
            xinput::state(
                pad.wButtons.0,
                (pad.bLeftTrigger, pad.bRightTrigger),
                (pad.sThumbLX, pad.sThumbLY),
                (pad.sThumbRX, pad.sThumbRY),
            )
        })
    }
}
