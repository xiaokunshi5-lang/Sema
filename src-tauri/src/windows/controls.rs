//! Tauri IPC command handlers for Sidecar discovery and single-window overlay controls.
//! Adapted from MIT `yuxino/Mimi` (commit `bce7164`, v1.7.6).

use crate::sidecar::{PythonSidecarManager, SidecarEndpoint};
use crate::windows::macos_drag::start_native_drag;
use crate::windows::macos_pointer::{apply_ignore_cursor_events, PointerPassThroughState};
use crate::windows::native::{
    configure_macos_overlay_window, hide_macos_panel, native_panel_diagnostics, show_macos_panel,
    NativePanelDiagnostics, NativePanelKind,
};
use crate::windows::overlay::{
    persist_hud_geometry, OverlayDisplayMode, OverlayMode, OverlaySnapshot, OverlayState,
    PRIMARY_OVERLAY_LABEL,
};
use crate::windows::pointer_interaction::interaction_modifier_pressed;
use crate::windows::resize::ResizeEdge;
use crate::windows::summary::SummaryWindowState;
use crate::windows::work_area::{primary_work_area, work_area_for_window, ScreenRect};
use parking_lot::Mutex;
use serde::Serialize;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};
use tauri::{Emitter, LogicalPosition, LogicalSize, Manager, Position, Size, State};
use tauri_plugin_opener::OpenerExt;

const POINTER_UNLOCK_POLL_MS: u64 = 16;
const RESIZE_MOVE_GUARD_MS: u64 = 250;
const RESIZE_COMMIT_MOVE_GUARD_MS: u64 = 80;

pub struct SharedAppState {
    pub project_root: PathBuf,
    pub sidecar: Arc<PythonSidecarManager>,
    pub overlay: Arc<Mutex<OverlayState>>,
    pub pointer: Arc<Mutex<PointerPassThroughState>>,
    pub summary: Arc<Mutex<SummaryWindowState>>,
    pub projection: Arc<Mutex<OverlayProjectionState>>,
    pub geometry_revision: Arc<AtomicU64>,
    pub geometry_move_guard_until: Arc<Mutex<Option<Instant>>>,
    pub quitting: Arc<AtomicBool>,
}

