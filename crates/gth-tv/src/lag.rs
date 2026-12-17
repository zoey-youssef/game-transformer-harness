//! The numbers on the program's timing, gathered as it plays: the lag from reading the
//! controller to the picture on the screen, and how much sound to keep queued (docs/tv.md,
//! "Input lag" and "Sound").

use crate::pacer::Shown;

/// The lag of the frames shown since it was made.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Lag {
    frames: u64,
    late: u64,
    sum: f64,
    most: f64,
}

impl Lag {
    pub fn add(&mut self, shown: Shown) {
        self.frames += 1;
        self.late += u64::from(shown.late);
        self.sum += shown.lag;
        self.most = self.most.max(shown.lag);
    }

    /// The average and the longest in seconds, once there is one.
    pub fn seconds(&self) -> Option<(f64, f64)> {
        (self.frames > 0).then(|| (self.sum / self.frames as f64, self.most))
    }
}

impl std::fmt::Display for Lag {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let Some((average, most)) = self.seconds() else {
            return f.write_str("not measured");
        };
        write!(
            f,
            "{:.1} ms on average, {:.1} at most, {} of {} frames late",
            average * 1e3,
            most * 1e3,
            self.late,
            self.frames
        )
    }
}

/// How much sound to keep queued: little, so that it stays in step with the picture, and a step
/// more each time the device ran out of it.
#[derive(Debug)]
pub struct Cushion {
    seconds: f64,
    gaps: u64,
    /// The device's count of missing samples at the last look.
    missing: u64,
    next_look: f64,
}

const CUSHION_STEP: f64 = 0.01;
const CUSHION_MOST: f64 = 0.1;

impl Cushion {
    /// Enough for what the device takes at a time (10 ms where Windows mixes) and what a frame
    /// brings at a time (17 ms at 60 a second), and a little over.
    pub const START: f64 = 0.03;

    pub fn seconds(&self) -> f64 {
        self.seconds
    }

    /// Times the sound ran out.
    pub fn gaps(&self) -> u64 {
        self.gaps
    }

    /// The device stream was opened anew, with its count at 0.
    pub fn reopened(&mut self) {
        self.missing = 0;
    }

    /// `missing` is the device's count so far. Returns the new amount when it changes: at most
    /// once a second, since one gap may be counted over several frames.
    pub fn look(&mut self, missing: u64, now: f64) -> Option<f64> {
        if missing <= self.missing || now < self.next_look {
            return None;
        }
        self.missing = missing;
        self.next_look = now + 1.0;
        self.gaps += 1;
        let before = self.seconds;
        self.seconds = (before + CUSHION_STEP).min(CUSHION_MOST);
        (self.seconds > before).then_some(self.seconds)
    }
}

impl Default for Cushion {
    fn default() -> Cushion {
        Cushion {
            seconds: Cushion::START,
            gaps: 0,
            missing: 0,
            next_look: 0.0,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lag_is_summed_up() {
        let mut lag = Lag::default();
        assert_eq!(lag.to_string(), "not measured");
        for (lag_ms, late) in [(4.0, false), (5.0, false), (21.0, true)] {
            lag.add(Shown {
                lag: lag_ms / 1e3,
                late,
            });
        }
        assert_eq!(
            lag.to_string(),
            "10.0 ms on average, 21.0 at most, 1 of 3 frames late"
        );
    }

    #[test]
    fn a_gap_in_the_sound_adds_a_step_up_to_the_most() {
        let mut cushion = Cushion::default();
        assert_eq!(cushion.look(0, 0.0), None);
        let after = cushion.look(100, 1.0).unwrap();
        assert!((after - 0.04).abs() < 1e-9);
        assert_eq!(cushion.look(200, 1.5), None, "the same gap");
        assert!(cushion.look(200, 2.5).is_some());
        cushion.reopened();
        assert!(cushion.look(5, 4.0).is_some(), "a new stream's count");
        for n in 0..50 {
            cushion.look(1000 + n, 10.0 + n as f64 * 2.0);
        }
        assert!((cushion.seconds() - CUSHION_MOST).abs() < 1e-9);
    }
}
