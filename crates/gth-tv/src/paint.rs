//! Draws a [`View`] into a picture as large as the canvas (docs/tv.md, "Menus"), on the CPU and
//! only when the view changes. The GPU turns it with the game, so this only knows upright.

use ab_glyph::{Font as _, FontRef, PxScale, ScaleFont as _, point};

use crate::picture::Picture;
use crate::view::{Menu, View};

type Colour = [u8; 3];

const BACKGROUND: [u8; 4] = [13, 15, 22, 255];
/// Over the game: dark enough to read on, light enough to see where play stopped.
const SHADE: [u8; 4] = [0, 0, 0, 190];
const TEXT: Colour = [240, 240, 235];
const QUIET: Colour = [165, 170, 180];
const FAINT: Colour = [105, 110, 120];
const CHOSEN: Colour = [255, 205, 70];
const CHOSEN_FAINT: Colour = [120, 110, 80];
const ON_CHOSEN: Colour = [20, 18, 10];

/// Holds the fonts. Atkinson Hyperlegible was drawn to keep letters apart when they're hard to
/// see, as they are from a sofa (`fonts/OFL.txt` is its licence).
pub struct Painter {
    regular: FontRef<'static>,
    bold: FontRef<'static>,
}

impl Default for Painter {
    fn default() -> Painter {
        let font = |bytes| FontRef::try_from_slice(bytes).expect("a font of ours parses");
        Painter {
            regular: font(include_bytes!("../fonts/AtkinsonHyperlegible-Regular.ttf")),
            bold: font(include_bytes!("../fonts/AtkinsonHyperlegible-Bold.ttf")),
        }
    }
}

/// The size of the text, in pixels, that fits both an upright and a lying canvas: about 24
/// letters' heights across or 20 down, whichever is smaller.
fn text_size(canvas: (u32, u32)) -> f32 {
    (canvas.0 as f32 / 24.0).min(canvas.1 as f32 / 20.0)
}

impl Painter {
    pub fn paint(&self, view: &View, canvas: (u32, u32)) -> Picture {
        match view {
            View::Menu(menu) => self.menu(menu, canvas),
            View::Notice(text) => self.notice(text, canvas),
        }
    }

    fn notice(&self, text: &str, canvas: (u32, u32)) -> Picture {
        let mut picture = Picture::new(canvas.0, canvas.1, [0; 4]);
        let size = text_size(canvas) * 2.0;
        let width = self.width(&self.bold, text, size);
        let (w, h) = (canvas.0 as f32, canvas.1 as f32);
        let top = (h - size) / 2.0;
        fill(&mut picture, 0.0, top - size * 0.5, w, size * 2.0, SHADE);
        self.text(
            &mut picture,
            &self.bold,
            text,
            size,
            ((w - width) / 2.0, top),
            TEXT,
        );
        picture
    }

    fn menu(&self, menu: &Menu, canvas: (u32, u32)) -> Picture {
        let background = if menu.over_game { SHADE } else { BACKGROUND };
        let mut picture = Picture::new(canvas.0, canvas.1, background);
        let size = text_size(canvas);
        let margin = size * 1.5;
        let (w, h) = (canvas.0 as f32, canvas.1 as f32);
        let inner = w - 2.0 * margin;

        let title = size * 1.8;
        let mut y = margin;
        let fitted = self.fitted(&self.bold, &menu.title, title, inner);
        self.text(&mut picture, &self.bold, &fitted, title, (margin, y), TEXT);
        y += title * 1.4;
        for line in &menu.lines {
            for part in self.wrapped(line, size, inner) {
                self.text(&mut picture, &self.regular, &part, size, (margin, y), QUIET);
                y += size * 1.3;
            }
            y += size * 0.2;
        }
        y += size * 0.6;

        let hint = size * 0.8;
        let hints = self.wrapped(&menu.hint, hint, inner * size / hint);
        let bottom = h - margin - hints.len() as f32 * hint * 1.3;
        for (i, part) in hints.iter().enumerate() {
            let at = (margin, bottom + i as f32 * hint * 1.3);
            self.text(&mut picture, &self.regular, part, hint, at, QUIET);
        }

        // The items that fit, with the chosen one in the middle where the list is longer.
        let row = size * 1.7;
        let fits = (((bottom - size * 0.5 - y) / row) as usize).max(1);
        let first =
            (menu.selected.saturating_sub(fits / 2)).min(menu.items.len().saturating_sub(fits));
        let pad = size * 0.5;
        for (i, item) in menu.items.iter().enumerate().skip(first).take(fits) {
            let top = y + (i - first) as f32 * row;
            let chosen = i == menu.selected;
            let (label, value) = match (chosen, item.enabled) {
                (true, _) => (ON_CHOSEN, ON_CHOSEN),
                (false, true) => (TEXT, QUIET),
                (false, false) => (FAINT, FAINT),
            };
            if chosen {
                let [r, g, b] = if item.enabled { CHOSEN } else { CHOSEN_FAINT };
                let bar = [r, g, b, 255];
                fill(&mut picture, margin - pad, top, inner + 2.0 * pad, row, bar);
            }
            let at = top + (row - size) / 2.0;
            let text = self.fitted(&self.regular, &item.label, size, inner);
            let end = self.width(&self.regular, &text, size) + size;
            self.text(
                &mut picture,
                &self.regular,
                &text,
                size,
                (margin, at),
                label,
            );
            let text = self.fitted(&self.regular, &item.value, size, inner - end);
            let left = w - margin - self.width(&self.regular, &text, size);
            self.text(&mut picture, &self.regular, &text, size, (left, at), value);
        }
        // More above or below.
        let mark = |picture: &mut Picture, at: f32| {
            let width = size * 2.0;
            fill(
                picture,
                (w - width) / 2.0,
                at,
                width,
                size * 0.12,
                [165, 170, 180, 255],
            );
        };
        if first > 0 {
            mark(&mut picture, y - size * 0.3);
        }
        if first + fits < menu.items.len() {
            mark(&mut picture, y + fits as f32 * row + size * 0.2);
        }
        picture
    }