pub struct OverlayControlServer {
    address: SocketAddr,
    visible: Arc<AtomicBool>,
    stop: Arc<AtomicBool>,
    thread: Option<JoinHandle<()>>,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OverlayNativeDiagnostics {
    overlay: NativePanelDiagnostics,
    summary: Option<NativePanelDiagnostics>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectionMonitor {
    pub id: String,
    pub name: String,
    pub width: u32,
    pub height: u32,
    pub scale_factor: f64,
    pub primary: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectionStatus {
    pub active: bool,
    pub monitor_id: Option<String>,
    pub font_scale: f64,
}

pub struct OverlayProjectionState {
    pub(crate) active: bool,
    monitor_id: Option<String>,
    font_scale: f64,
    pub(crate) suppress_geometry_until: Option<Instant>,
}

impl Default for OverlayProjectionState {
    fn default() -> Self {
        Self {
            active: false,
            monitor_id: None,
            font_scale: 1.0,
            suppress_geometry_until: None,
        }
    }
}

impl OverlayControlServer {
    pub fn start(app: tauri::AppHandle) -> std::io::Result<Self> {
        let listener = TcpListener::bind("127.0.0.1:0")?;
        let address = listener.local_addr()?;
        listener.set_nonblocking(true)?;
        let stop = Arc::new(AtomicBool::new(false));
        let visible = Arc::new(AtomicBool::new(false));
        let stop_for_thread = Arc::clone(&stop);
        let visible_for_thread = Arc::clone(&visible);
        let thread = thread::spawn(move || {
            while !stop_for_thread.load(Ordering::SeqCst) {
                match listener.accept() {
                    Ok((stream, _)) => {
                        handle_control_connection(stream, &app, Arc::clone(&visible_for_thread));
                    }
                    Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {
                        thread::sleep(Duration::from_millis(20));
                    }
                    Err(error) => {
                        tracing::warn!("overlay control accept failed: {error}");
                        thread::sleep(Duration::from_millis(50));
                    }
                }
            }
        });
        Ok(Self {
            address,
            visible,
            stop,
            thread: Some(thread),
        })
    }

    pub fn control_url(&self) -> String {
        format!("http://127.0.0.1:{}", self.address.port())
    }

    pub fn is_visible(&self) -> bool {
        self.visible.load(Ordering::SeqCst)
    }

    pub fn set_visible(&self, visible: bool) {
        self.visible.store(visible, Ordering::SeqCst);
    }
}

impl Drop for OverlayControlServer {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

fn write_control_response(stream: &mut TcpStream, status: &str, body: &str) {
    let response = format!(
        "HTTP/1.1 {status}\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    let _ = stream.write_all(response.as_bytes());
}

fn handle_control_connection(
    mut stream: TcpStream,
    app: &tauri::AppHandle,
    visible: Arc<AtomicBool>,
) {
    let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));
    let mut buffer = [0_u8; 4096];
    let Ok(read) = stream.read(&mut buffer) else {
        return;
    };
    if read == 0 {
        return;
    }
    let request = String::from_utf8_lossy(&buffer[..read]);
    let Some(request_line) = request.lines().next() else {
        return;
    };
    let mut parts = request_line.split_whitespace();
    let method = parts.next().unwrap_or("");
    let path = parts.next().unwrap_or("");
    match (method, path) {
        ("GET", "/health") => {
            let body = serde_json::json!({
                "ok": true,
                "visible": visible.load(Ordering::SeqCst),
            })
            .to_string();
            write_control_response(&mut stream, "200 OK", &body);
        }
        ("GET", "/diagnostics") => match collect_native_diagnostics(app) {
            Ok(diagnostics) => {
                let body = serde_json::to_string(&diagnostics).unwrap_or_else(|_| {
                    r#"{"ok":false,"error":"diagnostics_serialization_failed"}"#.to_string()
                });
                write_control_response(&mut stream, "200 OK", &body);
            }
            Err(error) => {
                let body = serde_json::json!({
                    "ok": false,
                    "error": error,
                })
                .to_string();
                write_control_response(&mut stream, "503 Service Unavailable", &body);
            }
        },
        ("POST", "/show") | ("POST", "/hide") => {
            let show = method == "POST" && path == "/show";
            let result = if show {
                show_primary_overlay_window(app)
            } else {
                hide_primary_overlay(app)
            };
            if let Err(error) = result {
                let body = serde_json::json!({
                    "ok": false,
                    "error": error,
                })
                .to_string();
                write_control_response(&mut stream, "503 Service Unavailable", &body);
                return;
            }
            visible.store(show, Ordering::SeqCst);
            let _ = app.emit_to(
                PRIMARY_OVERLAY_LABEL,
                "overlay-visibility-changed",
                serde_json::json!({ "visible": show }),
            );
            let body = serde_json::json!({
                "ok": true,
                "visible": show,
            })
            .to_string();
            write_control_response(&mut stream, "200 OK", &body);
        }
        ("POST", "/shutdown") => {
            write_control_response(
                &mut stream,
                "202 Accepted",
                r#"{"ok":true,"action":"shutdown"}"#,
            );
            let app_for_exit = app.clone();
            thread::spawn(move || {
                thread::sleep(Duration::from_millis(25));
                app_for_exit.exit(0);
            });
        }
        _ => {
            write_control_response(
                &mut stream,
                "404 Not Found",
                r#"{"ok":false,"error":"not_found"}"#,
            );
        }
    }
}

pub(crate) fn show_primary_overlay_window(app: &tauri::AppHandle) -> Result<(), String> {
    let window = app
        .get_webview_window(PRIMARY_OVERLAY_LABEL)
        .ok_or_else(|| "overlay_window_missing".to_string())?;
    configure_macos_overlay_window(&window, NativePanelKind::Overlay)?;
    show_macos_panel(app, PRIMARY_OVERLAY_LABEL)?;
    if let Some(server) = app.try_state::<OverlayControlServer>() {
        server.set_visible(true);
    }
    crate::windows::tray::sync_tray_session(app, true);
    Ok(())
}

pub(crate) fn hide_primary_overlay(app: &tauri::AppHandle) -> Result<(), String> {
    if let Some(state) = app.try_state::<SharedAppState>() {
        exit_overlay_projection(app, &state)?;
    }
    hide_macos_panel(app, PRIMARY_OVERLAY_LABEL)?;
    if let Some(server) = app.try_state::<OverlayControlServer>() {
        server.set_visible(false);
    }
    crate::windows::tray::sync_tray_session(app, false);
    Ok(())
}

fn collect_native_diagnostics(app: &tauri::AppHandle) -> Result<OverlayNativeDiagnostics, String> {
    let overlay = native_panel_diagnostics(app, PRIMARY_OVERLAY_LABEL)?;
    let summary = app
        .get_webview_window(crate::windows::summary::SUMMARY_WINDOW_LABEL)
        .and_then(|_| {
            native_panel_diagnostics(app, crate::windows::summary::SUMMARY_WINDOW_LABEL).ok()
        });
    Ok(OverlayNativeDiagnostics { overlay, summary })
}

fn register_with_sidecar(
    endpoint: &SidecarEndpoint,
    control_url: &str,
    visible: bool,
    timeout: Duration,
) -> Result<(), String> {
    let deadline = Instant::now() + timeout;
    let body = serde_json::json!({
        "control_url": control_url,
        "visible": visible,
    })
    .to_string();
    let request = format!(
        "POST /api/overlay/register HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
        endpoint.port,
        body.len(),
        body
    );
    let address: SocketAddr = ([127, 0, 0, 1], endpoint.port).into();
    let mut stream = TcpStream::connect_timeout(&address, remaining_timeout(deadline)?)
        .map_err(|e| e.to_string())?;
    stream
        .set_write_timeout(Some(remaining_timeout(deadline)?))
        .map_err(|e| e.to_string())?;
    stream
        .set_read_timeout(Some(remaining_timeout(deadline)?))
        .map_err(|e| e.to_string())?;
    stream
        .write_all(request.as_bytes())
        .map_err(|e| e.to_string())?;
    let mut response = [0_u8; 128];
    stream
        .set_read_timeout(Some(remaining_timeout(deadline)?))
        .map_err(|e| e.to_string())?;
    let read = stream.read(&mut response).map_err(|e| e.to_string())?;
    let head = String::from_utf8_lossy(&response[..read]);
    if head.starts_with("HTTP/1.1 2") || head.starts_with("HTTP/1.0 2") {
        Ok(())
    } else {
        Err(format!("sidecar rejected control registration: {head}"))
    }
}

fn remaining_timeout(deadline: Instant) -> Result<Duration, String> {
    let remaining = deadline.saturating_duration_since(Instant::now());
    if remaining.is_zero() {
        Err("overlay_control_registration_timeout".to_string())
    } else {
        Ok(remaining)
    }
}

fn request_overlay_hide(endpoint: &SidecarEndpoint) -> Result<(), String> {
    let address: SocketAddr = ([127, 0, 0, 1], endpoint.port).into();
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_millis(600))
        .map_err(|error| error.to_string())?;
    stream
        .set_write_timeout(Some(Duration::from_millis(600)))
        .map_err(|error| error.to_string())?;
    stream
        .set_read_timeout(Some(Duration::from_millis(1_500)))
        .map_err(|error| error.to_string())?;
    let request = format!(
        "POST /api/overlay/hide HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        endpoint.port
    );
    stream
        .write_all(request.as_bytes())
        .map_err(|error| error.to_string())?;
    let mut response = [0_u8; 128];
    let read = stream
        .read(&mut response)
        .map_err(|error| error.to_string())?;
    let head = String::from_utf8_lossy(&response[..read]);
    if head.starts_with("HTTP/1.1 2") || head.starts_with("HTTP/1.0 2") {
        Ok(())
    } else {
        Err(format!("overlay_hide_rejected: {head}"))
    }
}

pub(crate) fn request_application_exit(app: tauri::AppHandle) {
    let Some(state) = app.try_state::<SharedAppState>() else {
        app.exit(0);
        return;
    };
    let sidecar = Arc::clone(&state.sidecar);
    let quitting = Arc::clone(&state.quitting);
    if quitting
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return;
    }

    thread::spawn(move || {
        if let Some(endpoint) = sidecar.current_endpoint() {
            if let Err(error) = request_overlay_hide(&endpoint) {
                tracing::warn!("application exit could not hide overlay cleanly: {error}");
            }
        }
        sidecar.shutdown_for_application_exit();
        app.exit(0);
    });
}

pub(crate) fn register_overlay_control_blocking(
    endpoint: &SidecarEndpoint,
    control_url: String,
    visible: bool,
) -> Result<(), String> {
    let deadline = Instant::now() + Duration::from_millis(225);
    let mut last_error = "overlay_control_registration_timeout".to_string();
    for _attempt in 0..3 {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            break;
        }
        let timeout = remaining.min(Duration::from_millis(75));
        match register_with_sidecar(endpoint, &control_url, visible, timeout) {
            Ok(()) => return Ok(()),
            Err(error) => last_error = error,
        }
    }
    Err(last_error)
}

