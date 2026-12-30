"""Desktop interface: review the titles on a disc, name them, then rip."""

import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from playsound3 import playsound
from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QProcess,
    QSettings,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtDBus import QDBusConnection, QDBusMessage
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from dvd_ripper import core
from dvd_ripper.core import Row

# List everything except tiny menu clips. The length limits in the settings
# only decide which titles are preselected.
SCAN_MIN_SECONDS = 60
POLL_INTERVAL_MS = 2000
DEFAULT_OUTPUT = Path.home() / "Videos"
RESOURCES = Path(__file__).resolve().parent / "ressources"
BELL = RESOURCES / "bell.mp3"
ICON = RESOURCES / "icon.svg"

CHECK, EPISODE, NAME, LENGTH, SIZE, CHAPTERS, AUDIO, SUBTITLES, STATUS = range(9)
HEADERS = [
    "Title", "Episode", "Episode title", "Length", "Size",
    "Chapters", "Audio", "Subtitles", "Status",
]
RESULT_TEXT = {
    "queued": "Waiting",
    "ripping": "Ripping…",
    "done": "Done",
    "failed": "Failed",
    "cancelled": "Cancelled",
}


def format_length(seconds: int) -> str:
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def format_size(size: int) -> str:
    return f"{size / 1024**3:.1f} GB" if size >= 1024**3 else f"{size / 1024**2:.0f} MB"


class Settings:
    def __init__(self) -> None:
        self._store = QSettings("dvd-ripper", "dvd-ripper")

    @property
    def output(self) -> Path:
        return Path(self._store.value("output", str(DEFAULT_OUTPUT)))

    @output.setter
    def output(self, value: Path) -> None:
        self._store.setValue("output", str(value))

    @property
    def drive(self) -> str:
        return self._store.value("drive", "")

    @drive.setter
    def drive(self, value: str) -> None:
        self._store.setValue("drive", value)

    def length_range(self, is_movie: bool) -> tuple[int, int]:
        key, default = ("movie", core.MOVIE_RANGE) if is_movie else ("tv", core.TV_RANGE)
        return (
            int(self._store.value(f"{key}_min", default[0])),
            int(self._store.value(f"{key}_max", default[1])),
        )

    def set_length_range(self, is_movie: bool, low: int, high: int) -> None:
        key = "movie" if is_movie else "tv"
        self._store.setValue(f"{key}_min", low)
        self._store.setValue(f"{key}_max", high)


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self._settings = settings

        self.output = QLineEdit(str(settings.output))
        self.output.setMinimumWidth(320)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        output_row = QHBoxLayout()
        output_row.addWidget(self.output)
        output_row.addWidget(browse)

        form = QFormLayout(self)
        form.addRow("Output folder:", output_row)
        self.ranges = {}
        for is_movie, label in ((False, "Episode length:"), (True, "Movie length:")):
            low, high = QSpinBox(), QSpinBox()
            row = QHBoxLayout()
            for box, value in zip((low, high), settings.length_range(is_movie)):
                box.setRange(1, 600)
                box.setSuffix(" min")
                box.setValue(value)
            row.addWidget(low)
            row.addWidget(QLabel("to"))
            row.addWidget(high)
            row.addStretch()
            form.addRow(label, row)
            self.ranges[is_movie] = (low, high)
        hint = QLabel("Titles within these lengths are selected automatically.")
        hint.setEnabled(False)
        form.addRow("", hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose output folder", self.output.text()
        )
        if folder:
            self.output.setText(folder)

    def accept(self) -> None:
        output = Path(self.output.text().strip()).expanduser()
        if not output.is_absolute() or (output != DEFAULT_OUTPUT and not output.is_dir()):
            QMessageBox.warning(self, "Settings", "The output folder does not exist.")
            return
        if any(low.value() > high.value() for low, high in self.ranges.values()):
            QMessageBox.warning(
                self, "Settings", "The minimum length must not exceed the maximum."
            )
            return
        self._settings.output = output
        for is_movie, (low, high) in self.ranges.items():
            self._settings.set_length_range(is_movie, low.value(), high.value())
        super().accept()


