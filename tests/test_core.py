from pathlib import Path

import pytest

from dvd_ripper import core
from dvd_ripper.core import Disc, Row, Title


def disc(*lengths):
    return Disc("X", True, [Title(i, s, s * 1000) for i, s in enumerate(lengths)])


def wanted(rows):
    return [row.title.id for row in rows if row.wanted]


def episodes(rows):
    return [row.episode for row in rows]


def tv_rows(count):
    return [Row(Title(i, 1300 + i, 1), wanted=True) for i in range(count)]


def test_parse_disc():
    parsed = core.parse_disc(
        'CINFO:1,6206,"DVD"\nCINFO:2,0,"SHOW \\"A\\", D1"\n'
        'TINFO:0,9,0,"1:04:30"\nTINFO:0,8,0,"7"\nTINFO:0,11,0,"581558272"\n'
        'TINFO:0,24,0,"02"\n'
        'SINFO:0,1,1,6202,"Audio"\nSINFO:0,1,3,0,"ger"\n'
        'SINFO:0,2,1,6202,"Audio"\nSINFO:0,2,3,0,"ger"\n'
        'SINFO:0,3,1,6203,"Untertitel"\nSINFO:0,3,3,0,"eng"\n'
        'TINFO:broken\ngarbage\n'
    )
    assert parsed.label == 'SHOW "A", D1'
    assert parsed.is_dvd
    assert parsed.titles == [Title(0, 3870, 581558272, 7, 2, ["ger"], ["eng"])]


def test_failure_is_detected_despite_exit_code_zero():
    failed = 'MSG:5003,0,2,"Titel 3 schlug fehl","x","3","y"'
    assert core.rip_failed(0, failed)
    assert core.rip_failed(1, "")
    assert core.scan_failed(0, 'MSG:5010,0,0,"Öffnen schlug fehl","x"')
    assert not core.scan_failed(0, 'MSG:5011,0,0,"Erfolgreich","x"')
    assert not core.rip_failed(0, 'MSG:5036,260,1,"1 Titel gesichert","x","1"')


def test_scan_and_rip_use_the_same_numbering():
    assert "--minlength=900" in core.scan_command("disc:0", 900)
    assert "--minlength=900" in core.rip_command("disc:0", 1, Path("/x"), 900)


@pytest.mark.parametrize(
    ("device", "expected"),
    [
        ("/dev/sr1", ["eject", "/dev/sr1"]),
        ("dev:/dev/sr1", ["eject", "/dev/sr1"]),
        ("disc:1", ["eject", "/dev/sr5"]),
        ("disc:3", ["eject"]),
        ("iso:/x.iso", None),
    ],
)
def test_eject_targets_the_used_drive(device, expected):
    output = 'DRV:0,2,999,1,"A","D","/dev/sr0"\nDRV:1,2,999,1,"B","D","/dev/sr5"'
    assert core.eject_command(device, output) == expected


def test_preview_converts_title_number():
    command = core.preview_command("/dev/sr0", Title(0, source_title=3))
    assert command[-1] == "dvd://2"
    assert "--dvd-device=/dev/sr0" in command
    assert core.preview_command("disc:0", Title(0, source_title=3)) is None
    assert core.preview_command("/dev/sr0", Title(0)) is None


def test_play_all_is_marked_and_not_selected():
    rows = core.make_rows(disc(120, 3870, 1260, 1290, 1320), (15, 25), False)
    assert wanted(rows) == [2, 3, 4]
    assert "Play all" in rows[1].note
    # Also when the length limits are wide enough to include it
    rows = core.make_rows(disc(3870, 1260, 1290, 1320), (15, 90), False)
    assert wanted(rows) == [1, 2, 3]


def test_duplicates_are_marked_and_not_selected():
    rows = core.make_rows(disc(1260, 1290, 1260), (15, 25), False)
    assert wanted(rows) == [0, 1]
    assert rows[2].note == "Possible duplicate of title 0"


