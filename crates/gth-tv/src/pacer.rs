//! When each game frame runs (docs/tv.md, "Input lag").
//!
//! The game has its own frame rate and the screen its refresh rate; they are never quite the
//! same. Running a frame whenever the game's clock says so leaves its picture waiting for the
//! next refresh, anything from nothing to a whole refresh, and the wait drifts. [`Pacer`]
//! instead gives each game frame a refresh to appear on, near its time on the game's clock,
//! and starts it just early enough to make it: the controller is read as late as possible and
//! the lag is short and steady, while the average speed stays exactly the game's own.
//!
//! Times are seconds on one clock of the caller's, as `f64` (exact to well under a microsecond
//! for months).

use std::collections::VecDeque;

/// The screen's refreshes: one at `at`, and every `period` before and after.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Refresh {
    pub at: f64,
    pub period: f64,
}

impl Refresh {
    /// The time of the refresh `n` after `at`.
    fn time(&self, n: f64) -> f64 {
        self.at + n * self.period
    }
}

/// The screen's refresh clock, worked out from the refresh counts and times the system reports
/// after presents.
#[derive(Debug)]
pub struct RefreshClock {
    nominal: f64,
    /// Samples (refresh count, time), oldest first; the ends give the period.
    samples: VecDeque<(u64, f64)>,
    /// Samples in a row that didn't fit the ones before.
    misfits: u32,
    /// Samples to go before a screen that didn't keep a steady refresh is tried again.
    distrust: u32,
}

/// Samples kept: about 10 seconds at 60 a second, which puts the period's error far below
/// what moves a refresh between two samples.
const SAMPLES: usize = 600;
/// Samples in a row that must fit before the clock is used. A screen that follows the game's
/// presents gives a sample now and then that fits by chance.
const STEADY: usize = 9;
/// Misfits in a row that mean the refresh isn't steady (a variable-refresh screen).
const MISFITS: u32 = 3;
/// How many samples such a screen is left alone for.
const DISTRUST: u32 = 600;

impl RefreshClock {
    /// `nominal`: the display mode's refresh period in seconds.
    pub fn new(nominal: f64) -> RefreshClock {
        RefreshClock {
            nominal,
            samples: VecDeque::new(),
            misfits: 0,
            distrust: 0,
        }
    }

    /// Refresh number `count` happened at `time`. The same refresh may be reported again.
    pub fn sample(&mut self, count: u64, time: f64) {
        if self.distrust > 0 {
            self.distrust -= 1;
            return;
        }
        if let Some(&(last, at)) = self.samples.back() {
            if count == last {
                return;
            }
            // The count starts over when the display mode changes.
            let fits = count > last && {
                let period = self.period();
                let elapsed = (time - at) / period;
                (elapsed - (count - last) as f64).abs() < 0.2
            };
            if !fits {
                self.samples.clear();
                self.misfits += 1;
                if self.misfits >= MISFITS {
                    self.misfits = 0;
                    self.distrust = DISTRUST;
                    return;
                }
            } else {
                self.misfits = 0;
            }
        }
        if self.samples.len() == SAMPLES {
            self.samples.pop_front();
        }
        self.samples.push_back((count, time));
    }

    fn period(&self) -> f64 {
        match (self.samples.front(), self.samples.back()) {
            (Some(&(first, from)), Some(&(last, to))) if last >= first + 8 => {
                (to - from) / (last - first) as f64
            }
            _ => self.nominal,
        }
    }

    /// The refresh clock, once several refreshes have kept to one; `None` for a screen that
    /// gives no times or doesn't refresh steadily.
    ///
    /// One case isn't told apart: a variable-refresh screen whose nominal rate is within a few
    /// percent of the game's, where refreshes that follow the presents look like its own.
    pub fn refresh(&self) -> Option<Refresh> {
        let &(_, at) = self
            .samples
            .back()
            .filter(|_| self.samples.len() >= STEADY)?;
        Some(Refresh {
            at,
            period: self.period(),
        })
    }
}

