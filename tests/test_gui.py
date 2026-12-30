import subprocess
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from dvd_ripper import core, gui


taskbar: list[int | None] = []  # what the taskbar icon was told to show
sounds: list[Path] = []  # what was played


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def make_window(app, tools, tmp_path, monkeypatch):
    monkeypatch.setattr(
        gui, "playsound", lambda sound, **kwargs: sounds.append(Path(sound))
    )
    sounds.clear()
    monkeypatch.setattr(
        gui.TaskbarProgress, "_send", lambda self, percent: taskbar.append(percent)
    )
    taskbar.clear()
    monkeypatch.setattr(core, "list_drives", lambda: [])
    monkeypatch.setattr(core, "drive_status", lambda device: core.DRIVE_DISC_OK)
    QSettings.setPath(
        QSettings.Format.NativeFormat, QSettings.Scope.UserScope, str(tmp_path / "config")
    )
    output = tmp_path / "out"
    output.mkdir()
    gui.Settings().output = output
    windows = []

    def make(device="iso:/fake.iso", scan=True):
        window = gui.MainWindow(device)
        windows.append(window)
        if scan:
            wait(lambda: window.disc or window.log)
        return window

    yield make
    for window in windows:
        window.busy = ""
        window.close()
        window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QSettings("dvd-ripper", "dvd-ripper").sync()


