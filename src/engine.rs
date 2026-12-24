//! Two threads: one listens to the PC when a music mode is on, one drives the lights.
use crate::capture::Screens;
use crate::logic::*;
use anyhow::{anyhow, Result};
use std::collections::VecDeque;
use std::io::{Read, Write};
use std::sync::atomic::{AtomicBool, Ordering::Relaxed};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

/// What the window and the engine share.
#[derive(Default)]
pub struct State {
    pub settings: Settings,
    pub colors: Vec<Rgb>,
    pub frames: Option<[Frame; 2]>,
    pub sound: Sound,
    pub device: String,
    pub status: String,
    /// COM port of the strip, once found.
    pub port: String,
    /// Set to run the red, green, blue light test.
    pub flash: Option<Instant>,
}

#[derive(Default)]
pub struct Shared {
    pub state: Mutex<State>,
    /// The window is on screen and wants screen pictures.
    pub watching: AtomicBool,
    pub stop: AtomicBool,
    heard: Mutex<VecDeque<(Instant, Sound)>>,
}

pub fn start(shared: Arc<Shared>) -> thread::JoinHandle<()> {
    let ears = shared.clone();
    thread::spawn(move || listen(ears));
    thread::spawn(move || {
        while !shared.stop.load(Relaxed) {
            if let Err(e) = drive(&shared) {
                let text = e.to_string();
                shared.state.lock().unwrap().status = if text.contains("Access is denied") {
                    "Another app is using the lights. Quit Ambit from the system tray.".into()
                } else {
                    format!("Can't find the lights. Plug the strip's USB cable in. ({text})")
                };
                wait(&shared, Duration::from_secs(1));
            }
        }
    })
}

fn wait(shared: &Shared, time: Duration) {
    if !shared.stop.load(Relaxed) {
        thread::sleep(time);
    }
}

fn wants_sound(mode: Mode) -> bool {
    matches!(mode, Mode::Music | Mode::Both)
}

fn listen(shared: Arc<Shared>) {
    let _ = wasapi::initialize_mta();
    while !shared.stop.load(Relaxed) {
        if !wants_sound(shared.state.lock().unwrap().settings.mode) {
            wait(&shared, Duration::from_millis(200));
        } else if let Err(e) = record(&shared) {
            shared.state.lock().unwrap().device = format!("Can't hear your PC: {e}");
            wait(&shared, Duration::from_secs(2));
        }
    }
}

/// Loopback-record the default output until the mode or the device changes.
fn record(shared: &Shared) -> Result<()> {
    use wasapi::*;
    let fail = |e: WasapiError| anyhow!(e.to_string());
    let default = || DeviceEnumerator::new().and_then(|e| e.get_default_device(Direction::Render));
    let device = default().map_err(fail)?;
    let id = device.get_id().map_err(fail)?;
    let mut client = device.get_iaudioclient().map_err(fail)?;
    let format = WaveFormat::new(32, 32, SampleType::Float, RATE, 2, None);
    let mode = StreamMode::PollingShared { autoconvert: true, buffer_duration_hns: 2_000_000 };
    client.initialize_client(&format, Direction::Capture, mode, None).map_err(fail)?;
    let capture = client.get_audiocaptureclient().map_err(fail)?;
    client.start_stream().map_err(fail)?;
    shared.state.lock().unwrap().device = format!("Listening to {}", device.get_friendlyname().map_err(fail)?);

    let (mut bytes, mut mono) = (VecDeque::new(), Vec::with_capacity(BLOCK * 2));
    let mut analyser = Analyser::default();
    let (mut checked, mut fed) = (Instant::now(), Instant::now());
    while !shared.stop.load(Relaxed) && wants_sound(shared.state.lock().unwrap().settings.mode) {
        thread::sleep(Duration::from_millis(10));
        while capture.get_next_packet_size().map_err(fail)?.unwrap_or(0) > 0 {
            capture.read_from_device_to_deque(&mut bytes).map_err(fail)?;
        }
        while bytes.len() >= 8 {
            let mut s = [0u8; 8];
            s.iter_mut().for_each(|b| *b = bytes.pop_front().unwrap_or(0));
            let left = f32::from_le_bytes([s[0], s[1], s[2], s[3]]);
            let right = f32::from_le_bytes([s[4], s[5], s[6], s[7]]);
            mono.push((left + right) / 2.0);
        }
        // Windows sends nothing at all during silence, so make our own quiet blocks
        if mono.is_empty() && fed.elapsed() > Duration::from_millis(100) {
            mono.resize(BLOCK, 0.0);
        }
        while mono.len() >= BLOCK {
            let sound = analyser.feed(&mono[..BLOCK]);
            mono.drain(..BLOCK);
            let mut heard = shared.heard.lock().unwrap();
            heard.push_back((Instant::now(), sound));
            while heard.len() > 64 {
                heard.pop_front();
            }
            fed = Instant::now();
        }
        if checked.elapsed() > Duration::from_secs(2) {
            checked = Instant::now();
            if default().and_then(|d| d.get_id()).map_err(fail)? != id {
                break; // you switched speakers or headphones
            }
        }
    }
    Ok(())
}

