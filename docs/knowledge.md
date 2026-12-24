# What Spill is built on

## Hardware (this desk)
- 120-LED strip on a CH340 USB serial adapter, COM3, 460800 baud. Ships with the "Ambit" app (`F:\Ambit`).
- Wiring order: right monitor bottom, right side (upwards), right top, left top (both leftwards), left side (downwards). No bottom strip on the left monitor.
- Cables interrupt both top runs; those stretches of screen have no LED.
- Screens: two 1920x1080, left at x = -1920, primary on the right.

## Protocol (captured from Ambit by hooking its WriteFile calls)
`AA 55 | cmd | length (2 bytes, big endian) | payload | 0D 0A`

| cmd | payload | meaning |
|-----|---------|---------|
| 00 | none | device info (reply is 13 bytes) |
| 01 | `00` + 120 x RGB | set all LEDs |

The controller sends short acks; discard them. Adalight and Skydimo framing do **not** work.

## Colour
- Average screen edges as light (root mean square), so thin bright text still counts.
- LEDs are far more linear than screens: dim by overall level (gamma 1.8), never per channel,
  otherwise near-black rounds to stray reds. Below 8/255 switch the LED off.
- The strip's white is blue: scale green and blue down ("warmth").

## Sound
- WASAPI loopback of the default output; follows device changes. Silence sends no packets.
- Bands 30-250, 250-2000, 2000-12000 Hz with per-band auto gain (instant rise, slow fall).
- Beat = rising bass 1.4x above its ~0.9 s average, at most ~5 a second.
- Bluetooth headphones play late; the "delay" setting holds the lights back.

## Other apps looked at
- Ambit: screen, game, scene and music modes; music has six genre presets with fixed colours. Syncs one screen.
- Govee Desktop: screen and music modes. Hue Sync: content modes plus intensity levels.
- SignalRGB: screen ambience is a paid feature. HyperHDR: open source, TV-oriented.

Spill's take: the window is the desk itself (live screens with the real LED colours around them),
five modes, and every slider kept behind "Advanced".

## Not done
- Ambit's game and scene modes.
- "Auto" music style goes by beat rate; it does not recognise genres.
- More than two monitors, or a different strip length or port, need code changes.