    fn width(&self, font: &FontRef, text: &str, size: f32) -> f32 {
        let font = font.as_scaled(PxScale::from(size));
        let mut width = 0.0;
        let mut last = None;
        for c in text.chars() {
            let glyph = font.glyph_id(c);
            width += last.map_or(0.0, |last| font.kern(last, glyph)) + font.h_advance(glyph);
            last = Some(glyph);
        }
        width
    }

    /// `text`, or as much of it as fits in `width` with an ellipsis.
    fn fitted(&self, font: &FontRef, text: &str, size: f32, width: f32) -> String {
        if self.width(font, text, size) <= width {
            return text.to_owned();
        }
        let mut cut: String = text.to_owned();
        while cut.pop().is_some() {
            let shorter = format!("{}…", cut.trim_end());
            if self.width(font, &shorter, size) <= width {
                return shorter;
            }
        }
        String::new()
    }

    /// `text` broken between words into lines at most `width` wide. A longer word gets a line
    /// of its own.
    fn wrapped(&self, text: &str, size: f32, width: f32) -> Vec<String> {
        let mut lines: Vec<String> = Vec::new();
        for word in text.split_whitespace() {
            if let Some(line) = lines.last_mut() {
                let longer = format!("{line} {word}");
                if self.width(&self.regular, &longer, size) <= width {
                    *line = longer;
                    continue;
                }
            }
            lines.push(word.to_owned());
        }
        lines
    }

    /// Draws `text` with the top of its line at `at`.
    fn text(
        &self,
        picture: &mut Picture,
        font: &FontRef,
        text: &str,
        size: f32,
        at: (f32, f32),
        colour: Colour,
    ) {
        let scaled = font.as_scaled(PxScale::from(size));
        let baseline = at.1 + scaled.ascent();
        let mut x = at.0;
        let mut last = None;
        for c in text.chars() {
            let id = scaled.glyph_id(c);
            x += last.map_or(0.0, |last| scaled.kern(last, id));
            last = Some(id);
            let glyph = id.with_scale_and_position(size, point(x, baseline));
            x += scaled.h_advance(id);
            let Some(outline) = font.outline_glyph(glyph) else {
                continue; // a space
            };
            let bounds = outline.px_bounds();
            let (left, top) = (bounds.min.x as i32, bounds.min.y as i32);
            outline.draw(|dx, dy, coverage| {
                let alpha = (coverage.clamp(0.0, 1.0) * 255.0).round() as u8;
                blend(picture, left + dx as i32, top + dy as i32, colour, alpha);
            });
        }
    }
}

/// Fills a rectangle, cut off at the picture's edges, replacing what's there.
fn fill(picture: &mut Picture, x: f32, y: f32, width: f32, height: f32, colour: [u8; 4]) {
    let clamp = |v: f32, most: u32| v.round().clamp(0.0, most as f32) as usize;
    let (left, right) = (clamp(x, picture.width), clamp(x + width, picture.width));
    for row in clamp(y, picture.height)..clamp(y + height, picture.height) {
        let start = row * picture.width as usize;
        let row = &mut picture.rgba[(start + left) * 4..(start + right) * 4];
        row.as_chunks_mut::<4>().0.fill(colour);
    }
}

