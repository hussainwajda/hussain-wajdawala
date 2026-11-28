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

from qc import bounds, gps, network, persistence, solar, structure
from qc.flags import write_flags
from qc.loader import load_pack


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


# Each layer is a module exposing run(pack) -> list[Flag]. They are ordered
# cheapest-and-most-certain first, so that a pack that fails to parse still
# produces useful output.
LAYERS = [
    ("structure", structure),
    ("bounds", bounds),
    ("persistence", persistence),
    ("gps", gps),
    ("solar", solar),
    ("network", network),
]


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

    flags = []
    for name, layer in LAYERS:
        found = layer.run(data)
        if args.verbose:
            print(f"  {name:12s} {len(found):3d} flag(s)", file=sys.stderr)
        flags.extend(found)

    n = write_flags(flags, args.out)
    print(f"{n} flag(s) written to {os.path.abspath(args.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
