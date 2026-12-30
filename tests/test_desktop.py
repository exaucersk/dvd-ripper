import sys
from pathlib import Path

from dvd_ripper.desktop import current_program, install_menu_entry


def test_menu_entry(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    install_menu_entry(Path("/old/dvd-ripper"))
    entry = install_menu_entry(Path("/my apps/100%/dvd-ripper"))
    assert entry == tmp_path / "applications/dvd-ripper.desktop"
    assert 'Exec="/my apps/100%%/dvd-ripper"\n' in entry.read_text()
    assert (tmp_path / "icons/hicolor/scalable/apps/dvd-ripper.svg").is_file()


def test_current_program(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["/bin/dvd-ripper"])
    monkeypatch.setattr(sys, "prefix", "/tmp/.mount_dvd/python")
    monkeypatch.setenv("APPIMAGE", "/home/me/DVD_Ripper.AppImage")
    monkeypatch.setenv("APPDIR", "/tmp/.mount_dvd")
    assert current_program() == Path("/home/me/DVD_Ripper.AppImage")
    # Started from a terminal that is itself an AppImage
    monkeypatch.setenv("APPDIR", "/tmp/.mount_terminal")
    assert current_program() == Path("/bin/dvd-ripper")