pub(crate) fn register_overlay_control(
    endpoint: &SidecarEndpoint,
    control_url: String,
    visible: bool,
) {
    let endpoint = endpoint.clone();
    thread::spawn(move || {
        for attempt in 0..3 {
            match register_with_sidecar(
                &endpoint,
                &control_url,
                visible,
                Duration::from_millis(750),
            ) {
                Ok(()) => return,
                Err(error) if attempt < 2 => {
                    tracing::debug!(
                        "overlay control registration attempt {} failed: {error}",
                        attempt + 1
                    );
                    thread::sleep(Duration::from_millis(75));
                }
                Err(error) => {
                    tracing::warn!("overlay control registration failed: {error}");
                }
            }
        }
    });
}

pub(crate) fn apply_presentation_frame(app: &tauri::AppHandle, snapshot: &OverlaySnapshot) {
    if let Some(window) = app.get_webview_window(PRIMARY_OVERLAY_LABEL) {
        let projection_active = app
            .try_state::<SharedAppState>()
            .is_some_and(|state| state.projection.lock().active);
        if projection_active || window.is_fullscreen().unwrap_or(false) {
            return;
        }
        let frame = snapshot.presentation_frame;
        let _ = window.set_size(Size::Logical(LogicalSize::new(frame.width, frame.height)));
        let _ = window.set_position(Position::Logical(LogicalPosition::new(frame.x, frame.y)));
    }
}

pub(crate) fn overlay_work_area(app: &tauri::AppHandle) -> ScreenRect {
    app.get_webview_window(PRIMARY_OVERLAY_LABEL)
        .map(|window| work_area_for_window(&window))
        .unwrap_or_else(primary_work_area)
}

fn guard_programmatic_resize_move(state: &SharedAppState, duration: Duration) {
    *state.geometry_move_guard_until.lock() = Some(Instant::now() + duration);
}

fn clear_programmatic_resize_move_guard(state: &SharedAppState) {
    *state.geometry_move_guard_until.lock() = None;
}

fn projection_status(state: &SharedAppState) -> ProjectionStatus {
    let projection = state.projection.lock();
    ProjectionStatus {
        active: projection.active,
        monitor_id: projection.monitor_id.clone(),
        font_scale: projection.font_scale,
    }
}

fn emit_projection_status(app: &tauri::AppHandle, state: &SharedAppState) {
    let _ = app.emit("overlay-projection-changed", projection_status(state));
}

fn projection_monitor_id(monitor: &tauri::Monitor) -> String {
    let position = monitor.position();
    let size = monitor.size();
    format!(
        "{}:{}:{}:{}",
        position.x, position.y, size.width, size.height
    )
}

