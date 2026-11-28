#!/usr/bin/env python3
"""Ridgeline network data checker.

Usage:
    python3 check.py /path/to/ridgeline_data_pack

Reads the pack, runs every check, and writes ``flags.csv`` into the current
working directory. Standard library only.
"""

from __future__ import annotations

import argparse
import os
import sys

# Put this file's own directory on the import path before reaching for qc/.
# Python normally does that for you, but not under -I or -P, and not when the
# program is reached through a symlink on PATH. One line here means the single
# command in the README works however somebody chooses to run it.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from qc.flags import write_flags  # noqa: E402
from qc.loader import load_pack  # noqa: E402
from qc.pipeline import run as run_checks  # noqa: E402


def find_pack_root(path: str) -> str:
    """Accept the pack folder, or a folder containing exactly one pack.

    Packs arrive from zip files with inconsistent nesting, so a caller who
    points at the extracted parent should not get a confusing failure.
    """
    if os.path.isdir(os.path.join(path, "data")):
        return path
    try:
        entries = sorted(os.listdir(path))
    except OSError as exc:
        raise SystemExit(f"error: cannot read {path!r}: {exc}")
    nested = [
        os.path.join(path, e)
        for e in entries
        if os.path.isdir(os.path.join(path, e, "data"))
    ]
    if len(nested) == 1:
        return nested[0]
    raise SystemExit(
        f"error: {path!r} does not look like a data pack "
        f"(expected a 'data/' directory inside it)"
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="check.py",
        description="Check a Ridgeline weather-station data pack and write flags.csv",
    )
    ap.add_argument("pack", help="path to the data pack folder")
    ap.add_argument(
        "-o", "--out", default="flags.csv",
        help="output path (default: flags.csv in the current directory)",
    )
    ap.add_argument(
        "-v", "--verbose", action="store_true",
        help="print what each check found, to stderr",
    )
    args = ap.parse_args(argv)

    pack = find_pack_root(os.path.abspath(os.path.expanduser(args.pack)))

    data = load_pack(pack)
    for w in data.warnings:
        print(f"note: {w}", file=sys.stderr)

    def report(name, count, before=None):
        if not args.verbose:
            return
        if before is None:
            print(f"  {name:12s} {count:3d} finding(s)", file=sys.stderr)
        else:
            print(f"  {name:12s} {before} finding(s) -> {count} problem(s)",
                  file=sys.stderr)

    flags = run_checks(data, on_layer=report)

    n = write_flags(flags, args.out)
    print(f"{n} flag(s) written to {os.path.abspath(args.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
