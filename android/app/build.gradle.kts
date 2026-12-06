// The app module (docs/android.md, "Building"). What Gradle adds to the Kotlin sources:
//
// - `cargoNdk` and `nativeLibs`: build crates/gth-android for arm64 with cargo-ndk
//   (libgth_android.so) and, with -Pgth.testCore=true, gth-testcore as the core
//   libgth_testcore_libretro.so, for the first device check. Skipped with -Pgth.native=skip,
//   for a job that only compiles Kotlin.
// - `syncGthAssets`: copies the repo's games/*/game.toml, cores.lock and LICENSE into the APK's assets,
//   so the app and the Mac never disagree about a game config by hand.
// - `bundleCores`: with -Pgth.coresDir=DIR, packages the core builds cores.lock pins for
//   aarch64-linux-android as lib<name>_libretro.so, and refuses a directory that lacks one,
//   holds another build, or holds anything else. Without it the APK has no cores: CI's
//   per-push job builds it that way. A core-bundled APK is built on the Mac, or by the
//   release workflow from the cores' own GitHub releases (docs/android.md, "Cores and
//   licences", "Releases"). No core binary is ever in git.
//
// Version: -Pgth.versionName=MAJOR.MINOR.PATCH (default 0.1.0) sets versionName, and
// versionCode is derived from it (versionCodeOf), so a release tag android-v<versionName>
// fixes both and a later version always installs over an earlier one (docs/android.md,
// "Releases").
//
// Signing: -Pgth.debugKeystore=PATH (docs/android.md, "Signing"), required for every build
// that can go on the phone, i.e. all but -Pgth.native=skip, so that an install always
// updates the app in place instead of needing an uninstall that deletes its recordings.

import java.security.MessageDigest

plugins {
    id("com.android.application")
}

val repoRoot = rootDir.parentFile
val generated = layout.buildDirectory.dir("generated/gth")

/** The cargo-ndk release `cargoNdk` runs (docs/android.md, "Building", installs it). */
val cargoNdkVersion = "4.1.2"
/** The target whose builds cores.lock pins for the phone, as in docs/cores.md. */
val androidTarget = "aarch64-linux-android"

val nativeSkipped = providers.gradleProperty("gth.native").orNull == "skip"
val withTestCore = providers.gradleProperty("gth.testCore").orNull == "true"
val coresDir = providers.gradleProperty("gth.coresDir")
val debugKeystore = providers.gradleProperty("gth.debugKeystore")
val gthVersionName = providers.gradleProperty("gth.versionName").orElse("0.1.0").get()

/**
 * The versionCode of a MAJOR.MINOR.PATCH versionName: MAJOR * 1_000_000 + MINOR * 1_000 +
 * PATCH, so it grows with the version and is never edited by hand (docs/android.md,
 * "Releases"). MINOR and PATCH stay under 1000, and MAJOR under 2000 (versionCode's limit is
 * 2_100_000_000).
 */
fun versionCodeOf(name: String): Int {
    val parts = Regex("""^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$""").find(name)
        // A component too big for an Int is out of range below, like any other.
        ?.groupValues?.drop(1)?.map { it.toIntOrNull() ?: Int.MAX_VALUE }
    if (parts == null || parts[0] >= 2000 || parts[1] >= 1000 || parts[2] >= 1000) {
        throw GradleException(
            "-Pgth.versionName=$name: expected MAJOR.MINOR.PATCH, MAJOR < 2000, MINOR and " +
                "PATCH < 1000 (docs/android.md, \"Releases\")",
        )
    }
    val code = parts[0] * 1_000_000 + parts[1] * 1_000 + parts[2]
    if (code < 1) throw GradleException("-Pgth.versionName=$name: 0.0.0 has no versionCode")
    return code
}

if (!nativeSkipped && !debugKeystore.isPresent) {
    throw GradleException(
        "-Pgth.debugKeystore=PATH is required for a build that can go on the phone: a stable " +
            "key lets an install update the app in place (docs/android.md, \"Signing\"). " +
            "Only -Pgth.native=skip builds (CI's) may use another key.",
    )
}

