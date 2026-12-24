"""dual-ambient: native Windows app for screen-synced lights across two monitors.

  python app.py [--tray] [--autostart on|off] [--shot FILE]
"""
import sys
import winreg
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QRadialGradient
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QColorDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QSlider,
                               QSpinBox, QSystemTrayIcon, QVBoxLayout, QWidget)

import engine as core
import lights

NAME = "dual-ambient"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
MODES = [("sync", "Sync with screens"), ("solid", "One colour"), ("off", "Off")]
SLIDERS = [("brightness", "Brightness", ("sync", "solid")), ("smoothing", "Smoothing", ("sync",)),
           ("saturation", "Colour strength", ("sync",)), ("depth", "Screen edge depth", ("sync",)),
           ("gamma", "Deeper darks", ("sync", "solid")), ("warmth", "Warmer white", ("sync", "solid"))]
SIDES = ["Right monitor, bottom", "Right monitor, right side", "Right monitor, top",
         "Left monitor, top", "Left monitor, left side"]

STYLE = """
QWidget { background:#15171b; color:#eceae6; font:10pt "Segoe UI Variable Text","Segoe UI"; }
QLabel#title { font:600 17pt "Segoe UI Variable Display","Segoe UI"; }
QLabel#muted, QLabel#value { color:#a3a9b3; }
QLabel#warn { color:#ffc46b; }
QPushButton { background:#23262d; border:1px solid #3a3f49; border-radius:6px; padding:7px 16px; }
QPushButton:hover { background:#2d313a; }
QPushButton:pressed { background:#1c1f25; }
QPushButton:focus { border-color:#eceae6; }
QPushButton#mode { border-radius:0; margin:0; min-width:150px; font-weight:600; }
QPushButton#mode[edge="first"] { border-top-left-radius:6px; border-bottom-left-radius:6px; }
QPushButton#mode[edge="last"] { border-top-right-radius:6px; border-bottom-right-radius:6px; }
QPushButton#mode:checked { background:#eceae6; color:#15171b; }
QSlider::groove:horizontal { height:4px; background:#3a3f49; border-radius:2px; }
QSlider::sub-page:horizontal { background:#eceae6; border-radius:2px; }
QSlider::handle:horizontal { background:#eceae6; width:14px; margin:-5px 0; border-radius:7px; }
QSlider::handle:horizontal:focus { border:3px solid #6ea8ff; }
QSpinBox { background:#23262d; border:1px solid #3a3f49; border-radius:4px; padding:3px 6px; }
QSpinBox:focus { border-color:#eceae6; }
QSpinBox:disabled { color:#6d737d; }
QFrame#rule { background:#2b2f37; max-height:1px; }
"""


def command():
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return f'"{exe}" --tray'
    return f'"{exe.with_name("pythonw.exe")}" "{Path(__file__).resolve()}" --tray'


def autostart(enable=None):
    """Read, or set then read, whether the app starts when you sign in."""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                        winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        if enable:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, command())
        elif enable is not None:
            try:
                winreg.DeleteValue(key, NAME)
            except FileNotFoundError:
                pass
        try:
            winreg.QueryValueEx(key, NAME)
            return True
        except FileNotFoundError:
            return False


def app_icon():
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    for x, color in ((3, "#36c5ff"), (34, "#ff7a45")):
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(x, 14, 27, 34), 5, 5)
    p.end()
    return QIcon(pix)


