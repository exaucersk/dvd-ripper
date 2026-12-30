"""Adds DVD Ripper to the application menu of the desktop."""

import os
import re
import shutil
import sys
from pathlib import Path

ICON = Path(__file__).resolve().parent / "ressources" / "icon.svg"

# The file name must match QApplication.setDesktopFileName(), so that the
# desktop connects the running window with this entry.
ENTRY = """\
[Desktop Entry]
Type=Application
Name=DVD Ripper
Comment=Rip DVDs to MKV files and name the episodes
Comment[de]=DVDs als MKV-Dateien speichern und Episoden benennen
Exec={command}
Icon=dvd-ripper
Terminal=false
Categories=AudioVideo;Video;
Keywords=DVD;MakeMKV;MKV;Rip;
StartupWMClass=dvd-ripper
"""


def current_program() -> Path:
    """The file that starts this program, for use in the menu entry."""
    appimage, mount = os.environ.get("APPIMAGE"), os.environ.get("APPDIR")
    # Programs started from another AppImage inherit its variables, so check
    # that this Python really runs from the mounted image.
    if appimage and mount and Path(sys.prefix).is_relative_to(mount):
        return Path(appimage)
    return Path(sys.argv[0]).absolute()


def _quote(path: Path) -> str:
    """Quote a path for the Exec key of a desktop entry."""
    # Backslashes are unescaped twice: as a string value, then as an argument.
    quoted = re.sub(r'(["`$\\])', r"\\\1", str(path)).replace("\\", "\\\\")
    return '"' + quoted.replace("%", "%%") + '"'


def install_menu_entry(program: Path) -> Path:
    """Create or update the menu entry that starts program. Return its path."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    icon = data / "icons" / "hicolor" / "scalable" / "apps" / "dvd-ripper.svg"
    entry = data / "applications" / "dvd-ripper.desktop"
    for path in (icon, entry):
        path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ICON, icon)
    entry.write_text(ENTRY.format(command=_quote(program)), encoding="utf-8")
    return entry
