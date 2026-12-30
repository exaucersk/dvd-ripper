import shutil
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt
from PySide6.QtWidgets import QApplication

from dvd_ripper import core, gui


taskbar: list[int | None] = []  # what the taskbar icon was told to show


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def make_window(app, tmp_path, monkeypatch):
    tools = tmp_path / "bin"
    tools.mkdir()
    shutil.copy(Path(__file__).with_name("fake_makemkvcon.py"), tools / "makemkvcon")
    eject = tools / "eject"
    eject.write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/ejected\n')
    eject.chmod(0o755)
    monkeypatch.setenv("PATH", str(tools), prepend=":")
    monkeypatch.setattr(gui, "playsound", lambda *args, **kwargs: None)
    monkeypatch.setattr(gui.TaskbarProgress, "_send", lambda self, percent: taskbar.append(percent))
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

    def make(device="iso:/fake.iso"):
        window = gui.MainWindow(device)
        windows.append(window)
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
    assert not window.rip_button.isEnabled()


def test_failed_title_can_be_retried(make_window, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "3")
    window = make_window("/dev/sr9")
    window.series.setText("Show")
    rip(window)
    assert results(window)[2:] == ["done", "failed", "done"]
    assert "Kratzer" in window.log
    assert not (tmp_path / "ejected").exists()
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
    wait((tmp_path / "ejected").exists)
    assert (tmp_path / "ejected").read_text().strip() == "/dev/sr9"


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