class MakeMkv(QObject):
    """Runs one makemkvcon command at a time without blocking the window."""

    progress = Signal(float)  # 0..1 while a title is being saved
    finished = Signal(int, str)  # exit code, complete output

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._process.readyReadStandardOutput.connect(self._read)
        self._process.finished.connect(self._finish)
        self._process.errorOccurred.connect(self._error)
        self._buffer = b""
        self._lines: list[str] = []
        self._saving = False

    @property
    def running(self) -> bool:
        return self._process.state() != QProcess.ProcessState.NotRunning

    def start(self, command: list[str]) -> None:
        self._buffer, self._lines, self._saving = b"", [], False
        self._process.start(command[0], command[1:])

    def stop(self) -> None:
        if self.running:
            self._process.terminate()
            QTimer.singleShot(3000, self._process, self._process.kill)

    def stop_and_wait(self) -> None:
        """Stop without reporting a result, for closing the window."""
        self._process.blockSignals(True)
        self._process.terminate()
        if not self._process.waitForFinished(3000):
            self._process.kill()
            self._process.waitForFinished(3000)

    def _read(self) -> None:
        self._buffer += self._process.readAllStandardOutput().data()
        *lines, self._buffer = self._buffer.split(b"\n")
        for raw in lines:
            self._handle(raw.decode(errors="replace"))

    def _handle(self, line: str) -> None:
        kind, values = core.parse_line(line)
        if kind == "PRGV":
            # Progress lines are frequent and useless in the log.
            if self._saving and len(values) == 3:
                self.progress.emit(int(values[1]) / max(1, int(values[2])))
            return
        if kind == "PRGT" and values:
            self._saving = values[0] == str(core.PROGRESS_SAVING)
        self._lines.append(line)

    def _finish(self, code: int, status: QProcess.ExitStatus) -> None:
        self._read()
        if self._buffer:
            self._handle(self._buffer.decode(errors="replace"))
        crashed = status == QProcess.ExitStatus.CrashExit
        self.finished.emit(-1 if crashed else code, "\n".join(self._lines))

    def _error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.finished.emit(-1, self._process.errorString())


class DriveMonitor(QObject):
    """Polls the drive on a thread, because the ioctl can block for a while."""

    status = Signal(str, int)  # device, CDROM_DRIVE_STATUS value

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.device = ""
        self._busy = False
        self._timer = QTimer(self, interval=POLL_INTERVAL_MS)
        self._timer.timeout.connect(self.poll)

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def poll(self) -> None:
        if self.device and not self._busy:
            self._busy = True
            threading.Thread(target=self._check, args=(self.device,), daemon=True).start()

    def _check(self, device: str) -> None:
        status = core.drive_status(device)
        self._busy = False
        try:
            self.status.emit(device, status)
        except RuntimeError:  # the window closed in the meantime
            pass


class TaskbarProgress:
    """Shows progress on the taskbar icon.

    KDE Plasma and some other desktops listen for this D-Bus signal and match it
    to the window through dvd-ripper.desktop. Elsewhere it has no effect.
    """

    def __init__(self) -> None:
        self._percent: int | None = None

    def show(self, fraction: float) -> None:
        self._send(max(0, min(100, int(fraction * 100))))

    def hide(self) -> None:
        self._send(None)

    def _send(self, percent: int | None) -> None:
        if percent == self._percent:
            return
        self._percent = percent
        message = QDBusMessage.createSignal(
            "/com/canonical/Unity/LauncherEntry",
            "com.canonical.Unity.LauncherEntry",
            "Update",
        )
        message.setArguments([
            "application://dvd-ripper.desktop",
            {"progress": (percent or 0) / 100, "progress-visible": percent is not None},
        ])
        QDBusConnection.sessionBus().send(message)