#[tauri::command]
pub fn overlay_list_projection_monitors(
    app: tauri::AppHandle,
) -> Result<Vec<ProjectionMonitor>, String> {
    let window = app
        .get_webview_window(PRIMARY_OVERLAY_LABEL)
        .ok_or_else(|| "overlay_window_missing".to_string())?;
    let monitors = window
        .available_monitors()
        .map_err(|error| format!("projection_monitor_list_failed: {error}"))?;
    let primary_id = window
        .primary_monitor()
        .ok()
        .flatten()
        .as_ref()
        .map(projection_monitor_id);
    let mut options: Vec<_> = monitors
        .iter()
        .enumerate()
        .map(|(index, monitor)| {
            let id = projection_monitor_id(monitor);
            ProjectionMonitor {
                primary: primary_id.as_deref() == Some(id.as_str()),
                id,
                name: monitor
                    .name()
                    .cloned()
                    .unwrap_or_else(|| format!("显示器 {}", index + 1)),
                width: monitor.size().width,
                height: monitor.size().height,
                scale_factor: monitor.scale_factor(),
            }
        })
        .collect();
    options.sort_by_key(|monitor| !monitor.primary);
    Ok(options)
}

#[tauri::command]
pub fn overlay_get_projection_state(state: State<'_, SharedAppState>) -> ProjectionStatus {
    projection_status(&state)
}

fn validate_projection_font_scale(scale: f64) -> Result<f64, String> {
    const ALLOWED_SCALES: [f64; 5] = [1.0, 1.25, 1.5, 2.0, 2.5];
    ALLOWED_SCALES
        .into_iter()
        .find(|allowed| (scale - allowed).abs() < 0.001)
        .ok_or_else(|| "projection_font_scale_out_of_range".to_string())
}

#[tauri::command]
pub fn overlay_set_projection_font_scale(
    app: tauri::AppHandle,
    state: State<'_, SharedAppState>,
    scale: f64,
) -> Result<ProjectionStatus, String> {
    let scale = validate_projection_font_scale(scale)?;
    state.projection.lock().font_scale = scale;
    emit_projection_status(&app, &state);
    Ok(projection_status(&state))
}

#[tauri::command]
pub fn overlay_enter_projection(
    app: tauri::AppHandle,
    state: State<'_, SharedAppState>,
    monitor_id: String,
    font_scale: f64,
) -> Result<ProjectionStatus, String> {
    let font_scale = validate_projection_font_scale(font_scale)?;
    let window = app
        .get_webview_window(PRIMARY_OVERLAY_LABEL)
        .ok_or_else(|| "overlay_window_missing".to_string())?;
    let monitor = window
        .available_monitors()
        .map_err(|error| format!("projection_monitor_list_failed: {error}"))?
        .into_iter()
        .find(|monitor| projection_monitor_id(monitor) == monitor_id)
        .ok_or_else(|| "projection_monitor_unavailable".to_string())?;

    let was_visible = window.is_visible().unwrap_or(false);
    {
        let mut projection = state.projection.lock();
        projection.active = true;
        projection.monitor_id = Some(monitor_id.clone());
        projection.font_scale = font_scale;
    }
    let snapshot = state.overlay.lock().snapshot();
    apply_native_presentation(&app, &state, &snapshot, false);
    emit_projection_status(&app, &state);
    if let Err(error) = show_primary_overlay_window(&app) {
        {
            let mut projection = state.projection.lock();
            projection.active = false;
            projection.monitor_id = None;
        }
        apply_native_presentation(&app, &state, &snapshot, false);
        emit_projection_status(&app, &state);
        return Err(error);
    }
    let native_result = (|| {
        window
            .set_fullscreen(false)
            .map_err(|error| format!("projection_prepare_failed: {error}"))?;
        wait_for_fullscreen_state(&window, false)?;
        window
            .set_position(Position::Physical(monitor.position().to_owned()))
            .map_err(|error| format!("projection_monitor_select_failed: {error}"))?;
        window
            .set_fullscreen(true)
            .map_err(|error| format!("projection_enter_failed: {error}"))?;
        wait_for_fullscreen_state(&window, true)?;
        window
            .set_focus()
            .map_err(|error| format!("projection_focus_failed: {error}"))?;
        Ok::<(), String>(())
    })();
    if let Err(error) = native_result {
        if let Err(recovery_error) = exit_overlay_projection(&app, &state) {
            return Err(format!(
                "{error} (projection recovery failed: {recovery_error})"
            ));
        }
        if !was_visible {
            if let Err(recovery_error) = hide_primary_overlay(&app) {
                return Err(format!(
                    "{error} (overlay hide recovery failed: {recovery_error})"
                ));
            }
        }
        return Err(error);
    }

    emit_projection_status(&app, &state);
    Ok(projection_status(&state))
}

fn wait_for_fullscreen_state(
    window: &tauri::WebviewWindow,
    expected: bool,
) -> Result<(), String> {
    let deadline = Instant::now() + Duration::from_secs(2);
    loop {
        if window
            .is_fullscreen()
            .map_err(|error| format!("projection_state_query_failed: {error}"))?
            == expected
        {
            return Ok(());
        }
        if Instant::now() >= deadline {
            return Err("projection_fullscreen_transition_timeout".to_string());
        }
        thread::sleep(Duration::from_millis(20));
    }
}

