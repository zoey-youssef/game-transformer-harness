//! RAM variables: where a value (score, lives, ...) lives in a core's memory and how it is
//! encoded (docs/games.md, "RAM variables").

use std::collections::BTreeMap;

use gth_libretro_sys::{
    RETRO_MEMORY_RTC, RETRO_MEMORY_SAVE_RAM, RETRO_MEMORY_SYSTEM_RAM, RETRO_MEMORY_VIDEO_RAM,
};
use serde::{Deserialize, Serialize};

use crate::Condition;

/// A core memory exposed through `retro_get_memory_data`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MemoryId {
    SystemRam,
    SaveRam,
    VideoRam,
    Rtc,
}

impl MemoryId {
    pub const ALL: [MemoryId; 4] = [
        MemoryId::SystemRam,
        MemoryId::SaveRam,
        MemoryId::VideoRam,
        MemoryId::Rtc,
    ];

    /// Its name in `game.toml` (`system_ram`, ...).
    pub fn name(self) -> &'static str {
        match self {
            MemoryId::SystemRam => "system_ram",
            MemoryId::SaveRam => "save_ram",
            MemoryId::VideoRam => "video_ram",
            MemoryId::Rtc => "rtc",
        }
    }

    /// The `RETRO_MEMORY_*` id.
    pub fn id(self) -> u32 {
        match self {
            MemoryId::SystemRam => RETRO_MEMORY_SYSTEM_RAM,
            MemoryId::SaveRam => RETRO_MEMORY_SAVE_RAM,
            MemoryId::VideoRam => RETRO_MEMORY_VIDEO_RAM,
            MemoryId::Rtc => RETRO_MEMORY_RTC,
        }
    }
}

/// Where a variable's bytes are.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Location {
    /// `offset` bytes into a core memory.
    Memory { memory: MemoryId, offset: usize },
    /// An emulated address in the core's memory map (`SET_MEMORY_MAPS`).
    Address(usize),
}

/// How the bytes, after the optional 16-bit swap, become a number.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Encoding {
    /// Packed BCD, two decimal digits per byte, most significant byte first.
    Bcd,
    /// Unsigned little-endian.
    Le,
    /// Unsigned big-endian.
    Be,
    /// Signed (two's complement) little-endian: a score that goes negative (the ALE core's,
    /// docs/cores.md).
    Sle,
    /// One decimal digit (0 to 9) per byte, most significant first: a score a game keeps as
    /// the digits it draws.
    Digits,
}

impl Encoding {
    /// The encodings a RAM search reads candidates in (its views), not all of them: `Digits`
    /// is left out, since a search can't find a variable by one-digit-per-byte, so its bytes
    /// are found by looking at the RAM (docs/games.md, "RAM variables"), and so is `Sle`, whose
    /// non-negative values the `le` views already find.
    pub const SEARCHABLE: [Encoding; 3] = [Encoding::Bcd, Encoding::Le, Encoding::Be];

    /// Its name in `game.toml` (`bcd`, `le`, `be`, `sle`, `digits`).
    pub fn name(self) -> &'static str {
        match self {
            Encoding::Bcd => "bcd",
            Encoding::Le => "le",
            Encoding::Be => "be",
            Encoding::Sle => "sle",
            Encoding::Digits => "digits",
        }
    }
}

/// One named entry of `[ram]`: a plain variable, read from the core's memory, or a sum computed
/// from plain ones.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "RawRamVar", into = "RawRamVar")]
pub enum RamValue {
    Plain(RamVar),
    Sum(RamSum),
}

impl RamValue {
    /// The plain variable, unless this is a sum.
    pub fn plain(&self) -> Option<&RamVar> {
        match self {
            RamValue::Plain(var) => Some(var),
            RamValue::Sum(_) => None,
        }
    }
}

/// A derived value: its terms added up (docs/games.md, "Sums"). It reads plain variables only,
/// never another sum, which [`GameConfig`](crate::GameConfig) checks with the names.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RamSum {
    pub terms: Vec<Term>,
}

/// One term of a [`RamSum`]: `var` (1 without one) x `times`, or 0 while `when` doesn't hold.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Term {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub var: Option<String>,
    #[serde(default = "one_time", skip_serializing_if = "is_one")]
    pub times: i64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub when: Option<Condition>,
}