/// The reading from `delay` seconds ago, so lights can wait for Bluetooth audio.
fn heard(shared: &Shared, delay: f32) -> Sound {
    let heard = shared.heard.lock().unwrap();
    let Some(limit) = Instant::now().checked_sub(Duration::from_secs_f32(delay)) else {
        return Sound::default();
    };
    match heard.iter().rev().find(|(at, _)| *at <= limit) {
        Some((at, sound)) if limit - *at < Duration::from_millis(500) => *sound,
        _ => Sound::default(),
    }
}

const CALIBRATION: [u32; 5] = [0xa00000, 0x00a000, 0x0000a0, 0x966e00, 0x820096];

/// Returns the colours to ease towards and a gain applied after easing.
pub fn target(s: &Settings, frames: &[Frame; 2], sound: Sound, player: &mut Player, now: f32) -> (Vec<Rgb>, f32) {
    let dim = |c: Rgb| c.map(|v| v * s.brightness);
    match s.mode {
        Mode::Off => (vec![[0.0; 3]; LEDS], 1.0),
        Mode::Calibrate => {
            let mut out = Vec::with_capacity(LEDS);
            for (i, n) in s.segments().into_iter().enumerate() {
                for j in 0..n {
                    // one white LED where each new side begins
                    out.push(if i > 0 && j == 0 { [255.0; 3] } else { rgb(CALIBRATION[i]) });
                }
            }
            (out, 1.0)
        }
        Mode::Solid => (vec![dim(rgb(s.color)); LEDS], 1.0),
        Mode::Music => {
            let mut colours: Vec<Rgb> = PALETTES[s.palette].1.iter().map(|&c| rgb(c)).collect();
            if colours.is_empty() {
                for frame in frames {
                    for c in edge_colors(frame, Edge::Bottom, 2, 1.0) {
                        let c = grade(c, 2.0); // screen averages are muddy, so push them apart
                        let top = c[0].max(c[1]).max(c[2]).max(60.0);
                        colours.push(c.map(|v| v * 255.0 / top));
                    }
                }
            }
            let desk: Vec<_> = positions(s).iter().map(|&(x, y)| (x / 800.0, y / 260.0)).collect();
            let out = player.render(s.style, &colours, now, sound, &desk);
            (out.into_iter().map(dim).collect(), 1.0)
        }
        Mode::Sync | Mode::Both => {
            let out = screen_colors(frames, s).into_iter().map(|c| dim(grade(c, s.saturation))).collect();
            let swing = 0.25 + 0.75 * sound.level + 0.6 * sound.beat;
            let gain = if s.mode == Mode::Both { 1.0 - s.reaction + s.reaction * swing } else { 1.0 };
            (out, gain)
        }
    }
}

/// Plenty of gadgets (3D printers, Arduinos) share the strip's USB chip (CH340, vendor 1A86),
/// so only a device that answers the "who are you" message like the strip gets any colours.
/// Windows numbers COM ports differently on every PC, hence the search.
fn open_strip() -> Result<Box<dyn serialport::SerialPort>> {
    let mut last = anyhow!("no strip found");
    for found in serialport::available_ports()? {
        if !matches!(&found.port_type, serialport::SerialPortType::UsbPort(u) if u.vid == 0x1a86) {
            continue;
        }
        let answer = || -> Result<Box<dyn serialport::SerialPort>> {
            let mut port = serialport::new(&found.port_name, 460800).timeout(Duration::from_millis(500)).open()?;
            port.clear(serialport::ClearBuffer::Input)?;
            port.write_all(&INFO_QUERY)?;
            let mut reply = [0u8; 3];
            port.read_exact(&mut reply)?;
            if reply != [0xAA, 0x55, 0x00] {
                return Err(anyhow!("that device is not the strip"));
            }
            Ok(port)
        };
        match answer() {
            Ok(port) => return Ok(port),
            Err(e) => last = e,
        }
    }
    Err(last)
}

