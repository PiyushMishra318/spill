//! Everything that is pure maths: settings, strip layout, colour, effects, beat finding.
use rustfft::{num_complex::Complex32, Fft, FftPlanner};
use serde::{Deserialize, Serialize};
use std::sync::Arc;

pub const LEDS: usize = 120;
pub type Rgb = [f32; 3];

#[derive(Clone, Copy, PartialEq, Debug, Serialize, Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    #[default]
    Sync,
    Both,
    Music,
    Solid,
    Off,
    Calibrate,
}

pub const STYLES: [(&str, &str); 5] = [
    ("Auto", "Picks a style to suit the track"),
    ("Pulse", "The whole desk breathes with the music"),
    ("Ripple", "Each beat spreads out from between the screens"),
    ("Spectrum", "Bass in the middle, treble at the far edges"),
    ("Meter", "Loudness climbs from the bottom up"),
];

/// Last palette is empty: it takes its colours from whatever is on the screens.
pub const PALETTES: [(&str, &[u32]); 5] = [
    ("Ember", &[0xff2d00, 0xff7a00, 0xffc400, 0xff3d6e]),
    ("Neon", &[0xff0090, 0x7a00ff, 0x0047ff, 0x00f0d0]),
    ("Tide", &[0x001cff, 0x0077ff, 0x00d4c8, 0x7dffdc]),
    ("Grove", &[0x0a8f1e, 0x7ed100, 0xffd000, 0x00b894]),
    ("From screen", &[]),
];

#[derive(Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Settings {
    pub mode: Mode,
    pub color: u32,
    pub style: usize,
    pub palette: usize,
    pub brightness: f32,
    pub reaction: f32,
    pub delay: f32,
    pub smoothing: f32,
    pub saturation: f32,
    pub depth: f32,
    pub gamma: f32,
    pub warmth: f32,
    /// LEDs on: right bottom, right side, right top, left top. The left side gets the rest.
    pub counts: [usize; 4],
    /// Per side: a cable after N LEDs that is as wide as W LEDs.
    pub gaps: [[usize; 2]; 5],
}

impl Default for Settings {
    fn default() -> Self {
        Settings {
            mode: Mode::Sync,
            color: 0xff8a3d,
            style: 0,
            palette: 1,
            brightness: 0.85,
            reaction: 0.7,
            delay: 0.0,
            smoothing: 0.35,
            saturation: 1.3,
            depth: 0.10,
            gamma: 1.8,
            warmth: 0.6,
            counts: [20, 21, 29, 30],
            gaps: [[0, 0], [0, 0], [18, 9], [9, 8], [0, 0]],
        }
    }
}

impl Settings {
    /// Pull anything a hand-edited file got wrong back into range.
    pub fn sane(mut self) -> Self {
        let d = Settings::default();
        for (v, lo, hi) in [
            (&mut self.brightness, 0.0, 1.0),
            (&mut self.reaction, 0.0, 1.0),
            (&mut self.delay, 0.0, 0.5),
            (&mut self.smoothing, 0.0, 1.0),
            (&mut self.saturation, 0.0, 2.0),
            (&mut self.depth, 0.02, 0.3),
            (&mut self.gamma, 1.0, 3.0),
            (&mut self.warmth, 0.0, 1.0),
        ] {
            *v = v.clamp(lo, hi);
        }
        self.style = self.style.min(STYLES.len() - 1);
        self.palette = self.palette.min(PALETTES.len() - 1);
        if self.counts.iter().any(|&n| n > LEDS) || self.counts.iter().sum::<usize>() > LEDS {
            self.counts = d.counts;
        }
        if self.gaps.iter().flatten().any(|&n| n > LEDS) {
            self.gaps = d.gaps;
        }
        self
    }

    pub fn segments(&self) -> [usize; 5] {
        let c = self.counts;
        [c[0], c[1], c[2], c[3], LEDS - c.iter().sum::<usize>()]
    }
}