fn one_time() -> i64 {
    1
}

// serde passes a reference.
fn is_one(times: &i64) -> bool {
    *times == 1
}

impl RamSum {
    /// The variables the sum reads, in its terms and their conditions, sorted, each once.
    pub fn variables(&self) -> Vec<&str> {
        let mut names: Vec<&str> = (self.terms.iter())
            .flat_map(|term| {
                let when = term.when.iter().flat_map(Condition::variables);
                term.var.as_deref().into_iter().chain(when)
            })
            .collect();
        names.sort_unstable();
        names.dedup();
        names
    }

    /// The sum on its variables' values. Fails, naming it, if one is missing, or (for a sum
    /// that wasn't validated with its variables) if the result doesn't fit an `i64`.
    pub fn value(&self, values: &BTreeMap<String, i64>) -> Result<i64, String> {
        let mut total = 0i64;
        for term in &self.terms {
            if let Some(when) = &term.when
                && !when.eval(values)?
            {
                continue;
            }
            let value = match &term.var {
                Some(name) => *values
                    .get(name)
                    .ok_or_else(|| format!("no value for RAM variable {name:?}"))?,
                None => 1,
            };
            total = value
                .checked_mul(term.times)
                .and_then(|value| total.checked_add(value))
                .ok_or("the sum doesn't fit an i64")?;
        }
        Ok(total)
    }

    /// Checks the sum against the `[ram]` table it is in: every variable it reads is a plain
    /// one there, and its largest possible magnitude fits an `i64`.
    pub(crate) fn check(&self, ram: &BTreeMap<String, RamValue>) -> Result<(), String> {
        for name in self.variables() {
            match ram.get(name) {
                Some(RamValue::Plain(_)) => {}
                Some(RamValue::Sum(_)) => {
                    return Err(format!(
                        "the sum reads {name:?}, which is a sum too; a sum reads plain variables \
                         only"
                    ));
                }
                None => {
                    return Err(format!(
                        "the sum reads {name:?}, which isn't a RAM variable"
                    ));
                }
            }
        }
        let largest = (self.terms.iter())
            .map(|term| {
                let var = (term.var.as_ref())
                    .and_then(|name| ram[name].plain())
                    .map_or(1, RamVar::max_value);
                var.saturating_mul(u128::from(term.times.unsigned_abs()))
            })
            .fold(0, u128::saturating_add);
        if largest > i64::MAX as u128 {
            return Err(format!(
                "the sum can reach {largest}, which doesn't fit an i64"
            ));
        }
        Ok(())
    }
}

/// One plain RAM variable. Built only through validation, so its fields always agree.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "RawRamVar", into = "RawRamVar")]
pub struct RamVar {
    pub location: Location,
    /// Bytes, 1 to 8 (even when `swap16`).
    pub size: usize,
    pub encoding: Encoding,
    /// Swap the two bytes of each 16-bit word before decoding (FBNeo keeps 68k RAM as
    /// host-endian 16-bit words).
    pub swap16: bool,
    /// The decoded value is multiplied by this (a score stored in tens has `scale = 10`).
    pub scale: u32,
    /// Keeps only these bits of the value, before `scale` (`le` and `be` only): one flag of a
    /// byte that holds several.
    pub mask: Option<u64>,
    /// Makes the variable a flag: it reads 1 when the (scaled) value equals this, else 0. A
    /// game's mode byte gives `playing` or `game_over` this way when no byte is exactly 1 at
    /// those times (Zanac's `playing` is its mode byte at 15, docs/games.md).
    pub equals: Option<i64>,
}

/// The TOML form: `memory` + `offset`, or `address`, with `size` and `encoding`; or `sum` alone.
#[derive(Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct RawRamVar {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    memory: Option<MemoryId>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    offset: Option<usize>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    address: Option<usize>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    size: Option<usize>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    encoding: Option<Encoding>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    swap16: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    scale: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    mask: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    equals: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    sum: Option<Vec<Term>>,
}

impl TryFrom<RawRamVar> for RamValue {
    type Error = String;

