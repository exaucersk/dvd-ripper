"""Logic shared by the command line and the GUI.

Nothing in here prints, exits, or starts a rip on its own: it builds
``makemkvcon`` commands, interprets their output, and plans file names.
"""

import csv
import fcntl
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

# Length limits in minutes that mark a title as an episode or a movie.
TV_RANGE = (15, 25)
MOVIE_RANGE = (60, 180)

# MakeMKV message codes. The texts are localized, so only codes are reliable.
MSG_TITLE_FAILED = 5003
MSG_OPEN_FAILED = 5010
MSG_COPY_INCOMPLETE = 5037
PROGRESS_SAVING = 5024
_ROUTINE_MESSAGES = {1005, 3007, 3025, 3028, 5010, 5011, 5014, 5036, 5042}

# Results of the Linux CDROM_DRIVE_STATUS ioctl.
_CDROM_DRIVE_STATUS = 0x5326
DRIVE_DISC_OK = 4

BLOCK_DEVICES = Path("/sys/class/block")


@dataclass
class Title:
    id: int
    seconds: int = 0
    size: int = 0
    chapters: int = 0
    source_title: int | None = None  # number of the title on the DVD, from 1
    audio: list[str] = field(default_factory=list)
    subtitles: list[str] = field(default_factory=list)


@dataclass
class Disc:
    label: str = ""
    is_dvd: bool = False
    titles: list[Title] = field(default_factory=list)

    @property
    def fingerprint(self) -> tuple:
        return (self.label, *((t.seconds, t.size) for t in self.titles))


@dataclass
class Row:
    """One disc title together with what the user wants to do with it."""

    title: Title
    wanted: bool = False
    override: int | None = None  # episode number typed by the user
    name: str = ""
    note: str = ""
    result: str = ""  # "", queued, ripping, done, failed, cancelled
    # Filled in by plan_episodes() / plan_movie():
    episode: int | None = None
    target: Path | None = None
    existing: str = ""
    problem: str = ""

    @property
    def pending(self) -> bool:
        return self.wanted and not self.existing and self.result != "done"


# --- makemkvcon -----------------------------------------------------------


def makemkv_source(device: str) -> str:
    """makemkvcon only accepts device paths with a ``dev:`` prefix."""
    return f"dev:{device}" if device.startswith("/dev/") else device


def scan_command(device: str, min_seconds: int) -> list[str]:
    return [
        "makemkvcon", "-r", "info", makemkv_source(device),
        f"--minlength={min_seconds}",
    ]


def rip_command(
    device: str, title_id: int | str, folder: Path, min_seconds: int
) -> list[str]:
    """Build the rip command.

    MakeMKV numbers only the titles that pass ``--minlength``, so min_seconds
    must be the value used for the scan. Otherwise the ID means another title.
    """
    return [
        "makemkvcon", "mkv", makemkv_source(device), str(title_id), str(folder),
        "-r", "--progress=-same", f"--minlength={min_seconds}",
    ]


def parse_line(line: str) -> tuple[str, list[str]]:
    """Split a robot-mode line such as ``TINFO:0,9,0,"0:21:00"``."""
    kind, separator, rest = line.strip().partition(":")
    if not separator or not kind.isupper():
        return "", []
    return kind, next(csv.reader([rest], escapechar="\\"), [])


def _seconds(text: str) -> int:
    total = 0
    for part in text.split(":"):
        total = total * 60 + int(part)
    return total


