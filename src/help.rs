//! The Help page: plain-language checks a person can read out or paste to someone.
use crate::engine::State;
use std::io::Write;
use std::os::windows::process::CommandExt;
use windows::Win32::UI::WindowsAndMessaging::{GetSystemMetrics, SM_CMONITORS};

/// (what was checked, is it fine, what was found or what to do)
pub fn checks(state: &State) -> Vec<(&'static str, bool, String)> {
    let lights = if !state.status.is_empty() {
        (false, state.status.clone())
    } else if state.port.is_empty() {
        (false, "Still looking. Check again in a moment".to_string())
    } else {
        (true, format!("Connected on {}", state.port))
    };
    let screens = unsafe { GetSystemMetrics(SM_CMONITORS) };
    let screens = match screens {
        2 => (true, "Two monitors found".to_string()),
        n => (false, format!("{n} found. Spill is made for two side by side")),
    };
    // asked on a fresh thread: the window's thread uses a different kind of COM
    let sound = std::thread::spawn(|| {
        let _ = wasapi::initialize_mta();
        wasapi::DeviceEnumerator::new()
            .and_then(|e| e.get_default_device(wasapi::Direction::Render))
            .and_then(|d| d.get_friendlyname())
    })
    .join();
    let sound = match sound {
        Ok(Ok(name)) => (true, format!("Music modes listen to {name}")),
        _ => (false, "No speakers or headphones found. Plug some in for music modes".to_string()),
    };
    vec![("Lights", lights.0, lights.1), ("Screens", screens.0, screens.1), ("Sound", sound.0, sound.1)]
}

/// Put a report on the clipboard with Windows' own clip.exe.
pub fn copy_report(state: &State) -> bool {
    let mut report = format!("Spill {}\r\n", env!("CARGO_PKG_VERSION"));
    for (name, fine, found) in checks(state) {
        report += &format!("{name}: {} - {found}\r\n", if fine { "OK" } else { "PROBLEM" });
    }
    report += &format!("Settings: {}\r\n", serde_json::to_string(&state.settings).unwrap_or_default());
    let child = std::process::Command::new(crate::system32("clip.exe")).stdin(std::process::Stdio::piped()).creation_flags(0x0800_0000).spawn();
    let Ok(mut child) = child else { return false };
    let wrote = child.stdin.take().is_some_and(|mut pipe| pipe.write_all(report.as_bytes()).is_ok());
    child.wait().is_ok_and(|s| s.success()) && wrote
}
