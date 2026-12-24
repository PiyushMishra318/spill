#![windows_subsystem = "windows"]
//! Spill: your screens and your music, spilling light onto the wall.
//!
//!   spill.exe [--tray] [--shot FILE.bmp [mode] [page]] [--demo FOLDER]

mod capture;
mod demo;
mod engine;
mod help;
mod logic;

use logic::*;
use slint::{ComponentHandle, Model, ModelRc, Rgb8Pixel, SharedPixelBuffer, SharedString, VecModel};
use std::cell::Cell;
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::rc::Rc;
use std::sync::atomic::Ordering::Relaxed;
use std::sync::Arc;
use std::time::Duration;
use tray_icon::menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem};
use tray_icon::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use windows::core::w;
use windows::Win32::Foundation::{GetLastError, ERROR_ALREADY_EXISTS, WAIT_OBJECT_0};
use windows::Win32::System::Threading::{CreateEventW, CreateMutexW, SetEvent, WaitForSingleObject, INFINITE};
use windows::Win32::UI::WindowsAndMessaging::{SystemParametersInfoW, SPI_GETCLIENTAREAANIMATION, SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS};

slint::include_modules!();

const RUN_KEY: &str = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run";
const SWATCHES: [u32; 8] = [0xff8a3d, 0xffd7a8, 0xffffff, 0xff2d55, 0x8a3dff, 0x2f6bff, 0x00c2a8, 0x39c639];
const SIDES: [(&str, u32); 5] = [
    ("Right monitor, bottom", 0xdd3333),
    ("Right monitor, right side", 0x22bb22),
    ("Right monitor, top", 0x3366ff),
    ("Left monitor, top", 0xddaa00),
    ("Left monitor, left side", 0xbb33dd),
];
const TUNES: [(&str, f32, f32); 8] = [
    ("Brightness", 0.0, 1.0),
    ("How much the music moves it", 0.0, 1.0),
    ("Delay lights for Bluetooth audio", 0.0, 0.5),
    ("Smoothing", 0.0, 1.0),
    ("Colour strength", 0.0, 2.0),
    ("How far into the screen to look", 0.02, 0.3),
    ("Deeper darks", 1.0, 3.0),
    ("Warmer white", 0.0, 1.0),
];
const MODES: [Mode; 5] = [Mode::Sync, Mode::Both, Mode::Music, Mode::Solid, Mode::Off];

fn field(s: &mut Settings, key: usize) -> &mut f32 {
    match key {
        0 => &mut s.brightness,
        1 => &mut s.reaction,
        2 => &mut s.delay,
        3 => &mut s.smoothing,
        4 => &mut s.saturation,
        5 => &mut s.depth,
        6 => &mut s.gamma,
        _ => &mut s.warmth,
    }
}

fn config_path() -> PathBuf {
    PathBuf::from(std::env::var_os("USERPROFILE").unwrap_or_default()).join(".spill.json")
}

fn load() -> Settings {
    let mut s: Settings = std::fs::read_to_string(config_path())
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default();
    if s.mode == Mode::Calibrate {
        s.mode = Mode::Sync;
    }
    s.sane()
}

/// A Windows tool by full path: a bare name would first run a look-alike sitting next to us (say in Downloads).
pub fn system32(tool: &str) -> PathBuf {
    PathBuf::from(std::env::var_os("SystemRoot").unwrap_or_else(|| r"C:\Windows".into())).join("System32").join(tool)
}

/// Run reg.exe without flashing a console.
fn reg(args: &[&str]) -> bool {
    std::process::Command::new(system32("reg.exe"))
        .args(args)
        .creation_flags(0x0800_0000)
        .output()
        .is_ok_and(|o| o.status.success())
}

fn autostart(enable: Option<bool>) -> bool {
    match enable {
        Some(true) => {
            if let Ok(exe) = std::env::current_exe() {
                let command = format!("\"{}\" --tray", exe.display());
                reg(&["add", RUN_KEY, "/v", "Spill", "/d", &command, "/f"]);
            }
        }
        Some(false) => {
            reg(&["delete", RUN_KEY, "/v", "Spill", "/f"]);
        }
        None => {}
    }
    reg(&["query", RUN_KEY, "/v", "Spill"])
}

/// Windows' "Animation effects" accessibility switch.
fn animations_on() -> bool {
    let mut on = windows::core::BOOL(1);
    unsafe {
        let _ = SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, Some(&mut on as *mut _ as *mut _), SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0));
    }
    on.as_bool()
}