def parse_disc(output: str) -> Disc:
    disc = Disc()
    titles: dict[int, Title] = {}
    streams: dict[tuple[int, int], dict[int, str]] = {}

    for line in output.splitlines():
        kind, values = parse_line(line)
        try:
            if kind == "CINFO":
                if values[0] == "1":
                    disc.is_dvd = values[1] == "6206"
                elif values[0] in ("2", "32") and not disc.label:
                    disc.label = values[2]
            elif kind == "TINFO":
                title_id, attribute, value = int(values[0]), int(values[1]), values[3]
                title = titles.setdefault(title_id, Title(title_id))
                if attribute == 8:
                    title.chapters = int(value)
                elif attribute == 9:
                    title.seconds = _seconds(value)
                elif attribute == 11:
                    title.size = int(value)
                elif attribute == 24:
                    title.source_title = int(value)
            elif kind == "SINFO":
                stream = streams.setdefault((int(values[0]), int(values[1])), {})
                stream[int(values[2])] = values[4]
                if values[2] == "1":
                    stream[-1] = values[3]  # language-independent type code
        except (IndexError, ValueError):
            continue

    for (title_id, _), stream in sorted(streams.items()):
        title = titles.setdefault(title_id, Title(title_id))
        languages = {"6202": title.audio, "6203": title.subtitles}.get(stream.get(-1, ""))
        language = stream.get(3) or "?"
        if languages is not None and language not in languages:
            languages.append(language)

    disc.titles = [titles[key] for key in sorted(titles)]
    return disc


def _failed(returncode: int, output: str, *codes: int) -> bool:
    """makemkvcon exits with 0 after most errors, so check its messages too."""
    lines = (parse_line(line) for line in output.splitlines())
    return returncode != 0 or any(
        kind == "MSG" and values[0] in map(str, codes) for kind, values in lines
    )


def scan_failed(returncode: int, output: str) -> bool:
    return _failed(returncode, output, MSG_OPEN_FAILED)


def rip_failed(returncode: int, output: str) -> bool:
    return _failed(
        returncode, output, MSG_OPEN_FAILED, MSG_TITLE_FAILED, MSG_COPY_INCOMPLETE
    )


def error_text(output: str) -> str:
    """The most useful MakeMKV message to show for a failed run."""
    messages = []
    for line in output.splitlines():
        kind, values = parse_line(line)
        if kind == "MSG" and len(values) > 3 and int(values[0]) not in _ROUTINE_MESSAGES:
            messages.append(values[3].strip())
    return messages[0] if messages else ""


# --- Drives ---------------------------------------------------------------


def list_drives() -> list[tuple[str, str]]:
    """Return (device path, readable name) for every optical drive."""
    drives = []
    for block in sorted(BLOCK_DEVICES.glob("sr*")):
        parts = []
        for name in ("vendor", "model"):
            try:
                parts.append((block / "device" / name).read_text().strip())
            except OSError:
                pass
        device = f"/dev/{block.name}"
        drives.append((device, " ".join([*parts, f"({device})"])))
    return drives


def drive_status(device: str) -> int:
    """Return the CDROM_DRIVE_STATUS value, or 0 if the drive is unavailable."""
    try:
        fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return 0
    try:
        return fcntl.ioctl(fd, _CDROM_DRIVE_STATUS, 0)
    except OSError:
        return 0
    finally:
        os.close(fd)


def eject_command(device: str, output: str = "") -> list[str] | None:
    """Return the eject command for a MakeMKV source, None for disc images.

    ``disc:N`` is MakeMKV's own numbering. Its output maps it to a device path.
    """
    path = device.removeprefix("dev:")
    if path.startswith("/dev/"):
        return ["eject", path]
    if not device.startswith("disc:"):
        return None
    for line in output.splitlines():
        kind, values = parse_line(line)
        if kind == "DRV" and values[0] == device.removeprefix("disc:") and values[-1]:
            return ["eject", values[-1]]
    return ["eject"]


def preview_command(device: str, title: Title) -> list[str] | None:
    """Return the mpv command that plays a title straight from the disc."""
    path = re.sub(r"^(dev|iso):", "", device)
    if title.source_title is None or not path.startswith("/"):
        return None
    # mpv counts DVD titles from 0, the disc counts from 1.
    return [
        "mpv", "--force-window=yes", f"--dvd-device={path}",
        f"--title=Title {title.id} preview", f"dvd://{title.source_title - 1}",
    ]


# --- Names and planning ---------------------------------------------------


def sanitize_name(name: str) -> str:
    name = name.replace("/", "").replace("\\", "").replace("\x00", "")
    name = re.sub(r"\.{2,}", "", name)
    name = name.strip(". ")
    return name or "untitled"