fn exit_overlay_projection(
    app: &tauri::AppHandle,
    state: &SharedAppState,
) -> Result<ProjectionStatus, String> {
    if !state.projection.lock().active {
        return Ok(projection_status(state));
    }
    let window = app
        .get_webview_window(PRIMARY_OVERLAY_LABEL)
        .ok_or_else(|| "overlay_window_missing".to_string())?;
    window
        .set_fullscreen(false)
        .map_err(|error| format!("projection_exit_failed: {error}"))?;
    wait_for_fullscreen_state(&window, false)?;
    {
        let mut projection = state.projection.lock();
        projection.active = false;
        projection.monitor_id = None;
        projection.suppress_geometry_until =
            Some(Instant::now() + Duration::from_millis(500));
    }
    let snapshot = state.overlay.lock().snapshot();
    apply_native_presentation(app, state, &snapshot, false);
    emit_projection_status(app, state);
    Ok(projection_status(state))
}

#[tauri::command]
pub fn overlay_exit_projection(
    app: tauri::AppHandle,
    state: State<'_, SharedAppState>,
) -> Result<ProjectionStatus, String> {
    exit_overlay_projection(&app, &state)
}

pub(crate) fn persist_snapshot_best_effort(project_root: &PathBuf, snapshot: &OverlaySnapshot) {
    let settings_path = project_root.join("config").join("user_settings.json");
    let _ = persist_hud_geometry(&settings_path, snapshot);
}

pub(crate) fn apply_native_presentation(
    app: &tauri::AppHandle,
    state: &SharedAppState,
    snapshot: &OverlaySnapshot,
    persist: bool,
) {
    apply_presentation_frame(app, snapshot);
    let projection_active = state.projection.lock().active;
    let ignore_cursor_events = should_ignore_cursor_events(snapshot, projection_active);
    let should_apply = state.pointer.lock().apply_if_changed(ignore_cursor_events);
    if should_apply {
        if let Some(window) = app.get_webview_window(PRIMARY_OVERLAY_LABEL) {
            let _ = apply_ignore_cursor_events(&window, ignore_cursor_events);
        }
    }
    if persist {
        persist_snapshot_best_effort(&state.project_root, snapshot);
    }
    crate::windows::tray::sync_tray_checks(app, snapshot);
    let _ = app.emit_to(
        PRIMARY_OVERLAY_LABEL,
        "overlay-presentation-changed",
        snapshot.clone(),
    );
}

fn should_ignore_cursor_events(snapshot: &OverlaySnapshot, projection_active: bool) -> bool {
    projection_active || (snapshot.effective_click_through() && !snapshot.hover_unlocked)
}

fn should_temporarily_unlock(
    snapshot: &OverlaySnapshot,
    projection_active: bool,
    visible: bool,
    modifier_pressed: bool,
    cursor_inside: bool,
) -> bool {
    visible
        && modifier_pressed
        && !projection_active
        && snapshot.effective_click_through()
        && (cursor_inside || snapshot.hover_unlocked)
}

fn point_in_rect(
    cursor_x: f64,
    cursor_y: f64,
    left: f64,
    top: f64,
    width: f64,
    height: f64,
) -> bool {
    cursor_x >= left && cursor_y >= top && cursor_x < left + width && cursor_y < top + height
}

#[cfg(not(target_os = "macos"))]
fn cursor_inside_overlay(window: &tauri::WebviewWindow) -> bool {
    let Ok(cursor) = window.cursor_position() else {
        return false;
    };
    let Ok(position) = window.outer_position() else {
        return false;
    };
    let Ok(size) = window.outer_size() else {
        return false;
    };
    point_in_rect(
        cursor.x,
        cursor.y,
        f64::from(position.x),
        f64::from(position.y),
        f64::from(size.width),
        f64::from(size.height),
    )
}

#[derive(Clone, Copy, Default)]
struct PointerInteractionSample {
    visible: bool,
    modifier_pressed: bool,
    cursor_inside: bool,
}

#[cfg(target_os = "macos")]
fn sample_pointer_interaction(
    app: &tauri::AppHandle,
    window: &tauri::WebviewWindow,
) -> PointerInteractionSample {
    let (sender, receiver) = std::sync::mpsc::sync_channel(1);
    let window = window.clone();
    if app
        .run_on_main_thread(move || {
            let visible = window.is_visible().unwrap_or(false);
            let modifier_pressed = interaction_modifier_pressed();
            let cursor_inside = visible
                && modifier_pressed
                && crate::windows::pointer_interaction::cursor_inside_overlay_window(&window);
            let _ = sender.send(PointerInteractionSample {
                visible,
                modifier_pressed,
                cursor_inside,
            });
        })
        .is_err()
    {
        return PointerInteractionSample::default();
    }
    receiver
        .recv_timeout(Duration::from_millis(100))
        .unwrap_or_default()
}

#[cfg(not(target_os = "macos"))]
fn sample_pointer_interaction(
    _app: &tauri::AppHandle,
    window: &tauri::WebviewWindow,
) -> PointerInteractionSample {
    let visible = window.is_visible().unwrap_or(false);
    let modifier_pressed = interaction_modifier_pressed();
    let cursor_inside = visible && modifier_pressed && cursor_inside_overlay(window);
    PointerInteractionSample {
        visible,
        modifier_pressed,
        cursor_inside,
    }
}