def wait(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        QCoreApplication.processEvents()
        time.sleep(0.005)


def rip(window):
    window.rip()
    assert window.busy == "rip"
    wait(lambda: not window.busy)


def files(tmp_path):
    out = tmp_path / "out"
    return {str(p.relative_to(out)): p.read_text() for p in out.rglob("*") if p.is_file()}


def results(window):
    return [row.result for row in window.model.rows]


def test_rip_episodes(make_window, tmp_path):
    window = make_window()
    assert not window.rip_button.isEnabled()  # no name yet
    window.series.setText("Show")
    assert window.rip_button.text() == "Rip 3 titles"
    model = window.model
    assert model.setData(model.index(3, gui.NAME), "Pilot")
    rip(window)
    # "source N" proves that the right title was ripped.
    assert files(tmp_path) == {
        "Show/01/Show - S01E01.mkv": "source 3",
        "Show/01/Show - S01E02 - Pilot.mkv": "source 4",
        "Show/01/Show - S01E03.mkv": "source 5",
    }
    assert not list((tmp_path / "out/Show/01").glob(".*"))
    assert taskbar[0] == 0 and taskbar[-2:] == [100, None]
    assert taskbar[:-1] == sorted(taskbar[:-1])
    assert len(sounds) == 1 and sounds[0].is_file()
    assert not window.rip_button.isEnabled()


def test_failed_title_can_be_retried(make_window, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "3")
    window = make_window("/dev/sr9")
    window.series.setText("Show")
    rip(window)
    assert results(window)[2:] == ["done", "failed", "done"]
    assert "Kratzer" in window.log
    assert len(sounds) == 1  # the user should come back and look
    assert not (tmp_path / "eject.log").exists()
    assert "Show/01/Show - S01E02.mkv" not in files(tmp_path)

    # Take it out to clean it and put it back in
    window._drive_status("/dev/sr9", 1)
    assert window.start.value() == 4
    window._drive_status("/dev/sr9", core.DRIVE_DISC_OK)
    wait(lambda: window.disc)
    assert window.start.value() == 1

    monkeypatch.delenv("FAKE_FAIL")
    assert window.rip_button.text() == "Rip 1 title"
    rip(window)
    assert files(tmp_path)["Show/01/Show - S01E02.mkv"] == "source 4"
    wait((tmp_path / "eject.log").exists)
    assert (tmp_path / "eject.log").read_text().strip() == "/dev/sr9"


def test_next_disc_continues_numbering(make_window, tmp_path, monkeypatch):
    window = make_window("/dev/sr9")
    window.series.setText("Show")
    rip(window)
    window._drive_status("/dev/sr9", 1)
    assert "episode 4" in window.disc_label.text()
    assert "3 titles saved" in window.disc_label.text()
    monkeypatch.setenv("FAKE_LABEL", "SHOW_D2")
    window._drive_status("/dev/sr9", core.DRIVE_DISC_OK)
    wait(lambda: window.disc)
    assert [row.episode for row in window.model.rows] == [None, None, 4, 5, 6]
    assert window.busy == ""  # waits for confirmation


def test_other_show_is_not_renumbered(make_window, monkeypatch):
    window = make_window("/dev/sr9")
    window.series.setText("Show")
    rip(window)
    window._drive_status("/dev/sr9", 1)
    window.series.setText("Other")
    window.start.setValue(1)
    monkeypatch.setenv("FAKE_LABEL", "OTHER_D1")
    window._drive_status("/dev/sr9", core.DRIVE_DISC_OK)
    wait(lambda: window.disc)
    assert window.start.value() == 1


def test_existing_episode_is_skipped(make_window, tmp_path):
    folder = tmp_path / "out/Show/01"
    folder.mkdir(parents=True)
    (folder / "Show - S01E01 - Old.mkv").write_text("old")
    window = make_window()
    window.series.setText("Show")
    index = window.model.index(2, gui.CHECK)
    state = window.model.data(index, Qt.ItemDataRole.CheckStateRole)
    assert state == Qt.CheckState.PartiallyChecked
    rip(window)
    assert files(tmp_path) == {
        "Show/01/Show - S01E01 - Old.mkv": "old",
        "Show/01/Show - S01E02.mkv": "source 4",
        "Show/01/Show - S01E03.mkv": "source 5",
    }


def test_cancel_removes_partial_file(make_window, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_HANG", "1")
    window = make_window()
    window.series.setText("Show")
    window.rip()
    wait(lambda: window.progress.value() > 0)
    window.cancel()
    wait(lambda: not window.busy)
    assert files(tmp_path) == {}
    assert results(window)[2:] == ["cancelled"] * 3
    assert taskbar[-1] is None
    assert not sounds


def test_movie(make_window, tmp_path):
    window = make_window()
    window.movie_mode.setChecked(True)
    window.movie.setText("Heat")
    window.year.setValue(1995)
    assert window.rip_button.text() == "Rip 1 title"
    # Selecting another title replaces the selection
    model = window.model
    model.setData(model.index(4, gui.CHECK), None, Qt.ItemDataRole.CheckStateRole)
    rip(window)
    assert files(tmp_path) == {"Movies/Heat (1995)/Heat (1995).mkv": "source 5"}


def test_unreadable_disc_shows_reason(make_window, monkeypatch):
    monkeypatch.setenv("FAKE_LABEL", "BROKEN")
    window = make_window()
    assert "Lesefehler" in window.disc_label.text()
    assert not window.rip_button.isEnabled()


def test_not_enough_space(make_window, monkeypatch):
    monkeypatch.setattr(core, "free_space", lambda path: 1000)
    window = make_window()
    window.series.setText("Show")
    assert "Not enough space" in window.hint.text()
    assert not window.rip_button.isEnabled()


def test_app_icon_is_loaded(app):
    icon = gui.app_icon()
    assert len(icon.availableSizes()) == 7
    assert not icon.pixmap(32, 32).toImage().allGray()


def test_table_shows_every_state(make_window):
    window = make_window()
    window.series.setText("Show")
    window.resize(1000, 500)
    window.show()
    model = window.model
    assert model.setData(model.index(3, gui.EPISODE), 1)
    assert not model.setData(model.index(3, gui.EPISODE), -1)
    texts = [model.data(model.index(row, gui.STATUS)) for row in range(5)]
    assert "Play all" in texts[1]
    assert texts[2] == texts[3] == "Episode 1 is assigned twice"
    assert not window.rip_button.isEnabled()
    assert model.data(model.index(2, gui.LENGTH)) == "0:21:00"
    assert not window.grab().isNull()  # paints all rows


def test_preview_plays_the_selected_title(make_window, tmp_path):
    window = make_window()
    assert not window.preview_button.isEnabled()
    window.table.selectRow(2)
    window.preview_button.click()
    wait((tmp_path / "mpv.log").exists)
    # The third title on the disc, counted from 0
    assert (tmp_path / "mpv.log").read_text().split()[-1] == "dvd://2"


@pytest.mark.parametrize("answer", ["Yes", "No"])
def test_closing_while_ripping(make_window, tmp_path, monkeypatch, answer):
    monkeypatch.setenv("FAKE_HANG", "1")
    button = getattr(QMessageBox.StandardButton, answer)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: button)
    window = make_window()
    window.series.setText("Show")
    window.show()
    window.rip()
    wait(lambda: files(tmp_path))
    closed = window.close()
    assert closed == (answer == "Yes")
    assert bool(files(tmp_path)) == (answer == "No")
    assert window.makemkv.running == (answer == "No")


def test_settings_dialog(make_window, tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    window = make_window()
    dialog = gui.SettingsDialog(window.settings, window)
    dialog.output.setText(str(tmp_path / "missing"))
    dialog.accept()
    dialog.output.setText(str(tmp_path))
    low, high = dialog.ranges[False]
    low.setValue(60)
    dialog.accept()
    assert len(warnings) == 2
    assert dialog.result() != QDialog.DialogCode.Accepted
    high.setValue(70)
    dialog.accept()
    assert gui.Settings().output == tmp_path
    assert gui.Settings().length_range(False) == (60, 70)
    assert gui.Settings().length_range(True) == core.MOVIE_RANGE


def test_changed_length_limits_change_the_selection(make_window, monkeypatch):
    window = make_window()

    def change(dialog):
        window.settings.set_length_range(False, 22, 25)
        return True

    monkeypatch.setattr(gui.SettingsDialog, "exec", change)
    window.settings_button.click()
    assert [row.wanted for row in window.model.rows] == [False] * 4 + [True]


def test_drive_is_polled(make_window, monkeypatch):
    status = [1]
    monkeypatch.setattr(core, "list_drives", lambda: [("/dev/sr9", "Drive")])
    monkeypatch.setattr(gui, "POLL_INTERVAL_MS", 20)
    monkeypatch.setattr(core, "drive_status", lambda device: status[0])
    window = make_window(None, scan=False)
    wait(lambda: window.last_status == 1)
    assert "Insert a disc" in window.disc_label.text()
    status[0] = core.DRIVE_DISC_OK
    wait(lambda: window.disc)
    status[0] = 2
    wait(lambda: not window.disc)


def test_no_drive(make_window):
    window = make_window(None, scan=False)
    assert "No optical drive" in window.disc_label.text()
    window.rescan_button.click()
    assert not window.busy


def test_missing_programs(make_window, tools, monkeypatch):
    (tools / "makemkvcon").unlink()
    monkeypatch.setenv("PATH", str(tools))
    window = make_window(scan=False)
    assert "Not installed: makemkvcon" in window.disc_label.text()


def test_taskbar_signal(monkeypatch):
    sent = []

    class Bus:
        @staticmethod
        def sessionBus():
            return Bus

        send = sent.append

    monkeypatch.setattr(gui, "QDBusConnection", Bus)
    progress = gui.TaskbarProgress()
    for fraction in (0, 0.501, 0.502):
        progress.show(fraction)
    progress.hide()
    # Only real changes are sent
    assert [message.arguments()[1] for message in sent] == [
        {"progress": 0.0, "progress-visible": True},
        {"progress": 0.5, "progress-visible": True},
        {"progress": 0.0, "progress-visible": False},
    ]
    assert sent[0].arguments()[0] == "application://dvd-ripper.desktop"


def test_application_starts(tools, tmp_path):
    code = (
        "import sys; from PySide6.QtWidgets import QApplication; from dvd_ripper import gui;"
        "QApplication.exec = lambda *args: 0; sys.exit(gui.run('iso:/fake.iso'))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=20
    )
    assert result.returncode == 0, result.stderr