    fn try_from(mut raw: RawRamVar) -> Result<Self, String> {
        let Some(terms) = raw.sum.take() else {
            return RamVar::try_from(raw).map(RamValue::Plain);
        };
        let RawRamVar {
            memory: None,
            offset: None,
            address: None,
            size: None,
            encoding: None,
            swap16: None,
            scale: None,
            mask: None,
            equals: None,
            sum: None,
        } = raw
        else {
            return Err("a `sum` takes no other field: it has no bytes of its own".into());
        };
        if terms.is_empty() {
            return Err("a `sum` needs at least one term".into());
        }
        if terms.iter().any(|term| term.times == 0) {
            return Err("a term with times = 0 never counts".into());
        }
        Ok(RamValue::Sum(RamSum { terms }))
    }
}

impl From<RamValue> for RawRamVar {
    fn from(value: RamValue) -> Self {
        match value {
            RamValue::Plain(var) => var.into(),
            RamValue::Sum(sum) => RawRamVar {
                sum: Some(sum.terms),
                ..RawRamVar::default()
            },
        }
    }
}

impl TryFrom<RawRamVar> for RamVar {
    type Error = String;

    fn try_from(raw: RawRamVar) -> Result<Self, String> {
        if raw.sum.is_some() {
            return Err("a plain variable has no `sum`".into());
        }
        let size = raw.size.ok_or("missing field `size`")?;
        let encoding = raw.encoding.ok_or("missing field `encoding`")?;
        let (swap16, scale) = (raw.swap16.unwrap_or(false), raw.scale.unwrap_or(1));
        let location = match (raw.memory, raw.offset, raw.address) {
            (Some(memory), Some(offset), None) => Location::Memory { memory, offset },
            (None, None, Some(address)) => Location::Address(address),
            _ => return Err("give either `memory` and `offset`, or `address`".into()),
        };
        if !(1..=8).contains(&size) {
            return Err(format!("size must be 1 to 8 bytes, not {}", size));
        }
        if swap16 && !size.is_multiple_of(2) {
            return Err(format!("swap16 needs an even size, not {}", size));
        }
        if scale == 0 {
            return Err("scale must be at least 1".into());
        }
        if let Some(mask) = raw.mask {
            if !matches!(encoding, Encoding::Le | Encoding::Be) {
                return Err(format!(
                    "mask needs the encoding le or be, not {}: it keeps bits",
                    encoding.name()
                ));
            }
            let bits = (1u128 << (8 * size)) - 1;
            if mask == 0 || u128::from(mask) > bits {
                return Err(format!(
                    "mask = {mask:#x} keeps no bits of {size} bytes, or bits past them \
                     (0x1 to {bits:#x})"
                ));
            }
        }
        let var = RamVar {
            location,
            size,
            encoding,
            swap16,
            scale,
            mask: raw.mask,
            equals: raw.equals,
        };
        // A signed variable's largest magnitude is its most negative value, which may reach
        // i64::MIN (one past i64::MAX).
        let limit = i64::MAX as u128 + u128::from(var.encoding == Encoding::Sle);
        let max = var.max_raw() * u128::from(var.scale);
        if max > limit {
            return Err(format!(
                "{} {:?} bytes x scale {} can reach {max}, which doesn't fit an i64",
                var.size, var.encoding, var.scale
            ));
        }
        if let Some(equals) = var.equals {
            // A value the variable can never take would make a flag that always reads 0
            // (`playing` 0 counts no death at all).
            let scale = i128::from(var.scale);
            let (low, high) = match var.encoding {
                Encoding::Sle => (-(max as i128), (max as i128) - scale),
                _ => (0, max as i128),
            };
            let value = i128::from(equals);
            if !(low..=high).contains(&value) || value % scale != 0 {
                return Err(format!(
                    "equals = {equals} is no value of {} {:?} bytes x scale {} ({low} to {high}, \
                     in steps of {scale})",
                    var.size, var.encoding, var.scale
                ));
            }
            if let Some(mask) = var.mask
                && (value / scale) as u64 & !mask != 0
            {
                return Err(format!(
                    "equals = {equals} has bits that mask = {mask:#x} drops"
                ));
            }
        }
        Ok(var)
    }
}

