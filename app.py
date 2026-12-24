"""dual-ambient: native Windows app for screen- and music-synced lights across two monitors.

  python app.py [--tray] [--autostart on|off] [--shot FILE [mode] [advanced]]
"""
import ctypes
import sys
import winreg
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QColorDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QSlider,
                               QSpinBox, QSystemTrayIcon, QVBoxLayout, QWidget)

import effects
import engine as core
import lights

NAME = "dual-ambient"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
MODES = [("sync", "Screen", "Lights follow the edges of both screens."),
         ("both", "Screen + music", "Screen colours, brightening and dipping with the sound."),
         ("music", "Music", ""),
         ("solid", "Colour", ""),
         ("off", "Off", "The lights are off.")]
SWATCHES = ["#ff8a3d", "#ffd7a8", "#ffffff", "#ff2d55", "#8a3dff", "#2f6bff", "#00c2a8", "#39c639"]
SLIDERS = [("brightness", "Brightness", ("sync", "both", "music", "solid")),
           ("reaction", "How much the music moves it", ("both",)),
           ("delay", "Delay lights for Bluetooth audio", ("both", "music")),
           ("smoothing", "Smoothing", ("sync", "both")),
           ("saturation", "Colour strength", ("sync", "both")),
           ("depth", "How far into the screen to look", ("sync", "both")),
           ("gamma", "Deeper darks", ("sync", "both", "music", "solid")),
           ("warmth", "Warmer white", ("sync", "both", "music", "solid"))]
SIDES = ["Right monitor, bottom", "Right monitor, right side", "Right monitor, top",
         "Left monitor, top", "Left monitor, left side"]

INK, MUTED, BG, RAISED, LINE = "#eef0f4", "#9aa3b2", "#0f1116", "#1a1d25", "#2a2f3a"
STYLE = f"""
QWidget {{ background:{BG}; color:{INK}; font:10pt "Segoe UI Variable Text","Segoe UI"; }}
QLabel {{ background:transparent; }}
QLabel#muted, QLabel#value {{ color:{MUTED}; }}
QPushButton {{ background:{RAISED}; border:1px solid transparent; border-radius:8px; padding:8px 14px; }}
QPushButton:hover {{ background:#232733; }}
QPushButton:pressed {{ background:#14171d; padding:9px 14px 7px 14px; }}
QPushButton:focus {{ border-color:#7fb0ff; }}
QPushButton:checked {{ border-color:{INK}; background:#262b37; }}
QFrame#modes {{ background:{RAISED}; border-radius:14px; }}
QFrame#pill {{ background:{INK}; border-radius:10px; }}
QPushButton#mode {{ background:transparent; border-radius:10px; padding:10px 6px; font-weight:600; }}
QPushButton#mode:hover:!checked {{ background:rgba(255,255,255,18); }}
QPushButton#mode:checked {{ color:{BG}; border-color:transparent; }}
QPushButton#mode:focus {{ border-color:#7fb0ff; }}
QPushButton#quiet {{ background:transparent; color:{MUTED}; }}
QPushButton#quiet:hover {{ color:{INK}; background:{RAISED}; }}
QPushButton#quiet:checked {{ color:{INK}; border-color:{LINE}; }}
QCheckBox {{ color:{MUTED}; spacing:8px; }}
QSlider::groove:horizontal {{ height:4px; background:{LINE}; border-radius:2px; }}
QSlider::sub-page:horizontal {{ background:{INK}; border-radius:2px; }}
QSlider::handle:horizontal {{ background:{INK}; width:16px; margin:-6px 0; border-radius:8px; }}
QSlider::handle:horizontal:focus {{ border:3px solid #7fb0ff; }}
QSpinBox {{ background:{RAISED}; border:1px solid {LINE}; border-radius:6px; padding:3px 6px; }}
QSpinBox:focus {{ border-color:#7fb0ff; }}
QSpinBox:disabled {{ color:#6d737d; }}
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


def animations_on():
    """Windows' "Animation effects" accessibility switch."""
    value = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(value), 0)
    return bool(value.value)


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