pub fn rgb(hex: u32) -> Rgb {
    [(hex >> 16 & 255) as f32, (hex >> 8 & 255) as f32, (hex & 255) as f32]
}

// ---- layout ------------------------------------------------------------------------------

/// Each side on an 800x260 drawing of the desk (x1, y1, x2, y2), in wiring order.
const LINES: [[f32; 4]; 5] = [
    [408.0, 244.0, 768.0, 244.0],
    [784.0, 228.0, 784.0, 32.0],
    [768.0, 16.0, 408.0, 16.0],
    [392.0, 16.0, 32.0, 16.0],
    [16.0, 32.0, 16.0, 228.0],
];

pub fn positions(s: &Settings) -> Vec<(f32, f32)> {
    let mut out = Vec::with_capacity(LEDS);
    for ((line, n), [after, width]) in LINES.iter().zip(s.segments()).zip(s.gaps) {
        for i in 0..n {
            let skip = if i >= after { width } else { 0 };
            let t = (i as f32 + 0.5 + skip as f32) / (n + width) as f32;
            out.push((line[0] + (line[2] - line[0]) * t, line[1] + (line[3] - line[1]) * t));
        }
    }
    out
}

// ---- screen ------------------------------------------------------------------------------

#[derive(Clone, Default)]
pub struct Frame {
    pub w: usize,
    pub h: usize,
    pub rgb: Vec<u8>,
}

#[derive(Clone, Copy)]
pub enum Edge {
    Left,
    Right,
    Top,
    Bottom,
}

/// Average `n` zones along one edge of a frame, top to bottom / left to right.
pub fn edge_colors(f: &Frame, edge: Edge, n: usize, depth: f32) -> Vec<Rgb> {
    let dx = ((f.w as f32 * depth) as usize).clamp(1, f.w);
    let dy = ((f.h as f32 * depth) as usize).clamp(1, f.h);
    let along = match edge {
        Edge::Left | Edge::Right => f.h,
        _ => f.w,
    };
    (0..n)
        .map(|i| {
            let from = i * along / n;
            let to = ((i + 1) * along / n).max(from + 1).min(along);
            let (xs, ys) = match edge {
                Edge::Left => (0..dx, from..to),
                Edge::Right => (f.w - dx..f.w, from..to),
                Edge::Top => (from..to, 0..dy),
                Edge::Bottom => (from..to, f.h - dy..f.h),
            };
            let (mut sum, mut count) = ([0u32; 3], 0u32);
            for y in ys {
                for p in f.rgb[(y * f.w + xs.start) * 3..(y * f.w + xs.end) * 3].chunks_exact(3) {
                    for c in 0..3 {
                        sum[c] += p[c] as u32 * p[c] as u32;
                    }
                    count += 1;
                }
            }
            // average the light, not the pixel values: thin white text on black still glows
            sum.map(|v| (v as f32 / count.max(1) as f32).sqrt())
        })
        .collect()
}

/// frames = [left monitor, right monitor] -> one colour per LED in wiring order.
pub fn screen_colors(frames: &[Frame; 2], s: &Settings) -> Vec<Rgb> {
    // (monitor, edge, zones run against the strip)
    const SIDES: [(usize, Edge, bool); 5] = [
        (1, Edge::Bottom, false),
        (1, Edge::Right, true),
        (1, Edge::Top, true),
        (0, Edge::Top, true),
        (0, Edge::Left, false),
    ];
    let mut out = Vec::with_capacity(LEDS);
    for (((mon, edge, reverse), n), [after, width]) in SIDES.into_iter().zip(s.segments()).zip(s.gaps) {
        if n == 0 {
            continue;
        }
        let mut zones = edge_colors(&frames[mon], edge, n + width, s.depth);
        if reverse {
            zones.reverse();
        }
        let after = after.min(n);
        zones.drain(after..after + width); // nothing lights the cable
        out.extend(zones);
    }
    out
}