impl From<RamVar> for RawRamVar {
    fn from(var: RamVar) -> Self {
        let (memory, offset, address) = match var.location {
            Location::Memory { memory, offset } => (Some(memory), Some(offset), None),
            Location::Address(address) => (None, None, Some(address)),
        };
        RawRamVar {
            memory,
            offset,
            address,
            size: Some(var.size),
            encoding: Some(var.encoding),
            swap16: Some(var.swap16),
            scale: Some(var.scale),
            mask: var.mask,
            equals: var.equals,
            sum: None,
        }
    }
}

impl RamVar {
    /// The largest magnitude `size` bytes can hold in this encoding, before scaling (for
    /// `Sle`, that of its most negative value).
    fn max_raw(&self) -> u128 {
        let digits = 2 * self.size as u32;
        match self.encoding {
            Encoding::Bcd => 10u128.pow(digits) - 1,
            Encoding::Le | Encoding::Be => (1u128 << (4 * digits)) - 1,
            Encoding::Sle => 1u128 << (4 * digits - 1),
            Encoding::Digits => 10u128.pow(self.size as u32) - 1,
        }
    }

    /// The largest magnitude the variable can read: 1 for a flag, else its bytes' largest value
    /// under the mask, scaled.
    fn max_value(&self) -> u128 {
        match (self.equals, self.mask) {
            (Some(_), _) => 1,
            (None, Some(mask)) => u128::from(mask) * u128::from(self.scale),
            (None, None) => self.max_raw() * u128::from(self.scale),
        }
    }

    /// Decodes the variable's `size` bytes: its value, or with `equals` 1 when the value
    /// equals it and 0 otherwise. Fails on a BCD nibble or a `digits` byte above 9 (or, for a
    /// variable built without validation, a value that doesn't fit an `i64` after scaling:
    /// validation rejects any variable whose largest value wouldn't).
    pub fn decode(&self, input: &[u8]) -> Result<i64, String> {
        let value = self.decode_value(input)?;
        Ok(match self.equals {
            Some(equals) => i64::from(value == equals),
            None => value,
        })
    }

