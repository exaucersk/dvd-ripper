dvd-ripper
==========

[![CI](https://github.com/exaucersk/dvd-ripper/actions/workflows/ci.yml/badge.svg)](https://github.com/exaucersk/dvd-ripper/actions/workflows/ci.yml)

Small utility to batch-rip DVD discs (MakeMKV) and name output files as TV show episodes or movies. Use it through its desktop window or from the command line.

Summary
-------

This tool automates ripping of DVD discs using MakeMKV's command-line tool `makemkvcon`. It scans the disc for titles whose duration falls inside a configured range (default 15–25 minutes for TV episodes, 60–180 minutes for movies), rips each matching title to a specified destination folder, renames the resulting MKV files to a consistent format, and ejects the disc when finished. A notification sound (src/dvd_ripper/ressources/bell.mp3) is played after each disc is finished.

Requirements
------------

- Linux
- Python 3.14+ (uv downloads it if needed)
- MakeMKV (provides the `makemkvcon` CLI)
- `eject`
- mpv (optional, for previewing titles in the GUI; copy-protected DVDs also need libdvdcss)

The Python packages (PySide6 for the GUI, playsound3 for the sound) are installed automatically.

Installation
------------

### AppImage

The easiest way. It contains Python and Qt, so only MakeMKV has to be installed.

1. Install MakeMKV, from the official site or the packages of your distribution.
2. Download [DVD_Ripper-x86_64.AppImage](https://github.com/exaucersk/dvd-ripper/releases/latest/download/DVD_Ripper-x86_64.AppImage) and put it where you want to keep it.
3. Allow it to run, in its file properties or with `chmod +x DVD_Ripper-x86_64.AppImage`, and double-click it.
4. Optionally add it to your application menu. Repeat this if you move the file:

   ```bash
   ./DVD_Ripper-x86_64.AppImage --install-menu-entry
   ```

It runs on 64-bit PCs with Ubuntu 22.04, Debian 12 or newer. The command line works too, just use the file instead of `dvd-ripper`. To update, replace the file with the one from the latest release.

### With uv

1. Ensure `makemkvcon` is installed and available on your PATH. On most Linux distributions you can install MakeMKV from the official site or packaged repos.
2. Ensure you have `uv` installed. You can install it via:

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

3. Install the application globally on your machine using `uv`:

   **From a release (recommended):** Open the [latest release](https://github.com/exaucersk/dvd-ripper/releases/latest) and run the install command shown there. Or download the `.whl` file and install it:

   ```bash
   uv tool install ./dvd_ripper-*.whl
   ```

   **The current development version:**

   ```bash
   uv tool install git+https://github.com/exaucersk/dvd-ripper.git
   ```

   **From a local copy of this repository:**

   ```bash
   uv tool install .
   ```

This will automatically create an isolated environment and place the `dvd-ripper` command in your PATH.

4. Optionally add the GUI to your application menu:

   ```bash
   dvd-ripper --install-menu-entry
   ```

   To remove it again, delete `dvd-ripper.desktop` in `~/.local/share/applications/` and `dvd-ripper.svg` in `~/.local/share/icons/hicolor/scalable/apps/`.

Usage
-----

**GUI:**

Run `dvd-ripper` without arguments. To choose the source yourself, add only `-D`, e.g. `dvd-ripper -D /dev/sr1` or `dvd-ripper -D iso:/path/to/disc.iso`.

1. Insert a disc. It is scanned automatically.
2. Enter the show, season and first episode, or the movie and year.
3. Check the title list. Titles of the expected length are preselected; "Play all" titles and duplicates are marked. Change the selection, episode numbers and episode titles as needed. **Preview in mpv** plays the selected title from the disc.
4. Click **Rip**. When everything succeeded, the disc is ejected. Insert the next one and the numbering continues.

- Episodes that already exist are skipped (shown with a dash in the checkbox) and keep their number, even if their episode title differs.
- If a title fails, the others continue and the disc stays in the drive. Click **Rip** again to retry only the failed ones. You can also take the disc out to clean it first.
- On KDE Plasma, the taskbar icon shows the overall progress. This needs the menu entry from the installation.
- With an episode title, files are named `{Series} - S{season}E{episode:02d} - {Episode title}.mkv`.
- The output folder, the length limits for the preselection, and the drive are remembered. These settings only affect the GUI.

**Command line** examples:

**TV Series Mode:**
```bash
dvd-ripper -S "My Show" -s 1 -d 2 -e 1
```

**Movie Mode:**
```bash
dvd-ripper -m -M "The Matrix" -y 1999
dvd-ripper --movie --movie-name "Inception"
```

Options

- -S: Series Name (required for TV mode)
- -s: Season number (required for TV mode)
- -d: Total number of discs to process (required for TV mode)
- -e: Start episode number (optional; default 1, TV mode only)
- -m, --movie: Enable movie mode
- -M, --movie-name: Movie name (required for movie mode)
- -y, --year: Movie year (optional, for disambiguation)
- -D, --device: MakeMKV device spec (e.g. `disc:0`, `disc:1`, `/dev/sr0`, `iso:/path/to/disc.iso`). Default: `disc:0`
- --install-menu-entry: Add the GUI to the application menu and exit
- -h: Show usage and exit (exits with code 2)

Command line behavior

- **Disk space check**: Before ripping, the tool verifies at least 9 GB per disc is free at the save path. If insufficient, it exits with an error.
- **Name sanitization**: Series and movie names are cleaned of invalid characters (slashes, null bytes, leading/trailing dots and spaces) to prevent filesystem issues.
- **Input validation**: Season, total discs, and year are validated for reasonable ranges before processing.
- **TV Mode**: Calls `makemkvcon -r info {device}` to list titles and their durations. Titles with durations between 15 and 25 minutes are considered episodes and ripped. Files are saved under `~/Videos/{Series}/{Season}/` and renamed to the pattern: `{Series} - S{season}E{episode:02d}.mkv`.
- **Movie Mode**: Calls `makemkvcon -r info {device}` to list titles and their durations. Titles with durations between 60 and 180 minutes are considered movies and ripped. Files are saved under `~/Videos/Movies/{Movie Name}/` and renamed to the pattern: `{Movie Name} ({Year}).mkv` or `{Movie Name}.mkv` if no year is provided.
- After each disc is processed the tool ejects the disc from the drive it used and plays `src/dvd_ripper/ressources/bell.mp3`.
- TV mode supports multi-disc sets. Between discs, the tool polls for the next disc (waiting up to 2 minutes) instead of using a blind sleep delay.
- **Overwrite protection**: If a target filename already exists, the tool skips the rename to prevent data loss.
- **Episode assignments**: Each selected TV title receives a fixed episode number in scan order. Failed rips or existing target files leave that assignment reserved; later titles and the next disc retain their intended episode numbers.
- **Partial file cleanup**: On a failed rip or cancelled operation (Ctrl+C), any partially written files are automatically removed.
- Movie mode assumes single disc only.

Notes & Caveats
---------------

- The tool requires MakeMKV with `makemkvcon` accessible on your PATH.
- It defaults the output base path to `~/Videos/` (inside your home directory).
- The default title-length limits are 15–25 minutes for TV episodes and 60–180 minutes for movies. Adjust `get_valid_titles(min_length, max_length, is_movie)` if needed.
- TV mode and movie mode are mutually exclusive — you cannot use both at the same time.
- Multiple optical drives can be targeted using the `-D`/`--device` flag (e.g. `disc:1`, `/dev/sr1`).

Project files
-------------

- src/dvd_ripper/core.py — logic shared by GUI and command line: MakeMKV commands and output, episode planning, file names
- src/dvd_ripper/gui.py — desktop window (PySide6)
- src/dvd_ripper/desktop.py — creates the application menu entry
- src/dvd_ripper/main.py — command line, opens the GUI when started without arguments
- pyproject.toml — project metadata and dependency declaration
- src/dvd_ripper/ressources/bell.mp3 — notification sound played after ripping a disc
- src/dvd_ripper/ressources/icon.svg — application icon
- packaging/build-appimage.sh — builds the AppImage
- tests/ — automated tests with a simulated `makemkvcon`; run them with `uv run pytest tests`

License
-------

This project is licensed under the MIT License — see the LICENSE file for details.

Contributing
------------

Open an issue or submit a PR. Every PR must pass the tests and the dependency audit before it can be merged into `main`. Run the tests locally with:

```bash
uv run pytest tests
```

The tests simulate MakeMKV, so they need neither a drive nor a disc.

Releases are created by [release-please](https://github.com/googleapis/release-please). Start commit messages with `fix:` or `feat:` ([Conventional Commits](https://www.conventionalcommits.org/)). They determine the next version and the changelog, which are collected in a release PR. Merging that PR publishes the release with the packages attached.

TODO: Allow Choosing Optical Drive
---------------------------------

✅ **Done:** The `-D`/`--device` flag is now available and defaults to `disc:0`. The device spec is propagated into `get_valid_titles()` and `rip_titles()`. Remaining tasks:

1. Add an environment variable fallback (e.g. `DVD_RIPPER_DEVICE`) so users can set a default device without changing CLI args.
2. Add a small integration test or local test script to exercise multiple drives.

Example usage:

```bash
dvd-ripper -S "My Show" -s 1 -d 2 -e 1 -D disc:1
# or
dvd-ripper -S "My Show" -s 1 -d 2 -D /dev/sr1
```