def mode_icon(key):
    """Line icons on a 24 grid; light when idle, dark on the selected pill."""
    icon = QIcon()
    for state, colour in ((QIcon.Off, INK), (QIcon.On, BG)):
        pix = QPixmap(48, 48)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(2, 2)
        p.setPen(QPen(QColor(colour), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        if key in ("sync", "both"):
            p.drawRoundedRect(QRectF(3, 4, 18, 12), 2, 2)
            p.drawLine(9, 20, 15, 20)
        if key == "both":
            for x, h in ((8, 2), (12, 5), (16, 3)):
                p.drawLine(QPointF(x, 10 - h / 2), QPointF(x, 10 + h / 2))
        if key == "music":
            for x, h in ((4, 6), (9, 16), (14, 10), (19, 13)):
                p.drawLine(QPointF(x, 12 - h / 2), QPointF(x, 12 + h / 2))
        if key == "solid":
            p.drawEllipse(QPointF(12, 12), 8, 8)
            p.setBrush(QColor(colour))
            p.drawEllipse(QPointF(12, 12), 3, 3)
        if key == "off":
            p.drawArc(QRectF(4, 5, 16, 16), 125 * 16, 290 * 16)
            p.drawLine(12, 3, 12, 11)
        p.end()
        icon.addPixmap(pix, QIcon.Normal, state)
    return icon


def chip_icon(colours):
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    fill = QLinearGradient(0, 0, 64, 64)
    for i, c in enumerate(colours):
        fill.setColorAt(i / max(1, len(colours) - 1), QColor(c))
    p.setPen(Qt.NoPen)
    p.setBrush(fill)
    p.drawEllipse(4, 4, 56, 56)
    p.end()
    return QIcon(pix)


class Stage(QWidget):
    """A dark wall with your two monitors on it, lit exactly as the strip is."""

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.setMinimumSize(880, 360)
        self.setAccessibleName("Live preview of both screens and the colour of every light")

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#050609"))
        e = self.engine
        ok = e.status == "Connected"
        p.setPen(QColor(MUTED if ok else "#ffc46b"))
        status = "Lights connected" if ok else e.status
        if e.settings["mode"] in ("music", "both"):
            status = e.ears.error or (f"Listening to {e.ears.device}" if ok else status)
        p.drawText(QRectF(20, self.height() - 34, self.width() - 40, 22), Qt.AlignCenter, status)

        scale = min(self.width() / 880, (self.height() - 30) / 320)
        p.translate((self.width() - 800 * scale) / 2, (self.height() - 30 - 260 * scale) / 2)
        p.scale(scale, scale)
        dots = list(zip(core.led_positions(e.settings), e.colors))
        p.setPen(Qt.NoPen)
        p.setCompositionMode(QPainter.CompositionMode_Plus)  # light adds up on a dark wall
        for (x, y), rgb in dots:
            if any(rgb):
                glow = QRadialGradient(x, y, 62)
                glow.setColorAt(0, QColor(*rgb, 62))
                glow.setColorAt(0.45, QColor(*rgb, 22))
                glow.setColorAt(1, QColor(*rgb, 0))
                p.setBrush(glow)
                p.drawEllipse(QPointF(x, y), 62, 62)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)

        for i, x in enumerate((30, 404)):
            screen = QRectF(x, 30, 366, 200)
            shape = QPainterPath()
            shape.addRoundedRect(screen, 7, 7)
            p.fillPath(shape, QColor("#171a21"))
            if e.frames is not None:
                image = np.ascontiguousarray(e.frames[i][::2, ::2])
                h, w = image.shape[:2]
                p.save()
                p.setClipPath(shape)
                p.drawImage(screen, QImage(image.data, w, h, 3 * w, QImage.Format_RGB888))
                p.restore()
            p.setPen(QPen(QColor("#3a404d"), 2))
            p.drawPath(shape)
            p.setPen(Qt.NoPen)
        for (x, y), rgb in dots:
            p.setBrush(QColor(*rgb) if any(rgb) else QColor("#2c313c"))
            p.drawEllipse(QPointF(x, y), 3.4, 3.4)

        if e.settings["mode"] in ("music", "both"):  # proof that it can hear
            for i, key in enumerate(("bass", "mid", "treble")):
                height = 3 + 22 * e.sound[key]
                p.setBrush(QColor(INK))
                p.drawRoundedRect(QRectF(388 + i * 9, 262 - height, 6, height), 2, 2)


class ModeBar(QFrame):
    """Five buttons with a highlight that slides to the chosen one."""

    def __init__(self, choose):
        super().__init__()
        self.setObjectName("modes")
        self.pill = QFrame(self)
        self.pill.setObjectName("pill")
        self.slide = QPropertyAnimation(self.pill, b"geometry", self)
        self.slide.setDuration(180)
        self.slide.setEasingCurve(QEasingCurve.OutQuint)
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(4)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for key, text, _ in MODES:
            b = QPushButton(mode_icon(key), text)
            b.setObjectName("mode")
            b.setCheckable(True)
            b.setIconSize(QSize(20, 20))
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: choose(k))
            self.group.addButton(b)
            row.addWidget(b, 1)
            self.buttons[key] = b

    def select(self, key, animate=True):
        button = self.buttons[key]
        button.setChecked(True)
        self.slide.stop()
        if animate and self.isVisible() and animations_on():
            self.slide.setStartValue(self.pill.geometry())
            self.slide.setEndValue(button.geometry())
            self.slide.start()
        else:
            self.pill.setGeometry(button.geometry())
        self.pill.lower()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        checked = self.group.checkedButton()
        if checked:
            self.pill.setGeometry(checked.geometry())
            self.pill.lower()