fn colour(c: Rgb) -> slint::Color {
    slint::Color::from_rgb_u8(c[0] as u8, c[1] as u8, c[2] as u8)
}

fn picture(frame: &Frame) -> slint::Image {
    let buffer = SharedPixelBuffer::<Rgb8Pixel>::clone_from_slice(&frame.rgb, frame.w as u32, frame.h as u32);
    slint::Image::from_rgb8(buffer)
}

// The stage is 900x340; the desk drawing (800x260) sits inside it.
const GW: usize = 450;
const GH: usize = 170;

fn on_stage((x, y): (f32, f32)) -> (f32, f32) {
    (20.0 + x * 1.075, 30.0 + y * 1.075)
}

/// Light thrown on the wall: additive soft discs, drawn at half size.
fn glow(spots: &[((f32, f32), Rgb)]) -> slint::Image {
    let mut wall = vec![[5.0f32, 6.0, 9.0]; GW * GH];
    const R: f32 = 33.0;
    for &((x, y), c) in spots {
        if c[0].max(c[1]).max(c[2]) < 4.0 {
            continue;
        }
        let (cx, cy) = (x / 2.0, y / 2.0);
        for py in (cy - R).max(0.0) as usize..((cy + R) as usize).min(GH) {
            for px in (cx - R).max(0.0) as usize..((cx + R) as usize).min(GW) {
                let near = 1.0 - ((px as f32 - cx).powi(2) + (py as f32 - cy).powi(2)) / (R * R);
                if near > 0.0 {
                    let k = near * near * near * 0.3;
                    let p = &mut wall[py * GW + px];
                    for i in 0..3 {
                        p[i] += c[i] * k;
                    }
                }
            }
        }
    }
    let mut buffer = SharedPixelBuffer::<Rgb8Pixel>::new(GW as u32, GH as u32);
    for (out, p) in buffer.make_mut_slice().iter_mut().zip(&wall) {
        *out = Rgb8Pixel { r: p[0].min(255.0) as u8, g: p[1].min(255.0) as u8, b: p[2].min(255.0) as u8 };
    }
    slint::Image::from_rgb8(buffer)
}

/// Push the settings into the window.
fn show_settings(app: &App, s: &Settings) {
    app.set_mode(MODES.iter().position(|m| *m == s.mode).unwrap_or(0) as i32);
    app.set_style(s.style as i32);
    app.set_palette(s.palette as i32);
    app.set_solid(colour(rgb(s.color)));
    app.set_style_hint(STYLES[s.style].1.into());
    let mut s2 = s.clone();
    let tunes: Vec<Tune> = TUNES
        .iter()
        .enumerate()
        .map(|(key, &(label, low, high))| {
            let value = *field(&mut s2, key);
            let readout = if key == 2 { format!("{:.0} ms", value * 1000.0) } else { format!("{:.0}%", value * 100.0) };
            let used = match key {
                1 => s.mode == Mode::Both,
                2 => matches!(s.mode, Mode::Both | Mode::Music),
                3..=5 => matches!(s.mode, Mode::Sync | Mode::Both),
                _ => s.mode != Mode::Off,
            };
            Tune { key: key as i32, label: label.into(), value, low, high, readout: readout.into(), used }
        })
        .collect();
    // update rows in place so a slider being dragged is not recreated under the mouse
    let model = app.get_tunes();
    if model.row_count() == tunes.len() {
        for (i, t) in tunes.into_iter().enumerate() {
            model.set_row_data(i, t);
        }
    } else {
        app.set_tunes(ModelRc::new(VecModel::from(tunes)));
    }
}

fn show_sides(app: &App, s: &Settings) {
    let sides: Vec<Side> = SIDES
        .iter()
        .zip(s.segments())
        .zip(s.gaps)
        .map(|((&(name, swatch), leds), [after, width])| Side { name: name.into(), swatch: colour(rgb(swatch)), leds: leds as i32, after: after as i32, width: width as i32 })
        .collect();
    let model = app.get_sides();
    if model.row_count() == sides.len() {
        for (i, side) in sides.into_iter().enumerate() {
            model.set_row_data(i, side);
        }
    } else {
        app.set_sides(ModelRc::new(VecModel::from(sides)));
    }
}