fn set_temporary_pointer_unlock(app: &tauri::AppHandle, state: &SharedAppState, unlocked: bool) {
    let snapshot = {
        let mut guard = state.overlay.lock();
        if guard.snapshot().hover_unlocked == unlocked {
            return;
        }
        guard.set_hover_unlocked(unlocked)
    };
    let projection_active = state.projection.lock().active;
    let ignore_cursor_events = should_ignore_cursor_events(&snapshot, projection_active);
    let should_apply = state.pointer.lock().apply_if_changed(ignore_cursor_events);
    if should_apply {
        if let Some(window) = app.get_webview_window(PRIMARY_OVERLAY_LABEL) {
            let _ = apply_ignore_cursor_events(&window, ignore_cursor_events);
        }
    }
    let _ = app.emit_to(
        PRIMARY_OVERLAY_LABEL,
        "overlay-presentation-changed",
        snapshot,
    );
}

fn poll_temporary_pointer_unlock(app: &tauri::AppHandle) {
    let Some(state) = app.try_state::<SharedAppState>() else {
        return;
    };
    if state.quitting.load(Ordering::SeqCst) {
        return;
    }
    let Some(window) = app.get_webview_window(PRIMARY_OVERLAY_LABEL) else {
        return;
    };
    let snapshot = state.overlay.lock().snapshot();
    let projection_active = state.projection.lock().active;
    if projection_active || !snapshot.effective_click_through() {
        if snapshot.hover_unlocked {
            set_temporary_pointer_unlock(app, &state, false);
        }
        return;
    }
    let sample = sample_pointer_interaction(app, &window);
    let should_unlock = should_temporarily_unlock(
        &snapshot,
        projection_active,
        sample.visible,
        sample.modifier_pressed,
        sample.cursor_inside,
    );
    if should_unlock != snapshot.hover_unlocked {
        set_temporary_pointer_unlock(app, &state, should_unlock);
    }
}

pub(crate) fn spawn_overlay_pointer_unlock_monitor(app: tauri::AppHandle) {
    let spawn_result = thread::Builder::new()
        .name("overlay-pointer-unlock".to_string())
        .spawn(move || {
            while !app
                .try_state::<SharedAppState>()
                .is_some_and(|state| state.quitting.load(Ordering::SeqCst))
            {
                poll_temporary_pointer_unlock(&app);
                thread::sleep(Duration::from_millis(POINTER_UNLOCK_POLL_MS));
            }
        });
    if let Err(error) = spawn_result {
        tracing::warn!("failed to start overlay pointer unlock monitor: {error}");
    }
}

pub(crate) fn settings_url(endpoint: &SidecarEndpoint) -> String {
    format!("{}/settings", endpoint.base_url.trim_end_matches('/'))
}

pub(crate) fn open_settings_in_browser(app: &tauri::AppHandle) -> Result<(), String> {
    let state = app
        .try_state::<SharedAppState>()
        .ok_or_else(|| "overlay_state_missing".to_string())?;
    let endpoint = state
        .sidecar
        .current_endpoint()
        .ok_or_else(|| "sidecar_not_ready".to_string())?;
    app.opener()
        .open_url(settings_url(&endpoint), None::<&str>)
        .map_err(|error| error.to_string())
}

fn put_overlay_settings(
    endpoint: &SidecarEndpoint,
    snapshot: &OverlaySnapshot,
) -> Result<(), String> {
    let display_mode = match snapshot.display_mode {
        OverlayDisplayMode::Translation => "translation",
        OverlayDisplayMode::Original => "original",
        OverlayDisplayMode::Bilingual => "bilingual",
    };
    let body = serde_json::json!({
        "settings": {
            "overlay_immersive": snapshot.immersive,
            "is_overlay_locked": snapshot.locked,
            "overlay_click_through": snapshot.click_through,
            "subtitle_display_mode": display_mode,
            "hud_geometry": {
                "locked": snapshot.locked,
            },
        },
    })
    .to_string();
    let request = format!(
        "PUT /api/config HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
        endpoint.port,
        body.len(),
        body
    );
    let address: SocketAddr = ([127, 0, 0, 1], endpoint.port).into();
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_millis(250))
        .map_err(|e| e.to_string())?;
    stream
        .set_read_timeout(Some(Duration::from_millis(500)))
        .map_err(|e| e.to_string())?;
    stream
        .set_write_timeout(Some(Duration::from_millis(500)))
        .map_err(|e| e.to_string())?;
    stream
        .write_all(request.as_bytes())
        .map_err(|e| e.to_string())?;
    let mut response = [0u8; 64];
    let _ = stream.read(&mut response);
    Ok(())
}

pub(crate) fn sync_overlay_to_sidecar(app: &tauri::AppHandle) {
    let Some(state) = app.try_state::<SharedAppState>() else {
        return;
    };
    let Some(endpoint) = state.sidecar.current_endpoint() else {
        return;
    };
    let snapshot = state.overlay.lock().snapshot();
    std::thread::spawn(move || {
        let _ = put_overlay_settings(&endpoint, &snapshot);
    });
}

pub(crate) fn set_display_mode_from_tray(
    app: &tauri::AppHandle,
    mode: OverlayDisplayMode,
) -> Result<(), String> {
    let state = app
        .try_state::<SharedAppState>()
        .ok_or_else(|| "overlay_state_missing".to_string())?;
    let snapshot = state
        .overlay
        .lock()
        .resize_for_only_mode(mode, overlay_work_area(app));
    apply_native_presentation(app, &state, &snapshot, true);
    sync_overlay_to_sidecar(app);
    Ok(())
}