android {
    namespace = "io.github.zoeyyoussef.gth"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.zoeyyoussef.gth"
        minSdk = 26 // AAudio; the cores are built for API 26 (.github/actions/android-ndk)
        targetSdk = 36
        versionCode = versionCodeOf(gthVersionName)
        versionName = gthVersionName
        ndk {
            abiFilters += "arm64-v8a" // the only target the cores are built for
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    packaging {
        jniLibs {
            // Extracted to disk at install: a core is dlopen'ed by path, through a symlink in
            // the app's files (Storage.kt), which needs a real file in nativeLibraryDir.
            useLegacyPackaging = true
        }
    }

    sourceSets {
        getByName("main") {
            // Plain paths, not providers: AGP 9 refuses a Provider here, and `srcDir` is
            // deprecated for `directories`. The tasks that fill these directories run
            // before `preBuild` (below), which is what orders them before packaging.
            // Two jniLibs directories, one per task, so no two tasks write the same output.
            assets.directories += generated.get().dir("assets").asFile.path
            jniLibs.directories += generated.get().dir("jniLibs-native").asFile.path
            jniLibs.directories += generated.get().dir("jniLibs-cores").asFile.path
        }
    }

    signingConfigs {
        if (debugKeystore.isPresent) {
            // The debug key's well-known passwords: the file is what keeps installs
            // updating in place. The released APK (docs/android.md, "Releases") is signed
            // with it in CI, where the file comes from a repository secret.
            create("gth") {
                storeFile = file(debugKeystore.get())
                storePassword = "android"
                keyAlias = "androiddebugkey"
                keyPassword = "android"
            }
        }
    }

    buildTypes {
        getByName("debug") {
            if (debugKeystore.isPresent) signingConfig = signingConfigs.getByName("gth")
        }
    }
}

dependencies {
    // The upload queue (B5). AndroidX core comes with it; nothing else is needed: the
    // screens are plain Views, HTTP is HttpsURLConnection, JSON is org.json.
    implementation("androidx.work:work-runtime-ktx:2.10.0")

    testImplementation("junit:junit:4.13.2")
    // Android's org.json is a stub in JVM unit tests; this is the same API for them.
    testImplementation("org.json:json:20240303")
}

val syncGthAssets by tasks.registering(Sync::class) {
    description = "Copies games/*/game.toml, cores.lock and LICENSE from the repo into the APK's assets."
    from(repoRoot) {
        include("games/*/game.toml")
        include("cores.lock")
        include("LICENSE") // the harness's own, shown by About
    }
    into(generated.map { it.dir("assets") })
}

val cargoOut = generated.map { it.dir("cargo-ndk") }

val cargoNdk by tasks.registering(Exec::class) {
    description = "Builds libgth_android.so (and with -Pgth.testCore=true the test core) for arm64."
    onlyIf { !nativeSkipped }
    workingDir = repoRoot
    // What cargo reads, so Gradle skips this when no Rust source changed. cargo decides
    // what to rebuild itself; this only saves starting it.
    inputs.files(
        fileTree(repoRoot.resolve("crates")) { exclude("**/target/**") },
        repoRoot.resolve("Cargo.toml"),
        repoRoot.resolve("Cargo.lock"),
        repoRoot.resolve("rust-toolchain.toml"),
    )
    inputs.property("testCore", withTestCore)
    outputs.dir(cargoOut)
    val out = cargoOut.get().asFile
    val packages = listOf("gth-android") + if (withTestCore) listOf("gth-testcore") else emptyList()
    commandLine(
        listOf("cargo", "ndk", "-t", "arm64-v8a", "--platform", "26", "-o", out.path) +
            listOf("build", "--release", "--locked") +
            packages.flatMap { listOf("-p", it) },
    )
    doFirst {
        // A test core left from an earlier -Pgth.testCore build must not be packaged.
        out.deleteRecursively()
        val version = try {
            ProcessBuilder("cargo", "ndk", "--version").redirectErrorStream(true).start()
                .inputStream.bufferedReader().readText().trim()
        } catch (error: java.io.IOException) {
            "cargo not found ($error)"
        }
        if (version.split(" ").lastOrNull() != cargoNdkVersion) {
            throw GradleException(
                "cargo-ndk $cargoNdkVersion is needed, found \"$version\": " +
                    "cargo install cargo-ndk --version $cargoNdkVersion --locked",
            )
        }
    }
}

val nativeLibs by tasks.registering(Sync::class) {
    description = "Lays cargoNdk's libraries out as jniLibs; the test core gets a core's name."
    dependsOn(cargoNdk)
    into(generated.map { it.dir("jniLibs-native") })
    // With -Pgth.native=skip cargoNdk doesn't run, and an earlier build's libraries are
    // still in its output: taking nothing makes Gradle empty this directory instead.
    if (!nativeSkipped) {
        from(cargoOut) {
            include("arm64-v8a/libgth_android.so", "arm64-v8a/libgth_testcore.so")
            // Storage.linkCores finds bundled cores by this name, as any other core.
            rename("libgth_testcore\\.so", "libgth_testcore_libretro.so")
        }
    }
}

/**
 * The SHA-256 of each core build cores.lock pins for [target]: the `[cores.<name>.artifacts]`
 * tables' `<target> = "<hex>"` lines. A line parser rather than a TOML library, which the
 * build script has no other use for; the lock's layout is fixed by `gth cores`
 * (docs/cores.md), and gth-config refuses any lock this would misread.
 */
fun pinnedBuilds(lock: File, target: String): Map<String, String> {
    val section = Regex("""^\[cores\.([A-Za-z0-9_]+)\.artifacts]$""")
    val entry = Regex("""^"?([A-Za-z0-9_.-]+)"?\s*=\s*"([0-9a-f]{64})"$""")
    val pins = mutableMapOf<String, String>()
    var core: String? = null
    for (raw in lock.readLines()) {
        val line = raw.substringBefore('#').trim()
        if (line.startsWith("[")) {
            core = section.find(line)?.groupValues?.get(1)
            continue
        }
        val match = entry.find(line) ?: continue
        if (core != null && match.groupValues[1] == target) pins[core] = match.groupValues[2]
    }
    return pins
}

fun sha256(file: File): String =
    MessageDigest.getInstance("SHA-256").digest(file.readBytes()).joinToString("") { "%02x".format(it) }

/** The core a file in -Pgth.coresDir is a build of, from either name it may have. */
fun coreOf(file: File): String =
    file.name.removeSuffix(".so").removeSuffix(".$androidTarget").removeSuffix("_libretro")

val checkCores by tasks.registering {
    description = "Fails unless -Pgth.coresDir holds exactly the builds cores.lock pins for arm64."
    onlyIf { coresDir.isPresent }
    val lock = repoRoot.resolve("cores.lock")
    doLast {
        val dir = file(coresDir.get())
        val pins = pinnedBuilds(lock, androidTarget)
        val problems = mutableListOf<String>()
        if (!dir.isDirectory) problems += "not a directory"
        val files = dir.listFiles().orEmpty().filter { it.isFile }
        for (file in files) {
            val pin = pins[coreOf(file)]
            when {
                !file.name.endsWith("_libretro.so") &&
                    !file.name.endsWith("_libretro.$androidTarget.so") ->
                    problems += "${file.name}: not an $androidTarget core build"
                pin == null -> problems += "${file.name}: cores.lock pins no $androidTarget build of it"
                sha256(file) != pin -> problems += "${file.name}: not the build cores.lock pins"
            }
        }
        val present = files.map(::coreOf)
        for (core in pins.keys - present.toSet()) {
            problems += "${core}_libretro.$androidTarget.so: missing"
        }
        for (core in present.groupBy { it }.filterValues { it.size > 1 }.keys) {
            problems += "$core: there under both of its names"
        }
        if (problems.isNotEmpty()) {
            throw GradleException(
                "-Pgth.coresDir=$dir must hold exactly the core builds cores.lock pins for " +
                    "$androidTarget (docs/android.md, \"Cores and licences\"):\n  " +
                    problems.joinToString("\n  "),
            )
        }
    }
}

val bundleCores by tasks.registering(Sync::class) {
    description = "Packages the core builds cores.lock pins for arm64, from -Pgth.coresDir."
    dependsOn(checkCores)
    // With no -Pgth.coresDir it has no source: Gradle then deletes what an earlier
    // core-bundled build left, so the next APK has no cores.
    into(generated.map { it.dir("jniLibs-cores/arm64-v8a") })
    if (coresDir.isPresent) {
        from(coresDir.get()) {
            // Either name a core build has: the release asset's
            // (<name>_libretro.aarch64-linux-android.so) or a data directory's.
            include("*_libretro.so", "*_libretro.$androidTarget.so")
            rename { name -> "lib" + name.replace(".$androidTarget.so", ".so") }
        }
    }
}

tasks.named("preBuild") {
    dependsOn(syncGthAssets, nativeLibs, bundleCores)
}
