//! Compiles the host's log callback (`src/log.c`).

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=src/log.c");
    cc::Build::new().file("src/log.c").compile("gth_core_log");
}
