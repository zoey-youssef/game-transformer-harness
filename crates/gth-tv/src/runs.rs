//! The log of a game's runs, and from it which runs are warm-up and how much recorded time
//! counts (docs/tv.md, "Warm-up").
//!
//! The rule is the imitation training set's: a session starts after a break of an hour or
//! more, and its first three runs with any input are warm-up, which training leaves out. The
//! log only informs the player: no recording is marked, moved or deleted by it, and it
//! outlives recordings moved elsewhere.

use std::io::Write;
use std::path::Path;

/// Runs at the start of a session that don't count.
pub const WARM_UP_RUNS: u32 = 3;

/// A break this long (in seconds) between one run's end and the next one's start makes a new
/// session.
pub const SESSION_BREAK: u64 = 3600;

/// One finished run.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Run {
    /// Unix times, in seconds.
    pub started: u64,
    pub ended: u64,
    pub frames: u64,
    /// Whether any button was pressed in it. A run without input is no attempt: it counts
    /// neither as warm-up nor as recorded time.
    pub played: bool,
    /// The recording's directory name.
    pub name: String,
}

impl Run {
    fn to_line(&self) -> String {
        let played = if self.played { "played" } else { "idle" };
        format!(
            "{}\t{}\t{}\t{played}\t{}\n",
            self.started, self.ended, self.frames, self.name
        )
    }

    fn parse(line: &str) -> Option<Run> {
        let mut fields = line.split('\t');
        let run = Run {
            started: fields.next()?.parse().ok()?,
            ended: fields.next()?.parse().ok()?,
            frames: fields.next()?.parse().ok()?,
            played: match fields.next()? {
                "played" => true,
                "idle" => false,
                _ => return None,
            },
            name: fields.next().filter(|name| !name.is_empty())?.to_owned(),
        };
        fields.next().is_none().then_some(run)
    }
}

/// The runs in the log at `path`, oldest first; none if there is no log yet. A line that
/// doesn't read (one cut short by a power cut) is left out: it costs a count on the screen.
pub fn read(path: &Path) -> std::io::Result<Vec<Run>> {
    match std::fs::read(path) {
        // Lossy: one damaged line mustn't hide the others.
        Ok(bytes) => Ok(String::from_utf8_lossy(&bytes)
            .lines()
            .filter_map(Run::parse)
            .collect()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(Vec::new()),
        Err(error) => Err(error),
    }
}

/// Adds `run` to the log at `path`.
pub fn append(path: &Path, run: &Run) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    // After a line cut short, start a new one rather than lose this run with it.
    let torn = match std::fs::read(path) {
        Ok(bytes) => bytes.last().is_some_and(|&last| last != b'\n'),
        Err(_) => false,
    };
    let mut file = (std::fs::OpenOptions::new().create(true).append(true)).open(path)?;
    let line = run.to_line();
    file.write_all(if torn { format!("\n{line}") } else { line }.as_bytes())?;
    file.sync_all()
}

/// Where the next run stands.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Standing {
    /// The next run is this warm-up run of [`WARM_UP_RUNS`]; `None` once they're done.
    pub warm_up: Option<u32>,
    /// Frames recorded in runs that count, in this session and in all.
    pub session_frames: u64,
    pub total_frames: u64,
}

/// Where a run starting at `now` (Unix seconds) stands after `runs`, which are one game's,
/// oldest first.
pub fn standing(runs: &[Run], now: u64) -> Standing {
    let mut attempts = 0;
    let mut session_frames = 0;
    let mut total_frames = 0;
    let mut last_end: Option<u64> = None;
    let new_session = |last_end: Option<u64>, start: u64| {
        // A start long before the last end is after a clock that was ahead has been put right:
        // how long the break was isn't known, and a warm-up run too many is the smaller harm.
        last_end.is_some_and(|end| start.abs_diff(end) >= SESSION_BREAK)
    };
    for run in runs.iter().filter(|run| run.played) {
        if new_session(last_end, run.started) {
            (attempts, session_frames) = (0, 0);
        }
        last_end = Some(run.ended);
        attempts += 1;
        if attempts > WARM_UP_RUNS {
            session_frames += run.frames;
            total_frames += run.frames;
        }
    }
    if new_session(last_end, now) {
        (attempts, session_frames) = (0, 0);
    }
    Standing {
        warm_up: (attempts < WARM_UP_RUNS).then_some(attempts + 1),
        session_frames,
        total_frames,
    }
}

