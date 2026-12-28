#!/usr/bin/env python3
"""Графичен интерфейс за cfai2dng: RAW файлове от Fujifilm FinePix S8300 -> DNG.

  python3 cfai2dng_gui.py [ПАПКА]

Файлът трябва да стои до cfai2dng.py и badpixels_s8300.txt. Изисква PyQt5, numpy, Pillow.
"""
import getpass, re, shutil, subprocess, sys
from pathlib import Path

import numpy as np
from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor, QImage, QPixmap
from PyQt5.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QFileDialog,
                             QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
                             QMessageBox, QProgressBar, QPushButton, QSplitter,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

import cfai2dng as core

RAW_NAME = re.compile(r"(CFAI|DSCO)\d{4}\.RAW", re.I)
MEDIA = [Path("/media") / getpass.getuser(), Path("/run/media") / getpass.getuser()]
CARD_OUTPUT = Path.home() / "Pictures" / "FinePix_RAW"


def kind(path):
    size = path.stat().st_size
    return {core.FILE_SIZE12: "12 бита", core.FILE_SIZE: "8 бита"}.get(size, "непознат")


def on_card(path):
    return any(m in path.resolve().parents for m in MEDIA)


def find_card_folders():
    """Папките nnn_FUJI с RAW файлове на всички поставени карти."""
    found = []
    for base in MEDIA:
        for d in base.glob("*/DCIM/*") if base.is_dir() else ():
            try:
                if d.is_dir() and any(RAW_NAME.fullmatch(f.name) for f in d.iterdir()):
                    found.append(d)
            except OSError:
                pass
    return sorted(found)


