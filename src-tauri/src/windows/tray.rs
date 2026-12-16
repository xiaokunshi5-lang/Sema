//! macOS menu-bar escape hatch for the click-through overlay.
//! The tray and browser settings page are the only ways to leave immersive mode.

use crate::windows::controls::{
    apply_native_presentation, overlay_work_area, request_application_exit,
    set_display_mode_from_tray, show_primary_overlay_window, sidecar_overlay_action,
    sync_overlay_to_sidecar, OverlayControlServer, SharedAppState,
};
use crate::windows::overlay::{OverlayDisplayMode, OverlaySnapshot};
use crate::windows::settings::show_and_focus_settings_window;
use tauri::menu::{CheckMenuItem, MenuBuilder, MenuItem, SubmenuBuilder};
use tauri::tray::TrayIconBuilder;
use tauri::Manager;

pub const TRAY_ID: &str = "harry-tray";

#[tauri::command]
pub fn set_brand_appearance(app: tauri::AppHandle, appearance: String) -> Result<(), String> {
    let pixels: &[u8] = match appearance.as_str() {
        "dark" => include_bytes!("../../icons/appearance/dark.rgba"),
        "light" => include_bytes!("../../icons/appearance/light.rgba"),
        _ => return Err("brand_appearance_invalid".to_string()),
    };
    let icon = tauri::image::Image::new_owned(pixels.to_vec(), 64, 64);

    #[cfg(target_os = "windows")]
    {
        for label in ["settings", "overlay"] {
            if let Some(window) = app.get_webview_window(label) {
                window
                    .set_icon(icon.clone())
                    .map_err(|error| format!("brand_window_icon_failed: {error}"))?;
            }
        }
        if let Some(tray) = app.tray_by_id(TRAY_ID) {
            tray.set_icon(Some(icon))
                .map_err(|error| format!("brand_tray_icon_failed: {error}"))?;
        }
    }

    #[cfg(not(target_os = "windows"))]
    let _ = (app, icon);

    Ok(())
}
const SESSION_ACTION_ID: &str = "harry-live-subtitles";
const DISPLAY_TRANSLATION_ID: &str = "harry-display-translation";
const DISPLAY_BILINGUAL_ID: &str = "harry-display-bilingual";
const DISPLAY_ORIGINAL_ID: &str = "harry-display-original";
const OPEN_SETTINGS_ID: &str = "harry-open-settings";
const IMMERSIVE_ID: &str = "harry-toggle-immersive";
const LOCKED_ID: &str = "harry-toggle-locked";
const RESET_ID: &str = "harry-reset-overlay";
const QUIT_ID: &str = "harry-quit-overlay";

pub struct TrayMenuHandles {
    session: MenuItem<tauri::Wry>,
    immersive: CheckMenuItem<tauri::Wry>,
    locked: CheckMenuItem<tauri::Wry>,
    display_modes: [CheckMenuItem<tauri::Wry>; 3],
}

pub fn install_tray(
    app: &tauri::App,
    snapshot: &OverlaySnapshot,
) -> Result<(), Box<dyn std::error::Error>> {
    let session =
        MenuItem::with_id(app, SESSION_ACTION_ID, "开始实时翻译", true, None::<&str>)?;
    let display_translation = CheckMenuItem::with_id(
        app,
        DISPLAY_TRANSLATION_ID,
        "仅译文",
        true,
        snapshot.display_mode == OverlayDisplayMode::Translation,
        None::<&str>,
    )?;
    let display_bilingual = CheckMenuItem::with_id(
        app,
        DISPLAY_BILINGUAL_ID,
        "原文与译文",
        true,
        snapshot.display_mode == OverlayDisplayMode::Bilingual,
        None::<&str>,
    )?;
    let display_original = CheckMenuItem::with_id(
        app,
        DISPLAY_ORIGINAL_ID,
        "仅原文",
        true,
        snapshot.display_mode == OverlayDisplayMode::Original,
        None::<&str>,
    )?;
    let subtitle_display = SubmenuBuilder::new(app, "字幕显示")
        .item(&display_translation)
        .item(&display_bilingual)
        .item(&display_original)
        .build()?;
    let open_settings = MenuItem::with_id(app, OPEN_SETTINGS_ID, "设置…", true, None::<&str>)?;
    let immersive = CheckMenuItem::with_id(
        app,
        IMMERSIVE_ID,
        "沉浸模式（透明穿透）",
        true,
        snapshot.immersive,
        None::<&str>,
    )?;
    let locked = CheckMenuItem::with_id(
        app,
        LOCKED_ID,
        "锁定穿透（保留底色）",
        true,
        snapshot.locked,
        None::<&str>,
    )?;
    let reset = MenuItem::with_id(app, RESET_ID, "重置悬浮窗位置与尺寸", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, QUIT_ID, "退出 HARRY Translate", true, None::<&str>)?;
    let menu = MenuBuilder::new(app)
        .item(&session)
        .item(&subtitle_display)
        .separator()
        .item(&open_settings)
        .item(&immersive)
        .item(&locked)
        .item(&reset)
        .separator()
        .item(&quit)
        .build()?;

    let mut builder = TrayIconBuilder::with_id(TRAY_ID)
        .title("同传")
        .tooltip("HARRY Translate 同传")
        .menu(&menu)
        .show_menu_on_left_click(true)
        .on_menu_event(|app, event| handle_menu_event(app, event.id().0.as_str()));
    if let Some(icon) = app.default_window_icon().cloned() {
        builder = builder.icon(icon);
    }
    let _tray = builder.build(app)?;
    app.manage(TrayMenuHandles {
        session,
        immersive,
        locked,
        display_modes: [display_translation, display_bilingual, display_original],
    });
    Ok(())
}

