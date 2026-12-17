//! Tauri v2 Mac single-window thin shell + Python FastAPI Sidecar coordinator.

pub mod sidecar;
pub mod windows;
#[cfg(windows)]
pub mod windows_job;

use parking_lot::Mutex;
use sidecar::PythonSidecarManager;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tauri::menu::{Menu, MenuBuilder, MenuEvent, MenuItem, PredefinedMenuItem, SubmenuBuilder};
use tauri::{AppHandle, Manager, RunEvent, WindowEvent, Wry};
use windows::controls::{
    self, persist_snapshot_best_effort, OverlayControlServer, OverlayProjectionState,
    SharedAppState,
};
use windows::macos_pointer::PointerPassThroughState;
use windows::macos_space::{install_space_observer, SpaceFollowCoordinator};
use windows::native::{configure_macos_overlay_window, NativePanelKind};
use windows::overlay::{OverlayState, PRIMARY_OVERLAY_LABEL};
use windows::settings::show_and_focus_settings_window;
use windows::summary::SummaryWindowState;
use windows::tray::install_tray;

const MENU_OPEN_SETTINGS_ID: &str = "sema-menu-open-settings";
const MENU_QUIT_ID: &str = "sema-menu-quit";
const LEGACY_MIGRATION_MARKER: &str = ".sema-migrated-from-legacy";