def test_only_longest_movie_is_selected():
    assert wanted(core.make_rows(disc(3700, 7200, 5000), (60, 180), True)) == [1]
    assert wanted(core.make_rows(disc(100), (60, 180), True)) == []


def test_existing_episode_keeps_its_number(tmp_path):
    folder = tmp_path / "Show" / "01"
    folder.mkdir(parents=True)
    (folder / "Show - S01E02 - Some title.mkv").touch()
    (folder / "Show - S01E030.mkv").touch()
    rows = tv_rows(3)
    assert core.plan_episodes(rows, tmp_path, "Show", 1, 1) == 4
    assert episodes(rows) == [1, 2, 3]
    assert [row.pending for row in rows] == [True, False, True]


def test_swapped_episodes_and_conflicts(tmp_path):
    rows = tv_rows(3)
    rows[0].override, rows[1].override = 2, 1
    assert core.plan_episodes(rows, tmp_path, "Show", 1, 1) == 4
    assert episodes(rows) == [2, 1, 3]
    assert not any(row.problem for row in rows)
    rows[1].override = 2
    core.plan_episodes(rows, tmp_path, "Show", 1, 1)
    assert rows[0].problem and rows[1].problem and not rows[2].problem


def test_deselected_title_frees_its_number(tmp_path):
    rows = tv_rows(3)
    rows[0].wanted = False
    core.plan_episodes(rows, tmp_path, "Show", 1, 5)
    assert episodes(rows) == [None, 5, 6]


def test_file_names(tmp_path):
    rows = tv_rows(2)
    rows[0].name = "AC/DC..."
    rows[1].name = "x" * 300
    core.plan_episodes(rows, tmp_path, "../My Show", 2, 9)
    assert rows[0].target == tmp_path / "My Show/02/My Show - S02E09 - ACDC.mkv"
    assert rows[1].problem == "File name is too long"
    assert core.episode_filename("Show", "01", 3) == "Show - S01E03.mkv"
    assert core.movie_filename("Heat", 1995) == "Heat (1995).mkv"


def test_finished_rip_never_replaces_a_file(tmp_path):
    source, target = tmp_path / "new", tmp_path / "a.mkv"
    source.write_text("new")
    target.write_text("old")
    assert core.move_into_place(source, target).name == "a (2).mkv"
    assert target.read_text() == "old"


def test_error_text_prefers_the_cause():
    output = (
        'MSG:1005,0,1,"gestartet","x"\nMSG:2003,0,1,"Lesefehler","x"\n'
        'MSG:5010,0,0,"Öffnen schlug fehl","x"'
    )
    assert core.error_text(output) == "Lesefehler"
    assert core.error_text("") == ""


def test_list_drives(tmp_path, monkeypatch):
    device = tmp_path / "sr0" / "device"
    device.mkdir(parents=True)
    (device / "vendor").write_text("ASUS    \n")
    (device / "model").write_text("SDRW\n")
    (tmp_path / "sr1").mkdir()
    (tmp_path / "sda").mkdir()
    monkeypatch.setattr(core, "BLOCK_DEVICES", tmp_path)
    assert core.list_drives() == [
        ("/dev/sr0", "ASUS SDRW (/dev/sr0)"),
        ("/dev/sr1", "(/dev/sr1)"),
    ]


def test_drive_status_of_unusable_device(tmp_path):
    assert core.drive_status(str(tmp_path / "missing")) == 0
    (tmp_path / "file").touch()
    assert core.drive_status(str(tmp_path / "file")) == 0


def test_free_space_of_missing_folder(tmp_path):
    assert core.free_space(tmp_path / "not" / "there") > 0


@pytest.mark.parametrize(
    ("name", "expected"),
    [("AC/DC", "ACDC"), ("..", "untitled"), (" Wait... ", "Wait"), ("a\0b\\c", "abc")],
)
def test_sanitize_name(name, expected):
    assert core.sanitize_name(name) == expected
