//! `read_rlu_slice` on synthetic RL Unplugged Atari files: TFRecords of `tf.train.Example`
//! episodes as the dataset writes them (docs/recording-format.md, "RL Unplugged").

use std::io::Write;
use std::num::NonZeroU64;
use std::path::{Path, PathBuf};

use gth_datasets::example::{Feature, encode_example};
use gth_datasets::tfrecord::encode_record;
use gth_datasets::{Error, read_rlu_slice};
use gth_test_support::TempDir;

const H: usize = 6;
const W: usize = 5;

/// Step `step`'s frame of episode `episode`: a pattern no other step repeats.
fn frame(episode: usize, step: usize) -> Vec<u8> {
    (0..H * W)
        .map(|p| ((episode * 37 + step * 11 + p * 3) % 256) as u8)
        .collect()
}

fn png(pixels: &[u8], width: usize, height: usize, color: png::ColorType) -> Vec<u8> {
    let mut out = Vec::new();
    let mut encoder = png::Encoder::new(&mut out, width as u32, height as u32);
    encoder.set_color(color);
    encoder.set_depth(png::BitDepth::Eight);
    // Paeth, the filter with the most arithmetic, on every row.
    encoder.set_filter(png::Filter::Paeth);
    encoder
        .write_header()
        .unwrap()
        .write_image_data(pixels)
        .unwrap();
    out
}

struct Episode {
    pngs: Vec<Vec<u8>>,
    actions: Vec<i64>,
    rewards: Vec<f32>,
    discounts: Vec<f32>,
    checkpoint: i64,
    index: i64,
}

fn episode(index: usize, steps: usize, terminal: bool) -> Episode {
    let mut discounts = vec![1.0; steps];
    if terminal {
        discounts[steps - 1] = 0.0;
    }
    Episode {
        pngs: (0..steps)
            .map(|s| png(&frame(index, s), W, H, png::ColorType::Grayscale))
            .collect(),
        actions: (0..steps).map(|s| ((index + s) % 6) as i64).collect(),
        rewards: (0..steps)
            .map(|s| [0.0, 1.0, -1.0][(index + s) % 3])
            .collect(),
        discounts,
        checkpoint: 7,
        index: index as i64,
    }
}

fn example(e: &Episode) -> Vec<u8> {
    let unclipped: Vec<f32> = e.rewards.iter().map(|r| r * 3.0).collect();
    encode_example(&[
        (
            "observations",
            Feature::Bytes(e.pngs.iter().map(Vec::as_slice).collect()),
        ),
        ("actions", Feature::Int64(e.actions.clone())),
        ("clipped_rewards", Feature::Float(e.rewards.clone())),
        ("unclipped_rewards", Feature::Float(unclipped)),
        ("discounts", Feature::Float(e.discounts.clone())),
        ("checkpoint_idx", Feature::Int64(vec![e.checkpoint])),
        ("episode_idx", Feature::Int64(vec![e.index])),
        ("episode_return", Feature::Float(vec![0.0])),
    ])
}

fn write(dir: &Path, name: &str, records: &[Vec<u8>], gzip: bool) -> PathBuf {
    let bytes: Vec<u8> = records.iter().flat_map(|r| encode_record(r)).collect();
    let path = dir.join(name);
    let mut file = std::fs::File::create(&path).unwrap();
    if gzip {
        let mut encoder = flate2::write::GzEncoder::new(file, flate2::Compression::fast());
        encoder.write_all(&bytes).unwrap();
        encoder.finish().unwrap();
    } else {
        file.write_all(&bytes).unwrap();
    }
    path
}

fn three_episodes() -> Vec<Episode> {
    vec![
        episode(0, 5, true),
        episode(1, 3, true),
        episode(2, 4, false),
    ]
}

fn n(count: u64) -> NonZeroU64 {
    NonZeroU64::new(count).unwrap()
}

fn format_reason(error: Error) -> String {
    match error {
        Error::Format { reason, .. } => reason,
        other => panic!("expected a format error, got {other}"),
    }
}