const INFO_QUERY: [u8; 7] = [0xAA, 0x55, 0x00, 0x00, 0x00, 0x0D, 0x0A];

fn drive(shared: &Shared) -> Result<()> {
    let mut port = open_strip()?;
    shared.state.lock().unwrap().port = port.name().unwrap_or_default();
    let mut screens: Option<Screens> = None;
    let mut frames = [Frame { w: 1, h: 1, rgb: vec![0; 3] }, Frame { w: 1, h: 1, rgb: vec![0; 3] }];
    let mut player = Player::default();
    let mut current = vec![[0.0f32; 3]; LEDS];
    let mut sent: Vec<u8> = Vec::new();
    let mut sent_at = Instant::now();
    let started = Instant::now();
    let mut tick = 0u32;
    while !shared.stop.load(Relaxed) {
        let begin = Instant::now();
        let s = shared.state.lock().unwrap().settings.clone();
        let watching = shared.watching.load(Relaxed);
        let needs_screen = matches!(s.mode, Mode::Sync | Mode::Both)
            || (s.mode == Mode::Music && PALETTES[s.palette].1.is_empty());
        if needs_screen || (watching && tick % 6 == 0) {
            if screens.is_none() {
                screens = Screens::open().ok();
            }
            match screens.as_mut().map(Screens::grab) {
                Some(Ok(f)) => frames = f,
                _ => screens = None, // locked, unplugged or resolution change: reopen next tick
            }
        } else {
            screens = None; // nothing to look at, let the graphics card rest
        }
        tick = tick.wrapping_add(1);

        let sound = if wants_sound(s.mode) { heard(shared, s.delay) } else { Sound::default() };
        let (goal, gain) = target(&s, &frames, sound, &mut player, started.elapsed().as_secs_f32());
        // smoothing would blur the beat, so music and calibration go straight out
        let ease = match s.mode {
            Mode::Music | Mode::Calibrate => 1.0,
            _ => 1.0 - 0.92 * s.smoothing,
        };
        for (c, g) in current.iter_mut().zip(&goal) {
            for i in 0..3 {
                c[i] += (g[i] - c[i]) * ease;
            }
        }
        let shown: Vec<Rgb> = current.iter().map(|c| c.map(|v| (v * gain).clamp(0.0, 255.0))).collect();
        let bytes: Vec<[u8; 3]> = shown
            .iter()
            .map(|&c| match s.mode {
                Mode::Calibrate => c.map(|v| v as u8),
                _ => correct(c, s.gamma, s.warmth),
            })
            .collect();
        // the light test: a second each of red, green and blue
        let flash = shared.state.lock().unwrap().flash.map(|at| at.elapsed().as_secs() as usize);
        let packet = match flash {
            Some(second @ 0..3) => {
                let mut c = [0u8; 3];
                c[second] = 160;
                frame(&[c; LEDS])
            }
            _ => frame(&bytes),
        };
        // an unchanged picture only needs a keep-alive
        if packet != sent || sent_at.elapsed() > Duration::from_millis(250) {
            port.write_all(&packet)?;
            port.clear(serialport::ClearBuffer::Input)?; // discard the controller's acks
            sent = packet;
            sent_at = Instant::now();
        }
        {
            let mut state = shared.state.lock().unwrap();
            state.colors = shown;
            state.sound = sound;
            state.status.clear();
            if watching {
                state.frames = Some(frames.clone());
            } else {
                state.frames = None;
            }
        }
        let period = match s.mode {
            Mode::Off | Mode::Solid => Duration::from_millis(100),
            _ => Duration::from_millis(33), // 30 a second, matching most video
        };
        thread::sleep(period.saturating_sub(begin.elapsed()));
    }
    port.write_all(&frame(&[[0; 3]; LEDS]))?;
    port.flush()?;
    Ok(())
}
