#!/usr/bin/env python3
"""Stands in for makemkvcon. FAKE_FAIL lists title IDs that fail, FAKE_HANG hangs."""

import os
import sys
import time
from pathlib import Path

args = [arg for arg in sys.argv[1:] if not arg.startswith("-")]
minimum = 120  # the default of the real program
for arg in sys.argv:
    if arg.startswith("--minlength="):
        minimum = int(arg.split("=")[1])
label = os.environ.get("FAKE_LABEL", "SHOW_D1")
lengths = [int(n) for n in os.environ.get("FAKE_LENGTHS", "120,3870,1260,1290,1320").split(",")]
# Like the real program, number only the titles that are long enough.
titles = [(n, seconds) for n, seconds in enumerate(lengths, 1) if seconds >= minimum]


def out(line):
    print(line, flush=True)


out('DRV:0,2,999,1,"DVD-RW","SHOW","/dev/sr7"')
if args[0] == "info":
    out('MSG:1005,0,1,"MakeMKV gestartet","%1 gestartet","MakeMKV"')
    if label == "BROKEN":
        out('MSG:2003,0,3,"Lesefehler","%1","x"')
        out('MSG:5010,0,0,"Das Öffnen der Disk schlug fehl","x"')
        out("TCOUNT:0")
        sys.exit(0)
    out('CINFO:1,6206,"DVD"')
    out(f'CINFO:2,0,"{label}"')
    for i, (source, seconds) in enumerate(titles):
        time_text = f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
        out(f'TINFO:{i},8,0,"7"')
        out(f'TINFO:{i},9,0,"{time_text}"')
        out(f'TINFO:{i},11,0,"{seconds * 1000}"')
        out(f'TINFO:{i},24,0,"{source:02d}"')
        out(f'SINFO:{i},0,1,6201,"Video"')
        out(f'SINFO:{i},1,1,6202,"Audio"')
        out(f'SINFO:{i},1,3,0,"ger"')
        out(f'SINFO:{i},2,1,6203,"Untertitel"')
        out(f'SINFO:{i},2,3,0,"eng"')
else:
    title, folder = int(args[2]), Path(args[3])
    target = folder / f"title_t{title:02d}.mkv"
    target.write_text("partial")
    out('PRGT:5024,0,"Speichere"')
    out("PRGV:100,32768,65536")
    if "FAKE_HANG" in os.environ:
        time.sleep(60)
    if str(title) in os.environ.get("FAKE_FAIL", "").split(","):
        # The real program reports failures only in its messages and exits with 0.
        out('MSG:2010,0,1,"Kratzer auf der Disc","x"')
        out(f'MSG:5003,0,2,"Titel {title} schlug fehl","x","{title}","{target}"')
        sys.exit(0)
    target.write_text(f"source {titles[title][0]}")
    out("PRGV:65536,65536,65536")