def chips(items, current, choose, label):
    """A row of pick-one buttons: items are (key, text, icon or None)."""
    row = QHBoxLayout()
    row.setSpacing(8)
    group = QButtonGroup()
    buttons = {}
    for key, text, icon in items:
        b = QPushButton(text)
        if icon:
            b.setIcon(icon)
            b.setIconSize(QSize(20, 20))
        b.setCheckable(True)
        b.setChecked(key == current)
        b.setCursor(Qt.PointingHandCursor)
        b.setAccessibleName(f"{label}: {text or key}")
        b.clicked.connect(lambda _=False, k=key: choose(k))
        group.addButton(b)
        row.addWidget(b)
        buttons[key] = b
    return row, group, buttons


class Window(QWidget):
    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.setWindowTitle(NAME)
        self.setWindowIcon(app_icon())
        dark = ctypes.c_int(1)  # dark title bar
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(int(self.winId())), 20, ctypes.byref(dark), 4)
        s = engine.settings
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.stage = Stage(engine)
        root.addWidget(self.stage, 1)

        body = QVBoxLayout()
        body.setContentsMargins(24, 16, 24, 16)
        body.setSpacing(14)
        root.addLayout(body)
        self.bar = ModeBar(self.set_mode)
        body.addWidget(self.bar)
        body.addWidget(self.options_music())
        body.addWidget(self.options_colour())
        self.about = QLabel()
        self.about.setObjectName("muted")
        self.about.setAlignment(Qt.AlignCenter)
        self.about.setMinimumHeight(34)
        body.addWidget(self.about)

        foot = QHBoxLayout()
        boot = QCheckBox("Start when I sign in")
        boot.setChecked(autostart())
        boot.toggled.connect(autostart)
        self.align = QPushButton("Line up corners")
        self.more = QPushButton("Advanced")
        for b in (self.align, self.more):
            b.setObjectName("quiet")
            b.setCheckable(True)
        self.align.toggled.connect(self.set_aligning)
        self.more.toggled.connect(self.show_advanced)
        foot.addWidget(boot)
        foot.addStretch()
        foot.addWidget(self.align)
        foot.addWidget(self.more)
        body.addLayout(foot)
        body.addWidget(self.advanced_panel())
        body.addWidget(self.corner_panel())

        self.mode = s["mode"] if s["mode"] != "calibrate" else "sync"
        self.show_mode(animate=False)
        timer = QTimer(self)
        timer.timeout.connect(self.tick)
        timer.start(40)

    # --- option rows -------------------------------------------------------------------
    def options_music(self):
        self.music = QWidget()
        box = QVBoxLayout(self.music)
        box.setContentsMargins(0, 0, 0, 0)
        styles, self.style_group, _ = chips(
            [(k, name, None) for k, (name, _) in effects.STYLES.items()],
            self.engine.settings["style"], self.set_style, "Style")
        colours, self.palette_group, _ = chips(
            [(k, name, chip_icon(c or ["#36c5ff", "#ff7a45"]))
             for k, (name, c) in effects.PALETTES.items()],
            self.engine.settings["palette"],
            lambda k: self.engine.update({"palette": k}), "Colours")
        for row in (styles, colours):
            row.setAlignment(Qt.AlignCenter)
            box.addLayout(row)
        return self.music

    def options_colour(self):
        self.colour = QWidget()
        row, self.swatch_group, _ = chips(
            [(c, "", chip_icon([c])) for c in SWATCHES], self.engine.settings["color"],
            lambda c: self.engine.update({"color": c}), "Colour")
        row.setAlignment(Qt.AlignCenter)
        custom = QPushButton("Other colour")
        custom.clicked.connect(self.pick_colour)
        row.addWidget(custom)
        self.colour.setLayout(row)
        return self.colour

    def advanced_panel(self):
        self.advanced = QWidget()
        grid = QGridLayout(self.advanced)
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(14)
        self.rows = {}
        for row, (key, text, when) in enumerate(SLIDERS):
            low, high = core.RANGES[key]
            label, value, slider = QLabel(text), QLabel(), QSlider(Qt.Horizontal)
            value.setObjectName("value")
            value.setMinimumWidth(56)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            slider.setRange(round(low * 100), round(high * 100))
            slider.setAccessibleName(text)
            slider.valueChanged.connect(
                lambda v, k=key, out=value: (out.setText(self.readout(k, v)),
                                             self.engine.update({k: v / 100})))
            slider.setValue(round(self.engine.settings[key] * 100))
            value.setText(self.readout(key, slider.value()))
            for col, w in enumerate((label, slider, value)):
                grid.addWidget(w, row, col)
            self.rows[key] = (when, slider, (label, slider, value))
        reset = QPushButton("Use recommended settings")
        reset.clicked.connect(self.recommended)
        grid.addWidget(reset, len(SLIDERS), 0, 1, 3, Qt.AlignRight)
        self.advanced.hide()
        return self.advanced

    @staticmethod
    def readout(key, v):
        return f"{v * 10} ms" if key == "delay" else f"{v}%"

    def recommended(self):
        for key, (_, slider, _) in self.rows.items():
            slider.setValue(round(core.DEFAULTS[key] * 100))

    def corner_panel(self):
        self.panel = QWidget()
        grid = QGridLayout(self.panel)
        grid.setContentsMargins(0, 4, 0, 0)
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

    # --- actions -----------------------------------------------------------------------
    def save_corners(self):
        self.engine.update({"counts": [b.value() for b in self.counts[:-1]],
                            "gaps": [[a.value(), w.value()] for a, w in self.gaps]})
        self.counts[-1].setValue(core.segment_counts(self.engine.settings)[-1])

    def fit(self):
        self.layout().activate()
        self.resize(self.width(), self.minimumSizeHint().height())

    def set_aligning(self, on):
        if on:
            self.more.setChecked(False)
        self.panel.setVisible(on)
        self.align.setText("Done lining up" if on else "Line up corners")
        self.engine.update({"mode": "calibrate" if on else self.mode})
        self.fit()

    def show_advanced(self, on):
        if on:
            self.align.setChecked(False)
        self.advanced.setVisible(on)
        self.fit()

    def set_mode(self, mode):
        self.mode = mode
        self.align.setChecked(False)
        self.engine.update({"mode": mode})
        self.show_mode()

    def set_style(self, style):
        self.engine.update({"style": style})
        self.about.setText(effects.STYLES[style][1])

    def show_mode(self, animate=True):
        self.bar.select(self.mode, animate)
        self.music.setVisible(self.mode == "music")
        self.colour.setVisible(self.mode == "solid")
        text = dict((k, about) for k, _, about in MODES)[self.mode]
        if self.mode == "music":
            text = effects.STYLES[self.engine.settings["style"]][1]
        self.about.setText(text)
        self.about.setVisible(bool(text))
        for when, _, widgets in self.rows.values():
            for w in widgets:
                w.setVisible(self.mode in when)
        self.more.setEnabled(self.mode != "off")
        if self.mode == "off":
            self.more.setChecked(False)
        self.fit()

    def pick_colour(self):
        colour = QColorDialog.getColor(QColor(self.engine.settings["color"]), self, "Light colour")
        if colour.isValid():
            self.engine.update({"color": colour.name()})

    def tick(self):
        self.engine.watching = self.isVisible() and not self.isMinimized()
        if self.engine.watching:
            self.stage.update()

    def open(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):  # closing keeps the lights running in the tray
        self.align.setChecked(False)
        event.ignore()
        self.hide()
        self.engine.watching = False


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
    shot = args[args.index("--shot") + 1:] if "--shot" in args else []
    if len(shot) > 1:  # preview a mode without saving it
        engine.settings = dict(engine.settings, mode=shot[1])
    window = Window(engine)
    server = QLocalServer()
    server.listen(NAME)
    server.newConnection.connect(window.open)

    tray = QSystemTrayIcon(app_icon())
    tray.setToolTip(NAME)
    menu = QMenu()
    menu.addAction("Open", window.open)
    menu.addSeparator()
    for key, text, _ in MODES:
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
    if shot:  # save a picture of the window, for checking the design
        if "advanced" in shot:
            window.more.setChecked(True)
        QTimer.singleShot(2000, lambda: (window.grab().save(shot[0]), app.quit()))
    app.exec()
    engine.stop.set()
    engine.join(timeout=3)


if __name__ == "__main__":
    main()
