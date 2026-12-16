//! Screen work-area clamping adapted from MIT `yuxino/Mimi` (commit `bce7164`).
//! Copyright (c) 2026 yuxino — MIT License.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct ScreenRect {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

impl ScreenRect {
    pub fn default_work_area() -> Self {
        Self {
            x: 0.0,
            y: 0.0,
            width: 1440.0,
            height: 900.0,
        }
    }
}

pub fn clamp_frame_to_work_area(frame: ScreenRect, work_area: ScreenRect) -> ScreenRect {
    let width = frame.width.min(work_area.width).max(1.0);
    let height = frame.height.min(work_area.height).max(1.0);
    let max_x = (work_area.x + work_area.width - width).max(work_area.x);
    let max_y = (work_area.y + work_area.height - height).max(work_area.y);
    ScreenRect {
        x: frame.x.clamp(work_area.x, max_x),
        y: frame.y.clamp(work_area.y, max_y),
        width,
        height,
    }
}

pub fn appkit_visible_to_top_left_rect(
    screen_height: f64,
    visible_x: f64,
    visible_y: f64,
    visible_width: f64,
    visible_height: f64,
) -> ScreenRect {
    let top_y = (screen_height - (visible_y + visible_height)).max(0.0);
    ScreenRect {
        x: visible_x,
        y: top_y,
        width: visible_width.max(360.0),
        height: visible_height.max(100.0),
    }
}

pub fn physical_work_area_to_logical(
    left: i32,
    top: i32,
    right: i32,
    bottom: i32,
    scale_factor: f64,
) -> ScreenRect {
    let scale = scale_factor.max(0.01);
    ScreenRect {
        x: f64::from(left) / scale,
        y: f64::from(top) / scale,
        width: f64::from((right - left).max(1)) / scale,
        height: f64::from((bottom - top).max(1)) / scale,
    }
}

pub fn work_area_for_window(window: &tauri::WebviewWindow) -> ScreenRect {
    #[cfg(target_os = "windows")]
    {
        if let Some(work_area) = windows_work_area(window) {
            return work_area;
        }
    }
    let _ = window;
    primary_work_area()
}

#[cfg(target_os = "windows")]
fn windows_work_area(window: &tauri::WebviewWindow) -> Option<ScreenRect> {
    use windows_sys::Win32::Foundation::RECT;
    use windows_sys::Win32::Graphics::Gdi::{
        GetMonitorInfoW, MonitorFromWindow, MONITORINFO, MONITOR_DEFAULTTONEAREST,
    };

    let hwnd = window.hwnd().ok()?;
    let monitor = unsafe { MonitorFromWindow(hwnd.0, MONITOR_DEFAULTTONEAREST) };
    if monitor.is_null() {
        return None;
    }
    let mut info = MONITORINFO {
        cbSize: std::mem::size_of::<MONITORINFO>() as u32,
        rcMonitor: RECT {
            left: 0,
            top: 0,
            right: 0,
            bottom: 0,
        },
        rcWork: RECT {
            left: 0,
            top: 0,
            right: 0,
            bottom: 0,
        },
        dwFlags: 0,
    };
    if unsafe { GetMonitorInfoW(monitor, &mut info) } == 0 {
        return None;
    }
    let scale_factor = window.scale_factor().ok()?.max(0.01);
    Some(physical_work_area_to_logical(
        info.rcWork.left,
        info.rcWork.top,
        info.rcWork.right,
        info.rcWork.bottom,
        scale_factor,
    ))
}

#[cfg(target_os = "macos")]
pub fn primary_work_area() -> ScreenRect {
    use objc2::MainThreadMarker;
    use objc2_app_kit::NSScreen;

    let Some(mtm) = MainThreadMarker::new() else {
        return ScreenRect::default_work_area();
    };
    let Some(screen) = NSScreen::mainScreen(mtm) else {
        return ScreenRect::default_work_area();
    };
    let frame = screen.frame();
    let visible = screen.visibleFrame();
    appkit_visible_to_top_left_rect(
        frame.size.height,
        visible.origin.x,
        visible.origin.y,
        visible.size.width,
        visible.size.height,
    )
}

#[cfg(not(target_os = "macos"))]
pub fn primary_work_area() -> ScreenRect {
    ScreenRect::default_work_area()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clamp_frame_to_work_area_keeps_window_inside_bounds() {
        let work_area = ScreenRect {
            x: 0.0,
            y: 25.0,
            width: 1280.0,
            height: 775.0,
        };
        let clamped = clamp_frame_to_work_area(
            ScreenRect {
                x: -120.0,
                y: 900.0,
                width: 580.0,
                height: 240.0,
            },
            work_area,
        );
        assert_eq!(clamped.x, 0.0);
        assert_eq!(clamped.y, 25.0 + 775.0 - 240.0);
        assert_eq!(clamped.width, 580.0);
        assert_eq!(clamped.height, 240.0);
    }

    #[test]
    fn appkit_visible_to_top_left_rect_converts_bottom_left_origin() {
        let rect = appkit_visible_to_top_left_rect(982.0, 0.0, 68.0, 1512.0, 889.0);
        assert_eq!(rect.x, 0.0);
        assert_eq!(rect.y, 25.0);
        assert_eq!(rect.width, 1512.0);
        assert_eq!(rect.height, 889.0);
    }

    #[test]
    fn physical_work_area_converts_to_window_logical_coordinates() {
        let rect = physical_work_area_to_logical(0, 0, 1920, 1040, 1.25);
        assert_eq!(rect.x, 0.0);
        assert_eq!(rect.y, 0.0);
        assert_eq!(rect.width, 1536.0);
        assert_eq!(rect.height, 832.0);
    }
}
