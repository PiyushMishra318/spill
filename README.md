# dual-ambient

Native Windows app that syncs one monitor light strip across two monitors.
Replaces the Ambit app for a 120-LED strip on a CH340 serial controller (COM3).

```
pip install -r requirements.txt pyinstaller
python test_app.py     # checks
python app.py          # run from source
python build.py        # dist/dual-ambient/dual-ambient.exe
```

- Closing the window keeps the lights running; the tray icon opens or quits it.
- "Start when I sign in" adds it to your startup apps.
- "Line up corners" sets how many LEDs each side has and where cables interrupt it.
- Quit Ambit first: only one program can use the lights.
- Settings are kept in `~/.dual-ambient.json`.

`poc/` holds the experiments that found the protocol (documented in `lights.py`).