pub(crate) fn sidecar_overlay_action(
    app: &tauri::AppHandle,
    action: &str,
) -> Result<(), String> {
    let path = match action {
        "launch" => "/api/overlay/launch",
        "hide" => "/api/overlay/hide",
        _ => return Err(format!("unsupported_overlay_action: {action}")),
    };
    let state = app
        .try_state::<SharedAppState>()
        .ok_or_else(|| "overlay_state_missing".to_string())?;
    let endpoint = state
        .sidecar
        .current_endpoint()
        .ok_or_else(|| "sidecar_not_ready".to_string())?;
    let body = "{}";
    let request = format!(
        "POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
        endpoint.port,
        body.len(),
        body
    );
    let address: SocketAddr = ([127, 0, 0, 1], endpoint.port).into();
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_millis(250))
        .map_err(|error| error.to_string())?;
    stream
        .set_read_timeout(Some(Duration::from_millis(1500)))
        .map_err(|error| error.to_string())?;
    stream
        .set_write_timeout(Some(Duration::from_millis(500)))
        .map_err(|error| error.to_string())?;
    stream
        .write_all(request.as_bytes())
        .map_err(|error| error.to_string())?;
    let mut response = String::new();
    stream
        .read_to_string(&mut response)
        .map_err(|error| error.to_string())?;
    let status = response
        .lines()
        .next()
        .and_then(|line| line.split_whitespace().nth(1))
        .and_then(|code| code.parse::<u16>().ok())
        .unwrap_or(0);
    if (200..300).contains(&status) {
        Ok(())
    } else {
        Err(format!("overlay_{action}_failed: HTTP {status}"))
    }
}

#[tauri::command]
pub fn app_quit(app: tauri::AppHandle) -> Result<(), String> {
    request_application_exit(app);
    Ok(())
}

#[tauri::command]
pub fn get_backend_endpoint(state: State<'_, SharedAppState>) -> Result<SidecarEndpoint, String> {
    if let Some(endpoint) = state.sidecar.current_endpoint() {
        return Ok(endpoint);
    }
    Err("sidecar_not_ready".to_string())
}

#[tauri::command]
pub fn open_auxiliary_monitor_in_browser(app: tauri::AppHandle) -> Result<(), String> {
    let state = app
        .try_state::<SharedAppState>()
        .ok_or_else(|| "overlay_state_missing".to_string())?;
    let endpoint = state
        .sidecar
        .current_endpoint()
        .ok_or_else(|| "sidecar_not_ready".to_string())?;
    app.opener()
        .open_url(endpoint.base_url, None::<&str>)
        .map_err(|error| error.to_string())
}

#[tauri::command]
pub fn overlay_get_state(state: State<'_, SharedAppState>) -> OverlaySnapshot {
    state.overlay.lock().snapshot()
}

#[tauri::command]
pub fn overlay_native_diagnostics(
    app: tauri::AppHandle,
) -> Result<OverlayNativeDiagnostics, String> {
    collect_native_diagnostics(&app)
}

#[tauri::command]
pub fn overlay_get_visibility(app: tauri::AppHandle) -> bool {
    let Some(window) = app.get_webview_window(PRIMARY_OVERLAY_LABEL) else {
        return false;
    };
    window.is_visible().unwrap_or(false)
}

#[tauri::command]
pub fn overlay_set_mode(
    app: tauri::AppHandle,
    state: State<'_, SharedAppState>,
    mode: OverlayMode,
) -> Result<OverlaySnapshot, String> {
    let work_area = overlay_work_area(&app);
    let snapshot = state.overlay.lock().set_mode(mode, work_area);
    apply_native_presentation(&app, &state, &snapshot, true);
    Ok(snapshot)
}

#[tauri::command]
pub fn overlay_set_locked(
    app: tauri::AppHandle,
    state: State<'_, SharedAppState>,
    locked: bool,
) -> Result<OverlaySnapshot, String> {
    let snapshot = state.overlay.lock().set_locked(locked);
    apply_native_presentation(&app, &state, &snapshot, true);
    Ok(snapshot)
}

#[tauri::command]
pub fn overlay_sync_presentation(
    app: tauri::AppHandle,
    state: State<'_, SharedAppState>,
    immersive: bool,
    locked: bool,
    click_through: bool,
    display_mode: Option<String>,
    persist: Option<bool>,
) -> Result<OverlaySnapshot, String> {
    let snapshot = {
        let mut guard = state.overlay.lock();
        if let Some(mode) = display_mode {
            let work_area = overlay_work_area(&app);
            guard.resize_for_only_mode(OverlayDisplayMode::from_str_mode(&mode), work_area);
        }
        guard.set_presentation(immersive, locked, click_through)
    };
    apply_native_presentation(&app, &state, &snapshot, persist.unwrap_or(false));
    Ok(snapshot)
}

#[tauri::command]
pub fn overlay_start_drag(app: tauri::AppHandle) -> Result<(), String> {
    if let Some(state) = app.try_state::<SharedAppState>() {
        clear_programmatic_resize_move_guard(&state);
    }
    let Some(window) = app.get_webview_window(PRIMARY_OVERLAY_LABEL) else {
        return Err("overlay_window_missing".to_string());
    };
    start_native_drag(&window)
}