#[test]
fn reads_a_slice_across_episodes_gzipped_or_not() {
    let dir = TempDir::new("datasets-slice");
    let episodes = three_episodes();
    let records: Vec<Vec<u8>> = episodes.iter().map(example).collect();
    for gzip in [true, false] {
        let path = write(
            &dir,
            &format!("run_1-00007-of-00050.{gzip}"),
            &records,
            gzip,
        );
        // Steps 2..9: the last 3 of episode 0, all of episode 1, the first of episode 2.
        let got = read_rlu_slice(&path, 2, n(7)).unwrap();
        assert_eq!(got.len(), 3);
        let expect = [(0, 0u64, 2usize, 3usize), (1, 5, 0, 3), (2, 8, 0, 1)];
        for (piece, &(index, first, offset, steps)) in got.iter().zip(&expect) {
            let source = &episodes[index];
            assert_eq!(piece.record, index as u64);
            assert_eq!((piece.checkpoint_idx, piece.episode_idx), (7, index as i64));
            assert_eq!(piece.length, source.actions.len());
            assert_eq!((piece.first, piece.offset), (first, offset));
            let span = offset..offset + steps;
            assert_eq!(piece.actions, source.actions[span.clone()]);
            assert_eq!(piece.clipped_rewards, source.rewards[span.clone()]);
            let unclipped: Vec<f32> = source.rewards[span.clone()]
                .iter()
                .map(|r| r * 3.0)
                .collect();
            assert_eq!(piece.unclipped_rewards, unclipped);
            assert_eq!(piece.discounts, source.discounts[span.clone()]);
            assert_eq!((piece.height, piece.width), (H, W));
            let frames: Vec<u8> = span.flat_map(|s| frame(index, s)).collect();
            assert_eq!(piece.frames, frames);
        }
        // The whole file, and one step.
        let all = read_rlu_slice(&path, 0, n(12)).unwrap();
        assert_eq!(all.iter().map(|e| e.actions.len()).sum::<usize>(), 12);
        let one = read_rlu_slice(&path, 11, n(1)).unwrap();
        assert_eq!((one.len(), one[0].offset, one[0].first), (1, 3, 8));
    }
}

#[test]
fn stops_reading_at_the_slices_end() {
    let dir = TempDir::new("datasets-stop");
    let episodes = three_episodes();
    let mut records: Vec<Vec<u8>> = episodes.iter().map(example).collect();
    // A record after the slice that isn't an Example, and a truncated tail: never read.
    records.push(vec![0x0b, 0xff]);
    let path = write(&dir, "f", &records, false);
    let mut bytes = std::fs::read(&path).unwrap();
    bytes.extend_from_slice(&[1, 2, 3]);
    std::fs::write(&path, bytes).unwrap();
    assert_eq!(read_rlu_slice(&path, 0, n(12)).unwrap().len(), 3);
    let reason = format_reason(read_rlu_slice(&path, 0, n(13)).unwrap_err());
    assert!(reason.starts_with("record 3:"), "{reason}");
}

#[test]
fn refuses_a_slice_past_the_file() {
    let dir = TempDir::new("datasets-past");
    let records: Vec<Vec<u8>> = three_episodes().iter().map(example).collect();
    let path = write(&dir, "f", &records, true);
    let reason = format_reason(read_rlu_slice(&path, 10, n(3)).unwrap_err());
    assert_eq!(
        reason,
        "the slice ends at step 13, past the file's 12 steps"
    );
}

