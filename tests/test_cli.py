import os
import signal
import subprocess
import sys
import time

import pytest

from dvd_ripper import core, main


@pytest.fixture
def cli(tools, tmp_path, monkeypatch):
    """Run the command line in a temporary home folder, return its exit code."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(main, "playsound", lambda path: None)
    monkeypatch.setattr(core.shutil, "disk_usage", lambda path: Usage(100))

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["dvd-ripper", *args])
        try:
            main.main()
        except SystemExit as error:
            return error.code
        return 0

    return run


class Usage:
    def __init__(self, gigabytes):
        self.free = gigabytes * 1024**3


def videos(tmp_path):
    base = tmp_path / "Videos"
    return {str(p.relative_to(base)): p.read_text() for p in base.rglob("*.mkv")}


def test_rips_the_scanned_episodes(cli, tmp_path):
    assert cli("-S", "Show", "-s", "1", "-d", "1", "-e", "4") == 0
    # The short first title shifts MakeMKV's numbering. "source N" proves that
    # the titles found by the scan are the ones that were ripped.
    assert videos(tmp_path) == {
        "Show/01/Show - S01E04.mkv": "source 3",
        "Show/01/Show - S01E05.mkv": "source 4",
        "Show/01/Show - S01E06.mkv": "source 5",
    }


def test_failed_episode_keeps_its_number(cli, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_FAIL", "2")
    assert cli("-S", "Show", "-s", "1", "-d", "1") == 0
    assert videos(tmp_path) == {
        "Show/01/Show - S01E01.mkv": "source 3",
        "Show/01/Show - S01E03.mkv": "source 5",
    }
    assert "Kratzer auf der Disc" in capsys.readouterr().out


def test_existing_episode_is_not_replaced(cli, tmp_path):
    folder = tmp_path / "Videos/Show/01"
    folder.mkdir(parents=True)
    (folder / "Show - S01E01.mkv").write_text("old")
    assert cli("-S", "Show", "-s", "1", "-d", "1") == 0
    assert videos(tmp_path)["Show/01/Show - S01E01.mkv"] == "old"
    assert videos(tmp_path)["Show/01/Show - S01E02.mkv"] == "source 4"


def test_next_disc_continues_numbering(cli, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "3")  # the last episode of each disc
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    assert cli("-S", "Show", "-s", "2", "-d", "2") == 0
    assert sorted(videos(tmp_path)) == [
        f"Show/02/Show - S02E{number:02d}.mkv" for number in (1, 2, 4, 5)
    ]


def test_missing_next_disc_stops(cli, monkeypatch, capsys):
    monkeypatch.setattr(
        "builtins.input", lambda prompt: monkeypatch.setenv("FAKE_LABEL", "BROKEN")
    )
    monkeypatch.setattr(main.wait_for_disc, "__defaults__", ("disc:0", 0.2, 0.05))
    assert cli("-S", "Show", "-s", "1", "-d", "2") == 1
    assert "Timed out" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ((), "Movies/Heat/Heat.mkv"),
        (("-y", "1995"), "Movies/Heat (1995)/Heat (1995).mkv"),
    ],
)
def test_movie(cli, tmp_path, args, expected):
    assert cli("-m", "-M", "Heat", *args) == 0
    assert videos(tmp_path) == {expected: "source 2"}


@pytest.mark.parametrize(
    ("device", "ejected"), [("/dev/sr3", "/dev/sr3"), ("disc:0", "/dev/sr7")]
)
def test_ejects_the_used_drive(cli, tmp_path, monkeypatch, device, ejected):
    # disc:N is resolved through the drive list that MakeMKV prints
    monkeypatch.setenv("FAKE_LENGTHS", "1300")
    assert cli("-S", "Show", "-s", "1", "-d", "1", "-D", device) == 0
    assert (tmp_path / "eject.log").read_text().strip() == ejected


def test_unreadable_disc(cli, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_LABEL", "BROKEN")
    assert cli("-S", "Show", "-s", "1", "-d", "1") == 1
    assert "Lesefehler" in capsys.readouterr().out


def test_disc_without_matching_titles(cli, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_LENGTHS", "3000")
    assert cli("-S", "Show", "-s", "1", "-d", "1") == 0
    assert "No titles found" in capsys.readouterr().out
    assert videos(tmp_path) == {}


@pytest.mark.parametrize(("free", "code"), [(10, 0), (8, 1)])
def test_needs_nine_gigabytes_per_disc(cli, tmp_path, monkeypatch, free, code):
    monkeypatch.setattr(core.shutil, "disk_usage", lambda path: Usage(free))
    assert cli("-S", "Show", "-s", "1", "-d", "1") == code
    assert len(videos(tmp_path)) == (3 if code == 0 else 0)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["-S", "Show"], "TV mode requires"),
        (["-e", "3"], "TV mode requires"),
        (["-S", "Show", "-s", "0", "-d", "1"], "Season must be"),
        (["-S", "Show", "-s", "1", "-d", "-1"], "Total Discs must be"),
        (["-m"], "requires -M"),
        (["-M", "Heat"], "requires -m"),
        (["-m", "-M", "Heat", "-y", "1500"], "Year must be"),
        (["-m", "-M", "Heat", "-S", "Show"], "Cannot use"),
        (["-h"], "usage:"),
    ],
)
def test_invalid_arguments(cli, capsys, args, message):
    assert cli(*args) == 2
    assert message in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["makemkvcon", "eject"])
def test_missing_program(cli, tools, monkeypatch, capsys, missing):
    (tools / missing).unlink()
    monkeypatch.setenv("PATH", str(tools))
    assert cli("-S", "Show", "-s", "1", "-d", "1") == 1
    assert f"'{missing}' not found" in capsys.readouterr().out


def test_opens_gui_without_job(cli, monkeypatch):
    devices = []
    monkeypatch.setattr("dvd_ripper.gui.run", lambda device: devices.append(device) or 0)
    assert cli() == 0
    assert cli("-D", "/dev/sr1") == 0
    assert devices == [None, "/dev/sr1"]


def test_gui_without_display(cli, monkeypatch, capsys):
    for name in ("WAYLAND_DISPLAY", "DISPLAY", "QT_QPA_PLATFORM"):
        monkeypatch.delenv(name, raising=False)
    assert cli() == 2
    assert "No display" in capsys.readouterr().out


def test_install_menu_entry(cli, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert cli("--install-menu-entry") == 0
    assert (tmp_path / "data/applications/dvd-ripper.desktop").is_file()


def test_ctrl_c_removes_the_partial_file(tools, tmp_path):
    folder = tmp_path / "Videos/Show/01"
    folder.mkdir(parents=True)
    (folder / "other.mkv").write_text("keep")
    # Check the space first, so that a full disk is not mistaken for a bug
    if core.free_space(tmp_path) < 9 * 1024**3:
        pytest.skip("needs 9 GB of free space")
    process = subprocess.Popen(
        [sys.executable, "-m", "dvd_ripper.main", "-S", "Show", "-s", "1", "-d", "1"],
        env={**os.environ, "HOME": str(tmp_path), "FAKE_HANG": "1"},
        stdout=subprocess.PIPE, text=True,
    )
    deadline = time.monotonic() + 10
    while len(videos(tmp_path)) < 2:
        assert time.monotonic() < deadline, "the rip did not start"
        time.sleep(0.02)
    process.send_signal(signal.SIGINT)
    output, _ = process.communicate(timeout=10)
    assert "Removed 1 partial file" in output
    assert videos(tmp_path) == {"Show/01/other.mkv": "keep"}
