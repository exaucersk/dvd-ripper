#!/usr/bin/env python3

import os
import sys
import time
import shutil
from pathlib import Path
import argparse
import subprocess
import importlib.metadata
from playsound3 import playsound

from dvd_ripper import core
from dvd_ripper.core import MOVIE_RANGE, TV_RANGE, sanitize_name
from dvd_ripper.desktop import current_program, install_menu_entry


__version__ = importlib.metadata.version("dvd_ripper")

_rip_save_path: Path | None = None
_rip_existing_files: set[Path] | None = None


def check_disk_space(path: Path, *, disc_count: int = 1) -> bool:
    """Return True if at least 9 GB per disc is free at path."""
    required_bytes = disc_count * 9 * 1024**3
    usage = shutil.disk_usage(path)
    if usage.free < required_bytes:
        free_gb = usage.free / (1024**3)
        needed_gb = required_bytes / (1024**3)
        print(
            f"❌ Not enough disk space at {path}. "
            f"Free: {free_gb:.1f} GB, needed: ~{needed_gb:.1f} GB."
        )
        return False
    return True


def get_valid_titles(
    min_length: int = TV_RANGE[0],
    max_length: int = TV_RANGE[1],
    is_movie: bool = False,
    device: str = "disc:0",
):
    print("Scanning disc for titles...")

    if is_movie:
        min_length, max_length = MOVIE_RANGE
    min_length *= 60
    max_length *= 60

    command = core.scan_command(device, min_length)
    result = subprocess.run(command, capture_output=True, text=True)

    if core.scan_failed(result.returncode, result.stdout):
        details = (
            core.error_text(result.stdout) or result.stderr.strip() or "No readable disc"
        )
        print(f"❌ Failed to scan disc: {details}")
        sys.exit(1)

    valid_titles = []

    for title in core.parse_disc(result.stdout).titles:
        if min_length <= title.seconds <= max_length:
            valid_titles.append(str(title.id))
            print(f"Found valid Title {title.id} ({title.seconds} seconds)")
    return valid_titles


def rip_titles(
    *,
    titles: list[str],
    series_name: str | None = None,
    season: str | None = None,
    start_ep: int = 1,
    movie_name: str | None = None,
    year: str | None = None,
    is_movie: bool = False,
    device: str = "disc:0",
    min_length: int | None = None,
):
    """Rip titles. min_length (minutes) must match the scan that found them."""
    if min_length is None:
        min_length = (MOVIE_RANGE if is_movie else TV_RANGE)[0]

    if not titles:
        print("No titles found matching the length requirements.")
        return start_ep
    else:
        base_path = Path.home() / "Videos"

        if is_movie:
            save_path = core.movie_folder(base_path, movie_name, year).absolute()
        else:
            save_path = core.tv_folder(base_path, series_name, season).absolute()

        save_path.mkdir(parents=True, exist_ok=True)

        if not check_disk_space(save_path):
            sys.exit(1)

        next_ep = start_ep if is_movie else start_ep + len(titles)

        output = ""

        for title_index, title in enumerate(titles):
            current_ep = start_ep + title_index
            print(f"\nRipping Title {title}...")

            existing_files = set(save_path.glob("*.mkv"))

            global _rip_save_path, _rip_existing_files
            _rip_save_path = save_path
            _rip_existing_files = existing_files

            rip_command = core.rip_command(device, title, save_path, min_length * 60)
            result = subprocess.run(rip_command, capture_output=True, text=True)
            output = result.stdout or ""

            _rip_save_path = None
            _rip_existing_files = None

            if core.rip_failed(result.returncode, output):
                print(f"❌ Failed to rip Title {title}.")
                details = core.error_text(output) or (result.stderr or "").strip()[-500:]
                if details:
                    print(f"   makemkvcon: {details}")
                new_files = set(save_path.glob("*.mkv")) - existing_files
                for f in new_files:
                    f.unlink(missing_ok=True)
                continue

            current_files = set(save_path.glob("*.mkv"))
            new_files = current_files - existing_files

            if len(new_files) == 1:
                new_file = new_files.pop()
                if is_movie:
                    new_filename = core.movie_filename(movie_name, year)
                else:
                    new_filename = core.episode_filename(series_name, season, current_ep)
                target = save_path / new_filename
                if target.exists():
                    print(
                        f"⚠️ File '{new_filename}' already exists. Skipping rename to prevent overwrite."
                    )
                else:
                    new_file.rename(target)
                    if is_movie:
                        print(f"✅ Successfully ripped movie: {new_filename}")
                    else:
                        print(f"✅ Successfully ripped episode: {new_filename}")
            elif len(new_files) > 1:
                print(
                    f"⚠️ Warning: Multiple new files appeared for Title {title}. Skipping rename to prevent data loss."
                )
            else:
                print(
                    f"❌ Error: Makemkvcon reported success, but no new MKV file was found for Title {title}."
                )

        eject_command = core.eject_command(device, output)
        if eject_command:
            eject_result = subprocess.run(eject_command, capture_output=True, text=True)
            if eject_result.returncode != 0:
                print(f"⚠️ Could not eject disc: {eject_result.stderr.strip()}")
        BASE_DIR = Path(__file__).resolve().parent
        bell_path = BASE_DIR / "ressources" / "bell.mp3"

        try:
            playsound(str(bell_path))
        except Exception as e:
            print(f"Notification sound failed: {e}")

        return next_ep