#[test]
fn refuses_corrupt_and_truncated_records() {
    let dir = TempDir::new("datasets-corrupt");
    let records: Vec<Vec<u8>> = three_episodes().iter().map(example).collect();
    let path = write(&dir, "f", &records, false);
    let good = std::fs::read(&path).unwrap();
    let first = records[0].len() + 16;

    let mut bad_data = good.clone();
    bad_data[first + 20] ^= 1;
    std::fs::write(&path, &bad_data).unwrap();
    let reason = format_reason(read_rlu_slice(&path, 0, n(12)).unwrap_err());
    assert_eq!(reason, "record 1: its data's CRC doesn't match");

    let mut bad_length = good.clone();
    bad_length[first] ^= 1;
    std::fs::write(&path, &bad_length).unwrap();
    let reason = format_reason(read_rlu_slice(&path, 0, n(12)).unwrap_err());
    assert_eq!(reason, "record 1: its length's CRC doesn't match");

    std::fs::write(&path, &good[..good.len() - 2]).unwrap();
    let reason = format_reason(read_rlu_slice(&path, 0, n(12)).unwrap_err());
    assert_eq!(reason, "record 2: the file ends inside it");

    // The gzipped file cut anywhere before its 8-byte trailer (which the reader, stopping
    // at the slice's end, doesn't need), or with its deflate data flipped: a format error
    // naming the gzip stream, or the record framing when the inflated bytes end or differ.
    let zipped = std::fs::read(write(&dir, "z", &records, true)).unwrap();
    let mut flipped = zipped.clone();
    flipped[zipped.len() / 2] ^= 0xff;
    let cuts = (11..zipped.len() - 8)
        .step_by(7)
        .map(|end| zipped[..end].to_vec());
    let mut gzip_errors = 0;
    for bytes in cuts.chain([flipped]) {
        std::fs::write(&path, &bytes).unwrap();
        let reason = format_reason(read_rlu_slice(&path, 0, n(12)).unwrap_err());
        gzip_errors += usize::from(reason.contains("gzip"));
        assert!(
            reason.contains("the gzip stream is truncated or corrupt")
                || reason.contains("CRC doesn't match")
                || reason.contains("the file ends inside it"),
            "{reason}"
        );
    }
    assert!(gzip_errors > 0);
}

#[test]
fn refuses_records_that_dont_fit_the_format() {
    let dir = TempDir::new("datasets-format");
    let check = |e: Episode, edit: &dyn Fn(&Episode) -> Vec<u8>, expect: &str| {
        let path = write(&dir, "f", &[edit(&e)], true);
        let steps = e.pngs.len() as u64;
        let reason = format_reason(read_rlu_slice(&path, 0, n(steps)).unwrap_err());
        assert!(
            reason.contains(expect),
            "{reason:?} should contain {expect:?}"
        );
    };
    let mut mid_terminal = episode(0, 3, false);
    mid_terminal.discounts[1] = 0.0;
    check(mid_terminal, &example, "step 1's discount is 0");
    let mut half = episode(0, 3, true);
    half.discounts[2] = 0.5;
    check(half, &example, "step 2's discount is 0.5");
    let mut short = episode(0, 3, true);
    short.actions.pop();
    check(short, &example, "have [3, 2, 3, 3, 3] values");
    let mut rgb = episode(0, 2, true);
    rgb.pngs[0] = png(&[0; H * W * 3], W, H, png::ColorType::Rgb);
    check(
        rgb,
        &example,
        "frame 0 is Rgb at Eight, not 8-bit grayscale",
    );
    let mut sizes = episode(0, 2, true);
    sizes.pngs[1] = png(&[0; H * W], H, W, png::ColorType::Grayscale);
    check(sizes, &example, "frame 1 is 5x6, not 6x5 like the first");
    let mut garbage = episode(0, 1, true);
    garbage.pngs[0] = b"not a png".to_vec();
    check(garbage, &example, "frame 0 isn't a PNG");
    let no_checkpoint = |e: &Episode| {
        encode_example(&[
            ("observations", Feature::Bytes(vec![e.pngs[0].as_slice()])),
            ("actions", Feature::Int64(vec![0])),
            ("clipped_rewards", Feature::Float(vec![0.0])),
            ("unclipped_rewards", Feature::Float(vec![0.0])),
            ("discounts", Feature::Float(vec![1.0])),
            ("episode_idx", Feature::Int64(vec![0])),
        ])
    };
    check(
        episode(0, 1, false),
        &no_checkpoint,
        "no \"checkpoint_idx\" feature",
    );
    let float_actions = |e: &Episode| {
        let mut data = example(e);
        data.extend(encode_example(&[("actions", Feature::Float(vec![0.0]))]));
        data
    };
    check(
        episode(0, 1, false),
        &float_actions,
        "\"actions\" isn't int64",
    );
}
