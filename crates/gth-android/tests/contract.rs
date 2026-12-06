//! The JNI contract's two sides declare the same functions (docs/android.md, "JNI
//! contract"): every `external fun` in `Native.kt` has an export in `src/jni.rs`, in the same
//! order, with the same parameters (names, in either case convention, and types) and the
//! same return type, and the reverse. A missing or misspelt export, or one whose signature
//! drifted, otherwise fails only on the phone, at the first call (or, for a type that
//! differs but has the same size, never visibly). Each export's doc comment quotes its
//! Kotlin declaration; that quote is checked too.

use std::path::Path;

fn read(relative: &str) -> String {
    let manifest = std::env::var_os("CARGO_MANIFEST_DIR").expect("cargo test sets it");
    let path = Path::new(&manifest).join(relative);
    std::fs::read_to_string(&path).unwrap_or_else(|error| panic!("{}: {error}", path.display()))
}

/// One function: its name, its parameters (name, type) and its return type, `None` for
/// Kotlin's `Unit` (a Rust function without `->`).
#[derive(Debug, PartialEq)]
struct Function {
    name: String,
    parameters: Vec<(String, String)>,
    returns: Option<String>,
}

/// The function whose name starts at the beginning of `rest`: the name runs to its
/// parameter list (or a Rust lifetime list), the parameters are the `name: Type` pairs up to
/// the first `)` (neither side nests parentheses there), and the return type follows `:`
/// (Kotlin) or `->` (Rust). Types lose their lifetimes (`JString<'local>` is `JString`).
fn function(rest: &str) -> Function {
    let open = rest.find('(').expect("a parameter list");
    let close = open + rest[open..].find(')').expect("its end");
    let name = rest[..open].split('<').next().expect("a name").trim();
    let parameters = rest[open + 1..close]
        .split(',')
        .filter(|parameter| parameter.contains(':'))
        .map(|parameter| {
            let (name, kind) = parameter.split_once(':').expect("name: Type");
            (name.trim().to_string(), bare_type(kind))
        })
        .collect();
    let after = rest[close + 1..].trim_start();
    let returns = after
        .strip_prefix(':')
        .or_else(|| after.strip_prefix("->"))
        .map(|kind| {
            let kind = kind.trim_start();
            let end = kind
                .find(|c: char| c.is_whitespace() || c == '{' || c == '`')
                .unwrap_or(kind.len());
            bare_type(&kind[..end])
        });
    Function {
        name: name.to_string(),
        parameters,
        returns,
    }
}

fn bare_type(kind: &str) -> String {
    kind.split('<').next().expect("a type").trim().to_string()
}

/// Every function declared after `prefix` in `text`, in order.
fn functions(text: &str, prefix: &str) -> Vec<Function> {
    text.match_indices(prefix)
        .map(|(at, _)| function(&text[at + prefix.len()..]))
        .collect()
}

/// The JNI type a Kotlin type crosses as. A type not listed fails the test: add it here
/// with the type its export must take. Nullable types and default values fail too: neither
/// is supported.
fn jni_type(kotlin: &str) -> String {
    match kotlin {
        "Int" => "jint",
        "Long" => "jlong",
        "Float" => "jfloat",
        "Boolean" => "jboolean",
        "String" => "JString",
        "Context" | "Surface" => "JObject",
        other if other.contains('=') => panic!(
            "Native.kt gives a {} parameter a default value: contract.rs doesn't support \
             default parameters",
            other.split('=').next().expect("a type").trim()
        ),
        other if other.ends_with('?') => panic!(
            "Native.kt uses the nullable {other}: contract.rs doesn't support nullable types \
             (the export would have to handle null)"
        ),
        other => panic!("Native.kt uses {other}: add its JNI type to contract.rs"),
    }
    .to_string()
}