#[cfg(test)]
mod tests {
    use gth_test_support::TempDir;

    use super::*;

    /// A run of 10 minutes' wall time and `frames` frames.
    fn run(started: u64, frames: u64, played: bool) -> Run {
        Run {
            started,
            ended: started + 600,
            frames,
            played,
            name: format!("gunbird-{started}.gthrec"),
        }
    }

    fn at(runs: &[Run], now: u64) -> (Option<u32>, u64, u64) {
        let s = standing(runs, now);
        (s.warm_up, s.session_frames, s.total_frames)
    }

    #[test]
    fn the_first_three_runs_of_a_session_are_warm_up() {
        let mut runs = Vec::new();
        assert_eq!(at(&runs, 0), (Some(1), 0, 0));
        for (i, next) in [Some(2), Some(3), None, None].into_iter().enumerate() {
            runs.push(run(i as u64 * 1000, 10, true));
            let counted = 10 * (i as u64).saturating_sub(2);
            assert_eq!(at(&runs, i as u64 * 1000 + 700), (next, counted, counted));
        }
    }

    #[test]
    fn an_hours_break_starts_a_session() {
        let mut runs: Vec<Run> = (0..5).map(|i| run(i * 1000, 10, true)).collect();
        let end = runs[4].ended;
        assert_eq!(at(&runs, end + SESSION_BREAK - 1), (None, 20, 20));
        assert_eq!(at(&runs, end + SESSION_BREAK), (Some(1), 0, 20));
        // Long runs with short breaks are one session: the break is from end to start.
        runs.push(run(end + SESSION_BREAK, 10, true));
        assert_eq!(at(&runs, end + SESSION_BREAK + 700), (Some(2), 0, 20));
    }

    #[test]
    fn runs_without_input_count_for_nothing() {
        let runs = [
            run(0, 10, true),
            run(1000, 999, false),
            run(2000, 10, true),
            run(3000, 10, true),
            run(4000, 999, false),
            run(5000, 10, true),
        ];
        assert_eq!(at(&runs[..3], 3000), (Some(3), 0, 0));
        assert_eq!(at(&runs, 6000), (None, 10, 10));
        // Nor do they bridge a break.
        let idle_between = [run(0, 10, true), run(3000, 10, false)];
        assert_eq!(at(&idle_between, 600 + SESSION_BREAK), (Some(1), 0, 0));
    }

    #[test]
    fn a_clock_set_back_is_a_break_only_if_by_an_hour() {
        let ahead = [0, 1000, 2000].map(|start| run(10_000 + start, 10, true));
        assert_eq!(at(&ahead, 12_000), (None, 0, 0));
        assert_eq!(at(&ahead, 12_600 - SESSION_BREAK), (Some(1), 0, 0));
    }

    #[test]
    fn the_log_survives_a_line_cut_short() {
        let dir = TempDir::new("tv-runs");
        let path = dir.join("gunbird/runs.tsv");
        assert_eq!(read(&path).unwrap(), []);
        let runs = [run(0, 10, true), run(1000, 20, false), run(2000, 30, true)];
        append(&path, &runs[0]).unwrap();
        append(&path, &runs[1]).unwrap();
        let mut bytes = std::fs::read(&path).unwrap();
        bytes.extend_from_slice(b"1500\t16\xff");
        std::fs::write(&path, bytes).unwrap();
        assert_eq!(read(&path).unwrap(), runs[..2]);
        append(&path, &runs[2]).unwrap();
        assert_eq!(read(&path).unwrap(), runs);
    }
}