    /// The masked and scaled value of the variable's bytes, before `equals`.
    fn decode_value(&self, input: &[u8]) -> Result<i64, String> {
        assert_eq!(input.len(), self.size, "caller reads `size` bytes");
        let mut buffer = [0u8; 8];
        let bytes = &mut buffer[..self.size];
        bytes.copy_from_slice(input);
        if self.swap16 {
            bytes
                .as_chunks_mut::<2>()
                .0
                .iter_mut()
                .for_each(|word| word.swap(0, 1));
        }
        let le = |bytes: &[u8]| bytes.iter().rev().fold(0u64, |v, &b| v << 8 | u64::from(b));
        if self.encoding == Encoding::Sle {
            // Sign-extend from the top bit of the `size` bytes.
            let shift = 64 - 8 * self.size as u32;
            let value = ((le(bytes) << shift) as i64) >> shift;
            return value
                .checked_mul(i64::from(self.scale))
                .ok_or_else(|| format!("{value} x {} doesn't fit an i64", self.scale));
        }
        let value = match self.encoding {
            Encoding::Le => le(bytes),
            Encoding::Sle => unreachable!("decoded above"),
            Encoding::Be => bytes.iter().fold(0u64, |v, &b| v << 8 | u64::from(b)),
            Encoding::Bcd => {
                let mut value = 0u64;
                for &byte in bytes.iter() {
                    let (high, low) = (byte >> 4, byte & 0xF);
                    if high > 9 || low > 9 {
                        return Err(format!("byte {byte:#04x} isn't packed BCD"));
                    }
                    value = value * 100 + u64::from(high) * 10 + u64::from(low);
                }
                value
            }
            Encoding::Digits => {
                let mut value = 0u64;
                for &byte in bytes.iter() {
                    if byte > 9 {
                        return Err(format!("byte {byte:#04x} isn't a decimal digit"));
                    }
                    value = value * 10 + u64::from(byte);
                }
                value
            }
        };
        (value & self.mask.unwrap_or(u64::MAX))
            .checked_mul(u64::from(self.scale))
            .and_then(|v| i64::try_from(v).ok())
            .ok_or_else(|| format!("{value} x {} doesn't fit an i64", self.scale))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn var(size: usize, encoding: Encoding, swap16: bool, scale: u32) -> RamVar {
        RamVar {
            location: Location::Address(0),
            size,
            encoding,
            swap16,
            scale,
            mask: None,
            equals: None,
        }
    }

    #[test]
    fn decodes_each_encoding() {
        let bytes = [0x12, 0x34, 0x56, 0x78];
        assert_eq!(
            var(4, Encoding::Bcd, false, 1).decode(&bytes),
            Ok(12_345_678)
        );
        assert_eq!(
            var(4, Encoding::Be, false, 1).decode(&bytes),
            Ok(0x1234_5678)
        );
        assert_eq!(
            var(4, Encoding::Le, false, 1).decode(&bytes),
            Ok(0x7856_3412)
        );
        assert_eq!(
            var(4, Encoding::Bcd, true, 10).decode(&bytes),
            Ok(341_278_560)
        );
        assert_eq!(
            var(2, Encoding::Le, true, 1).decode(&bytes[..2]),
            Ok(0x1234)
        );
        let max = var(8, Encoding::Bcd, false, 1).decode(&[0x99; 8]);
        assert_eq!(max, Ok(9_999_999_999_999_999));
        // One digit per byte, most significant first; swap16 and scale apply as for the rest.
        let digits = [0, 4, 7, 6, 1, 0];
        assert_eq!(
            var(6, Encoding::Digits, false, 1).decode(&digits),
            Ok(47_610)
        );
        assert_eq!(
            var(6, Encoding::Digits, false, 10).decode(&digits),
            Ok(476_100)
        );
        assert_eq!(var(2, Encoding::Digits, true, 1).decode(&[1, 2]), Ok(21));
    }

    #[test]
    fn decodes_signed_little_endian() {
        // The ALE core's score: an i32, -21 for a lost game of Pong.
        let pong = (-21i32).to_le_bytes();
        assert_eq!(var(4, Encoding::Sle, false, 1).decode(&pong), Ok(-21));
        assert_eq!(var(4, Encoding::Sle, false, 10).decode(&pong), Ok(-210));
        assert_eq!(
            var(4, Encoding::Sle, false, 1).decode(&[21, 0, 0, 0]),
            Ok(21)
        );
        // The sign is the top bit of `size` bytes, whatever the size.
        assert_eq!(var(1, Encoding::Sle, false, 1).decode(&[0xFF]), Ok(-1));
        assert_eq!(var(1, Encoding::Sle, false, 1).decode(&[0x7F]), Ok(127));
        assert_eq!(
            var(2, Encoding::Sle, false, 1).decode(&[0x00, 0x80]),
            Ok(-32768)
        );
        assert_eq!(
            var(2, Encoding::Sle, true, 1).decode(&[0x80, 0x00]),
            Ok(-32768)
        );
        let min = var(8, Encoding::Sle, false, 1).decode(&i64::MIN.to_le_bytes());
        assert_eq!(min, Ok(i64::MIN));
        let max = var(8, Encoding::Sle, false, 1).decode(&i64::MAX.to_le_bytes());
        assert_eq!(max, Ok(i64::MAX));
        let error = var(8, Encoding::Sle, false, 2)
            .decode(&(i64::MIN / 2 - 1).to_le_bytes())
            .unwrap_err();
        assert!(error.contains("doesn't fit"), "{error}");
    }

    #[test]
    fn validates_signed_range_with_scale() {
        let parse = |size: usize, scale: u32| {
            RamVar::try_from(RawRamVar {
                address: Some(0),
                size: Some(size),
                encoding: Some(Encoding::Sle),
                scale: Some(scale),
                ..RawRamVar::default()
            })
        };
        assert!(parse(8, 1).is_ok(), "i64::MIN fits");
        assert!(parse(8, 2).unwrap_err().contains("doesn't fit an i64"));
        assert!(parse(4, 1 << 31).is_ok(), "-2^31 x 2^31 = -2^62");
        assert!(parse(4, u32::MAX).is_ok());
    }

    #[test]
    fn equals_reads_a_flag() {
        // Zanac's mode byte: 15 in a game, 8 in the attract demo, 0xFF at power-on.
        let mode: RamVar =
            toml::from_str("address = 0x51\nsize = 1\nencoding = \"le\"\nequals = 15").unwrap();
        assert_eq!(mode.equals, Some(15));
        assert_eq!(mode.decode(&[15]), Ok(1));
        assert_eq!(mode.decode(&[8]), Ok(0));
        assert_eq!(mode.decode(&[0xFF]), Ok(0));
        // It compares the scaled value, and still fails on bytes that don't decode.
        let tens = RamVar {
            equals: Some(120),
            ..var(1, Encoding::Bcd, false, 10)
        };
        assert_eq!(tens.decode(&[0x12]), Ok(1));
        assert!(tens.decode(&[0x1A]).is_err());
        // It round-trips, and a variable without it serializes without it.
        let text = toml::to_string(&mode).unwrap();
        assert!(text.contains("equals = 15"), "{text}");
        let plain = toml::to_string(&var(1, Encoding::Le, false, 1)).unwrap();
        assert!(!plain.contains("equals"), "{plain}");
    }

    #[test]
    fn rejects_an_equals_the_variable_cant_take() {
        let parse = |text: &str| toml::from_str::<RamVar>(text).map_err(|e| e.to_string());
        let byte = "address = 0\nsize = 1\n";
        assert!(parse(&format!("{byte}encoding = \"le\"\nequals = 255")).is_ok());
        assert!(parse(&format!("{byte}encoding = \"le\"\nequals = 0")).is_ok());
        let error = parse(&format!("{byte}encoding = \"le\"\nequals = 256")).unwrap_err();
        assert!(error.contains("equals = 256 is no value"), "{error}");
        assert!(parse(&format!("{byte}encoding = \"le\"\nequals = -1")).is_err());
        assert!(parse(&format!("{byte}encoding = \"bcd\"\nequals = 99")).is_ok());
        assert!(parse(&format!("{byte}encoding = \"bcd\"\nequals = 100")).is_err());
        // Signed: -128 to 127.
        assert!(parse(&format!("{byte}encoding = \"sle\"\nequals = -128")).is_ok());
        assert!(parse(&format!("{byte}encoding = \"sle\"\nequals = 127")).is_ok());
        assert!(parse(&format!("{byte}encoding = \"sle\"\nequals = 128")).is_err());
        assert!(parse(&format!("{byte}encoding = \"sle\"\nequals = -129")).is_err());
        // With a scale, only its multiples.
        let tens = format!("{byte}encoding = \"le\"\nscale = 10\n");
        assert!(parse(&format!("{tens}equals = 2550")).is_ok());
        let error = parse(&format!("{tens}equals = 15")).unwrap_err();
        assert!(error.contains("in steps of 10"), "{error}");
        assert!(parse(&format!("{tens}equals = 2560")).is_err());
        // 8 bytes: the whole i64 range.
        let wide = "address = 0\nsize = 8\nencoding = \"sle\"\n";
        assert!(parse(&format!("{wide}equals = {}", i64::MIN)).is_ok());
        assert!(parse(&format!("{wide}equals = {}", i64::MAX)).is_ok());
    }

    #[test]
    fn rejects_bad_bcd_and_overflow() {
        let error = var(2, Encoding::Bcd, false, 1)
            .decode(&[0x1A, 0])
            .unwrap_err();
        assert!(error.contains("0x1a isn't packed BCD"), "{error}");
        let error = var(2, Encoding::Digits, false, 1)
            .decode(&[1, 10])
            .unwrap_err();
        assert!(error.contains("0x0a isn't a decimal digit"), "{error}");
        let error = var(8, Encoding::Le, false, 1)
            .decode(&[0xFF; 8])
            .unwrap_err();
        assert!(error.contains("doesn't fit"), "{error}");
        let error = var(8, Encoding::Bcd, false, 1000)
            .decode(&[0x99; 8])
            .unwrap_err();
        assert!(error.contains("doesn't fit"), "{error}");
    }

    #[test]
    fn mask_keeps_bits_before_scale_and_equals() {
        let parse = |text: &str| toml::from_str::<RamVar>(text).map_err(|e| e.to_string());
        let byte = "address = 0\nsize = 1\nencoding = \"le\"\n";
        // Truxton's flags byte: bit 4 is the ship exploding.
        let exploding = parse(&format!("{byte}mask = 0x10")).unwrap();
        assert_eq!(exploding.decode(&[0x14]), Ok(0x10));
        assert_eq!(exploding.decode(&[0xEF]), Ok(0));
        let flag = parse(&format!("{byte}mask = 0x30\nscale = 2\nequals = 0x40")).unwrap();
        assert_eq!(flag.decode(&[0xEF]), Ok(1), "0x20 kept, x 2");
        assert_eq!(flag.decode(&[0x30]), Ok(0));
        // After the encoding, so after swap16 too.
        let word = "address = 0\nsize = 2\nencoding = \"be\"\nswap16 = true\nmask = 0xFF00";
        assert_eq!(parse(word).unwrap().decode(&[0x34, 0x12]), Ok(0x1200));
        let text = toml::to_string(&exploding).unwrap();
        assert_eq!(parse(&text), Ok(exploding), "round trip");
        let plain = toml::to_string(&var(1, Encoding::Le, false, 1)).unwrap();
        assert!(!plain.contains("mask") && !plain.contains("sum"), "{plain}");

        for (extra, reason) in [
            ("mask = 0", "keeps no bits"),
            ("mask = 0x100", "0x1 to 0xff"),
            ("mask = 0x10\nequals = 1", "drops"),
        ] {
            let error = parse(&format!("{byte}{extra}")).unwrap_err();
            assert!(error.contains(reason), "{extra}: {error}");
        }
        for encoding in ["bcd", "digits", "sle"] {
            let text = format!("address = 0\nsize = 1\nencoding = \"{encoding}\"\nmask = 1");
            let error = parse(&text).unwrap_err();
            assert!(error.contains("le or be"), "{encoding}: {error}");
        }
    }

    fn sum(text: &str) -> Result<RamSum, String> {
        match toml::from_str(text).map_err(|e| e.to_string())? {
            RamValue::Sum(sum) => Ok(sum),
            RamValue::Plain(var) => panic!("{text} is plain: {var:?}"),
        }
    }

    #[test]
    fn sums_add_terms_with_times_and_when() {
        let value = |text: &str, values: &[(&str, i64)]| {
            let values = values.iter().map(|&(k, v)| (k.to_owned(), v)).collect();
            sum(text).unwrap().value(&values)
        };
        let lives = r#"sum = [{ var = "spares" }, { when = "launched && !hit" }]"#;
        let at = |spares, launched, hit| [("spares", spares), ("launched", launched), ("hit", hit)];
        assert_eq!(
            value(lives, &at(2, 1, 0)),
            Ok(3),
            "a term without var counts 1"
        );
        assert_eq!(value(lives, &at(2, 1, 16)), Ok(2));
        assert_eq!(value(lives, &at(0, 0, 0)), Ok(0));
        let stage = r#"sum = [{ var = "round", times = 5 }, { var = "part", when = "live" }]"#;
        let at = |round, part, live| [("round", round), ("part", part), ("live", live)];
        assert_eq!(value(stage, &at(2, 3, 1)), Ok(13));
        assert_eq!(value(stage, &at(2, 3, 0)), Ok(10));
        let left = r#"sum = [{ times = 7 }, { var = "left", times = -1 }]"#;
        assert_eq!(
            value(left, &[("left", 3)]),
            Ok(4),
            "a counter that runs down"
        );
        let error = value(left, &[]).unwrap_err();
        assert!(error.contains("\"left\""), "{error}");
        assert_eq!(sum(stage).unwrap().variables(), ["live", "part", "round"]);
        let parsed = sum(stage).unwrap();
        let text = toml::to_string(&RamValue::Sum(parsed.clone())).unwrap();
        assert_eq!(sum(&text), Ok(parsed), "round trip of {text}");
    }

    #[test]
    fn rejects_malformed_sums() {
        for (text, reason) in [
            ("sum = []", "at least one term"),
            ("sum = [{ times = 0 }]", "never counts"),
            (r#"sum = [{ var = "a", time = 5 }]"#, "unknown field `time`"),
            (r#"sum = [{ when = "a = 1" }]"#, "`==`"),
            ("sum = [{}]\nscale = 10", "no other field"),
            ("sum = [{}]\naddress = 0", "no other field"),
            ("address = 0\nsize = 1", "missing field `encoding`"),
            ("address = 0\nencoding = \"le\"", "missing field `size`"),
            ("address = 0\nsiz = 1", "unknown field `siz`"),
        ] {
            let error = toml::from_str::<RamValue>(text).unwrap_err().to_string();
            assert!(error.contains(reason), "{text}: {error}");
        }
    }
}