/// How early a frame starts before its refresh: the time frames have lately taken to run and
/// draw, plus a margin that grows when one comes too late and slowly shrinks again.
#[derive(Debug)]
struct Lead {
    /// What recent frames took, from start to presented.
    work: VecDeque<f64>,
    margin: f64,
    on_time: u32,
}

const WORK_SAMPLES: usize = 120;
const START_MARGIN: f64 = 0.002;
const MIN_MARGIN: f64 = 0.001;
const MARGIN_STEP: f64 = 0.0005;
/// Frames on time in a row (10 s at 60 a second) that shrink the margin a little.
const SHRINK_AFTER: u32 = 600;

impl Lead {
    /// At most `game_period`: a machine that needs longer can't keep up by starting earlier.
    fn seconds(&self, game_period: f64) -> f64 {
        // The second longest, so that a lone hitch doesn't make every frame of the next two
        // seconds start early. Work that comes back, such as a recording's checks, counts.
        let (mut longest, mut second) = (0.0, 0.0);
        for &work in &self.work {
            if work > longest {
                (longest, second) = (work, longest);
            } else if work > second {
                second = work;
            }
        }
        (second + self.margin).min(game_period)
    }

    fn worked(&mut self, seconds: f64) {
        if self.work.len() == WORK_SAMPLES {
            self.work.pop_front();
        }
        self.work.push_back(seconds);
    }

    fn shown(&mut self, late: bool, period: f64) {
        if late {
            self.margin = (self.margin + MARGIN_STEP).min(period);
            self.on_time = 0;
            return;
        }
        self.on_time += 1;
        if self.on_time == SHRINK_AFTER {
            self.margin = (self.margin - MARGIN_STEP / 5.0).max(MIN_MARGIN);
            self.on_time = 0;
        }
    }
}

/// A frame presented and not yet reported shown.
#[derive(Debug)]
struct Waiting {
    present: u64,
    started: f64,
    /// The refresh it was meant for; `None` when paced by the game's clock alone.
    target: Option<f64>,
}

/// A frame that reached the screen.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Shown {
    /// From reading the controller to the refresh that showed it, in seconds.
    pub lag: f64,
    /// It came at least a refresh after the one it was meant for.
    pub late: bool,
}

/// Decides when each game frame starts. See the module's description.
#[derive(Debug)]
pub struct Pacer {
    game_period: f64,
    /// The next frame's time on the game's clock.
    due: f64,
    /// The refresh the last frame was given.
    last_target: Option<f64>,
    lead: Lead,
    waiting: VecDeque<Waiting>,
    /// Frames given up on because the program stalled.
    stalls: u64,
}

/// How far, in refreshes, a frame may appear from its time on the game's clock before one
/// refresh is skipped or doubled. Over a half, so that noise in the times can't make it skip
/// back and forth.
const SLACK: f64 = 0.6;

/// How far past a refresh a frame held for the next one is presented, in seconds.
const HOLD_PAST: f64 = 0.0005;

impl Pacer {
    /// `game_period`: seconds per game frame. The first frame is due at `now`.
    pub fn new(game_period: f64, now: f64) -> Pacer {
        Pacer {
            game_period,
            due: now,
            last_target: None,
            lead: Lead {
                work: VecDeque::new(),
                margin: START_MARGIN,
                on_time: 0,
            },
            waiting: VecDeque::new(),
            stalls: 0,
        }
    }

    /// Play goes on at `now` after a pause: the time paused isn't caught up on.
    pub fn resume(&mut self, now: f64) {
        self.due = now;
        self.last_target = None;
    }

    /// The refresh the next frame should appear on.
    fn target(&self, refresh: Refresh) -> f64 {
        let nearest = |time: f64| ((time - refresh.at) / refresh.period).round();
        let Some(last) = self.last_target else {
            // The first that a frame starting when it's due can still make.
            let ready = self.due + self.lead.seconds(self.game_period);
            return refresh.time(((ready - refresh.at) / refresh.period).ceil());
        };
        // Evenly after the last one, unless that has drifted too far from the game's clock.
        let steps = (self.game_period / refresh.period).round().max(1.0);
        let even = refresh.time(nearest(last) + steps);
        if (self.due - even).abs() <= SLACK * refresh.period {
            even
        } else {
            refresh.time(nearest(self.due))
        }
    }