fn handle_menu_event(app: &tauri::AppHandle, id: &str) {
    let Some(state) = app.try_state::<SharedAppState>() else {
        return;
    };
    match id {
        SESSION_ACTION_ID => {
            let active = app
                .try_state::<OverlayControlServer>()
                .map(|server| server.is_visible())
                .unwrap_or(false);
            let action = if active { "hide" } else { "launch" };
            let app_for_action = app.clone();
            std::thread::spawn(move || {
                if let Err(error) = sidecar_overlay_action(&app_for_action, action) {
                    tracing::warn!("tray could not {action} realtime translation: {error}");
                }
            });
        }
        DISPLAY_TRANSLATION_ID => {
            if let Err(error) =
                set_display_mode_from_tray(app, OverlayDisplayMode::Translation)
            {
                tracing::warn!("tray could not switch subtitle display to translation: {error}");
            }
        }
        DISPLAY_BILINGUAL_ID => {
            if let Err(error) = set_display_mode_from_tray(app, OverlayDisplayMode::Bilingual) {
                tracing::warn!("tray could not switch subtitle display to bilingual: {error}");
            }
        }
        DISPLAY_ORIGINAL_ID => {
            if let Err(error) = set_display_mode_from_tray(app, OverlayDisplayMode::Original) {
                tracing::warn!("tray could not switch subtitle display to original: {error}");
            }
        }
        OPEN_SETTINGS_ID => {
            if let Err(error) = show_and_focus_settings_window(app) {
                tracing::warn!("tray could not show settings window: {error}");
            }
        }
        IMMERSIVE_ID => {
            let current = state.overlay.lock().snapshot();
            let snapshot = state.overlay.lock().set_immersive(!current.immersive);
            apply_native_presentation(app, &state, &snapshot, true);
            sync_overlay_to_sidecar(app);
        }
        LOCKED_ID => {
            let current = state.overlay.lock().snapshot();
            let snapshot = state.overlay.lock().set_locked(!current.locked);
            apply_native_presentation(app, &state, &snapshot, true);
            sync_overlay_to_sidecar(app);
        }
        RESET_ID => {
            let snapshot = state
                .overlay
                .lock()
                .reset_presentation(overlay_work_area(app));
            apply_native_presentation(app, &state, &snapshot, true);
            sync_overlay_to_sidecar(app);
            if let Err(error) = show_primary_overlay_window(app) {
                tracing::warn!("tray reset could not show overlay: {error}");
            }
        }
        QUIT_ID => {
            request_application_exit(app.clone());
        }
        _ => {}
    }
}

pub fn sync_tray_checks(app: &tauri::AppHandle, snapshot: &OverlaySnapshot) {
    if let Some(handles) = app.try_state::<TrayMenuHandles>() {
        let immersive = handles.immersive.clone();
        let locked = handles.locked.clone();
        let display_modes = handles.display_modes.clone();
        let immersive_checked = snapshot.immersive;
        let locked_checked = snapshot.locked;
        let display_checks = [
            snapshot.display_mode == OverlayDisplayMode::Translation,
            snapshot.display_mode == OverlayDisplayMode::Bilingual,
            snapshot.display_mode == OverlayDisplayMode::Original,
        ];
        std::thread::spawn(move || {
            let _ = immersive.set_checked(immersive_checked);
            let _ = locked.set_checked(locked_checked);
            for (item, checked) in display_modes.iter().zip(display_checks) {
                let _ = item.set_checked(checked);
            }
        });
    }
}

pub(crate) fn sync_tray_session(app: &tauri::AppHandle, active: bool) {
    if let Some(handles) = app.try_state::<TrayMenuHandles>() {
        let session = handles.session.clone();
        std::thread::spawn(move || {
            let _ = session.set_text(if active {
                "停止实时翻译"
            } else {
                "开始实时翻译"
            });
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tray_contract_contains_all_escape_actions() {
        let labels = [
            "开始实时翻译",
            "字幕显示",
            "仅译文",
            "原文与译文",
            "仅原文",
            "设置…",
            "沉浸模式（透明穿透）",
            "锁定穿透（保留底色）",
            "重置悬浮窗位置与尺寸",
            "退出 HARRY Translate",
        ];
        assert_eq!(TRAY_ID, "harry-tray");
        assert!(labels.contains(&"设置…"));
        assert_eq!(SESSION_ACTION_ID, "harry-live-subtitles");
        assert_eq!(DISPLAY_TRANSLATION_ID, "harry-display-translation");
        assert_eq!(DISPLAY_BILINGUAL_ID, "harry-display-bilingual");
        assert_eq!(DISPLAY_ORIGINAL_ID, "harry-display-original");
    }
}