def wait_for_disc(device: str = "disc:0", timeout: int = 120, interval: int = 3) -> bool:
    print("Waiting for disc...")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = subprocess.run(
            ["makemkvcon", "-r", "info", core.makemkv_source(device)],
            capture_output=True, text=True,
        )
        if not core.scan_failed(result.returncode, result.stdout):
            return True
        time.sleep(interval)
    print("❌ Timed out waiting for disc.")
    return False


def run_gui(device: str | None) -> None:
    if not any(
        os.environ.get(name)
        for name in ("WAYLAND_DISPLAY", "DISPLAY", "QT_QPA_PLATFORM")
    ):
        print("Error: No display found for the GUI. Run 'dvd-ripper -h' for CLI usage.")
        sys.exit(2)

    from dvd_ripper.gui import run  # Qt is slow to load and not needed by the CLI

    sys.exit(run(device))


def run_cli():
    # Set up the argument parser with a custom usage string
    parser = argparse.ArgumentParser(
        prog="dvd_ripper",
        usage="%(prog)s [-S Series Name] [-s Season] [-d Total Disc number] [-e Start episode] [-m] [-M Movie Name] [-y Year] [-D Device] [--install-menu-entry] [-h help] [-v version]",
        add_help=False,
    )

    # TV Series arguments
    parser.add_argument("-S", dest="series_name", help="Series Name")
    parser.add_argument("-s", dest="season", type=int, help="Season number")
    parser.add_argument("-d", dest="total_discs", type=int, help="Total Discs")
    parser.add_argument(
        "-e",
        dest="start_episode",
        type=int,
        default=1,
        help="Which episode to start at.",
    )

    # Movie arguments
    parser.add_argument(
        "-m", "--movie", action="store_true", dest="is_movie", help="Movie mode"
    )
    parser.add_argument("-M", "--movie-name", dest="movie_name", help="Movie Name")
    parser.add_argument("-y", "--year", dest="year", type=int, help="Movie Year (optional)")
    parser.add_argument(
        "-D", "--device", dest="device",
        help="MakeMKV device spec (e.g. disc:0, disc:1, /dev/sr0). Default: disc:0",
    )
    parser.add_argument(
        "-h", action="store_true", dest="help", help="Show help message and exit"
    )
    parser.add_argument(
        "-v", "--version", action="version", version=f"%(prog)s {__version__}"
    )

    parser.add_argument(
        "--install-menu-entry", action="store_true",
        help="Add the GUI to the application menu and exit",
    )

    # Parse the arguments from the command line
    args = parser.parse_args()

    # Handle the help flag manually to match the bash exit code (2)
    if args.help:
        parser.print_usage()
        sys.exit(2)

    if args.install_menu_entry:
        entry = install_menu_entry(current_program())
        print(f"✅ Added DVD Ripper to the application menu: {entry}")
        return

    # Without anything to rip, open the GUI
    if args.start_episode == 1 and all(
        value is None or value is False
        for name, value in vars(args).items()
        if name not in ("device", "start_episode")
    ):
        run_gui(args.device)

    if not shutil.which("makemkvcon"):
        print("Error: 'makemkvcon' not found in PATH. Please install MakeMKV.")
        sys.exit(1)
    if not shutil.which("eject"):
        print("Error: 'eject' not found in PATH.")
        sys.exit(1)

    args.device = args.device or "disc:0"

    # Validate mutual exclusivity between TV and Movie modes
    tv_mode = args.series_name or args.season or args.total_discs
    movie_mode = args.is_movie or args.movie_name

    if tv_mode and movie_mode:
        print("Error: Cannot use TV series mode and movie mode together.")
        parser.print_usage()
        sys.exit(2)

    # Validate TV mode requirements
    if not movie_mode:
        if not args.series_name or args.season is None or not args.total_discs:
            print(
                "Error: TV mode requires -S (Series Name), -s (Season), and -d (Total Discs)."
            )
            parser.print_usage()
            sys.exit(2)
        if args.season < 1:
            print("Error: Season must be a positive integer.")
            sys.exit(2)
        if args.total_discs < 1:
            print("Error: Total Discs must be a positive integer.")
            sys.exit(2)
        args.series_name = sanitize_name(args.series_name)

    # Validate movie mode requirements
    if args.is_movie and not args.movie_name:
        print("Error: Movie mode requires -M (Movie Name).")
        parser.print_usage()
        sys.exit(2)

    if args.movie_name and not args.is_movie:
        print("Error: -M (Movie Name) requires -m (Movie mode) flag.")
        parser.print_usage()
        sys.exit(2)

    if args.movie_name:
        args.movie_name = sanitize_name(args.movie_name)
    if args.year is not None and (args.year < 1888 or args.year > 2100):
        print("Error: Year must be between 1888 and 2100.")
        sys.exit(2)

    # Movie mode
    if args.is_movie:
        print(f"Starting movie rip for: {args.movie_name}")
        if args.year:
            print(f"Year: {args.year}")

        titles = get_valid_titles(is_movie=True, device=args.device)
        rip_titles(
            titles=titles,
            movie_name=args.movie_name,
            year=args.year,
            is_movie=True,
            device=args.device,
        )

        print(f"Ripping complete for {args.movie_name}!")
    else:
        # TV mode
        episode_counter = args.start_episode

        print(
            f"Starting batch rip for: {args.series_name}. Total Discs: {args.total_discs}"
        )

        tv_save_path = (
            Path.home() / "Videos" / args.series_name / str(args.season).zfill(2)
        )
        tv_save_path.mkdir(parents=True, exist_ok=True)
        if not check_disk_space(tv_save_path, disc_count=args.total_discs):
            sys.exit(1)

        for disc in range(1, args.total_discs + 1):
            print(f"{args.series_name} - Season {args.season} - Disc {disc}")

            padded_season = str(args.season).zfill(2)

            titles = get_valid_titles(device=args.device)
            episode_counter = rip_titles(
                titles=titles,
                series_name=args.series_name,
                season=padded_season,
                start_ep=episode_counter,
                device=args.device,
            )

            if disc < args.total_discs:
                input(
                    f"\n✅ Disc {disc} complete! Insert Disc {disc + 1} and press enter..."
                )
                if not wait_for_disc(device=args.device):
                    print("❌ Disc not detected. Aborting batch rip.")
                    sys.exit(1)

        print(f"Ripping complete for {args.series_name} Season {args.season}!")


def main():
    try:
        run_cli()
    except KeyboardInterrupt:
        if _rip_save_path is not None and _rip_existing_files is not None:
            current_files = set(_rip_save_path.glob("*.mkv"))
            partial_files = current_files - _rip_existing_files
            for f in partial_files:
                f.unlink(missing_ok=True)
            print(f"\n\nRipping cancelled. Removed {len(partial_files)} partial file(s).")
        else:
            print("\n\nRipping cancelled.")


if __name__ == "__main__":
    main()
