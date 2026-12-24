# Spill

Light that spills off your screens and music, across two monitors. A small native Windows app (Rust)
for a 120-LED serial strip, replacing Ambit.

```powershell
cargo test --release
cargo build --release
.\install.ps1        # copies to dist\, starts it, and runs it at sign-in
```

- **Screen**, **Screen + music**, **Music**, **Colour**, **Off**. Sliders live under **Advanced**.
- **Line up corners** sets how many LEDs each side has and where cables interrupt it.
- Closing the window keeps it running in the tray.
- Quit Ambit first: only one program can use the lights.
- Settings: `%USERPROFILE%\.spill.json`.

Hardware, protocol and design notes: [docs/knowledge.md](docs/knowledge.md).
