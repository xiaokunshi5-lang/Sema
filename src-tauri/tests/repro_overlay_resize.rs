use sema_lib::windows::overlay::{OverlayMode, OverlayState};
use sema_lib::windows::resize::ResizeEdge;
use sema_lib::windows::work_area::ScreenRect;
use std::fs;
use std::path::PathBuf;

fn work_area() -> ScreenRect {
    ScreenRect {
        x: 0.0,
        y: 25.0,
        width: 1512.0,
        height: 957.0,
    }
}

fn temporary_settings_path(name: &str) -> PathBuf {
    std::env::temp_dir().join(format!(
        "sema-overlay-resize-{name}-{}",
        std::process::id()
    ))
}

#[test]
fn collapsed_native_resize_promotes_to_expanded_window() {
    let mut state = OverlayState::default();
    state.set_mode(OverlayMode::Collapsed, work_area());
    let collapsed = state.snapshot();
    assert_eq!(collapsed.presentation_frame.width, 280.0);
    assert_eq!(collapsed.presentation_frame.height, 54.0);

    let resized = state.resize_by_edge(ResizeEdge::Se, 160.0, 80.0, work_area());

    assert_eq!(
        resized.mode,
        OverlayMode::Expanded,
        "Resizing the native overlay must leave the browser-only collapsed mode"
    );
    assert_eq!(
        resized.presentation_frame, resized.user_frame,
        "The native presentation frame must receive the resized geometry"
    );
    assert!(resized.presentation_frame.width > collapsed.presentation_frame.width);
    assert!(resized.presentation_frame.height > collapsed.presentation_frame.height);
}

#[test]
fn legacy_collapsed_geometry_is_expanded_during_native_startup() {
    let root = temporary_settings_path("startup");
    let settings_path = root.join("user_settings.json");
    fs::create_dir_all(&root).expect("create temporary settings directory");
    fs::write(
        &settings_path,
        r#"{
  "overlay_immersive": false,
  "is_overlay_locked": false,
  "overlay_click_through": true,
  "hud_geometry": {
    "x": 435,
    "y": 423,
    "width": 758,
    "height": 487,
    "mode": "collapsed",
    "locked": false
  },
  "subtitle_display_mode": "bilingual"
}"#,
    )
    .expect("write temporary settings");

    let state = OverlayState::from_settings_file(&settings_path, work_area());
    let snapshot = state.snapshot();

    assert_eq!(
        snapshot.mode,
        OverlayMode::Expanded,
        "Legacy browser-only collapsed state must not disable native resizing"
    );
    assert_eq!(snapshot.presentation_frame.width, 758.0);
    assert_eq!(snapshot.presentation_frame.height, 487.0);
    assert_eq!(snapshot.presentation_frame, snapshot.user_frame);

    let _ = fs::remove_dir_all(root);
}
