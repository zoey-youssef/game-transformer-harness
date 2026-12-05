//! `cores.lock`: the pinned build of each libretro core (docs/cores.md): the upstream commit
//! the cores workflow builds, the version it reports and the SHA-256 of each platform's build,
//! which `gth cores fetch` checks.

use std::collections::BTreeMap;
use std::path::Path;

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::roms::{hex, sha256_file};
use crate::{Result, invalid};

/// The comment `to_toml` puts first, since serializing drops the file's own comments.
const HEADER: &str = "# Pinned libretro core builds. docs/cores.md says how to bump a pin.\n\n";

/// The phone's target (arm64-v8a). Each core's build for it has a release of its own
/// ([`CoresLock::release_tag_for`]; docs/cores.md, "The android releases").
pub const ANDROID_TARGET: &str = "aarch64-linux-android";

/// The whole lock file: one `[cores.<name>]` table per core.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CoresLock {
    /// The Linux build environment, `<runner image>/glibc-<floor>` (e.g.
    /// `ubuntu-24.04/glibc-2.39`; docs/cores.md, "Linux builds"). It is part of the release
    /// tag, so changing the image publishes a fresh release. The cores workflow fails when the
    /// image or glibc floor it uses differs from this.
    pub build: String,
    /// The android build environment, `ndk-<NDK version>/api-<minimum API level>` (e.g.
    /// `ndk-27.3.13750724/api-26`; docs/cores.md, "Android builds"). It is part of each
    /// core's android release tag, so changing the NDK or API level publishes fresh android
    /// releases. The cores workflow fails when the NDK or API level it uses differs from this.
    pub android_build: String,
    #[serde(default)]
    pub cores: BTreeMap<String, CoreLock>,
}

/// One pinned core.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CoreLock {
    /// The upstream git repository, e.g. `https://github.com/libretro/FBNeo`.
    pub repo: String,
    /// The full commit hash built.
    pub commit: String,
    /// What `retro_get_system_info` reports as `library_version` for this build.
    pub library_version: String,
    /// SHA-256 of the built library per target triple (e.g. `aarch64-apple-darwin`).
    pub artifacts: BTreeMap<String, String>,
}

impl CoresLock {
    pub fn parse(text: &str, what: &str) -> Result<CoresLock> {
        let lock: CoresLock =
            toml::from_str(text).map_err(|error| invalid(what, error.to_string()))?;
        if lock.build.trim().is_empty() {
            return Err(invalid(what, "build is empty".to_owned()));
        }
        if lock.android_build.trim().is_empty() {
            return Err(invalid(what, "android_build is empty".to_owned()));
        }
        for (name, core) in &lock.cores {
            let is_hex = |s: &str, n: usize| {
                s.len() == n && s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
            };
            if !is_hex(&core.commit, 40) {
                return Err(invalid(what, format!("{name}: commit isn't a full hash")));
            }
            if let Some((target, _)) = core.artifacts.iter().find(|(_, h)| !is_hex(h, 64)) {
                return Err(invalid(
                    what,
                    format!("{name}: artifact for {target} isn't a SHA-256"),
                ));
            }
        }
        Ok(lock)
    }

    pub fn load(path: &Path) -> Result<CoresLock> {
        Self::parse(&crate::read(path)?, &path.display().to_string())
    }

    /// The lock as TOML, after a fixed header comment.
    pub fn to_toml(&self) -> String {
        HEADER.to_owned() + &toml::to_string(self).expect("every field serializes to TOML")
    }

    /// The core called `name`; an error naming the cores there are if there's none.
    pub fn core(&self, name: &str) -> Result<&CoreLock> {
        self.cores.get(name).ok_or_else(|| {
            let names: Vec<&str> = self.cores.keys().map(String::as_str).collect();
            invalid(
                "cores.lock",
                format!("no core {name} (it has {})", names.join(", ")),
            )
        })
    }

