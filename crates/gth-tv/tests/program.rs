//! The real program, in a window, with its buttons from a file (docs/tv.md, "Tests").
//!
//! It opens a window, so it runs only with `GTH_TV_RUN_PROGRAM` set, as it is in CI.

mod home;

use std::process::Command;

use gth_play::game::verify;
use gth_test_support::serial;
use gth_tv::setup::Remembered;
use home::Home;

#[test]
fn it_plays_and_records() {
    if std::env::var_os("GTH_TV_RUN_PROGRAM").is_none() {
        eprintln!("skipped: GTH_TV_RUN_PROGRAM isn't set");
        return;
    }
    let _serial = serial();
    let home = Home::new();
    let remembered = Remembered {
        turn_chosen: true,
        turn_vertical: gth_tv::picture::Turn::Right,
        last_game: "testcore".into(),
        ..Default::default()
    };
    remembered.save(&home.remembered()).unwrap();
    let paths = (home.setup.lock.display(), home.dir.display());
    // Literal strings, for Windows's backslashes.
    let setup = format!(
        "games_dir = 'games'\ndata_dir = 'data'\ncores_dir = 'cores'\nrom_dir = 'roms'\nlock = '{}'\n\
         recordings = '{}/recordings'\npractice = 'practice'\nplayer = 'Tester'\nlicense = 'CC0-1.0'\n",
        paths.0, paths.1
    );
    let path = home.dir.join("gth-tv.toml");
    std::fs::write(&path, setup).unwrap();
    // The list starts on the game played last. Play, the pause menu, its first item, play again,
    // and the end in the middle of it.
    let drive = home.dir.join("drive.txt");
    let steps = "180\n2 b\n30\n2 b\n150\n200 down\n40 select start\n30\n2 b\n100\n60 left\n";
    std::fs::write(&drive, steps).unwrap();

    let output = Command::new(env!("CARGO_BIN_EXE_gth-tv"))
        .args(["--window", "640x360", "--setup"])
        .arg(&path)
        .arg("--drive")
        .arg(&drive)
        .output()
        .unwrap();
    let log = std::fs::read_to_string(home.dir.join("gth-tv.log")).unwrap_or_default();
    println!("{log}");
    assert!(
        output.status.success(),
        "{:?}\n{}",
        output.status,
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(!log.contains("panic"), "{log}");
    let recordings = home.recordings();
    assert_eq!(recordings.len(), 1);
    let frames = verify(&recordings[0], &home.paths()).unwrap();
    assert!(frames > 200, "{frames} frames");
}