pub fn grade(c: Rgb, saturation: f32) -> Rgb {
    let grey = (c[0] + c[1] + c[2]) / 3.0;
    c.map(|v| (grey + (v - grey) * saturation).clamp(0.0, 255.0))
}

/// Screen values -> LED bytes. LEDs are linear (so darks glow) and their white is blue.
pub fn correct(c: Rgb, gamma: f32, warmth: f32) -> [u8; 3] {
    let c = c.map(|v| v.clamp(0.0, 255.0));
    // one dimming factor per LED so hue survives; per-channel gamma left stray reds
    let level = (c[0].max(c[1]).max(c[2]) / 255.0).powf(gamma - 1.0);
    let out = [c[0] * level, c[1] * level * (1.0 - 0.25 * warmth), c[2] * level * (1.0 - 0.45 * warmth)];
    if out[0].max(out[1]).max(out[2]) < 8.0 {
        return [0; 3]; // too faint to mix a true colour
    }
    out.map(|v| v.round() as u8)
}

/// The Ambit serial protocol: AA 55 | cmd | length (big endian) | payload | 0D 0A.
pub fn frame(colors: &[[u8; 3]]) -> Vec<u8> {
    let mut out = vec![0xAA, 0x55, 0x01];
    out.extend(((colors.len() * 3 + 1) as u16).to_be_bytes());
    out.push(0);
    out.extend(colors.iter().flatten());
    out.extend([0x0D, 0x0A]);
    out
}

// ---- sound -------------------------------------------------------------------------------

pub const RATE: usize = 48000;
pub const BLOCK: usize = 1024;
const BANDS: [(f32, f32); 3] = [(30.0, 250.0), (250.0, 2000.0), (2000.0, 12000.0)];

#[derive(Clone, Copy, Default)]
pub struct Sound {
    pub level: f32,
    /// bass, mid, treble
    pub bands: [f32; 3],
    pub beat: f32,
    pub beats: u32,
}

pub struct Analyser {
    fft: Arc<dyn Fft<f32>>,
    peaks: [f32; 3],
    history: [f32; 43],
    filled: usize,
    previous: f32,
    since: u32,
    out: Sound,
}

impl Default for Analyser {
    fn default() -> Self {
        Analyser {
            fft: FftPlanner::new().plan_fft_forward(BLOCK),
            peaks: [1e-3; 3],
            history: [0.0; 43],
            filled: 0,
            previous: 0.0,
            since: 99,
            out: Sound::default(),
        }
    }
}

impl Analyser {
    /// One block of mono samples in, levels 0..1 (relative to the recent loudest) out.
    pub fn feed(&mut self, mono: &[f32]) -> Sound {
        let mut buf: Vec<Complex32> = (0..BLOCK)
            .map(|i| {
                let hann = 0.5 - 0.5 * (std::f32::consts::TAU * i as f32 / (BLOCK - 1) as f32).cos();
                Complex32::new(mono.get(i).copied().unwrap_or(0.0) * hann, 0.0)
            })
            .collect();
        self.fft.process(&mut buf);
        let mut raw = [0.0f32; 3];
        for (b, (lo, hi)) in BANDS.iter().enumerate() {
            let bin = |hz: f32| (hz * BLOCK as f32 / RATE as f32).ceil() as usize;
            raw[b] = buf[bin(*lo)..bin(*hi)]
                .iter()
                .map(|c| (c.norm() / (BLOCK as f32 / 4.0)).powi(2))
                .sum::<f32>()
                .sqrt();
            // auto gain: jump to a new peak, forget it slowly; the floor keeps hiss dark
            self.peaks[b] = raw[b].max(self.peaks[b] * 0.997).max(0.01);
            self.out.bands[b] = raw[b] / self.peaks[b];
        }
        let bands = self.out.bands;
        self.out.level = bands[0].max(bands[1]).max(bands[2]) * 0.4 + bands.iter().sum::<f32>() / 3.0 * 0.6;
        let bass = raw[0];
        let usual = if self.filled == 0 {
            0.0
        } else {
            self.history.iter().sum::<f32>() / self.filled as f32 // unfilled slots are 0
        };
        self.since += 1;
        if bass > self.previous && bass > 0.03 && bass > usual * 1.4 && self.since > 9 {
            self.out.beat = 1.0;
            self.out.beats += 1;
            self.since = 0;
        } else {
            self.out.beat *= 0.85;
        }
        self.previous = bass;
        self.history.rotate_left(1);
        self.history[42] = bass;
        self.filled = (self.filled + 1).min(43);
        self.out
    }
}

