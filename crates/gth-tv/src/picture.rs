//! Where things go on the screen (docs/tv.md, "Drawing"): the quarter turns, the game's
//! place, and the menu's picture. All positions are on the canvas, the screen as the player
//! sees it once turned: upright, x to the right, y down.

use serde::{Deserialize, Serialize};

/// How far the whole picture is turned clockwise on the panel.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(into = "u16", try_from = "u16")]
pub enum Turn {
    #[default]
    None,
    Right,
    Half,
    Left,
}

impl Turn {
    pub const ALL: [Turn; 4] = [Turn::None, Turn::Right, Turn::Half, Turn::Left];

    pub fn degrees(self) -> u16 {
        self.quarters() * 90
    }

    /// Quarter turns clockwise.
    pub fn quarters(self) -> u16 {
        self as u16
    }

    /// Turned a quarter further clockwise.
    pub fn right(self) -> Turn {
        Turn::ALL[(usize::from(self.quarters()) + 1) % 4]
    }

    /// Turned a quarter back.
    pub fn left(self) -> Turn {
        Turn::ALL[(usize::from(self.quarters()) + 3) % 4]
    }

    /// The canvas of a `panel` of this many pixels (width, height).
    pub fn canvas(self, panel: (u32, u32)) -> (u32, u32) {
        match self {
            Turn::None | Turn::Half => panel,
            Turn::Right | Turn::Left => (panel.1, panel.0),
        }
    }
}

impl From<Turn> for u16 {
    fn from(turn: Turn) -> u16 {
        turn.degrees()
    }
}

impl TryFrom<u16> for Turn {
    type Error = String;

    fn try_from(degrees: u16) -> Result<Turn, String> {
        (Turn::ALL.into_iter().find(|turn| turn.degrees() == degrees))
            .ok_or_else(|| format!("a turn is 0, 90, 180 or 270 degrees, not {degrees}"))
    }
}

/// How large the game is drawn.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Size {
    /// The largest whole number of times its own size: every pixel equally large.
    #[default]
    Whole,
    /// As large as fits, keeping its shape.
    Fill,
}

/// A rectangle on the canvas, in pixels.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub width: u32,
    pub height: u32,
}

/// Where a `picture` (width, height) goes on a `canvas`: centred, as large as `size` says. One
/// larger than the canvas is drawn at its own size under [`Size::Whole`], cut off at the
/// edges.
pub fn place(picture: (u32, u32), canvas: (u32, u32), size: Size) -> Rect {
    let (w, h) = (picture.0.max(1), picture.1.max(1));
    let (width, height) = match size {
        Size::Whole => {
            let scale = (canvas.0 / w).min(canvas.1 / h).max(1);
            (w * scale, h * scale)
        }
        // Compared as products, so the side that fits exactly does.
        Size::Fill if u64::from(canvas.0) * u64::from(h) <= u64::from(canvas.1) * u64::from(w) => {
            (canvas.0, scaled(h, canvas.0, w))
        }
        Size::Fill => (scaled(w, canvas.1, h), canvas.1),
    };
    let centred = |room: u32, size: u32| (i64::from(room) - i64::from(size)).div_euclid(2) as i32;
    Rect {
        x: centred(canvas.0, width),
        y: centred(canvas.1, height),
        width,
        height,
    }
}

/// `value * times / over`, rounded, at least 1.
fn scaled(value: u32, times: u32, over: u32) -> u32 {
    let product = u64::from(value) * u64::from(times) + u64::from(over) / 2;
    (product / u64::from(over)).max(1) as u32
}

/// A picture with transparency: RGBA, 8 bits each, the colours already multiplied by the
/// alpha, rows from the top.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Picture {
    pub width: u32,
    pub height: u32,
    pub rgba: Vec<u8>,
}

impl Picture {
    /// All of it `colour`.
    pub fn new(width: u32, height: u32, colour: [u8; 4]) -> Picture {
        let pixels = width as usize * height as usize;
        Picture {
            width,
            height,
            rgba: colour.repeat(pixels),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn turns_go_round() {
        for turn in Turn::ALL {
            assert_eq!(turn.right().left(), turn);
            assert_eq!(turn.right().right().right().right(), turn);
            assert_eq!(Turn::try_from(turn.degrees()), Ok(turn));
        }
        assert_eq!(Turn::None.right().degrees(), 90);
        assert_eq!(Turn::None.left().degrees(), 270);
        assert!(Turn::try_from(45).is_err());
        assert_eq!(Turn::Left.canvas((3840, 2160)), (2160, 3840));
        assert_eq!(Turn::Half.canvas((3840, 2160)), (3840, 2160));
    }

    #[test]
    fn the_game_is_centred_at_a_whole_scale() {
        // Gunbird on an upright 4K screen: 9 times.
        let rect = place((224, 320), (2160, 3840), Size::Whole);
        assert_eq!((rect.width, rect.height), (2016, 2880));
        assert_eq!((rect.x, rect.y), (72, 480));
        // And on the same screen lying down: 6 times.
        let rect = place((224, 320), (3840, 2160), Size::Whole);
        assert_eq!((rect.width, rect.height), (1344, 1920));
        // Larger than the canvas: its own size, the edges off it.
        let rect = place((224, 320), (200, 201), Size::Whole);
        assert_eq!(
            (rect.x, rect.y, rect.width, rect.height),
            (-12, -60, 224, 320)
        );
    }

    #[test]
    fn filling_touches_two_edges_and_keeps_the_shape() {
        let rect = place((224, 320), (2160, 3840), Size::Fill);
        assert_eq!(
            (rect.x, rect.y, rect.width, rect.height),
            (0, 377, 2160, 3086)
        );
        let rect = place((224, 320), (3840, 2160), Size::Fill);
        assert_eq!(
            (rect.x, rect.y, rect.width, rect.height),
            (1164, 0, 1512, 2160)
        );
        assert_eq!(place((4, 3), (4000, 3000), Size::Fill).width, 4000);
    }
}