    /// Core `name`'s entry if `path` is the build for `target` that this lock pins (by
    /// SHA-256), else `None`: the lock has no such core or no build of it for `target`, or
    /// `path` isn't that build (or can't be read). This is what a recording keeps as its
    /// core's lock entry (`[core.lock]`), which then says exactly which build made it.
    pub fn pinned(&self, name: &str, target: &str, path: &Path) -> Option<&CoreLock> {
        let core = self.cores.get(name)?;
        core.check_artifact(name, target, path).ok().map(|()| core)
    }

    /// The tag of the GitHub release with this lock's builds: `cores-` and 16 hex digits of a
    /// SHA-256 over the `build` environment and each core's name, repository and commit. The
    /// versions and artifact hashes are left out, so writing them into the lock after the
    /// release keeps its tag.
    pub fn release_tag(&self) -> String {
        let mut hasher = Sha256::new();
        hasher.update(format!("build\n{}\n", self.build));
        for (name, core) in &self.cores {
            hasher.update(format!("{name}\n{}\n{}\n", core.repo, core.commit));
        }
        format!("cores-{}", &hex(&hasher.finalize())[..16])
    }

    /// The tag of the release that holds core `name`'s build for `target`:
    /// [`release_tag`](Self::release_tag) for the desktop targets (one release with every
    /// core), and for [`ANDROID_TARGET`] `cores-android-<16 hex digits>-<name>`, one release
    /// per core, the digits from a SHA-256 over `android_build` and that core's name,
    /// repository and commit only. So the phone's builds never rebuild (and move the hashes
    /// of) a published desktop release; each core is published once it passes on the phone,
    /// without waiting for the others (releases are immutable, so none can be added later);
    /// and bumping one core, or the Linux `build`, leaves the others' android releases and
    /// pins as they are. A core the lock doesn't have gets the tag of its name alone.
    pub fn release_tag_for(&self, target: &str, name: &str) -> String {
        if target != ANDROID_TARGET {
            return self.release_tag();
        }
        let mut hasher = Sha256::new();
        hasher.update(format!("android_build\n{}\n{name}\n", self.android_build));
        if let Some(core) = self.cores.get(name) {
            hasher.update(format!("{}\n{}\n", core.repo, core.commit));
        }
        format!("cores-android-{}-{name}", &hex(&hasher.finalize())[..16])
    }

    /// This lock with the `artifacts` of each core in `names` for `targets` set to the
    /// SHA-256 of `<dir>/<target>/<library file>` ([`library_file`]), as the cores workflow
    /// lays out its builds; other cores and targets keep theirs. Fails if a build is missing or
    /// the lock has no core of a name.
    pub fn with_builds(&self, dir: &Path, targets: &[&str], names: &[&str]) -> Result<CoresLock> {
        let mut lock = self.clone();
        for name in names {
            self.core(name)?;
        }
        for (name, core) in &mut lock.cores {
            if !names.contains(&name.as_str()) {
                continue;
            }
            for target in targets {
                let path = dir.join(target).join(library_file(name, target));
                core.artifacts
                    .insert((*target).to_owned(), sha256_file(&path)?);
            }
        }
        Ok(lock)
    }
}

impl CoreLock {
    /// Fails unless `path` is the build of core `name` for `target` that the lock pins.
    pub fn check_artifact(&self, name: &str, target: &str, path: &Path) -> Result<()> {
        let pinned = self.artifacts.get(target).ok_or_else(|| {
            invalid(
                "cores.lock",
                format!(
                    "{name} has no build for {target}: the cores release for this lock may not \
                     have been written into it yet (docs/cores.md)"
                ),
            )
        })?;
        let found = sha256_file(path)?;
        if &found != pinned {
            return Err(invalid(
                path.display().to_string(),
                format!("SHA-256 {found}, but cores.lock pins {pinned} for {name} on {target}"),
            ));
        }
        Ok(())
    }