// ---- music styles ------------------------------------------------------------------------

/// Gradient through the palette; `at` wraps at 1.
fn blend(colours: &[Rgb], at: f32) -> Rgb {
    let x = at.rem_euclid(1.0) * colours.len() as f32;
    let i = x as usize % colours.len();
    let (a, b, f) = (colours[i], colours[(i + 1) % colours.len()], x.fract());
    [0, 1, 2].map(|c| a[c] * (1.0 - f) + b[c] * f)
}

#[derive(Default)]
pub struct Player {
    waves: Vec<(f32, u32)>,
    seen: u32,
    turn: f32,
    auto: usize,
    decided: f32,
    mark: u32,
}

impl Player {
    /// `pos` is each LED from (0,0) top left of the desk to (1,1) bottom right.
    pub fn render(&mut self, style: usize, colours: &[Rgb], now: f32, s: Sound, pos: &[(f32, f32)]) -> Vec<Rgb> {
        let mut style = style;
        if style == 0 {
            // Auto: re-decided every 8 s from the beat rate. Not genre detection.
            if self.auto == 0 || now - self.decided > 8.0 {
                let rate = s.beats.saturating_sub(self.mark) as f32 / 8.0;
                self.auto = if rate > 1.4 { 2 } else if rate > 0.7 { 1 } else { 3 };
                self.decided = now;
                self.mark = s.beats;
            }
            style = self.auto;
        }
        self.turn += 0.002 + 0.01 * s.level;
        if s.beats != self.seen {
            self.seen = s.beats;
            self.waves.push((now, s.beats));
        }
        self.waves.retain(|w| now - w.0 < 1.2);
        let scale = |c: Rgb, k: f32| c.map(|v| v * k);
        pos.iter()
            .map(|&(x, y)| {
                let out = (x - 0.5).abs() * 2.0;
                match style {
                    1 => scale(blend(colours, x * 0.35 + self.turn * 0.3), (0.15 + 0.7 * s.level + 0.4 * s.beat).min(1.0)),
                    2 => {
                        let mut c = scale(blend(colours, x * 0.25 + self.turn * 0.2), 0.08 + 0.2 * s.level);
                        for &(born, n) in &self.waves {
                            let age = now - born;
                            let ring = (-((out - age * 1.3) / 0.16).powi(2)).exp() * (1.0 - age / 1.2);
                            let wave = colours[n as usize % colours.len()];
                            c = [0, 1, 2].map(|i| c[i] + (wave[i] - c[i]) * ring);
                        }
                        c
                    }
                    3 => {
                        let [bass, mid, treble] = s.bands;
                        let energy = if out < 0.5 { bass + (mid - bass) * out * 2.0 } else { mid + (treble - mid) * (out - 0.5) * 2.0 };
                        scale(blend(colours, out * 0.75), 0.06 + 0.94 * energy.max(0.0).powf(1.5))
                    }
                    _ => {
                        let height = 1.0 - y;
                        scale(blend(colours, height * 0.75), ((s.level * 1.1 - height) * 6.0 + 0.5).clamp(0.0, 1.0))
                    }
                }
            })
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn solid(c: [u8; 3]) -> Frame {
        Frame { w: 240, h: 100, rgb: c.repeat(240 * 100) }
    }

    #[test]
    fn strip_starts_right_and_ends_left() {
        let out = screen_colors(&[solid([255, 0, 0]), solid([0, 0, 255])], &Settings::default());
        assert_eq!(out.len(), LEDS);
        assert_eq!(out[0], [0.0, 0.0, 255.0]);
        assert_eq!(out[LEDS - 1], [255.0, 0.0, 0.0]);
    }

    #[test]
    fn nothing_samples_under_a_cable() {
        let mut left = solid([0, 0, 0]);
        for y in 0..100 {
            left.rgb[(y * 240 + 80) * 3..(y * 240 + 160) * 3].fill(9);
        }
        let s = Settings { counts: [0, 0, 0, 40], gaps: [[0, 0], [0, 0], [0, 0], [20, 20], [0, 0]], ..Default::default() };
        assert!(screen_colors(&[left, solid([0, 0, 0])], &s)[..40].iter().all(|c| *c == [0.0; 3]));
    }

    #[test]
    fn frame_matches_captured_ambit_header() {
        let f = frame(&[[0; 3]; LEDS]);
        assert_eq!(f[..6], [0xAA, 0x55, 0x01, 0x01, 0x69, 0x00]);
        assert_eq!(f.len(), 368);
    }

    #[test]
    fn dark_screen_is_off_and_never_a_lone_channel() {
        assert_eq!(correct([27.0, 25.0, 26.0], 1.8, 0.6), [0; 3]);
        for v in 0..256 {
            let [r, g, b] = correct([v as f32; 3], 1.8, 0.6);
            assert!((r, g, b) == (0, 0, 0) || (r > g && g > b && b > 0));
        }
    }

    #[test]
    fn white_text_on_black_still_glows() {
        let mut f = solid([0, 0, 0]);
        for x in (0..240).step_by(12) {
            f.rgb[x * 3..(x + 1) * 3].fill(255); // one pixel in twelve on the top row
        }
        let c = edge_colors(&f, Edge::Top, 1, 0.01)[0];
        let [r, g, b] = correct(c, 1.8, 0.6);
        assert!(r > 10 && r < 80 && g > 0 && b > 0, "{r} {g} {b}");
    }

    #[test]
    fn hears_bass_and_treble() {
        let tone = |hz: f32| -> Vec<f32> { (0..BLOCK).map(|i| 0.5 * (std::f32::consts::TAU * hz * i as f32 / RATE as f32).sin()).collect() };
        let mut ears = Analyser::default();
        for _ in 0..20 {
            assert_eq!(ears.feed(&[0.0; BLOCK]).beats, 0);
        }
        let hit = ears.feed(&tone(80.0));
        assert!(hit.beats == 1 && hit.bands[0] > 0.9 && hit.bands[2] < 0.1);
        assert!(Analyser::default().feed(&tone(6000.0)).bands[2] > 0.9);
    }

    #[test]
    fn every_style_stays_in_range() {
        let s = Settings::default();
        let desk: Vec<_> = positions(&s).iter().map(|&(x, y)| (x / 800.0, y / 260.0)).collect();
        assert_eq!(desk.len(), LEDS);
        let colours: Vec<Rgb> = PALETTES[1].1.iter().map(|&c| rgb(c)).collect();
        let loud = Sound { level: 1.0, bands: [1.0; 3], beat: 1.0, beats: 1 };
        for style in 0..STYLES.len() {
            let frame = Player::default().render(style, &colours, 1.0, loud, &desk);
            assert_eq!(frame.len(), LEDS);
            assert!(frame.iter().flatten().all(|v| (0.0..=255.0).contains(v)), "style {style}");
        }
    }

    #[test]
    fn bad_settings_are_repaired() {
        let s = Settings { brightness: 9.0, counts: [120, 1, 0, 0], palette: 99, ..Default::default() }.sane();
        assert_eq!((s.brightness, s.counts, s.palette), (1.0, Settings::default().counts, 4));
    }
}
