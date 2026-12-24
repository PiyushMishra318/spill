"""python build.py  ->  dist/dual-ambient/dual-ambient.exe"""
import PyInstaller.__main__
from PySide6.QtWidgets import QApplication

import app

qt = QApplication([])
app.app_icon().pixmap(64, 64).save("icon.ico")
PyInstaller.__main__.run(["app.py", "--name", app.NAME, "--windowed", "--noconfirm",
                          "--icon", "icon.ico", "--log-level", "ERROR"])
