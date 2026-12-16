//! Global modifier-key detection for temporarily suspending overlay click-through.

#[cfg(target_os = "windows")]
pub fn interaction_modifier_pressed() -> bool {
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, VK_MENU};

    unsafe { (GetAsyncKeyState(VK_MENU as i32) as u16 & 0x8000) != 0 }
}

#[cfg(target_os = "macos")]
pub fn interaction_modifier_pressed() -> bool {
    use objc2_app_kit::{NSEvent, NSEventModifierFlags};

    NSEvent::modifierFlags_class().contains(NSEventModifierFlags::Option)
}

#[cfg(target_os = "macos")]
pub fn cursor_inside_overlay_window(window: &tauri::WebviewWindow) -> bool {
    use objc2_app_kit::{NSEvent, NSWindow};

    let Ok(pointer) = window.ns_window() else {
        return false;
    };
    if pointer.is_null() {
        return false;
    }
    let native: &NSWindow = unsafe { &*pointer.cast() };
    let frame = native.frame();
    let cursor = NSEvent::mouseLocation();
    cursor.x >= frame.origin.x
        && cursor.y >= frame.origin.y
        && cursor.x < frame.origin.x + frame.size.width
        && cursor.y < frame.origin.y + frame.size.height
}

#[cfg(not(any(target_os = "windows", target_os = "macos")))]
pub fn interaction_modifier_pressed() -> bool {
    false
}