class Desk(QWidget):
    """The two monitors, with every LED where it sits on the strip."""
    # wiring segment -> line on an 800x260 drawing
    LINES = [(408, 244, 768, 244), (784, 228, 784, 32), (768, 16, 408, 16),
             (392, 16, 32, 16), (16, 32, 16, 228)]

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.setMinimumSize(720, 234)
        self.setAccessibleName("Preview of your two monitors and the colour of every light")

    def dots(self):
        s = self.engine.settings
        for (x1, y1, x2, y2), n, (after, width) in zip(self.LINES, core.segment_counts(s), s["gaps"]):
            for i in range(n):
                t = (i + 0.5 + (width if i >= after else 0)) / (n + width)
                yield QPointF(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        scale = min(self.width() / 800, self.height() / 260)
        p.translate((self.width() - 800 * scale) / 2, (self.height() - 260 * scale) / 2)
        p.scale(scale, scale)
        p.setPen(Qt.NoPen)
        dots = list(zip(self.dots(), self.engine.colors))
        for centre, rgb in dots:  # the glow on the wall, under the screens
            glow = QRadialGradient(centre, 20)
            glow.setColorAt(0, QColor(*rgb, 110))
            glow.setColorAt(1, QColor(*rgb, 0))
            p.setBrush(glow)
            p.drawEllipse(centre, 20, 20)
        for x, label in ((30, "Left monitor"), (404, "Right monitor")):
            screen = QRectF(x, 30, 366, 200)
            p.setBrush(QColor("#22252c"))
            p.drawRoundedRect(screen, 5, 5)
            p.setPen(QColor("#a3a9b3"))
            p.drawText(screen, Qt.AlignCenter, label)
            p.setPen(Qt.NoPen)
        p.setPen(QColor("#5a616e"))  # keeps a dark or unlit LED visible
        for centre, rgb in dots:
            p.setBrush(QColor(*rgb) if any(rgb) else QColor("#3a3f49"))
            p.drawEllipse(centre, 4, 4)


class Window(QWidget):
    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.setWindowTitle(NAME)
        self.setWindowIcon(app_icon())
        s = engine.settings
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        head = QHBoxLayout()
        title = QLabel(NAME)
        title.setObjectName("title")
        self.status = QLabel()
        head.addWidget(title)
        head.addStretch()
        head.addWidget(self.status)
        root.addLayout(head)

        self.desk = Desk(engine)
        root.addWidget(self.desk, 1)

        modes = QHBoxLayout()
        modes.setSpacing(0)
        self.modes = QButtonGroup(self)
        for i, (key, text) in enumerate(MODES):
            b = QPushButton(text)
            b.setObjectName("mode")
            b.setProperty("edge", "first" if i == 0 else "last" if i == len(MODES) - 1 else "")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.set_mode(k))
            self.modes.addButton(b, i)
            modes.addWidget(b)
        modes.addStretch()
        self.colour = QPushButton("Choose colour")
        self.colour.clicked.connect(self.pick_colour)
        modes.addWidget(self.colour)
        root.addLayout(modes)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        self.rows = []
        for row, (key, text, when) in enumerate(SLIDERS):
            low, high = core.RANGES[key]
            label, value, slider = QLabel(text), QLabel(), QSlider(Qt.Horizontal)
            value.setObjectName("value")
            value.setMinimumWidth(44)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            slider.setRange(round(low * 100), round(high * 100))
            slider.setValue(round(s[key] * 100))
            slider.setAccessibleName(text)
            value.setText(f"{slider.value()}%")
            slider.valueChanged.connect(
                lambda v, k=key, out=value: (out.setText(f"{v}%"), self.engine.update({k: v / 100})))
            for col, w in enumerate((label, slider, value)):
                grid.addWidget(w, row, col)
            self.rows.append((when, (label, slider, value)))
        root.addLayout(grid)

        rule = QFrame()
        rule.setObjectName("rule")
        root.addWidget(rule)
        foot = QHBoxLayout()
        boot = QCheckBox("Start when I sign in")
        boot.setChecked(autostart())
        boot.toggled.connect(autostart)
        self.align = QPushButton("Line up corners")
        self.align.setCheckable(True)
        self.align.toggled.connect(self.set_aligning)
        foot.addWidget(boot)
        foot.addStretch()
        foot.addWidget(self.align)
        root.addLayout(foot)
        root.addWidget(self.corner_panel())

        self.mode = s["mode"]
        self.show_mode()
        timer = QTimer(self)
        timer.timeout.connect(self.tick)
        timer.start(66)

    def corner_panel(self):
        self.panel = QWidget()
        grid = QGridLayout(self.panel)
        grid.setContentsMargins(0, 0, 0, 0)
        hint = QLabel("Each side has its own colour. Change the numbers until every white "
                      "light sits just past a corner, or where the monitors meet.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        grid.addWidget(hint, 0, 0, 1, 5)
        for col, text in enumerate(("Side", "LEDs", "Cable after", "Cable width"), 1):
            grid.addWidget(QLabel(text), 1, col)
        self.counts, self.gaps = [], []
        for i, side in enumerate(SIDES):
            swatch = QLabel()
            swatch.setFixedSize(12, 12)
            swatch.setStyleSheet(f"background:{QColor(*core.CALIBRATION[i]).name()};border-radius:3px")
            grid.addWidget(swatch, i + 2, 0)
            grid.addWidget(QLabel(side), i + 2, 1)
            boxes = []
            for col, (value, what) in enumerate(zip(
                    [core.segment_counts(self.engine.settings)[i], *self.engine.settings["gaps"][i]],
                    ("LEDs", "cable after", "cable width"))):
                box = QSpinBox()
                box.setRange(0, lights.LEDS)
                box.setValue(value)
                box.setAccessibleName(f"{side}, {what}")
                grid.addWidget(box, i + 2, col + 2)
                boxes.append(box)
            self.counts.append(boxes[0])
            self.gaps.append(boxes[1:])
        self.counts[-1].setEnabled(False)  # whatever is left of the strip
        for box in self.counts[:-1] + [b for pair in self.gaps for b in pair]:
            box.valueChanged.connect(self.save_corners)
        self.panel.hide()
        return self.panel

    def save_corners(self):
        self.engine.update({"counts": [b.value() for b in self.counts[:-1]],
                            "gaps": [[a.value(), w.value()] for a, w in self.gaps]})
        self.counts[-1].setValue(core.segment_counts(self.engine.settings)[-1])

    def set_aligning(self, on):
        self.panel.setVisible(on)
        self.align.setText("Done lining up" if on else "Line up corners")
        self.engine.update({"mode": "calibrate" if on else self.mode})
        self.adjustSize()

    def set_mode(self, mode):
        self.mode = mode
        self.align.setChecked(False)
        self.engine.update({"mode": mode})
        self.show_mode()

    def show_mode(self):
        keys = [k for k, _ in MODES]
        self.modes.button(keys.index(self.mode) if self.mode in keys else 0).setChecked(True)
        self.colour.setVisible(self.mode == "solid")
        for when, widgets in self.rows:
            for w in widgets:
                w.setEnabled(self.mode in when)

    def pick_colour(self):
        colour = QColorDialog.getColor(QColor(self.engine.settings["color"]), self, "Light colour")
        if colour.isValid():
            self.engine.update({"color": colour.name()})

    def tick(self):
        if not self.isVisible():
            return
        ok = self.engine.status == "Connected"
        self.status.setText("Lights connected" if ok else self.engine.status)
        name = "muted" if ok else "warn"
        if self.status.objectName() != name:
            self.status.setObjectName(name)
            self.status.style().polish(self.status)
        self.desk.update()

    def open(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):  # closing keeps the lights running in the tray
        self.align.setChecked(False)
        event.ignore()
        self.hide()


def main():
    args = sys.argv[1:]
    if "--autostart" in args:
        print("start when signed in:", autostart(args[args.index("--autostart") + 1] == "on"))
        return
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setQuitOnLastWindowClosed(False)

    other = QLocalSocket()
    other.connectToServer(NAME)
    if other.waitForConnected(200):
        return  # already running; connecting is enough to bring its window up

    engine = core.Engine()
    window = Window(engine)
    server = QLocalServer()
    server.listen(NAME)
    server.newConnection.connect(window.open)

    tray = QSystemTrayIcon(app_icon())
    tray.setToolTip(NAME)
    menu = QMenu()
    menu.addAction("Open", window.open)
    menu.addSeparator()
    for key, text in MODES:
        menu.addAction(text, lambda k=key: window.set_mode(k))
    menu.addSeparator()
    menu.addAction("Turn off lights and quit", app.quit)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda why: window.open() if why == QSystemTrayIcon.Trigger else None)
    tray.show()

    engine.start()
    if "--tray" not in args:
        window.open()
    if "--shot" in args:  # save a picture of the window, for checking the design
        target = args[args.index("--shot") + 1]
        QTimer.singleShot(1500, lambda: (window.grab().save(target), app.quit()))
    app.exec()
    engine.stop.set()
    engine.join(timeout=3)


if __name__ == "__main__":
    main()