/// Puts `colour` over one pixel, if it's in the picture.
fn blend(picture: &mut Picture, x: i32, y: i32, colour: Colour, alpha: u8) {
    let (Ok(x), Ok(y)) = (u32::try_from(x), u32::try_from(y)) else {
        return;
    };
    if x >= picture.width || y >= picture.height {
        return;
    }
    let i = (y as usize * picture.width as usize + x as usize) * 4;
    let times = |value: u8, by: u8| (u16::from(value) * u16::from(by) + 127) / 255;
    for (under, over) in picture.rgba[i..i + 4]
        .iter_mut()
        .zip([colour[0], colour[1], colour[2], 255])
    {
        *under = (times(over, alpha) + times(*under, 255 - alpha)).min(255) as u8;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::view::Item;

    const CANVASES: [(u32, u32); 4] = [(540, 960), (960, 540), (320, 240), (861, 360)];

    fn menu(items: usize, selected: usize) -> Menu {
        Menu {
            title: "Games".into(),
            lines: vec!["A line that is long enough to need a second one on any screen.".into()],
            items: (0..items)
                .map(|i| Item::new(format!("Game {i}")).value("ready"))
                .collect(),
            selected,
            hint: "Shot: choose".into(),
            over_game: false,
        }
    }

    fn rows_of(picture: &Picture, colour: Colour) -> Vec<usize> {
        let width = picture.width as usize * 4;
        (picture.rgba.chunks(width).enumerate())
            .filter(|(_, row)| row.as_chunks::<4>().0.iter().any(|p| p[..3] == colour))
            .map(|(y, _)| y)
            .collect()
    }

    /// However long the list, the chosen item is on the screen and above the hint.
    #[test]
    fn the_chosen_item_is_always_shown() {
        let painter = Painter::default();
        for canvas in CANVASES {
            for (items, selected) in [(1, 0), (3, 2), (40, 0), (40, 20), (40, 39)] {
                let picture = painter.paint(&View::Menu(menu(items, selected)), canvas);
                let rows = rows_of(&picture, CHOSEN);
                let height = (text_size(canvas) * 1.7) as usize;
                assert!(
                    rows.len() + 2 >= height && rows.len() <= height + 2,
                    "{canvas:?}, {selected} of {items}: {} rows, not {height}",
                    rows.len()
                );
            }
        }
    }

    #[test]
    fn colours_never_exceed_their_alpha() {
        let painter = Painter::default();
        let mut over = menu(5, 1);
        over.over_game = true;
        for view in [View::Menu(over), View::Notice("3".into())] {
            let picture = painter.paint(&view, (540, 960));
            assert!(
                picture
                    .rgba
                    .as_chunks::<4>()
                    .0
                    .iter()
                    .all(|p| p[..3].iter().all(|c| *c <= p[3])),
                "{view:?}"
            );
        }
    }

    #[test]
    fn text_is_cut_and_wrapped_to_fit() {
        let painter = Painter::default();
        let long = "A very long reason why this game can't be played right now";
        let cut = painter.fitted(&painter.regular, long, 30.0, 300.0);
        assert!(
            cut.ends_with('…') && long.starts_with(cut.trim_end_matches('…')),
            "{cut}"
        );
        assert!(painter.width(&painter.regular, &cut, 30.0) <= 300.0);
        assert_eq!(
            painter.fitted(&painter.regular, "Play", 30.0, 300.0),
            "Play"
        );
        assert_eq!(painter.fitted(&painter.regular, "Play", 30.0, 1.0), "");

        let lines = painter.wrapped(long, 30.0, 300.0);
        assert!(lines.len() > 2);
        assert!(
            lines
                .iter()
                .all(|l| painter.width(&painter.regular, l, 30.0) <= 300.0)
        );
        assert_eq!(lines.join(" "), long);
        assert_eq!(painter.wrapped("", 30.0, 300.0), Vec::<String>::new());
    }

    /// The characters the menus use are in the fonts (a missing one draws an empty box).
    #[test]
    fn the_fonts_have_our_characters() {
        let painter = Painter::default();
        for font in [&painter.regular, &painter.bold] {
            for c in (' '..='~').chain("…·°–×".chars()) {
                assert_ne!(font.glyph_id(c).0, 0, "{c:?}");
            }
        }
    }
}