class TitleModel(QAbstractTableModel):
    edited = Signal()

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.rows: list[Row] = []
        self.is_movie = False
        self.locked = False

    def set_rows(self, rows: list[Row]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def refresh(self) -> None:
        if self.rows:
            self.dataChanged.emit(
                self.index(0, 0), self.index(len(self.rows) - 1, len(HEADERS) - 1)
            )

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if (
            orientation == Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
        ):
            return HEADERS[section]
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        row = self.rows[index.row()]
        if self.locked or row.result == "done":
            return flags
        if index.column() == CHECK:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        elif index.column() in (EPISODE, NAME) and row.wanted:
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def status_text(self, row: Row) -> str:
        if row.result:
            return RESULT_TEXT[row.result]
        if row.problem:
            return row.problem
        if row.existing:
            return f"Already exists, will be skipped: {row.existing}"
        return row.note

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        row, column = self.rows[index.row()], index.column()
        title = row.title

        if role == Qt.ItemDataRole.CheckStateRole and column == CHECK:
            if not row.wanted:
                return Qt.CheckState.Unchecked
            # A dash: the title keeps its number but is not ripped again.
            skipped = row.existing and row.result != "done"
            return Qt.CheckState.PartiallyChecked if skipped else Qt.CheckState.Checked

        if role == Qt.ItemDataRole.EditRole and column == EPISODE:
            return row.episode
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return {
                CHECK: str(title.id),
                EPISODE: "" if row.episode is None else str(row.episode),
                NAME: row.name,
                LENGTH: format_length(title.seconds),
                SIZE: format_size(title.size),
                CHAPTERS: str(title.chapters),
                AUDIO: ", ".join(title.audio),
                SUBTITLES: ", ".join(title.subtitles),
                STATUS: self.status_text(row),
            }[column]

        if role == Qt.ItemDataRole.ToolTipRole:
            if column == STATUS:
                return self.status_text(row)
            if column in (EPISODE, NAME) and row.target:
                return str(row.target)

        if role == Qt.ItemDataRole.ForegroundRole:
            if column == STATUS and (row.problem or row.result == "failed"):
                dark = QApplication.palette().color(QPalette.ColorRole.Base).lightness() < 128
                return QBrush(QColor("#ff8a80" if dark else "#b3261e"))
            if not row.pending and row.result != "done":
                # Quieter than selected titles, but still easy to read
                color = QApplication.palette().color(QPalette.ColorRole.Text)
                color.setAlphaF(0.65)
                return QBrush(color)
        if role == Qt.ItemDataRole.FontRole and row.result == "ripping":
            font = QFont()
            font.setBold(True)
            return font
        if role == Qt.ItemDataRole.TextAlignmentRole and column in (LENGTH, SIZE, CHAPTERS):
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        return None

    def setData(self, index: QModelIndex, value, role=Qt.ItemDataRole.EditRole) -> bool:
        row, column = self.rows[index.row()], index.column()
        if role == Qt.ItemDataRole.CheckStateRole and column == CHECK:
            row.wanted = not row.wanted
            row.override = None
            if row.wanted and self.is_movie:
                for other in self.rows:
                    other.wanted = other is row
        elif role == Qt.ItemDataRole.EditRole and column == EPISODE:
            if value == row.episode or value < 0:
                return False
            row.override = value
        elif role == Qt.ItemDataRole.EditRole and column == NAME:
            row.name = value.strip()
        else:
            return False
        row.result = ""
        self.edited.emit()
        return True


@dataclass
class LastRun:
    """What was ripped from the previous disc, in case it is inserted again."""

    fingerprint: tuple
    rows: list[Row]
    job: tuple  # mode and names the rows belong to
    start: int
    following: int


class MainWindow(QMainWindow):
    def __init__(self, device: str | None = None) -> None:
        super().__init__()
        self.settings = Settings()
        self.disc: core.Disc | None = None
        self.log = ""
        self.last_run: LastRun | None = None
        self.summary = ""
        self.busy = ""  # "", "scan" or "rip"
        self.queue: list[Row] = []
        self.current: Row | None = None
        self.work_folder: Path | None = None
        self.cancelled = False
        self.done_bytes = self.total_bytes = 0
        self.last_status: int | None = None
        self.scanned_device = ""

        self.makemkv = MakeMkv(self)
        self.makemkv.progress.connect(self._show_progress)
        self.makemkv.finished.connect(self._process_finished)
        self.preview = QProcess(self)
        self.preview.finished.connect(self._preview_finished)
        self.eject_process = QProcess(self)
        self.eject_process.finished.connect(self._eject_finished)
        self.taskbar = TaskbarProgress()
        self.monitor = DriveMonitor(self)
        self.monitor.status.connect(self._drive_status)

        self._build()
        self._load_drives(device)
        self._mode_changed()

    # --- Layout -----------------------------------------------------------

    def _build(self) -> None:
        self.setWindowTitle("DVD Ripper")
        self.resize(1080, 620)

        self.drive = QComboBox()
        self.drive.setMinimumContentsLength(24)
        self.rescan_button = QPushButton("Scan disc")
        self.rescan_button.clicked.connect(self.scan)
        self.eject_button = QPushButton("Eject")
        self.eject_button.clicked.connect(self.eject)
        settings_button = self.settings_button = QPushButton("Settings…")
        settings_button.clicked.connect(self._open_settings)
        drive_row = QHBoxLayout()
        drive_row.addWidget(QLabel("Drive:"))
        drive_row.addWidget(self.drive)
        drive_row.addWidget(self.rescan_button)
        drive_row.addWidget(self.eject_button)
        drive_row.addStretch()
        drive_row.addWidget(settings_button)

        self.tv_mode = QRadioButton("TV show")
        self.movie_mode = QRadioButton("Movie")
        self.tv_mode.setChecked(True)
        self.tv_mode.toggled.connect(self._mode_changed)

        self.series = QLineEdit(placeholderText="Name of the show")
        self.season = QSpinBox(minimum=1, maximum=999)
        self.start = QSpinBox(minimum=0, maximum=9999, value=1)
        tv_form = self._form_page(
            ("Show:", self.series, 1),
            ("Season:", self.season, 0),
            ("First episode:", self.start, 0),
        )
        self.movie = QLineEdit(placeholderText="Name of the movie")
        self.year = QSpinBox(minimum=1887, maximum=2100, specialValueText="None")
        self.year.setValue(1887)
        movie_form = self._form_page(("Movie:", self.movie, 1), ("Year:", self.year, 0))

        self.forms = QStackedWidget()
        self.forms.addWidget(tv_form)
        self.forms.addWidget(movie_form)
        self.forms.setFixedHeight(self.forms.sizeHint().height())
        form_row = QHBoxLayout()
        form_row.addWidget(self.tv_mode)
        form_row.addWidget(self.movie_mode)
        form_row.addSpacing(12)
        form_row.addWidget(self.forms, 1)
        for box in (self.season, self.start, self.year):
            box.valueChanged.connect(self.replan)
        for edit in (self.series, self.movie):
            edit.textChanged.connect(self.replan)

        self.disc_label = QLabel()
        self.disc_label.setTextFormat(Qt.TextFormat.PlainText)
        self.disc_label.setWordWrap(True)
        self.log_button = QPushButton("Show log")
        self.log_button.clicked.connect(self._show_log)
        self.log_button.hide()
        disc_row = QHBoxLayout()
        disc_row.addWidget(self.disc_label, 1)
        disc_row.addWidget(self.log_button)

        self.model = TitleModel(self)
        self.model.edited.connect(self.replan)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.SelectedClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(STATUS, QHeaderView.ResizeMode.Stretch)
        self.table.selectionModel().selectionChanged.connect(self._update_controls)
        self.model.modelReset.connect(self._update_controls)

        self.progress = QProgressBar(maximum=1000)
        self.progress.hide()
        self.hint = QLabel()
        self.hint.setTextFormat(Qt.TextFormat.PlainText)
        self.hint.setWordWrap(True)
        self.preview_button = QPushButton("Preview in mpv")
        self.preview_button.clicked.connect(self._start_preview)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        self.rip_button = QPushButton("Rip")
        self.rip_button.clicked.connect(self.rip)
        action_row = QHBoxLayout()
        action_row.addWidget(self.preview_button)
        action_row.addWidget(self.hint, 1)
        action_row.addWidget(self.cancel_button)
        action_row.addWidget(self.rip_button)

        central = QWidget()
        layout = QVBoxLayout(central)
        for row in (drive_row, form_row, disc_row):
            layout.addLayout(row)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.progress)
        layout.addLayout(action_row)
        self.setCentralWidget(central)

    @staticmethod
    def _form_page(*fields: tuple[str, QWidget, int]) -> QWidget:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        for text, widget, stretch in fields:
            label = QLabel(text)
            label.setBuddy(widget)
            layout.addWidget(label)
            layout.addWidget(widget, stretch)
        if not any(stretch for *_, stretch in fields):
            layout.addStretch()
        return page

    # --- State ------------------------------------------------------------

    @property
    def is_movie(self) -> bool:
        return self.movie_mode.isChecked()

    @property
    def device(self) -> str:
        return self.drive.currentData() or ""

    @property
    def movie_year(self) -> int | None:
        return self.year.value() if self.year.value() > self.year.minimum() else None

    def _load_drives(self, device: str | None) -> None:
        for path, name in core.list_drives():
            self.drive.addItem(name, path)
        if device:
            device = device.removeprefix("dev:")
            if self.drive.findData(device) < 0:
                self.drive.addItem(device, device)
        index = self.drive.findData(device or self.settings.drive)
        self.drive.setCurrentIndex(max(index, 0))
        self.drive.currentIndexChanged.connect(self._drive_changed)
        self._watch_drive()

    def _drive_changed(self) -> None:
        if self.device.startswith("/dev/"):
            self.settings.drive = self.device
        self._clear_disc()
        self._watch_drive()

    def _watch_drive(self) -> None:
        """Watch real drives for new discs. Disc images are scanned once."""
        self.monitor.stop()
        self.last_status = None
        if missing := [tool for tool in ("makemkvcon", "eject") if not shutil.which(tool)]:
            self._say(f"Not installed: {', '.join(missing)}. Install it and restart.")
        elif not self.device:
            self._say("No optical drive found. Connect one and click “Scan disc”.")
        elif self.device.startswith("/dev/"):
            self._say("Insert a disc.")
            self.monitor.device = self.device
            self.monitor.start()
            self.monitor.poll()
        else:
            QTimer.singleShot(0, self.scan)
        self._update_controls()

    def _drive_status(self, device: str, status: int) -> None:
        if self.busy or device != self.device:
            return
        previous, self.last_status = self.last_status, status
        if status == previous:
            return
        if status == core.DRIVE_DISC_OK:
            self.scan()
        elif previous == core.DRIVE_DISC_OK:
            run = self.last_run
            if (
                run and self.disc and not self.is_movie
                and run.fingerprint == self.disc.fingerprint
                and run.job == self._job()
            ):
                self.start.setValue(run.following)
                text = f"Insert the next disc. It continues with episode {run.following}."
            else:
                text = "Insert a disc."
            self._clear_disc()
            self._say(f"{self.summary} {text}".strip())
            self.summary = ""

    def _job(self) -> tuple:
        if self.is_movie:
            return ("movie", self.movie.text(), self.movie_year)
        return ("tv", self.series.text(), self.season.value())

    def _clear_disc(self) -> None:
        self.preview.kill()
        self.disc = None
        self.model.set_rows([])
        self.replan()

    def _say(self, text: str, log: str = "") -> None:
        self.disc_label.setText(text)
        self.log = log
        self.log_button.setVisible(bool(log))

    def _mode_changed(self) -> None:
        self.forms.setCurrentIndex(int(self.is_movie))
        self.model.is_movie = self.is_movie
        for column in (EPISODE, NAME):
            self.table.setColumnHidden(column, self.is_movie)
        self._make_rows()

    def _make_rows(self) -> None:
        rows = []
        if self.disc:
            length_range = self.settings.length_range(self.is_movie)
            rows = core.make_rows(self.disc, length_range, self.is_movie)
        self.model.set_rows(rows)
        self.replan()

    def replan(self) -> None:
        """Recalculate episode numbers, file names and conflicts."""
        if self.busy == "rip":
            return
        rows, output = self.model.rows, self.settings.output
        if self.is_movie:
            core.plan_movie(rows, output, self.movie.text(), self.movie_year)
        else:
            core.plan_episodes(
                rows, output, self.series.text(), self.season.value(), self.start.value()
            )
        self.model.refresh()
        self._update_controls()

    def _blocker(self) -> str:
        """Why ripping is not possible right now, or an empty string."""
        rows = [row for row in self.model.rows if row.pending]
        if not self.disc or self.busy:
            return ""
        if not (self.movie if self.is_movie else self.series).text().strip():
            return f"Enter the name of the {'movie' if self.is_movie else 'show'}."
        for row in rows:
            if row.problem:
                return f"{row.problem}."
        if not rows:
            return "No titles left to rip. Select the ones you want."
        output = self.settings.output
        if output != DEFAULT_OUTPUT and not output.is_dir():
            return f"The output folder {output} is not available."
        # Leave some room for the difference between DVD and MKV size.
        needed = int(sum(row.title.size for row in rows) * 1.05)
        free = core.free_space(output)
        if free < needed:
            return (
                f"Not enough space in {output}: "
                f"{format_size(needed)} needed, {format_size(free)} free."
            )
        return ""

    def _selected_row(self) -> Row | None:
        indexes = self.table.selectionModel().selectedRows()
        return self.model.rows[indexes[0].row()] if indexes else None

    def _update_controls(self) -> None:
        idle = not self.busy
        pending = [row for row in self.model.rows if row.pending]
        blocker = self._blocker()
        for widget in (
            self.drive, self.settings_button, self.tv_mode, self.movie_mode, self.forms,
        ):
            widget.setEnabled(idle)
        # Names can already be typed while the disc is being scanned.
        if self.busy == "scan":
            self.forms.setEnabled(True)
        self.rescan_button.setEnabled(idle)
        self.eject_button.setEnabled(idle and self.device.startswith("/dev/"))
        self.model.locked = not idle
        self.rip_button.setVisible(self.busy != "rip")
        self.rip_button.setEnabled(idle and bool(pending) and not blocker)
        count = len(pending)
        self.rip_button.setText(
            f"Rip {count} title{'s' if count != 1 else ''}" if count else "Rip"
        )
        self.cancel_button.setVisible(not idle)

        row = self._selected_row()
        command = core.preview_command(self.device, row.title) if row else None
        available = bool(self.disc and self.disc.is_dvd and shutil.which("mpv"))
        self.preview_button.setEnabled(idle and available and command is not None)
        self.preview_button.setToolTip(
            "Play the selected title from the disc"
            if shutil.which("mpv")
            else "Install mpv to preview titles"
        )

        if idle:
            folder = next((row.target.parent for row in pending if row.target), None)
            self.hint.setText(blocker or (f"Saves to {folder}" if folder else ""))

    # --- Scanning ---------------------------------------------------------

    def scan(self) -> None:
        if self.busy:
            return
        if not self.device:
            self.drive.blockSignals(True)
            for path, name in core.list_drives():
                self.drive.addItem(name, path)
            self.drive.blockSignals(False)
            self._watch_drive()
            return
        self._clear_disc()
        self.busy = "scan"
        self.cancelled = False
        self.scanned_device = self.device
        self._say("Scanning disc. This can take a minute…")
        self.progress.setMaximum(0)
        self.progress.show()
        self._update_controls()
        self.makemkv.start(core.scan_command(self.device, SCAN_MIN_SECONDS))

    def _scan_finished(self, output: str) -> None:
        self.busy = ""
        self.progress.hide()
        self.last_status = core.DRIVE_DISC_OK
        disc = core.parse_disc(output)
        if self.cancelled:
            self._say("Scan cancelled.")
        elif not disc.titles:
            details = core.error_text(output) or "MakeMKV found no titles."
            self._say(f"Could not read the disc. {details}", output)
        else:
            self.disc = disc
            self._say(f"{disc.label or 'Disc'}: {len(disc.titles)} titles")
            run = self.last_run
            if run and run.job == self._job():
                if run.fingerprint == disc.fingerprint:
                    # The same disc again, perhaps cleaned: pick up where it stopped.
                    if self.start.value() in (run.start, run.following):
                        self.start.setValue(run.start)
                        self.model.set_rows(run.rows)
                        self.replan()
                        return
                elif self.is_movie:
                    self.movie.clear()
                    self.year.setValue(self.year.minimum())
        self._make_rows()

    # --- Ripping ----------------------------------------------------------

    def rip(self) -> None:
        self.replan()  # files may have changed since the last edit
        self.queue = [row for row in self.model.rows if row.pending]
        if self.busy or not self.queue or self._blocker():
            return
        if self.preview.state() != QProcess.ProcessState.NotRunning:
            self.preview.kill()
            self.preview.waitForFinished(2000)
        for row in self.queue:
            row.result = "queued"
        self.busy = "rip"
        self.cancelled = False
        self.done_bytes = 0
        self.total_bytes = max(1, sum(row.title.size for row in self.queue))
        self.log = ""
        self.log_button.hide()
        self.progress.setMaximum(1000)
        self.progress.show()
        self._set_progress(0)
        self._update_controls()
        self._rip_next()

    def _rip_next(self) -> None:
        if not self.queue:
            self._rip_done()
            return
        row = self.current = self.queue.pop(0)
        row.result = "ripping"
        self.model.refresh()
        self.hint.setText(f"Opening disc for {row.target.name}")
        try:
            row.target.parent.mkdir(parents=True, exist_ok=True)
            # A folder of its own makes it certain which file belongs to this rip.
            self.work_folder = Path(
                tempfile.mkdtemp(prefix=".dvd-ripper-", dir=row.target.parent)
            )
        except OSError as error:
            self._title_finished(-1, str(error))
            return
        self.makemkv.start(
            core.rip_command(
                self.scanned_device, row.title.id, self.work_folder, SCAN_MIN_SECONDS
            )
        )

    def _set_progress(self, fraction: float) -> None:
        self.progress.setValue(int(1000 * fraction))
        self.taskbar.show(fraction)

    def _show_progress(self, fraction: float) -> None:
        if self.busy != "rip" or not self.current:
            return
        done = self.done_bytes + fraction * self.current.title.size
        self._set_progress(done / self.total_bytes)
        self.hint.setText(f"{self.current.target.name}: {fraction:.0%}")

    def _title_finished(self, code: int, output: str) -> None:
        row, self.current = self.current, None
        files = list(self.work_folder.glob("*.mkv")) if self.work_folder else []
        if self.cancelled:
            row.result = "cancelled"
        elif core.rip_failed(code, output) or len(files) != 1:
            row.result = "failed"
        else:
            try:
                row.target = core.move_into_place(files[0], row.target)
                row.result = "done"
                row.override = row.episode  # stays put if the user edits other rows
            except OSError as error:
                row.result = "failed"
                output += f"\n{error}"
        self._remove_work_folder()
        if row.result == "failed":
            self.log += f"Title {row.title.id} ({row.target.name})\n{output}\n\n"
        self.done_bytes += row.title.size
        self._set_progress(self.done_bytes / self.total_bytes)
        if self.cancelled:
            for waiting in self.queue:
                waiting.result = "cancelled"
            self.queue = []
        self._rip_next()

    def _remove_work_folder(self) -> None:
        if self.work_folder:
            shutil.rmtree(self.work_folder, ignore_errors=True)
            self.work_folder = None

    def _rip_done(self) -> None:
        self.busy = ""
        self.progress.hide()
        self.taskbar.hide()
        rows = self.model.rows
        done = sum(row.result == "done" for row in rows)
        failed = sum(row.result == "failed" for row in rows)
        episodes = [row.episode for row in rows if row.episode is not None]
        self.last_run = LastRun(
            self.disc.fingerprint, rows, self._job(), self.start.value(),
            max(episodes, default=self.start.value() - 1) + 1,
        )
        self.summary = ""
        self.replan()

        if self.cancelled:
            self._say("Cancelled. Unfinished files were removed.", self.log)
            return
        try:
            playsound(str(BELL), block=False)
        except Exception as error:  # a missing sound must never look like a failed rip
            self.statusBar().showMessage(f"Notification sound failed: {error}", 5000)
        if failed:
            self._say(
                f"{failed} title{'s' if failed != 1 else ''} failed. The disc stays in "
                "the drive, so you can clean it and try again.",
                self.log,
            )
        else:
            self.summary = f"Finished: {done} title{'s' if done != 1 else ''} saved."
            self._say(self.summary)
            self.eject()

    def cancel(self) -> None:
        self.cancelled = True
        self.hint.setText("Stopping…")
        self.makemkv.stop()

    def _process_finished(self, code: int, output: str) -> None:
        if self.busy == "scan":
            self._scan_finished(output)
        elif self.busy == "rip":
            self._title_finished(code, output)

    # --- Other actions ----------------------------------------------------

    def eject(self) -> None:
        command = core.eject_command(self.device)
        if command and self.eject_process.state() == QProcess.ProcessState.NotRunning:
            self.preview.kill()
            self.eject_process.start(command[0], command[1:])

    def _eject_finished(self, code: int) -> None:
        if code != 0:
            error = self.eject_process.readAllStandardError().data().decode(errors="replace")
            self.statusBar().showMessage(f"Could not eject the disc: {error.strip()}", 10000)
        self.monitor.poll()

    def _start_preview(self) -> None:
        row = self._selected_row()
        command = core.preview_command(self.device, row.title) if row else None
        if command:
            self.preview.kill()
            self.preview.waitForFinished(2000)
            self.preview.start(command[0], command[1:])

    def _preview_finished(self, code: int, status: QProcess.ExitStatus) -> None:
        if code != 0 and status == QProcess.ExitStatus.NormalExit:
            self.statusBar().showMessage(
                "mpv could not play this title. Copy-protected DVDs need libdvdcss.", 10000
            )

    def _open_settings(self) -> None:
        before = [self.settings.length_range(movie) for movie in (False, True)]
        if SettingsDialog(self.settings, self).exec():
            after = [self.settings.length_range(movie) for movie in (False, True)]
            # Keep the user's edits unless the preselection rules changed.
            self._make_rows() if before != after else self.replan()

    def _show_log(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("MakeMKV log")
        dialog.resize(760, 420)
        text = QPlainTextEdit(self.log, readOnly=True)
        QVBoxLayout(dialog).addWidget(text)
        dialog.exec()

    def closeEvent(self, event) -> None:
        if self.busy == "rip":
            answer = QMessageBox.question(
                self,
                "Stop ripping?",
                "A rip is still running. Stop it and delete the unfinished file?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.monitor.stop()
        self.taskbar.hide()
        if self.makemkv.running:
            self.makemkv.stop_and_wait()
        self._remove_work_folder()
        self.preview.blockSignals(True)
        self.preview.kill()
        self.preview.waitForFinished(2000)
        event.accept()


def app_icon() -> QIcon:
    """Load the icon in fixed sizes, which Wayland needs to pass it on."""
    source, icon = QIcon(str(ICON)), QIcon()
    for size in (16, 22, 32, 48, 64, 128, 256):
        icon.addPixmap(source.pixmap(size, size))
    return icon


def run(device: str | None = None) -> int:
    app = QApplication([])
    app.setApplicationName("dvd-ripper")
    app.setApplicationDisplayName("DVD Ripper")
    app.setDesktopFileName("dvd-ripper")
    app.setWindowIcon(app_icon())
    window = MainWindow(device)
    window.show()
    return app.exec()
