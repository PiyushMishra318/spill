# Spill

**Makes the light strip behind your two monitors match what's on screen, or move with your music.**

![Spill cycling through its modes](docs/demo.gif)

*The picture above is the app itself, showing two made-up wallpapers. The dots are the lights.*

## Will it work for me?

You need all of these:

- A **Windows 10 or 11** computer.
- A **120-light USB strip** of the kind that comes with the **Ambit** app.
- **Two monitors side by side**, with the strip stuck on the back like this (seen from the front):

```
     ◄───────── 4 ──────────      ◄───────── 3 ──────────
   ┌────────────────────────┐   ┌────────────────────────┐ ▲
   │                        │   │                        │ │
 5 │      left monitor      │   │     right monitor      │ │ 2
 ▼ │                        │   │                        │ │
   └────────────────────────┘   └────────────────────────┘
                                  ──────────── 1 ─────────►
                                  start: the USB end
```

With one monitor, or a different strip or wiring, it will not look right.

## Install

1. Go to the **[latest release](https://github.com/PiyushMishra318/spill/releases/latest)**.
2. Click **Spill-Setup.exe** to download it.
3. Open the downloaded file. Windows may say **"Windows protected your PC"** because the app is new
   and unsigned. Click **More info**, then **Run anyway**.
4. Click **Next** until it finishes. Leave **Start Spill when I sign in** ticked if you want it always on.

No administrator password is needed, and there is nothing else to install.

## First time

1. **Quit the Ambit app** if you have it: right-click its icon near the clock and choose quit.
   Only one program can control the lights at a time.
2. Plug in the light strip's USB cable.
3. Open **Spill** from the Start menu.
4. Click **Line up corners**. Each side of your strip lights up in its own colour. Change the numbers
   until each white light sits just past a corner. Then click **Done lining up**. You only do this once.

## Using it

| Choose | What the lights do |
|---|---|
| **Screen** | Match the colours around the edges of your screens |
| **Screen + music** | Match the screen, and get brighter and dimmer with the sound |
| **Music** | Dance to whatever your computer is playing. Pick a style and a set of colours |
| **Colour** | Stay one colour |
| **Off** | Switch off |

Closing the window does **not** stop Spill. It keeps going as a small icon near the clock
(you may have to click the **^** arrow to see it). Right-click that icon to change mode or to quit.

The lights go out by themselves when your screens turn off or the PC goes to sleep.

The settings are already chosen for you. If you want to fiddle, click **Advanced**;
**Use recommended settings** puts everything back.

## If something is wrong

Open Spill and click **Help**. It checks the lights, screens and sound and says what to do.
**Flash the lights** tests the strip, and **Copy report** gives you something to send to whoever is helping.

| Problem | What to try |
|---|---|
| "Another app is using the lights" | Quit Ambit from the icons near the clock |
| "Can't find the lights" | Unplug the USB cable and plug it back in, or try another USB port. If Windows still doesn't recognise it, run Windows Update |
| Colours appear on the wrong side | Use **Line up corners** |
| Lights move before you hear the sound (Bluetooth headphones) | **Advanced** → raise **Delay lights for Bluetooth audio** |
| Lights are off on a mostly black screen | That is normal: a dark screen gives little light |

## Privacy

Spill looks at your screens and listens to your computer's sound only to work out light colours.
Nothing is recorded, saved or sent anywhere. It never uses your microphone.

## Uninstall

Windows **Settings** → **Apps** → **Installed apps** → **Spill** → **Uninstall**.

---

## Make it your own

**Forks are very welcome.** Different strip, one monitor, three monitors, new effects: press **Fork**
and change whatever you like, under the [MIT licence](LICENSE).

This project does **not accept pull requests** or other contributions back. Please keep your changes
in your fork.

## For programmers

Rust with a Slint interface. You need Rust and the Visual Studio C++ build tools.

```powershell
cargo test --release
cargo build --release
```

Pushing a tag such as `v1.0.1` builds the installer and publishes a release.
Hardware, protocol and design notes are in [docs/knowledge.md](docs/knowledge.md).

Spill is not made by or affiliated with the makers of Ambit.
