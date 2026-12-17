//! What a menu says, apart from how it looks (docs/tv.md, "Menus"): the menu logic makes a
//! [`View`], [`paint`](crate::paint) draws it, and the tests read it.

/// Something on the screen besides the game.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum View {
    Menu(Menu),
    /// A few words in the middle of the screen, over the game.
    Notice(String),
}

/// A list to choose from.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Menu {
    pub title: String,
    /// Paragraphs under the title.
    pub lines: Vec<String>,
    pub items: Vec<Item>,
    /// The chosen item's index.
    pub selected: usize,
    /// What the buttons do, at the bottom.
    pub hint: String,
    /// Whether the game shows through.
    pub over_game: bool,
}

/// One item of a [`Menu`].
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Item {
    pub label: String,
    /// Shown at the right: a setting's value, or why the item can't be chosen.
    pub value: String,
    /// One that isn't can be moved to but not chosen.
    pub enabled: bool,
}

impl Item {
    pub fn new(label: impl Into<String>) -> Item {
        Item {
            label: label.into(),
            value: String::new(),
            enabled: true,
        }
    }

    pub fn value(self, value: impl Into<String>) -> Item {
        Item {
            value: value.into(),
            ..self
        }
    }

    pub fn disabled(self, why: impl Into<String>) -> Item {
        Item {
            value: why.into(),
            enabled: false,
            ..self
        }
    }
}