fn resolve_project_root() -> PathBuf {
    if let Ok(explicit) = std::env::var("SEMA_PROJECT_ROOT")
        .or_else(|_| std::env::var("HARRY_PROJECT_ROOT"))
    {
        let candidate = PathBuf::from(explicit);
        if candidate.is_dir() {
            return candidate;
        }
    }
    if cfg!(debug_assertions) {
        let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        if let Some(root) = manifest_dir.parent() {
            return root.to_path_buf();
        }
    }
    #[cfg(windows)]
    return windows_project_root();
    #[cfg(not(windows))]
    {
        let home = std::env::var_os("HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("."));
        let support_dir = home.join("Library").join("Application Support");
        let app_data = migrate_legacy_data_dir(
            support_dir.join("Sema"),
            support_dir.join("HARRY Translate"),
        );
        let _ = std::fs::create_dir_all(&app_data);
        app_data
    }
}

/// Migrate the pre-rename application data directory once. A whole-directory
/// rename is preferred; if both directories exist, copy only missing entries
/// into the Sema directory without overwriting newer Sema data.
fn migrate_legacy_data_dir(primary: PathBuf, legacy: PathBuf) -> PathBuf {
    if !legacy.is_dir() {
        return primary;
    }
    if !primary.exists() {
        if let Some(parent) = primary.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        if std::fs::rename(&legacy, &primary).is_ok() {
            return primary;
        }
    }
    if primary.is_dir() {
        let marker = primary.join(LEGACY_MIGRATION_MARKER);
        if !marker.exists() && merge_missing_entries(&legacy, &primary).is_ok() {
            let _ = std::fs::write(&marker, b"migrated-from-harry-v1\n");
        }
        return primary;
    }
    legacy
}

fn merge_missing_entries(source: &Path, target: &Path) -> std::io::Result<()> {
    std::fs::create_dir_all(target)?;
    for entry in std::fs::read_dir(source)? {
        let entry = entry?;
        let file_type = entry.file_type()?;
        let destination = target.join(entry.file_name());
        if file_type.is_dir() {
            if !destination.exists() {
                std::fs::create_dir_all(&destination)?;
            }
            if destination.is_dir() {
                merge_missing_entries(&entry.path(), &destination)?;
            }
        } else if file_type.is_file() && !destination.exists() {
            std::fs::copy(entry.path(), &destination)?;
        }
    }
    Ok(())
}

#[cfg(windows)]
fn windows_project_root() -> PathBuf {
    let local_data = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .or_else(|| {
            std::env::var_os("USERPROFILE")
                .map(PathBuf::from)
                .filter(|path| path.is_absolute())
                .map(|path| path.join("AppData").join("Local"))
        })
        .unwrap_or_else(std::env::temp_dir);
    // Keep the legacy directory name only as a one-time migration source.
    let app_data = migrate_legacy_data_dir(
        local_data.join("Sema Data"),
        local_data.join("HARRY Translate Data"),
    );
    if let Err(error) = std::fs::create_dir_all(&app_data) {
        tracing::error!("could not initialize Windows application data: {error}");
    }
    app_data
}

fn should_open_settings() -> bool {
    if std::env::var("SEMA_NO_OPEN_SETTINGS")
        .or_else(|_| std::env::var("HARRY_NO_OPEN_SETTINGS"))
        .as_deref()
        == Ok("1")
    {
        return false;
    }
    !std::env::args().any(|arg| arg == "--no-open-settings")
}

fn build_app_menu(app: &AppHandle<Wry>) -> tauri::Result<Menu<Wry>> {
    let open_settings = MenuItem::with_id(
        app,
        MENU_OPEN_SETTINGS_ID,
        "打开设置窗口",
        true,
        Some("CmdOrCtrl+,"),
    )?;
    let quit = MenuItem::with_id(
        app,
        MENU_QUIT_ID,
        "退出 Sema",
        true,
        Some("CmdOrCtrl+Q"),
    )?;
    let about = PredefinedMenuItem::about(app, None, None)?;

    let app_menu = SubmenuBuilder::new(app, app.package_info().name.clone())
        .item(&about)
        .separator()
        .item(&open_settings)
        .separator()
        .services()
        .separator()
        .hide()
        .hide_others()
        .show_all()
        .separator()
        .item(&quit)
        .build()?;
    let edit_menu = SubmenuBuilder::new(app, "编辑")
        .undo()
        .redo()
        .separator()
        .cut()
        .copy()
        .paste()
        .select_all()
        .build()?;
    let window_menu = SubmenuBuilder::new(app, "窗口")
        .minimize()
        .maximize()
        .separator()
        .close_window()
        .build()?;
    MenuBuilder::new(app)
        .items(&[&app_menu, &edit_menu, &window_menu])
        .build()
}

fn handle_app_menu_event(app: &AppHandle<Wry>, event: MenuEvent) {
    match event.id().0.as_str() {
        MENU_OPEN_SETTINGS_ID => {
            if let Err(error) = show_and_focus_settings_window(app) {
                tracing::warn!("app menu could not show settings window: {error}");
            }
        }
        MENU_QUIT_ID => controls::request_application_exit(app.clone()),
        _ => {}
    }
}

pub fn run() {
    let project_root = resolve_project_root();
    let sidecar = Arc::new(PythonSidecarManager::new(project_root.clone(), None));
    let overlay = Arc::new(Mutex::new(OverlayState::default()));
    let pointer = Arc::new(Mutex::new(PointerPassThroughState::default()));
    let summary = Arc::new(Mutex::new(SummaryWindowState::default()));
    let projection = Arc::new(Mutex::new(OverlayProjectionState::default()));
    let space_coordinator = Arc::new(SpaceFollowCoordinator::new());
    let space_coordinator_for_events = Arc::clone(&space_coordinator);
    let geometry_revision = Arc::new(AtomicU64::new(0));
    let geometry_move_guard_until: Arc<Mutex<Option<Instant>>> = Arc::new(Mutex::new(None));

    let shared_state = SharedAppState {
        project_root: project_root.clone(),
        sidecar: Arc::clone(&sidecar),
        overlay: Arc::clone(&overlay),
        pointer: Arc::clone(&pointer),
        summary: Arc::clone(&summary),
        projection: Arc::clone(&projection),
        geometry_revision: Arc::clone(&geometry_revision),
        geometry_move_guard_until: Arc::clone(&geometry_move_guard_until),
        quitting: Arc::new(std::sync::atomic::AtomicBool::new(false)),
    };

    let sidecar_for_setup = Arc::clone(&sidecar);
    let sidecar_for_events = Arc::clone(&sidecar);

    let builder =
        tauri::Builder::default().plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if should_open_settings() {
                if let Err(error) = show_and_focus_settings_window(app) {
                    tracing::warn!("secondary launch could not show settings window: {error}");
                }
            }
        }));
    #[cfg(target_os = "macos")]
    let builder = builder.plugin(tauri_nspanel::init());
    let app = builder
        .plugin(tauri_plugin_opener::init())
        .menu(build_app_menu)
        .on_menu_event(handle_app_menu_event)
        .manage(shared_state)
        .invoke_handler(tauri::generate_handler![
            windows::controls::app_quit,
            windows::tray::set_brand_appearance,
            windows::settings::settings_window_minimize,
            windows::settings::settings_window_toggle_maximize,
            windows::settings::settings_window_close,
            windows::settings::settings_window_start_dragging,
            windows::controls::get_backend_endpoint,
            windows::controls::open_auxiliary_monitor_in_browser,
            windows::controls::overlay_get_state,
            windows::controls::overlay_get_visibility,
            windows::controls::overlay_native_diagnostics,
            windows::controls::overlay_set_mode,
            windows::controls::overlay_set_locked,
            windows::controls::overlay_sync_presentation,
            windows::controls::overlay_start_drag,
            windows::controls::overlay_resize,
            windows::controls::overlay_commit_geometry,
            windows::controls::overlay_set_geometry,
            windows::controls::overlay_open_settings_in_browser,
            windows::controls::overlay_list_system_fonts,
            windows::controls::overlay_list_projection_monitors,
            windows::controls::overlay_get_projection_state,
            windows::controls::overlay_set_projection_font_scale,
            windows::controls::overlay_enter_projection,
            windows::controls::overlay_exit_projection,
            windows::summary::summary_set_enabled,
            windows::summary::summary_set_expanded,
            windows::summary::summary_close,
            windows::summary::summary_forward_update,
        ])
        .setup(move |app| {
            let initial_snapshot = app.state::<SharedAppState>().overlay.lock().snapshot();
            if let Err(error) = install_tray(app, &initial_snapshot) {
                tracing::error!("failed to install tray escape hatch: {error}");
            }

            let control_url = match OverlayControlServer::start(app.handle().clone()) {
                Ok(server) => {
                    let url = server.control_url();
                    app.manage(server);
                    Some(url)
                }
                Err(error) => {
                    tracing::error!("failed to start overlay control service: {error}");
                    None
                }
            };

            if let Some(overlay_window) = app.get_webview_window(PRIMARY_OVERLAY_LABEL) {
                let state = app.state::<SharedAppState>();
                let work_area = windows::work_area::work_area_for_window(&overlay_window);
                let settings_path = state.project_root.join("config").join("user_settings.json");
                let loaded = OverlayState::from_settings_file(&settings_path, work_area);
                let snapshot = {
                    let mut guard = state.overlay.lock();
                    *guard = loaded;
                    guard.snapshot()
                };

                configure_macos_overlay_window(&overlay_window, NativePanelKind::Overlay)
                    .map_err(|error| std::io::Error::other(error))?;
                let _ = install_space_observer(
                    app.handle().clone(),
                    overlay_window.clone(),
                    Arc::clone(&space_coordinator),
                );
                windows::controls::apply_presentation_frame(app.handle(), &snapshot);
                controls::apply_native_presentation(app.handle(), &state, &snapshot, false);
                controls::spawn_overlay_pointer_unlock_monitor(app.handle().clone());

                let overlay_for_events = Arc::clone(&state.overlay);
                let move_guard_for_events = Arc::clone(&state.geometry_move_guard_until);
                let projection_for_events = Arc::clone(&state.projection);
                let project_root_for_events = state.project_root.clone();
                let revision_for_events = Arc::clone(&state.geometry_revision);
                let scale_factor = overlay_window.scale_factor().unwrap_or(1.0);
                let overlay_window_for_events = overlay_window.clone();
                overlay_window.on_window_event(move |event| {
                    let WindowEvent::Moved(position) = event else {
                        return;
                    };
                    let programmatic_resize_move = move_guard_for_events
                        .lock()
                        .as_ref()
                        .is_some_and(|until| Instant::now() < *until);
                    if programmatic_resize_move {
                        return;
                    }
                    let projection_state = projection_for_events.lock();
                    let suppress_move = projection_state.active
                        || projection_state
                            .suppress_geometry_until
                            .is_some_and(|until| std::time::Instant::now() < until);
                    drop(projection_state);
                    if suppress_move {
                        return;
                    }
                    let current_scale_factor =
                        overlay_window_for_events.scale_factor().unwrap_or(scale_factor);
                    let logical = position.to_logical::<f64>(current_scale_factor);
                    overlay_for_events
                        .lock()
                        .set_user_position(logical.x, logical.y);
                    let revision = revision_for_events.fetch_add(1, Ordering::SeqCst) + 1;
                    let overlay_for_timer = Arc::clone(&overlay_for_events);
                    let revision_for_timer = Arc::clone(&revision_for_events);
                    let project_root_for_timer = project_root_for_events.clone();
                    std::thread::spawn(move || {
                        std::thread::sleep(Duration::from_millis(350));
                        if revision_for_timer.load(Ordering::SeqCst) != revision {
                            return;
                        }
                        let snapshot = overlay_for_timer.lock().snapshot();
                        persist_snapshot_best_effort(&project_root_for_timer, &snapshot);
                    });
                });
            }

            let skip_sidecar = std::env::var("SEMA_SKIP_SIDECAR")
                .or_else(|_| std::env::var("HARRY_SKIP_SIDECAR"))
                .as_deref()
                == Ok("1");
            let endpoint = if skip_sidecar {
                None
            } else {
                match sidecar_for_setup.start(Some(app.handle().clone())) {
                    Ok(endpoint) => Some(endpoint),
                    Err(error) => {
                        tracing::error!("failed to start Python FastAPI sidecar: {error}");
                        None
                    }
                }
            };

            if let (Some(endpoint), Some(control_url)) = (endpoint.as_ref(), control_url.as_ref()) {
                let visible = app.state::<OverlayControlServer>().is_visible();
                if let Err(error) = controls::register_overlay_control_blocking(
                    endpoint,
                    control_url.clone(),
                    visible,
                ) {
                    tracing::warn!(
                        "initial overlay control registration failed; retrying in background: {error}"
                    );
                    controls::register_overlay_control(
                        endpoint,
                        control_url.clone(),
                        visible,
                    );
                }
            }

            if endpoint.is_some() && should_open_settings() {
                if let Err(error) = show_and_focus_settings_window(app.handle()) {
                    tracing::warn!("could not open native settings window: {error}");
                }
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Sema Tauri application");

    app.run(move |app_handle, event| match event {
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { .. } => {
            if let Err(error) = show_and_focus_settings_window(app_handle) {
                tracing::warn!("Dock reopen could not show settings window: {error}");
            }
        }
        RunEvent::ExitRequested {
            code: None, api, ..
        } => {
            api.prevent_exit();
            controls::request_application_exit(app_handle.clone());
        }
        RunEvent::ExitRequested { .. } | RunEvent::Exit => {
            space_coordinator_for_events.cancel();
            sidecar_for_events.shutdown();
        }
        _ => {}
    });
}

#[cfg(test)]
mod tests {
    use super::migrate_legacy_data_dir;
    use std::path::PathBuf;

    #[test]
    fn default_build_enables_custom_protocol_for_embedded_frontend() {
        assert!(cfg!(feature = "custom-protocol"));
        assert!(!tauri::is_dev());
    }

    fn migration_test_root(name: &str) -> PathBuf {
        std::env::temp_dir().join(format!(
            "sema-migration-test-{}-{name}",
            std::process::id()
        ))
    }

    #[test]
    fn migrates_legacy_directory_when_primary_is_absent() {
        let root = migration_test_root("rename");
        let legacy = root.join("HARRY Translate Data");
        let primary = root.join("Sema Data");
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&legacy).unwrap();
        std::fs::write(legacy.join("user_settings.json"), b"legacy").unwrap();

        let resolved = migrate_legacy_data_dir(primary.clone(), legacy.clone());

        assert_eq!(resolved, primary);
        assert!(!legacy.exists());
        assert_eq!(
            std::fs::read(primary.join("user_settings.json")).unwrap(),
            b"legacy"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn merges_missing_legacy_files_without_overwriting_primary_data() {
        let root = migration_test_root("merge");
        let legacy = root.join("HARRY Translate Data");
        let primary = root.join("Sema Data");
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&legacy).unwrap();
        std::fs::create_dir_all(&primary).unwrap();
        std::fs::write(primary.join("user_settings.json"), b"new").unwrap();
        std::fs::write(legacy.join("user_settings.json"), b"old").unwrap();
        std::fs::write(legacy.join("glossary.json"), b"legacy-glossary").unwrap();

        let resolved = migrate_legacy_data_dir(primary.clone(), legacy);

        assert_eq!(resolved, primary);
        assert_eq!(
            std::fs::read(primary.join("user_settings.json")).unwrap(),
            b"new"
        );
        assert_eq!(
            std::fs::read(primary.join("glossary.json")).unwrap(),
            b"legacy-glossary"
        );
        assert!(primary.join(super::LEGACY_MIGRATION_MARKER).is_file());
        let _ = std::fs::remove_dir_all(&root);
    }
}
