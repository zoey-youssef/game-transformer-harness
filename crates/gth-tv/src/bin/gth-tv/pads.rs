//! The controllers (docs/tv.md, "Controllers"). On Windows, Xbox-style ones are read through
//! XInput at the moment they're asked for; the rest, and all of them elsewhere, come through
//! gilrs, whose reading on Windows is up to 8 ms old.

use gilrs::ev::filter::{Filter, Jitter, axis_dpad_to_button};
use gilrs::{Axis, Button, EventType, Gilrs, GilrsBuilder};
use gth_config::RetroButton;
use gth_play::input::clean_opposites;
use gth_tv::pad::{Layout, layout};

/// The buttons held on every controller together.
#[derive(Debug, Clone, Copy, Default)]
pub struct Held {
    pub mask: u16,
    /// A controller that was there at the last reading is gone.
    pub lost: bool,
}

pub struct Pads {
    #[cfg(windows)]
    xinput: xinput::Slots,
    gilrs: Option<(Gilrs, Jitter)>,
    /// The sticks' settings, and no buttons.
    sticks: Layout,
}

/// gilrs's names, where an Xbox controller has them.
const BUTTONS: [(Button, RetroButton); 16] = [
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
    (Button::DPadUp, RetroButton::Up),
    (Button::DPadDown, RetroButton::Down),
    (Button::DPadLeft, RetroButton::Left),
    (Button::DPadRight, RetroButton::Right),
];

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
            sticks: layout([]),
        }
    }

    /// Reads them all. `now` in seconds.
    pub fn read(&mut self, now: f64) -> Held {
        let mut held = self.read_gilrs();
        #[cfg(windows)]
        {
            let xinput = self.xinput.read(now);
            held.mask |= xinput.mask;
            held.lost |= xinput.lost;
        }
        #[cfg(not(windows))]
        let _ = now;
        held.mask = clean_opposites(held.mask);
        held
    }

    fn read_gilrs(&mut self) -> Held {
        let mut held = Held::default();
        let Some((gilrs, jitter)) = &mut self.gilrs else {
            return held;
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
                EventType::Connected => crate::log(&format!(
                    "controller: {:?} ({:04x?}:{:04x?}){}",
                    pad.name(),
                    pad.vendor_id().unwrap_or(0),
                    pad.product_id().unwrap_or(0),
                    if through_xinput(&pad) { ", XInput" } else { "" },
                )),
                EventType::Disconnected => held.lost |= !through_xinput(&pad),
                _ => {}
            }
        }
        for (_, pad) in gilrs.gamepads() {
            if through_xinput(&pad) {
                continue;
            }
            for (button, retro) in BUTTONS {
                if pad.is_pressed(button) {
                    held.mask |= retro.bit();
                }
            }
            let (x, y) = (pad.value(Axis::LeftStickX), pad.value(Axis::LeftStickY));
            held.mask |= self.sticks.stick_map().dpad(x, y);
        }
        held
    }
}

/// Whether XInput has this controller too, where it's read sooner. gilrs gives such a one no
/// id of its own on Windows.
fn through_xinput(pad: &gilrs::Gamepad) -> bool {
    cfg!(windows) && pad.uuid() == [0; 16]
}

#[cfg(windows)]
mod xinput {
    use gth_tv::pad::{Layout, xinput};
    use windows::Win32::UI::Input::XboxController::{XINPUT_STATE, XInputGetState};

    use super::Held;

    /// How long an empty slot is left alone: asking for one takes far longer than reading a
    /// controller.
    const LOOK_AGAIN: f64 = 1.0;

    /// XInput's four controllers.
    pub struct Slots {
        connected: [bool; 4],
        /// The empty slot to ask next, and when.
        next: (u32, f64),
        layout: Layout,
    }

    impl Slots {
        pub fn new() -> Slots {
            let mut slots = Slots {
                connected: [false; 4],
                next: (0, 0.0),
                layout: xinput::default_layout(),
            };
            for slot in 0..4 {
                slots.connected[slot as usize] = slots.mask(slot).is_some();
            }
            crate::log(&format!("XInput's slots: {:?}", slots.connected));
            slots
        }

        fn mask(&self, slot: u32) -> Option<u16> {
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
                .mask(&self.layout)
            })
        }

        pub fn read(&mut self, now: f64) -> Held {
            let mut held = Held::default();
            for slot in 0..4 {
                let was = self.connected[slot as usize];
                // One empty slot at a time, so that none of them holds up a frame by much.
                let look = self.next.0 == slot && now >= self.next.1;
                if !was && !look {
                    continue;
                }
                let mask = self.mask(slot);
                self.connected[slot as usize] = mask.is_some();
                held.mask |= mask.unwrap_or(0);
                held.lost |= was && mask.is_none();
                if was != mask.is_some() {
                    crate::log(&format!("XInput's slots: {:?}", self.connected));
                }
            }
            if now >= self.next.1 {
                self.next = ((self.next.0 + 1) % 4, now + LOOK_AGAIN);
            }
            held
        }
    }
}