    /// When to start the next frame: read the controller then, run the frame and present it.
    /// A time in the past means now. Ask again whenever `refresh` is newer; nothing changes
    /// until [`started`](Self::started).
    pub fn next_start(&self, refresh: Option<Refresh>) -> f64 {
        match refresh {
            Some(refresh) => self.target(refresh) - self.lead.seconds(self.game_period),
            None => self.due,
        }
    }

    /// The next frame starts at `now`. Returns the refresh it's meant for, to give to
    /// [`presented`](Self::presented).
    pub fn started(&mut self, refresh: Option<Refresh>, now: f64) -> Option<f64> {
        // Far behind (the window was held, the machine slept): go on from here rather than run
        // a burst of frames to catch up.
        if now > self.due + 4.0 * self.game_period {
            self.stalls += 1;
            self.resume(now);
        }
        let target = refresh.map(|refresh| self.target(refresh));
        if let (None, Some(target)) = (self.last_target, target) {
            // From here on the game's clock says when frames appear, not when they start.
            self.due = target;
        }
        self.last_target = target;
        self.due += self.game_period;
        target
    }

    /// The earliest time to present a frame meant for `target`: before that it would appear on
    /// the refresh before. It matters when a frame may take longer than a refresh and so starts
    /// more than one early, but then doesn't.
    pub fn hold_until(refresh: Refresh, target: f64) -> f64 {
        // Past the refresh before by enough for the noise in its time.
        target - refresh.period + HOLD_PAST
    }

    /// The frame that started at `started`, meant for `target`, was presented as present
    /// number `present` after `work` seconds of work, without the time it was held.
    pub fn presented(&mut self, present: u64, started: f64, target: Option<f64>, work: f64) {
        self.lead.worked(work);
        // A screen that never reports what it showed mustn't grow this.
        if self.waiting.len() == 16 {
            self.waiting.pop_front();
        }
        self.waiting.push_back(Waiting {
            present,
            started,
            target,
        });
    }

    /// Present number `present` was the one on the screen from the refresh at `time`. Returns
    /// that frame's lag the first time it's reported. Frames before it that were never
    /// reported are forgotten: newer ones replaced them.
    pub fn shown(&mut self, present: u64, time: f64, period: f64) -> Option<Shown> {
        while self.waiting.front().is_some_and(|w| w.present < present) {
            self.waiting.pop_front();
        }
        let frame = self.waiting.pop_front_if(|w| w.present == present)?;
        let late = (frame.target).is_some_and(|target| time > target + period / 2.0);
        if frame.target.is_some() {
            self.lead.shown(late, period);
        }
        Some(Shown {
            lag: time - frame.started,
            late,
        })
    }