/// Show what the engine is doing right now.
fn paint_window(app: &App, leds: &VecModel<Led>, state: &engine::State) {
    let s = &state.settings;
    let colors = if state.colors.len() == LEDS { state.colors.clone() } else { vec![[0.0; 3]; LEDS] };
    let spots: Vec<_> = positions(s).into_iter().map(on_stage).zip(colors).collect();
    for (i, &((x, y), c)) in spots.iter().enumerate() {
        let lit = c.iter().any(|&v| v >= 1.0);
        leds.set_row_data(i, Led { x, y, color: if lit { colour(c) } else { colour(rgb(0x2c313c)) } });
    }
    app.set_glow(glow(&spots));
    if let Some([left, right]) = &state.frames {
        app.set_left_screen(picture(left));
        app.set_right_screen(picture(right));
    }
    let listening = matches!(s.mode, Mode::Music | Mode::Both);
    app.set_bars(ModelRc::new(VecModel::from(if listening { state.sound.bands.to_vec() } else { vec![] })));
    let warning = !state.status.is_empty();
    app.set_warning(warning);
    app.set_status(if warning {
        state.status.as_str().into()
    } else if listening {
        state.device.as_str().into()
    } else if state.port.is_empty() {
        "Looking for the lights".into()
    } else {
        "Lights connected".into()
    });
}

/// The lists the window offers to pick from.
fn fill_choices(app: &App) {
    app.set_styles(ModelRc::new(VecModel::from(STYLES.map(|s| SharedString::from(s.0)).to_vec())));
    let names = ["Orange", "Warm white", "White", "Red", "Violet", "Blue", "Teal", "Green"];
    app.set_swatch_names(ModelRc::new(VecModel::from(names.map(SharedString::from).to_vec())));
    app.set_swatches(ModelRc::new(VecModel::from(SWATCHES.map(|c| colour(rgb(c))).to_vec())));
    let palettes: Vec<Palette> = PALETTES
        .iter()
        .map(|(name, c)| Palette {
            name: (*name).into(),
            a: colour(rgb(c.first().copied().unwrap_or(0x36c5ff))),
            b: colour(rgb(c.get(2).copied().unwrap_or(0xff7a45))),
        })
        .collect();
    app.set_palettes(ModelRc::new(VecModel::from(palettes)));
}

fn save_bmp(path: &str, app: &App) {
    let Ok(shot) = app.window().take_snapshot() else { return };
    let (w, h) = (shot.width(), shot.height());
    let mut out = b"BM".to_vec();
    for v in [54 + w * h * 4, 0, 54, 40, w, (h as i32).wrapping_neg() as u32, 0x0020_0001, 0, w * h * 4, 0, 0, 0, 0] {
        out.extend(v.to_le_bytes());
    }
    for p in shot.as_slice() {
        out.extend([p.b, p.g, p.r, 255]);
    }
    let _ = std::fs::write(path, out);
}

