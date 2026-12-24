//! Frames for the README's demo reel, drawn from made-up screens so nothing private is filmed.
use crate::logic::*;
use crate::*;

/// A sunset on the left, an aurora on the right, both drifting.
fn scene(which: usize, t: f32) -> Frame {
    let (w, h) = (240, 135);
    let mut rgb = Vec::with_capacity(w * h * 3);
    for y in 0..h {
        for x in 0..w {
            let (u, v) = (x as f32 / w as f32, y as f32 / h as f32);
            let c = if which == 0 {
                let sun = (1.0 - ((u - 0.2 - 0.12 * t.sin().abs()) * 2.2).hypot(v - 0.55) * 2.4).max(0.0);
                let sea = if v > 0.66 { 0.45 } else { 1.0 };
                [(90.0 + 165.0 * v + 255.0 * sun) * sea, (20.0 + 90.0 * v + 200.0 * sun) * sea, 130.0 - 100.0 * v]
            } else {
                let wave = (1.0 - (v - 0.4 - 0.2 * (u * 5.0 + t * 1.6).sin()).abs() * 2.6).max(0.0);
                [20.0 + 150.0 * wave * u, 30.0 + 225.0 * wave * (1.0 - u * 0.6), 60.0 + 190.0 * wave * u]
            };
            rgb.extend(c.map(|v| v.clamp(0.0, 255.0) as u8));
        }
    }
    Frame { w, h, rgb }
}

const FPS: usize = 12;
/// (mode index, page, seconds)
const REEL: [(usize, i32, usize); 5] = [(0, 0, 4), (2, 0, 4), (1, 0, 3), (3, 0, 2), (0, 2, 3)];

pub fn run(folder: &str) -> anyhow::Result<()> {
    std::fs::create_dir_all(folder)?;
    let app = App::new()?;
    let leds = Rc::new(VecModel::from(vec![Led::default(); LEDS]));
    app.set_leds(ModelRc::from(leds.clone()));
    app.set_at_startup(true);
    fill_choices(&app);
    show_sides(&app, &Settings::default());
    app.show()?;

    let weak = app.as_weak();
    let folder = folder.to_string();
    let mut player = Player::default();
    let mut tick = 0usize;
    let timer = slint::Timer::default();
    timer.start(slint::TimerMode::Repeated, Duration::from_millis(1000 / FPS as u64), move || {
        let Some(app) = weak.upgrade() else { return };
        let mut end = 0;
        let Some(&(mode, page, _)) = REEL.iter().find(|r| {
            end += r.2 * FPS;
            tick < end
        }) else {
            let _ = slint::quit_event_loop();
            return;
        };
        let now = tick as f32 / FPS as f32;
        // a pretend beat at 120 a minute
        let pulse = (1.0 - (now * 2.0).fract() * 2.5).max(0.0);
        let sound = Sound { level: 0.45 + 0.5 * pulse, bands: [pulse, 0.5 + 0.4 * (now * 3.0).sin(), 0.4 + 0.3 * (now * 7.0).cos()], beat: pulse, beats: (now * 2.0) as _ };
        let mut s = Settings { mode: MODES[mode], color: 0x8a3dff, ..Settings::default() };
        if page == 2 {
            s.mode = Mode::Calibrate;
        }
        let frames = [scene(0, now), scene(1, now)];
        let (colors, gain) = engine::target(&s, &frames, sound, &mut player, now);
        let state = engine::State {
            colors: colors.iter().map(|c| c.map(|v| (v * gain).clamp(0.0, 255.0))).collect(),
            frames: Some(frames),
            sound,
            device: "Listening to Speakers".into(),
            settings: s.clone(),
            status: String::new(),
            ..Default::default()
        };
        app.set_page(page);
        show_settings(&app, &s);
        if page == 2 {
            app.set_mode(0);
        }
        paint_window(&app, &leds, &state);
        // the picture is taken before this tick's changes are drawn, so it trails by one frame
        if tick > 0 {
            save_bmp(&format!("{folder}/{tick:04}.bmp"), &app);
        }
        tick += 1;
    });
    slint::run_event_loop()?;
    Ok(())
}
