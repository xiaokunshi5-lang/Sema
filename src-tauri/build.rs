fn main() {
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") {
        println!("cargo:rerun-if-changed=icons/icon.ico");
        println!("cargo:rerun-if-changed=icons/appearance/dark.rgba");
        println!("cargo:rerun-if-changed=icons/appearance/light.rgba");
    }
    tauri_build::build();
}