#[tauri::command]
pub fn overlay_resize(
    app: tauri::AppHandle,
    state: State<'_, SharedAppState>,
    edge: String,
    dx: f64,
    dy: f64,
) -> Result<OverlaySnapshot, String> {
    let parsed_edge =
        ResizeEdge::from_str_edge(&edge).ok_or_else(|| format!("invalid resize edge: {edge}"))?;
    if !dx.is_finite() || !dy.is_finite() {
        return Err("overlay_invalid_resize_delta".to_string());
    }
    let work_area = overlay_work_area(&app);
    guard_programmatic_resize_move(&state, Duration::from_millis(RESIZE_MOVE_GUARD_MS));
    let snapshot = state
        .overlay
        .lock()
        .resize_by_edge(parsed_edge, dx, dy, work_area);
    apply_presentation_frame(&app, &snapshot);
    Ok(snapshot)
}

#[tauri::command]
pub fn overlay_commit_geometry(
    app: tauri::AppHandle,
    state: State<'_, SharedAppState>,
) -> Result<OverlaySnapshot, String> {
    guard_programmatic_resize_move(&state, Duration::from_millis(RESIZE_COMMIT_MOVE_GUARD_MS));
    let snapshot = state.overlay.lock().snapshot();
    apply_presentation_frame(&app, &snapshot);
    persist_snapshot_best_effort(&state.project_root, &snapshot);
    Ok(snapshot)
}

#[tauri::command]
pub fn overlay_set_geometry(
    app: tauri::AppHandle,
    state: State<'_, SharedAppState>,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
) -> Result<OverlaySnapshot, String> {
    let work_area = overlay_work_area(&app);
    let snapshot = state
        .overlay
        .lock()
        .set_user_geometry(x, y, width, height, work_area);
    apply_native_presentation(&app, &state, &snapshot, true);
    Ok(snapshot)
}

#[tauri::command]
pub fn overlay_open_settings_in_browser(app: tauri::AppHandle) -> Result<(), String> {
    open_settings_in_browser(&app)
}

#[tauri::command]
pub fn overlay_list_system_fonts() -> Vec<String> {
    vec![
        "PingFang SC".to_string(),
        "SF Pro Display".to_string(),
        "SF Pro Text".to_string(),
        "Hiragino Sans GB".to_string(),
        "Helvetica Neue".to_string(),
    ]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn visibility_ipc_targets_the_primary_window_and_fails_closed() {
        let source = include_str!("controls.rs");
        let implementation = source
            .split("#[cfg(test)]")
            .next()
            .expect("controls implementation");
        assert!(implementation.contains("pub fn overlay_get_visibility"));
        assert!(implementation.contains("get_webview_window(PRIMARY_OVERLAY_LABEL)"));
        assert!(implementation.contains("is_visible().unwrap_or(false)"));
        assert!(include_str!("../lib.rs").contains("overlay_get_visibility"));
        assert_eq!(crate::windows::overlay::MAX_OVERLAY_WINDOWS, 1);
    }

    #[test]
    fn pointer_override_only_unlocks_click_through_modes_while_modifier_is_held() {
        let mut snapshot = OverlayState::default().snapshot();

        assert!(!should_ignore_cursor_events(&snapshot, false));
        assert!(!should_temporarily_unlock(
            &snapshot, false, true, true, true
        ));

        snapshot.immersive = true;
        snapshot.locked = false;
        snapshot.click_through = true;
        snapshot.hover_unlocked = false;
        assert!(should_ignore_cursor_events(&snapshot, false));
        assert!(should_temporarily_unlock(
            &snapshot, false, true, true, true
        ));
        assert!(!should_temporarily_unlock(
            &snapshot, false, true, true, false
        ));
        assert!(!should_temporarily_unlock(
            &snapshot, false, true, false, true
        ));
        assert!(!should_temporarily_unlock(
            &snapshot, true, true, true, true
        ));
        assert!(!should_temporarily_unlock(
            &snapshot, false, false, true, true
        ));

        snapshot.hover_unlocked = true;
        assert!(!should_ignore_cursor_events(&snapshot, false));
        assert!(should_temporarily_unlock(
            &snapshot, false, true, true, false
        ));
        assert!(should_ignore_cursor_events(&snapshot, true));
        assert!(!should_temporarily_unlock(
            &snapshot, true, true, true, true
        ));

        snapshot.immersive = false;
        snapshot.locked = true;
        snapshot.hover_unlocked = false;
        assert!(should_ignore_cursor_events(&snapshot, false));
        assert!(should_temporarily_unlock(
            &snapshot, false, true, true, true
        ));

        snapshot.click_through = false;
        assert!(!should_ignore_cursor_events(&snapshot, false));
        assert!(!should_temporarily_unlock(
            &snapshot, false, true, true, true
        ));
    }

    #[test]
    fn pointer_hit_box_uses_half_open_window_bounds() {
        assert!(point_in_rect(10.0, 20.0, 10.0, 20.0, 100.0, 50.0));
        assert!(point_in_rect(109.9, 69.9, 10.0, 20.0, 100.0, 50.0));
        assert!(!point_in_rect(110.0, 40.0, 10.0, 20.0, 100.0, 50.0));
        assert!(!point_in_rect(50.0, 70.0, 10.0, 20.0, 100.0, 50.0));
        assert!(!point_in_rect(9.9, 40.0, 10.0, 20.0, 100.0, 50.0));
    }
}