fn main() -> anyhow::Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let shot: Vec<String> = args.iter().position(|a| a == "--shot").map(|i| args[i + 1..].to_vec()).unwrap_or_default();

    if let Some(i) = args.iter().position(|a| a == "--demo") {
        return demo::run(args.get(i + 1).map_or("demo", |s| s.as_str()));
    }

    // one copy only: a second launch just asks the first to show itself
    let (_mutex, open_event) = unsafe {
        let mutex = CreateMutexW(None, false, w!("Local\\Spill"))?;
        let again = GetLastError() == ERROR_ALREADY_EXISTS;
        let event = CreateEventW(None, false, false, w!("Local\\SpillOpen"))?;
        if again {
            // a sign-in start that finds us running stays quiet
            if !args.iter().any(|a| a == "--tray") {
                SetEvent(event)?;
            }
            return Ok(());
        }
        (mutex, event)
    };

    let shared = Arc::new(engine::Shared::default());
    {
        let mut state = shared.state.lock().unwrap();
        state.settings = load();
        if let Some(mode) = shot.get(1).and_then(|m| m.parse::<usize>().ok()) {
            state.settings.mode = MODES[mode.min(4)]; // preview only, not saved
        }
    }
    let engine_thread = engine::start(shared.clone());

    let app = App::new()?;
    let leds = Rc::new(VecModel::from(vec![Led::default(); LEDS]));
    app.set_leds(ModelRc::from(leds.clone()));
    app.set_animate_ui(animations_on());
    app.set_at_startup(autostart(None));
    fill_choices(&app);
    {
        let s = shared.state.lock().unwrap().settings.clone();
        show_settings(&app, &s);
        show_sides(&app, &s);
    }

    // every control: change the settings, save them, redraw what depends on them
    let change = {
        let shared = shared.clone();
        let weak = app.as_weak();
        move |edit: &dyn Fn(&mut Settings)| {
            let s = {
                let mut state = shared.state.lock().unwrap();
                edit(&mut state.settings);
                state.settings = state.settings.clone().sane();
                state.settings.clone()
            };
            if let Ok(text) = serde_json::to_string_pretty(&s) {
                // write beside, then swap: a power cut can't leave half a file and lose the corners
                let new = config_path().with_extension("tmp");
                if std::fs::write(&new, text).is_ok() {
                    let _ = std::fs::rename(new, config_path());
                }
            }
            if let Some(app) = weak.upgrade() {
                if s.mode != Mode::Calibrate {
                    show_settings(&app, &s);
                }
                show_sides(&app, &s);
            }
        }
    };
    let change = Rc::new(change);
    let before_corners = Rc::new(Cell::new(Mode::Sync));

    macro_rules! on {
        ($setter:ident, |$change:ident $(, $arg:ident)*| $body:expr) => {{
            let $change = change.clone();
            app.$setter(move |$($arg),*| $body);
        }};
    }
    {
        let (change, weak) = (change.clone(), app.as_weak());
        app.on_set_mode(move |i| {
            // picking a mode ends the corner line-up
            if let Some(app) = weak.upgrade().filter(|app| app.get_page() == 2) {
                app.invoke_set_page(0);
            }
            change(&|s| s.mode = MODES[i.clamp(0, 4) as usize]);
        });
    }
    on!(on_set_style, |change, i| change(&|s| s.style = i as usize));
    on!(on_set_palette, |change, i| change(&|s| s.palette = i as usize));
    on!(on_set_colour, |change, c| change(&|s| s.color = c.as_argb_encoded() & 0xff_ffff));
    on!(on_tune, |change, key, v| change(&|s| *field(s, key as usize) = v));
    on!(on_recommended, |change| change(&|s| {
        let mut d = Settings::default();
        for key in 0..TUNES.len() {
            *field(s, key) = *field(&mut d, key);
        }
    }));
    on!(on_set_corner, |change, side, column, v| change(&|s| {
        let (side, v) = (side as usize, v.max(0) as usize);
        match column {
            0 => {
                let mut counts = s.counts;
                counts[side.min(3)] = v;
                if counts.iter().sum::<usize>() <= LEDS {
                    s.counts = counts;
                }
            }
            c => s.gaps[side][c as usize - 1] = v,
        }
    }));
    {
        let change = change.clone();
        let weak = app.as_weak();
        let shared = shared.clone();
        app.on_set_page(move |page| {
            let Some(app) = weak.upgrade() else { return };
            let now = shared.state.lock().unwrap().settings.mode;
            if page == 2 {
                before_corners.set(now);
                change(&|s| s.mode = Mode::Calibrate);
            } else if now == Mode::Calibrate {
                let back = before_corners.get();
                change(&|s| s.mode = back);
            }
            app.set_page(page);
            if page == 3 {
                app.set_note("".into());
                app.invoke_check_again();
            }
        });
    }
    app.set_version(env!("CARGO_PKG_VERSION").into());
    {
        let (shared, weak) = (shared.clone(), app.as_weak());
        app.on_check_again(move || {
            let Some(app) = weak.upgrade() else { return };
            let rows: Vec<Check> = help::checks(&shared.state.lock().unwrap())
                .into_iter()
                .map(|(name, fine, found)| Check { name: name.into(), fine, found: found.into() })
                .collect();
            app.set_checks(ModelRc::new(VecModel::from(rows)));
        });
    }
    {
        let (shared, weak) = (shared.clone(), app.as_weak());
        app.on_flash(move || {
            shared.state.lock().unwrap().flash = Some(std::time::Instant::now());
            if let Some(app) = weak.upgrade() {
                app.set_note("The strip should show red, then green, then blue.".into());
            }
        });
    }
    {
        let (shared, weak) = (shared.clone(), app.as_weak());
        app.on_copy_report(move || {
            let copied = help::copy_report(&shared.state.lock().unwrap());
            if let Some(app) = weak.upgrade() {
                app.set_note(if copied { "Copied. Paste it into a message to whoever is helping you." } else { "Could not copy the report." }.into());
            }
        });
    }
    {
        let (change, weak) = (change.clone(), app.as_weak());
        // asks twice, because it forgets the corner line-up; leaving the page clears the note
        const ASK: &str = "This also forgets your corner line-up. Click again to reset.";
        app.on_reset_all(move || {
            let Some(app) = weak.upgrade() else { return };
            if app.get_note() == ASK {
                change(&|s| *s = Settings::default());
                app.set_note("Everything is back to how it was on day one.".into());
            } else {
                app.set_note(ASK.into());
            }
        });
    }
    {
        let weak = app.as_weak();
        app.on_set_startup(move |on| {
            let on = autostart(Some(on)); // show what Windows actually has
            if let Some(app) = weak.upgrade() {
                app.set_at_startup(on);
            }
        });
    }

    // the window hides to the tray; the lights carry on
    {
        let shared = shared.clone();
        let weak = app.as_weak();
        app.window().on_close_requested(move || {
            shared.watching.store(false, Relaxed);
            if let Some(app) = weak.upgrade() {
                if app.get_page() == 2 {
                    app.invoke_set_page(0);
                }
            }
            slint::CloseRequestResponse::HideWindow
        });
    }

    let paint = slint::Timer::default();
    {
        let shared = shared.clone();
        let weak = app.as_weak();

        paint.start(slint::TimerMode::Repeated, Duration::from_millis(40), move || {
            let Some(app) = weak.upgrade() else { return };
            let visible = app.window().is_visible() && !app.window().is_minimized();
            shared.watching.store(visible, Relaxed);
            if !visible {
                return;
            }
            paint_window(&app, &leds, &shared.state.lock().unwrap());
        });
    }

    // tray
    let menu = Menu::new();
    let names = ["Screen", "Screen + music", "Music", "Colour", "Off"];
    menu.append(&MenuItem::with_id("open", "Open Spill", true, None))?;
    menu.append(&PredefinedMenuItem::separator())?;
    for (i, name) in names.iter().enumerate() {
        menu.append(&MenuItem::with_id(i.to_string(), name, true, None))?;
    }
    menu.append(&PredefinedMenuItem::separator())?;
    menu.append(&MenuItem::with_id("quit", "Turn off lights and quit", true, None))?;
    let _tray = TrayIconBuilder::new()
        .with_tooltip("Spill")
        .with_icon(tray_icon::Icon::from_resource(1, None)?)
        .with_menu(Box::new(menu))
        .with_menu_on_left_click(false)
        .build()?;
    let weak = app.as_weak();
    MenuEvent::set_event_handler(Some(Arc::new(move |e: MenuEvent| {
        let _ = weak.upgrade_in_event_loop(move |app| match e.id.0.as_str() {
            "open" => drop(app.show()),
            "quit" => drop(slint::quit_event_loop()),
            i => {
                app.invoke_set_page(0);
                app.invoke_set_mode(i.parse().unwrap_or(0));
            }
        });
    })));
    let weak = app.as_weak();
    TrayIconEvent::set_event_handler(Some(move |e| {
        if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = e {
            let _ = weak.upgrade_in_event_loop(|app| drop(app.show()));
        }
    }));
    let weak = app.as_weak();
    let event = open_event.0 as usize;
    std::thread::spawn(move || {
        let event = windows::Win32::Foundation::HANDLE(event as *mut _);
        while unsafe { WaitForSingleObject(event, INFINITE) } == WAIT_OBJECT_0 {
            let _ = weak.upgrade_in_event_loop(|app| drop(app.show()));
        }
    });

    if !args.iter().any(|a| a == "--tray") {
        app.show()?;
    }
    let shot_timer = slint::Timer::default();
    if let Some(path) = shot.first().cloned() {
        let weak = app.as_weak();
        let page = shot.get(2).and_then(|p| p.parse::<i32>().ok()).unwrap_or(0);
        if page != 0 {
            app.invoke_set_page(page);
        }
        shot_timer.start(slint::TimerMode::SingleShot, Duration::from_secs(2), move || {
            if let Some(app) = weak.upgrade() {
                save_bmp(&path, &app);
                if app.get_page() == 2 {
                    app.invoke_set_page(0);
                }
            }
            let _ = slint::quit_event_loop();
        });
    }
    slint::run_event_loop_until_quit()?;
    shared.stop.store(true, Relaxed);
    let _ = engine_thread.join();
    Ok(())
}