    /// Times play skipped ahead because the program stalled.
    pub fn stalls(&self) -> u64 {
        self.stalls
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A screen refreshing every `period` from `phase` on, which shows the newest picture
    /// presented before each refresh, and a machine on which a frame takes `work(n)`.
    struct Sim {
        period: f64,
        phase: f64,
        /// Whether the system reports refresh times.
        reports: bool,
        /// How long before a refresh a picture must be presented to appear on it.
        deadline: f64,
    }

    /// A screen at `hz` that reports its refreshes and takes a picture until the last moment.
    fn screen(hz: f64) -> Sim {
        Sim {
            period: 1.0 / hz,
            phase: 0.0031,
            reports: true,
            deadline: 0.0,
        }
    }

    struct Run {
        /// Lag of every frame shown, from the controller's read to the refresh.
        lags: Vec<f64>,
        late: usize,
        /// Frames started over the time they took.
        rate: f64,
        /// Refreshes between one shown frame and the next, per frame.
        gaps: Vec<i64>,
    }

    impl Sim {
        /// The refresh that shows a picture presented at `at`, if no newer one does.
        fn shows(&self, at: f64) -> i64 {
            ((at + self.deadline - self.phase) / self.period).ceil() as i64
        }

        fn run(&self, game_hz: f64, frames: u64, work: impl Fn(u64) -> f64) -> Run {
            let game_period = 1.0 / game_hz;
            let mut pacer = Pacer::new(game_period, 0.0);
            let mut clock = RefreshClock::new(self.period);
            let mut now = 0.0;
            let mut run = Run {
                lags: Vec::new(),
                late: 0,
                rate: 0.0,
                gaps: Vec::new(),
            };
            // Presents not shown yet: (number, when).
            let mut queue: Vec<(u64, f64)> = Vec::new();
            let mut last_shown: Option<i64> = None;
            let mut first_start = None;
            for n in 0..frames {
                let refresh = clock.refresh().filter(|_| self.reports);
                now = pacer.next_start(refresh).max(now);
                // What the screen showed up to now.
                let latest = ((now - self.phase) / self.period).floor() as i64;
                for (i, &(present, at)) in queue.iter().enumerate() {
                    let on = self.shows(at);
                    let replaced =
                        (queue.get(i + 1)).is_some_and(|&(_, next)| self.shows(next) == on);
                    if on > latest || replaced {
                        continue;
                    }
                    let time = self.phase + on as f64 * self.period;
                    if let Some(shown) = pacer.shown(present, time, self.period) {
                        run.lags.push(shown.lag);
                        run.late += usize::from(shown.late);
                        if let Some(last) = last_shown.replace(on) {
                            run.gaps.push(on - last);
                        }
                    }
                }
                queue.retain(|&(_, at)| at > now - 2.0 * self.period);
                if latest >= 0 {
                    // Times come with a few microseconds of noise.
                    let noise = ((n * 7919) % 11) as f64 * 1e-6;
                    clock.sample(
                        latest as u64,
                        self.phase + latest as f64 * self.period + noise,
                    );
                }
                first_start.get_or_insert(now);
                let target = pacer.started(refresh, now);
                let started = now;
                now += work(n);
                if let (Some(refresh), Some(target)) = (refresh, target) {
                    now = now.max(Pacer::hold_until(refresh, target));
                }
                queue.push((n, now));
                pacer.presented(n, started, target, work(n));
            }
            run.rate = (frames - 1) as f64 / (now - first_start.unwrap());
            run
        }
    }

    fn mean(values: &[f64]) -> f64 {
        values.iter().sum::<f64>() / values.len() as f64
    }

    const GUNBIRD_HZ: f64 = 59.3;

    /// 2 ms a frame, now and then 3.
    fn work(n: u64) -> f64 {
        if n.is_multiple_of(50) { 0.003 } else { 0.002 }
    }

    #[test]
    fn frames_start_just_before_their_refresh() {
        for hz in [59.94, 60.0, 100.0, 120.0, 144.0] {
            let run = screen(hz).run(GUNBIRD_HZ, 20_000, work);
            let settled = &run.lags[200..];
            let worst = settled.iter().copied().fold(0.0, f64::max);
            assert!(worst < 0.0055, "{hz} Hz: worst lag {worst}");
            assert!(
                (run.rate / GUNBIRD_HZ - 1.0).abs() < 1e-4,
                "{hz} Hz: {}",
                run.rate
            );
            assert!(run.late < 5, "{hz} Hz: {} late", run.late);
        }
    }

    /// What the pacer is for: by the game's clock alone the lag at 60 Hz is half a refresh on
    /// average and a whole one at worst.
    #[test]
    fn the_games_clock_alone_lags_more() {
        let sim = |reports| Sim {
            reports,
            ..screen(60.0)
        };
        let by_clock = sim(false).run(GUNBIRD_HZ, 20_000, work);
        let paced = sim(true).run(GUNBIRD_HZ, 20_000, work);
        let (clock_lag, paced_lag) = (mean(&by_clock.lags), mean(&paced.lags[200..]));
        assert!((0.009..0.012).contains(&clock_lag), "{clock_lag}");
        assert!(paced_lag < 0.0055, "{paced_lag}");
        assert!((by_clock.rate / GUNBIRD_HZ - 1.0).abs() < 1e-4);
    }

    /// At 60 Hz a 59.3 Hz game repeats a picture about every 1.4 s and is otherwise even; a
    /// game a hair off the screen's rate doesn't stutter back and forth.
    #[test]
    fn pictures_repeat_or_skip_no_more_than_the_rates_ask_for() {
        let sim = screen(60.0);
        let frames = 60_000;
        let uneven = |hz: f64| {
            let run = sim.run(hz, frames, work);
            // A game faster than the screen has pictures that are never shown.
            let skipped = frames as usize - run.lags.len();
            let repeated = run.gaps[200..].iter().filter(|&&gap| gap != 1).count();
            (skipped + repeated) as f64
        };
        let expected = |hz: f64| frames as f64 * (60.0 / hz - 1.0).abs();
        for hz in [GUNBIRD_HZ, 59.82, 59.999, 60.0, 60.1] {
            let (uneven, expected) = (uneven(hz), expected(hz));
            assert!(
                (uneven - expected).abs() <= expected * 0.02 + 2.0,
                "{hz} Hz: {uneven} uneven, {expected} expected"
            );
        }
    }

    #[test]
    fn misses_make_frames_start_earlier() {
        // Every 10th frame takes 9 ms once frames have settled at 2: the lead grows to it.
        let run = screen(60.0).run(GUNBIRD_HZ, 5000, |n| {
            if n > 1000 && n.is_multiple_of(10) {
                0.009
            } else {
                0.002
            }
        });
        assert!(run.late <= 3, "{} late", run.late);
    }

    /// The work alone can't tell that the screen wants its picture 4 ms before a refresh: only
    /// a margin that grows with each miss finds it.
    #[test]
    fn a_screen_with_an_early_deadline_is_found_out() {
        let sim = Sim {
            deadline: 0.004,
            ..screen(60.0)
        };
        let run = sim.run(GUNBIRD_HZ, 10_000, work);
        // Finding it, and now and then trying a little less.
        assert!(run.late < 30, "{} late", run.late);
    }

    /// At 120 Hz a frame has two refreshes' time, so one that takes longer than a refresh
    /// starts earlier; a quick one between those still waits for its turn.
    #[test]
    fn work_longer_than_a_refresh_is_started_earlier() {
        let uneven: fn(u64) -> f64 = |n| if n.is_multiple_of(3) { 0.009 } else { 0.007 };
        let wide: fn(u64) -> f64 = |n| if n.is_multiple_of(3) { 0.012 } else { 0.002 };
        for work in [uneven, wide, |_| 0.009] {
            let run = screen(120.0).run(GUNBIRD_HZ, 10_000, work);
            assert!(run.late < 10, "{} late", run.late);
            let odd = run.gaps[200..].iter().filter(|&&gap| gap != 2).count();
            // 120 refreshes a second are 1.4 more than two for each frame.
            let expected = run.gaps[200..].len() as f64 * (120.0 / GUNBIRD_HZ - 2.0);
            assert!((odd as f64) < expected * 1.05 + 2.0, "{odd} odd gaps");
        }
    }

    #[test]
    fn one_hitch_doesnt_make_the_frames_after_it_early() {
        let hitch = |n| if n == 1000 { 0.040 } else { 0.002 };
        let run = screen(60.0).run(GUNBIRD_HZ, 1200, hitch);
        // A few frames around it are late; the last hundred have nothing of it.
        let lag = mean(&run.lags[run.lags.len() - 150..]);
        assert!(lag < 0.0055, "{lag}");
    }

    /// Wherever between two refreshes play goes on, the first frame gets one it can make.
    #[test]
    fn the_first_frame_after_a_pause_is_shown() {
        let refresh = Refresh {
            at: 0.0,
            period: 1.0 / 60.0,
        };
        for step in 0..1000 {
            let now = 1.0 + f64::from(step) * refresh.period / 1000.0;
            let mut pacer = Pacer::new(1.0 / GUNBIRD_HZ, 0.0);
            for n in 0..3 {
                pacer.presented(n, 0.0, None, 0.003);
            }
            pacer.resume(now);
            let mut last = None;
            for _ in 0..3 {
                let start = pacer.next_start(Some(refresh));
                assert!(start >= now - 1e-9, "{step}: starts before it can");
                let target = pacer.started(Some(refresh), start).unwrap();
                assert!(target - start >= 0.003, "{step}: no time for the work");
                if let Some(last) = last.replace(target) {
                    let gap = (target - last) / refresh.period;
                    assert!((0.99..2.01).contains(&gap), "{step}: {gap} refreshes");
                }
            }
        }
    }

    #[test]
    fn a_stall_is_not_caught_up_on() {
        let mut pacer = Pacer::new(0.016, 0.0);
        pacer.started(None, 0.0);
        assert_eq!(pacer.next_start(None), 0.016);
        pacer.started(None, 5.0);
        assert_eq!(pacer.stalls(), 1);
        assert!((pacer.next_start(None) - 5.016).abs() < 1e-9);
        // A frame or two late is caught up on: the speed stays the game's.
        pacer.started(None, 5.05);
        assert!((pacer.next_start(None) - 5.032).abs() < 1e-9);
        assert_eq!(pacer.stalls(), 1);
        // The limit is four frames.
        pacer.started(None, 5.032 + 3.9 * 0.016);
        assert_eq!(pacer.stalls(), 1);
        pacer.started(None, 5.048 + 4.1 * 0.016);
        assert_eq!(pacer.stalls(), 2);
    }

    #[test]
    fn a_variable_refresh_gives_no_clock() {
        let mut clock = RefreshClock::new(1.0 / 120.0);
        // Refreshes that follow the game's presents.
        // Long enough to be tried again a few times.
        for n in 0..5000u64 {
            clock.sample(n, n as f64 / GUNBIRD_HZ);
            assert_eq!(clock.refresh(), None, "after {n}");
        }
    }

    #[test]
    fn the_refresh_clock_learns_the_real_period() {
        // "60 Hz" that is 59.94, every other refresh reported, 100 us of noise.
        let real = 1001.0 / 60_000.0;
        let mut clock = RefreshClock::new(1.0 / 60.0);
        for n in 0..600u64 {
            let noise = if n.is_multiple_of(3) { 1e-4 } else { 0.0 };
            clock.sample(2 * n, 100.0 + 2.0 * n as f64 * real + noise);
        }
        let refresh = clock.refresh().unwrap();
        assert!((refresh.period / real - 1.0).abs() < 1e-5, "{refresh:?}");
        // A new display mode starts the count over; a few refreshes and it goes on.
        for n in 0..9u64 {
            assert_eq!(clock.refresh().is_some(), n == 0, "before {n}");
            clock.sample(5 + n, 200.0 + n as f64 * real);
        }
        assert_eq!(clock.refresh().unwrap().at, 200.0 + 8.0 * real);
    }

    #[test]
    fn only_the_present_on_the_screen_counts() {
        let mut pacer = Pacer::new(0.016, 0.0);
        for n in 0..3u32 {
            let start = f64::from(n) * 0.016;
            pacer.presented(n.into(), start, Some(start + 0.003), 0.001);
        }
        let shown = pacer.shown(1, 0.0195, 0.008).unwrap();
        assert!((shown.lag - 0.0035).abs() < 1e-9 && !shown.late);
        assert_eq!(pacer.shown(1, 0.0195, 0.008), None, "reported again");
        assert_eq!(pacer.shown(0, 0.0195, 0.008), None, "replaced");
        assert!(
            pacer.shown(2, 0.0432, 0.008).unwrap().late,
            "a refresh late"
        );
    }
}