    /// Fails unless `reported` (`retro_get_system_info`'s `library_version`) is the pinned
    /// version, which tells a core built from another commit or recipe from this one.
    pub fn check_library_version(&self, name: &str, reported: &str) -> Result<()> {
        if reported != self.library_version {
            return Err(invalid(
                name,
                format!(
                    "the core reports library_version {reported:?}, but cores.lock pins {:?}",
                    self.library_version
                ),
            ));
        }
        Ok(())
    }
}

/// The library file name of core `name` for a target triple, as its Makefile names it and
/// `RetroEnv.from_game` looks for it: `<name>_libretro.<dll|dylib|so>`.
pub fn library_file(name: &str, target: &str) -> String {
    format!("{name}_libretro.{}", library_extension(target))
}

/// The release asset name of core `name`'s build for a target triple:
/// `<name>_libretro.<target>.<dll|dylib|so>`.
pub fn asset_name(name: &str, target: &str) -> String {
    format!("{name}_libretro.{target}.{}", library_extension(target))
}

fn library_extension(target: &str) -> &'static str {
    if target.contains("-windows") {
        "dll"
    } else if target.contains("-apple-") {
        "dylib"
    } else {
        "so"
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const LOCK: &str = r#"
build = "ubuntu-24.04/glibc-2.39"
android_build = "ndk-27.3.13750724/api-26"

[cores.fbneo]
repo = "https://github.com/libretro/FBNeo"
commit = "0123456789abcdef0123456789abcdef01234567"
library_version = "v1.0.0.03 0123456"

[cores.fbneo.artifacts]
aarch64-apple-darwin = "0000000000000000000000000000000000000000000000000000000000000000"
x86_64-pc-windows-msvc = "1111111111111111111111111111111111111111111111111111111111111111"
"#;

    #[test]
    fn round_trips() {
        let lock = CoresLock::parse(LOCK, "cores.lock").unwrap();
        assert_eq!(lock.cores["fbneo"].artifacts.len(), 2);
        assert_eq!(CoresLock::parse(&lock.to_toml(), "again").unwrap(), lock);
    }

    #[test]
    fn build_is_required() {
        let without = LOCK.replace("build = \"ubuntu-24.04/glibc-2.39\"\n", "");
        let error = CoresLock::parse(&without, "x").unwrap_err().to_string();
        assert!(error.contains("build"), "{error}");
        let error = CoresLock::parse("", "empty").unwrap_err().to_string();
        assert!(error.contains("build"), "{error}");
        let blank = LOCK.replace("ubuntu-24.04/glibc-2.39", " ");
        let error = CoresLock::parse(&blank, "x").unwrap_err().to_string();
        assert!(error.contains("build is empty"), "{error}");
    }

    #[test]
    fn names_files_per_target() {
        assert_eq!(
            library_file("fbneo", "x86_64-pc-windows-msvc"),
            "fbneo_libretro.dll"
        );
        assert_eq!(
            library_file("fceumm", "aarch64-apple-darwin"),
            "fceumm_libretro.dylib"
        );
        assert_eq!(
            asset_name("fceumm", "x86_64-unknown-linux-gnu"),
            "fceumm_libretro.x86_64-unknown-linux-gnu.so"
        );
        // The android cores (docs/cores.md, "Android builds").
        assert_eq!(
            library_file("fbneo", "aarch64-linux-android"),
            "fbneo_libretro.so"
        );
        assert_eq!(
            asset_name("fceumm", "aarch64-linux-android"),
            "fceumm_libretro.aarch64-linux-android.so"
        );
    }

    #[test]
    fn release_tag_covers_the_build_and_the_sources() {
        let lock = CoresLock::parse(LOCK, "cores.lock").unwrap();
        let tag = lock.release_tag();
        assert!(tag.starts_with("cores-") && tag.len() == 22, "{tag}");
        let mut filled = lock.clone();
        let fbneo = filled.cores.get_mut("fbneo").unwrap();
        fbneo.library_version = "other".into();
        fbneo.artifacts.clear();
        assert_eq!(
            filled.release_tag(),
            tag,
            "versions and hashes don't change it"
        );
        let bumped = CoresLock::parse(&LOCK.replace("01234567\"", "89abcdef\""), "x").unwrap();
        assert_ne!(bumped.release_tag(), tag, "a new commit does");
        let rebuilt = CoresLock::parse(&LOCK.replace("ubuntu-24.04", "ubuntu-22.04"), "x").unwrap();
        assert_ne!(rebuilt.release_tag(), tag, "a new build environment does");
        let renamed = CoresLock::parse(&LOCK.replace("cores.fbneo", "cores.fbn"), "x").unwrap();
        assert_ne!(renamed.release_tag(), tag);
    }

    #[test]
    fn each_core_s_android_build_has_a_release_of_its_own() {
        const FCEUMM: &str = r#"
[cores.fceumm]
repo = "https://github.com/libretro/libretro-fceumm"
commit = "fedcba9876543210fedcba9876543210fedcba98"
library_version = "(SVN) fedcba9"

[cores.fceumm.artifacts]
"#;
        let lock = CoresLock::parse(&format!("{LOCK}{FCEUMM}"), "cores.lock").unwrap();
        let tag = lock.release_tag();
        assert_eq!(lock.release_tag_for("aarch64-apple-darwin", "fbneo"), tag);
        assert_eq!(lock.release_tag_for("x86_64-pc-windows-msvc", "fbneo"), tag);
        let fbneo = lock.release_tag_for(ANDROID_TARGET, "fbneo");
        assert!(
            fbneo.starts_with("cores-android-") && fbneo.ends_with("-fbneo"),
            "{fbneo}"
        );
        assert_eq!(fbneo.len(), "cores-android-".len() + 16 + "-fbneo".len());
        let fceumm = lock.release_tag_for(ANDROID_TARGET, "fceumm");
        assert_ne!(fbneo[..30], fceumm[..30], "each core has its own digits");

        let with = |from: &str, to: &str| {
            let text = format!("{LOCK}{FCEUMM}").replacen(from, to, 1);
            CoresLock::parse(&text, "x").unwrap()
        };
        // Bumping fceumm, or the Linux build, moves the desktop tag but not fbneo's android one.
        let bumped = with("fedcba9876543210", "0000000000000000");
        assert_ne!(bumped.release_tag(), tag);
        assert_eq!(bumped.release_tag_for(ANDROID_TARGET, "fbneo"), fbneo);
        assert_ne!(bumped.release_tag_for(ANDROID_TARGET, "fceumm"), fceumm);
        let linux = with("ubuntu-24.04", "ubuntu-22.04");
        assert_ne!(linux.release_tag(), tag);
        assert_eq!(linux.release_tag_for(ANDROID_TARGET, "fbneo"), fbneo);
        // Its own source, and the NDK or API level, move it.
        let fbneo_bumped = with("0123456789abcdef", "1123456789abcdef");
        assert_ne!(fbneo_bumped.release_tag_for(ANDROID_TARGET, "fbneo"), fbneo);
        assert_eq!(
            fbneo_bumped.release_tag_for(ANDROID_TARGET, "fceumm"),
            fceumm
        );
        let fork = with("libretro/FBNeo", "zoey-youssef/FBNeo");
        assert_ne!(fork.release_tag_for(ANDROID_TARGET, "fbneo"), fbneo);
        for android_build in ["ndk-27.3.13750724/api-28", "ndk-28.0.0/api-26"] {
            let ndk = with("ndk-27.3.13750724/api-26", android_build);
            assert_eq!(
                ndk.release_tag(),
                tag,
                "the desktop release doesn't cover the NDK"
            );
            assert_ne!(ndk.release_tag_for(ANDROID_TARGET, "fbneo"), fbneo);
            assert_ne!(ndk.release_tag_for(ANDROID_TARGET, "fceumm"), fceumm);
        }
        // Versions and hashes don't.
        let mut filled = lock.clone();
        let core = filled.cores.get_mut("fbneo").unwrap();
        core.library_version = "other".into();
        core.artifacts.insert(ANDROID_TARGET.into(), "2".repeat(64));
        assert_eq!(filled.release_tag_for(ANDROID_TARGET, "fbneo"), fbneo);

        let error = CoresLock::parse(&LOCK.replace("ndk-27.3.13750724/api-26", " "), "x");
        assert!(
            error
                .unwrap_err()
                .to_string()
                .contains("android_build is empty")
        );
        let error = CoresLock::parse(&LOCK.replace("android_build", "# android_build"), "x");
        assert!(error.unwrap_err().to_string().contains("android_build"));
    }

    #[test]
    fn checks_artifacts_and_versions() {
        let dir = std::env::temp_dir().join(format!("gth-lock-{}", std::process::id()));
        let target = "aarch64-apple-darwin";
        std::fs::create_dir_all(dir.join(target)).unwrap();
        let build = dir.join(target).join("fbneo_libretro.dylib");
        std::fs::write(&build, b"a core").unwrap();
        let lock = CoresLock::parse(LOCK, "cores.lock").unwrap();

        let filled = lock.with_builds(&dir, &[target], &["fbneo"]).unwrap();
        assert_eq!(
            lock.with_builds(&dir, &[target], &[]).unwrap(),
            lock,
            "other cores keep their hashes"
        );
        let error = lock.with_builds(&dir, &[target], &["fbn"]).unwrap_err();
        assert!(error.to_string().contains("no core fbn"), "{error}");
        let fbneo = filled.core("fbneo").unwrap();
        fbneo.check_artifact("fbneo", target, &build).unwrap();
        assert_eq!(
            fbneo.artifacts["x86_64-pc-windows-msvc"],
            lock.cores["fbneo"].artifacts["x86_64-pc-windows-msvc"],
            "other targets keep their hashes"
        );
        let error = lock.cores["fbneo"]
            .check_artifact("fbneo", target, &build)
            .unwrap_err()
            .to_string();
        assert!(error.contains("but cores.lock pins 0000"), "{error}");
        let error = (fbneo.check_artifact("fbneo", "riscv64gc-unknown-linux-gnu", &build))
            .unwrap_err()
            .to_string();
        assert!(error.contains("no build for riscv64gc"), "{error}");
        assert_eq!(filled.pinned("fbneo", target, &build), Some(fbneo));
        assert_eq!(lock.pinned("fbneo", target, &build), None, "another hash");
        assert_eq!(
            filled.pinned("fceumm", target, &build),
            None,
            "no such core"
        );
        let other = "riscv64gc-unknown-linux-gnu";
        assert_eq!(
            filled.pinned("fbneo", other, &build),
            None,
            "no build pinned"
        );
        assert_eq!(filled.pinned("fbneo", target, &dir.join("none")), None);
        let missing = lock.with_builds(&dir, &["x86_64-unknown-linux-gnu"], &["fbneo"]);
        assert!(
            missing
                .unwrap_err()
                .to_string()
                .contains("fbneo_libretro.so")
        );

        fbneo
            .check_library_version("fbneo", "v1.0.0.03 0123456")
            .unwrap();
        let error = (fbneo.check_library_version("fbneo", "v1.0.0.03 89abcde"))
            .unwrap_err()
            .to_string();
        assert!(error.contains("pins \"v1.0.0.03 0123456\""), "{error}");
        let error = lock.core("fceumm").unwrap_err().to_string();
        assert!(error.contains("no core fceumm (it has fbneo)"), "{error}");
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn rejects_short_hashes_and_unknown_fields() {
        for (from, to, reason) in [
            ("commit = \"0123", "commit = \"123", "full hash"),
            (
                "= \"1111",
                "= \"111",
                "x86_64-pc-windows-msvc isn't a SHA-256",
            ),
            ("repo =", "branch = \"main\"\nrepo =", "unknown field"),
        ] {
            let error = CoresLock::parse(&LOCK.replacen(from, to, 1), "cores.lock")
                .unwrap_err()
                .to_string();
            assert!(error.contains(reason), "{error}");
        }
    }
}