/// `deviceId` as Rust spells it: `device_id`.
fn snake_case(camel: &str) -> String {
    let mut snake = String::new();
    for c in camel.chars() {
        if c.is_ascii_uppercase() {
            snake.push('_');
            snake.push(c.to_ascii_lowercase());
        } else {
            snake.push(c);
        }
    }
    snake
}

/// The export a Kotlin declaration needs, without the `JNIEnv` and `Native` parameters.
fn expected_export(kotlin: &Function) -> Function {
    Function {
        name: kotlin.name.clone(),
        parameters: kotlin
            .parameters
            .iter()
            .map(|(name, kind)| (snake_case(name), jni_type(kind)))
            .collect(),
        returns: kotlin
            .returns
            .as_deref()
            .filter(|kind| *kind != "Unit")
            .map(jni_type),
    }
}

/// The exports in `rust`, after checking each one's first two parameters are the
/// `JNIEnv` and the `Native` object, and dropping them.
fn exports(rust: &str) -> Vec<Function> {
    functions(
        rust,
        "extern \"system\" fn Java_io_github_zoeyyoussef_gth_Native_",
    )
    .into_iter()
    .map(|mut export| {
        let receiver: Vec<_> = export.parameters.drain(..2).map(|(_, kind)| kind).collect();
        assert_eq!(receiver, ["EnvUnowned", "JObject"], "{}", export.name);
        export
    })
    .collect()
}

/// The Kotlin declaration quoted by each export's doc comment (`/// \`external fun ...\``,
/// which may wrap onto further `///` lines), in order.
fn quoted(rust: &str) -> Vec<Function> {
    // The doc comments as one text, so a wrapped quote reads as one line.
    let docs: String = rust
        .lines()
        .filter_map(|line| line.trim_start().strip_prefix("///"))
        .map(|line| format!("{} ", line.trim()))
        .collect();
    functions(&docs, "`external fun ")
}

/// Fails naming the first function where `left` and `right` differ (`what` says which
/// sides they are), or the names when the lists differ in length.
fn assert_same(left: &[Function], right: &[Function], what: &str) {
    let names = |functions: &[Function]| -> Vec<String> {
        functions.iter().map(|f| f.name.clone()).collect()
    };
    for (left, right) in left.iter().zip(right) {
        assert_eq!(left, right, "{what} differ at {}", left.name);
    }
    assert_eq!(
        names(left),
        names(right),
        "{what} differ in their functions"
    );
}

fn sides() -> (Vec<Function>, String) {
    let kotlin = read("../../android/app/src/main/kotlin/io/github/zoeyyoussef/gth/Native.kt");
    assert!(kotlin.contains("System.loadLibrary(\"gth_android\")"));
    (functions(&kotlin, "    external fun "), read("src/jni.rs"))
}

#[test]
fn kotlin_and_rust_declare_the_same_native_functions() {
    let (declared, rust) = sides();
    assert!(declared.len() >= 15, "{declared:?}");
    let expected: Vec<Function> = declared.iter().map(expected_export).collect();
    assert_same(
        &expected,
        &exports(&rust),
        "Native.kt (left, as the exports it needs) and jni.rs (right)",
    );
    // The parser reads what it should: spot checks of the widest signatures.
    let set_surface = declared.iter().find(|f| f.name == "setSurface").unwrap();
    assert_eq!(
        set_surface.parameters[1],
        ("surface".into(), "Surface".into())
    );
    assert_eq!(set_surface.returns, None);
    let axes = declared.iter().find(|f| f.name == "axes").unwrap();
    assert_eq!(axes.parameters.len(), 8);
    assert_eq!(axes.parameters[7], ("hatY".into(), "Float".into()));
    assert_eq!(axes.returns.as_deref(), Some("Boolean"));
}

#[test]
fn each_export_quotes_its_kotlin_declaration() {
    let (declared, rust) = sides();
    assert_same(
        &declared,
        &quoted(&rust),
        "Native.kt (left) and the declarations jni.rs's doc comments quote (right)",
    );
}
