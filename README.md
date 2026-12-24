# dual-ambient

Screen-synced monitor lights across two monitors, mapping any light zone to any edge of either screen.

Status: proof of concept. See `poc/`.

```
pip install pyserial mss numpy
python poc/capture.py          # capture speed test
python poc/probe.py query      # identify the controller (quit Ambit first)
```
