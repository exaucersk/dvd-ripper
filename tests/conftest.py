import os
import shutil
from pathlib import Path

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"


@pytest.fixture
def tools(tmp_path, monkeypatch):
    """Put simulated external programs first in PATH and return their folder.

    Each call of eject or mpv is recorded as a line in tmp_path/<program>.log.
    """
    folder = tmp_path / "bin"
    folder.mkdir()
    shutil.copy(Path(__file__).with_name("fake_makemkvcon.py"), folder / "makemkvcon")
    for name in ("eject", "mpv"):
        script = folder / name
        script.write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path}/{name}.log"\n')
        script.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder), prepend=":")
    return folder