def make_preview(path):
    """Бърз цветен преглед в 1/4 размер с автоматична яркост."""
    raw = np.fromfile(path, np.uint8)
    if raw.size == core.FILE_SIZE12:
        m = raw.view("<u2").reshape(core.ROWS12, core.WIDTH)[core.TOP12:]
        m = m.astype(np.float32) - core.BLACK12
        white, neutral = core.WHITE12 - core.BLACK12, core.DAYLIGHT_NEUTRAL12
        r, g1, g2, b = m[0::2, 0::2], m[0::2, 1::2], m[1::2, 0::2], m[1::2, 1::2]
    elif raw.size == core.FILE_SIZE:
        m = raw[core.HEADER:].reshape(core.ROWS, core.WIDTH)[:core.HEIGHT]
        m = core.LUT[m].astype(np.float32)
        white, neutral = core.WHITE, core.DEFAULT_NEUTRAL
        g1, b, r, g2 = m[0::2, 0::2], m[0::2, 1::2], m[1::2, 0::2], m[1::2, 1::2]
    else:
        raise ValueError("непознат размер на файла")
    rgb = np.stack([r, (g1 + g2) / 2, b], -1)
    h, w = rgb.shape[0] // 2 * 2, rgb.shape[1] // 2 * 2
    rgb = rgb[:h, :w].reshape(h // 2, 2, w // 2, 2, 3).mean((1, 3)) / white / neutral
    rgb = np.clip(rgb, 0, 1) @ core.CAMWB_TO_SRGB.T
    rgb = np.clip(rgb * np.clip(.18 / max(np.median(rgb[..., 1]), 1e-4), 1, 6), 0, 1)
    rgb = np.where(rgb <= .0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - .055)
    return (rgb * 255).astype(np.uint8).copy()


class PreviewThread(QThread):
    ready = pyqtSignal(object, object, str)

    def __init__(self, path, parent):
        super().__init__(parent)
        self.path = path

    def run(self):
        try:
            self.ready.emit(self.path, make_preview(self.path), "")
        except (OSError, ValueError) as e:
            self.ready.emit(self.path, None, str(e))


class ConvertThread(QThread):
    status = pyqtSignal(object, str, str)          # файл, вид, текст
    step = pyqtSignal(int)

    def __init__(self, files, output, force, parent):
        super().__init__(parent)
        self.files, self.output, self.force, self.stop = files, output, force, False
        self.done, self.skipped, self.failed = [], 0, 0

    def run(self):
        for i, src in enumerate(self.files):
            if self.stop:
                break
            dst = self.output / (src.stem + ".dng")
            if dst.exists() and not self.force:
                self.skipped += 1
                self.status.emit(src, "skip", "Пропуснат: DNG вече съществува")
            else:
                self.status.emit(src, "work", "Конвертира се…")
                try:
                    note = core.convert(src, dst)
                    self.done.append(dst)
                    self.status.emit(src, "ok", "Готов, баланс: " + note)
                except Exception as e:              # един лош файл не бива да спира останалите
                    self.failed += 1
                    dst.with_name(dst.name + ".tmp").unlink(missing_ok=True)
                    self.status.emit(src, "error", f"Грешка: {e}")
            self.step.emit(i + 1)


class Window(QMainWindow):
    COLORS = {"ok": "#2e7d32", "error": "#c62828", "skip": "#8d6e00", "work": "#1565c0"}

    def __init__(self):
        super().__init__()
        self.setWindowTitle("FinePix S8300: RAW → DNG")
        self.resize(1150, 680)
        self.files, self.worker, self.previews, self.pixmap = [], None, set(), None
        self.current = None

        self.b_folder = QPushButton("Отвори папка…", clicked=self.choose_folder)
        self.b_card = QPushButton("Намери SD картата", clicked=self.open_card)
        self.l_folder = QLabel("Няма избрана папка")
        self.l_folder.setTextInteractionFlags(Qt.TextSelectableByMouse)
        top = QHBoxLayout()
        for w in (self.b_folder, self.b_card):
            top.addWidget(w)
        top.addWidget(self.l_folder, 1)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Файл", "Вид", "Състояние"])
        self.table.verticalHeader().hide()
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        head.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        head.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.currentCellChanged.connect(lambda row, *_: self.show_preview(row))
        self.b_all = QPushButton("Избери всички", clicked=lambda: self.check_all(True))
        self.b_none = QPushButton("Изчисти избора", clicked=lambda: self.check_all(False))
        marks = QHBoxLayout()
        marks.addWidget(self.b_all)
        marks.addWidget(self.b_none)
        marks.addStretch()
        left = QWidget()
        box = QVBoxLayout(left)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.table)
        box.addLayout(marks)

        self.preview = QLabel("Избери файл за преглед", alignment=Qt.AlignCenter)
        self.preview.setMinimumSize(360, 270)
        self.preview.setStyleSheet("background:#222; color:#bbb")
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.preview)
        split.setSizes([560, 590])
        self.split = split

        self.e_out = QLineEdit()
        self.e_out.editingFinished.connect(self.refresh_status)
        self.b_out = QPushButton("Избери…", clicked=self.choose_output)
        self.c_force = QCheckBox("Презапиши готовите DNG")
        out = QHBoxLayout()
        out.addWidget(QLabel("Запиши DNG в:"))
        out.addWidget(self.e_out, 1)
        out.addWidget(self.b_out)
        out.addWidget(self.c_force)

        self.bar = QProgressBar()
        self.bar.setFormat("%v от %m")
        self.b_go = QPushButton("Конвертирай", clicked=self.start)
        self.b_go.setDefault(True)
        self.b_stop = QPushButton("Спри", clicked=self.stop, enabled=False)
        self.b_dt = QPushButton("Отвори в darktable", clicked=self.open_darktable, enabled=False)
        run = QHBoxLayout()
        run.addWidget(self.bar, 1)
        for w in (self.b_go, self.b_stop, self.b_dt):
            run.addWidget(w)

        root = QWidget()
        lay = QVBoxLayout(root)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        lay.addLayout(out)
        lay.addLayout(run)
        self.setCentralWidget(root)
        if not core.BADPIXELS.exists():
            self.statusBar().showMessage(
                "Липсва badpixels_s8300.txt: дефектните пиксели няма да се поправят")

    # --- избор на файлове
    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Папка с RAW файлове", str(Path.home()))
        if d:
            self.load([Path(d)])

    def open_card(self):
        folders = find_card_folders()
        if folders:
            self.load(folders)
        else:
            QMessageBox.information(self, "SD карта", "Не намерих карта с DSCO или CFAI файлове.\n"
                                    "Провери дали е поставена и отворена във файловия мениджър.")

    def load(self, folders):
        try:
            self.files = sorted(f for d in folders for f in d.iterdir()
                                if RAW_NAME.fullmatch(f.name))
            kinds = [kind(f) for f in self.files]
        except OSError as e:
            QMessageBox.warning(self, "Грешка", f"Папката не се чете:\n{e}")
            return
        self.l_folder.setText(", ".join(map(str, folders)))
        self.e_out.setText(str(CARD_OUTPUT if on_card(folders[0]) else folders[0]))
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.files))
        for row, (f, k) in enumerate(zip(self.files, kinds)):
            name = QTableWidgetItem(f.name)
            name.setFlags(name.flags() | Qt.ItemIsUserCheckable)
            name.setCheckState(Qt.Unchecked)
            name.setToolTip(str(f))
            self.table.setItem(row, 0, name)
            self.table.setItem(row, 1, QTableWidgetItem(k))
            self.table.setItem(row, 2, QTableWidgetItem(""))
        self.refresh_status()
        for row, k in enumerate(kinds):             # отметнати са само новите разпознати файлове
            new = k != "непознат" and not self.target(self.files[row]).exists()
            self.table.item(row, 0).setCheckState(Qt.Checked if new else Qt.Unchecked)
        self.pixmap, self.current = None, None
        self.preview.setPixmap(QPixmap())
        self.preview.setText("Избери файл за преглед" if self.files
                             else "Няма DSCO*.RAW или CFAI*.RAW файлове тук")
        self.bar.reset()
        if self.files:
            self.table.setCurrentCell(0, 0)

    def output(self):
        return Path(self.e_out.text().strip() or ".").expanduser()

    def target(self, src):
        return self.output() / (src.stem + ".dng")

    def choose_output(self):
        d = QFileDialog.getExistingDirectory(self, "Къде да се запишат DNG файловете",
                                             str(self.output()))
        if d:
            self.e_out.setText(d)
            self.refresh_status()

    def refresh_status(self):
        if self.worker:
            return
        for row, f in enumerate(self.files):
            if self.target(f).exists():
                self.set_status(row, "skip", "Има готов DNG")
            else:
                self.set_status(row, "", "Нов")

    def set_status(self, row, state, text):
        item = self.table.item(row, 2)
        item.setText(text)
        item.setToolTip(text)
        item.setForeground(QColor(self.COLORS[state]) if state in self.COLORS
                           else self.palette().text())

    def check_all(self, on):
        for row in range(self.table.rowCount()):
            self.table.item(row, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)

    # --- преглед
    def show_preview(self, row):
        if not 0 <= row < len(self.files):
            return
        self.current = self.files[row]
        self.pixmap = None
        self.preview.setPixmap(QPixmap())
        self.preview.setText("Зареждане…")
        t = PreviewThread(self.current, self)
        self.previews.add(t)
        t.ready.connect(self.preview_ready)
        t.finished.connect(lambda: self.previews.discard(t))
        t.start()

    def preview_ready(self, path, rgb, error):
        if path != self.current:
            return
        if rgb is None:
            self.preview.setText(f"Няма преглед: {error}")
            return
        h, w, _ = rgb.shape
        self.pixmap = QPixmap.fromImage(QImage(rgb.tobytes(), w, h, w * 3, QImage.Format_RGB888))
        self.draw_preview()

    def draw_preview(self):
        if self.pixmap:
            self.preview.setPixmap(self.pixmap.scaled(self.preview.size(), Qt.KeepAspectRatio,
                                                      Qt.SmoothTransformation))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.draw_preview()

    # --- конвертиране
    def start(self):
        chosen = [f for row, f in enumerate(self.files)
                  if self.table.item(row, 0).checkState() == Qt.Checked]
        if not chosen:
            QMessageBox.information(self, "Конвертиране", "Отметни поне един файл.")
            return
        out = self.output()
        try:
            out.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(out).free
        except OSError as e:
            QMessageBox.warning(self, "Грешка", f"Не мога да пиша в {out}:\n{e}")
            return
        if free < len(chosen) * 33_000_000:
            QMessageBox.warning(self, "Малко място", f"Нужни са около {len(chosen) * 33} MB, "
                                f"а свободните са {free // 1_000_000} MB.")
            return
        self.bar.setMaximum(len(chosen))
        self.bar.setValue(0)
        self.worker = ConvertThread(chosen, out, self.c_force.isChecked(), self)
        self.worker.status.connect(lambda f, s, t: self.set_status(self.files.index(f), s, t))
        self.worker.step.connect(self.bar.setValue)
        self.worker.finished.connect(self.finished)
        self.busy(True)
        self.worker.start()

    def busy(self, on):
        for w in (self.b_folder, self.b_card, self.b_go, self.b_out, self.e_out, self.c_force,
                  self.b_all, self.b_none):
            w.setEnabled(not on)
        self.b_stop.setEnabled(on)

    def stop(self):
        self.worker.stop = True
        self.b_stop.setEnabled(False)

    def finished(self):
        w, self.worker = self.worker, None
        self.busy(False)
        self.results = w.done
        self.b_dt.setEnabled(bool(w.done) and shutil.which("darktable") is not None)
        self.statusBar().showMessage(f"Готови: {len(w.done)}, пропуснати: {w.skipped}, "
                                     f"грешки: {w.failed}" + (" (спряно)" if w.stop else ""))

    def open_darktable(self):
        subprocess.Popen(["darktable", *map(str, self.results)], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def closeEvent(self, e):
        if self.worker:
            self.worker.stop = True
            self.worker.wait()                      # довършва текущия файл
        for t in list(self.previews):
            t.wait()
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    w = Window()
    w.show()
    if len(sys.argv) > 1:
        w.load([Path(sys.argv[1])])
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
