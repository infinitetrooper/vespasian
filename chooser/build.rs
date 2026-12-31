//! Compiles src/half.c with the system's clang.
use std::{env, process::Command};

fn main() {
    println!("cargo:rerun-if-changed=src/half.c");
    println!("cargo:rerun-if-env-changed=VESPASIAN_CHOOSER_BUILD_HASH");
    let out = format!("{}/half.o", env::var("OUT_DIR").unwrap());
    let cpu: &[&str] = if env::var("CARGO_CFG_TARGET_OS").unwrap() == "macos" {
        &["-mcpu=apple-m1"]
    } else {
        // (not the machine's own processor: clang 18 crashes on some with half-precision instructions)
        &["-march=x86-64-v3", "-Xclang", "-ffloat16-excess-precision=none"]
    };
    let ok = Command::new("clang")
        .args(["-c", "-O3", "-fPIC", "-Wall", "-Werror", "-ffp-contract=fast", "src/half.c", "-o", &out]).args(cpu).status();
    assert!(ok.expect("clang is needed").success(), "half.c did not compile");
    println!("cargo:rustc-link-arg={out}");
}