def episode_filename(series: str, season: str, episode: int, name: str = "") -> str:
    suffix = f" - {sanitize_name(name)}" if name.strip() else ""
    return f"{series} - S{season}E{episode:02d}{suffix}.mkv"


def movie_filename(movie: str, year: int | str | None = None) -> str:
    return f"{movie} ({year}).mkv" if year else f"{movie}.mkv"


def tv_folder(base: Path, series: str, season: str) -> Path:
    return base / series / season


def movie_folder(base: Path, movie: str, year: int | str | None = None) -> Path:
    return base / "Movies" / (f"{movie} ({year})" if year else movie)


def existing_episodes(folder: Path, series: str, season: str) -> dict[int, str]:
    """Map episode numbers to files in folder, whatever their episode title."""
    pattern = re.compile(rf"{re.escape(series)} - S{season}E(\d+)(?!\d).*\.mkv")
    found = {}
    if folder.is_dir():
        for path in sorted(folder.iterdir()):
            if match := pattern.fullmatch(path.name):
                found.setdefault(int(match.group(1)), path.name)
    return found


def make_rows(disc: Disc, length_range: tuple[int, int], is_movie: bool) -> list[Row]:
    """Create the rows for a disc with a sensible preselection."""
    low, high = (minutes * 60 for minutes in length_range)
    rows = [Row(title) for title in disc.titles]
    seen: dict[tuple[int, int], int] = {}

    for row in rows:
        title = row.title
        original = seen.setdefault((title.seconds, title.size), title.id)
        if original != title.id:
            row.note = f"Possible duplicate of title {original}"
        row.wanted = low <= title.seconds <= high and not row.note

    if is_movie:
        candidates = [row for row in rows if row.wanted]
        longest = max(candidates, key=lambda row: row.title.seconds, default=None)
        for row in rows:
            row.wanted = row is longest
        return rows

    episodes = [row.title.seconds for row in rows if row.wanted]
    for row in rows:
        others = episodes.copy()
        if row.wanted:
            others.remove(row.title.seconds)
        total = sum(others)
        if len(others) > 1 and abs(total - row.title.seconds) <= max(30, total * 0.02):
            row.note = "Probably “Play all”"
            row.wanted = False
    return rows


def _check_target(row: Row) -> None:
    if row.target and len(os.fsencode(row.target.name)) > 255:
        row.problem = "File name is too long"


def plan_episodes(
    rows: list[Row], base: Path, series: str, season: int, start: int
) -> int:
    """Assign episode numbers and targets. Return the next free number.

    Every wanted title reserves its number, even if the file already exists or
    the rip fails, so the titles after it keep theirs.
    """
    padded = f"{season:02d}"
    series = sanitize_name(series)
    folder = tv_folder(base, series, padded)
    existing = existing_episodes(folder, series, padded)
    used: dict[int, Row] = {}
    following = start

    for row in rows:
        row.episode = row.target = None
        row.existing = row.problem = ""
        if not row.wanted:
            continue
        row.episode = following if row.override is None else row.override
        following = max(following, row.episode + 1)
        row.target = folder / episode_filename(series, padded, row.episode, row.name)
        row.existing = existing.get(row.episode, "")
        _check_target(row)
        if row.episode in used:
            row.problem = used[row.episode].problem = (
                f"Episode {row.episode} is assigned twice"
            )
        used[row.episode] = row
    return following


def plan_movie(rows: list[Row], base: Path, movie: str, year: int | None) -> None:
    movie = sanitize_name(movie)
    for row in rows:
        row.episode = row.target = None
        row.existing = row.problem = ""
        if row.wanted:
            row.target = movie_folder(base, movie, year) / movie_filename(movie, year)
            row.existing = row.target.name if row.target.exists() else ""
            _check_target(row)


def free_space(path: Path) -> int:
    """Free bytes at path, which does not have to exist yet."""
    while not path.exists():
        path = path.parent
    return shutil.disk_usage(path).free


def move_into_place(source: Path, target: Path) -> Path:
    """Move a finished rip to target without ever replacing another file."""
    candidate, number = target, 2
    while candidate.exists():
        candidate = target.with_name(f"{target.stem} ({number}){target.suffix}")
        number += 1
    return source.rename(candidate)
