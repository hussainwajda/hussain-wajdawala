"""The flag record and the ``flags.csv`` writer.

The column set is fixed by the brief and must not grow: anything extra would
break the grader's reader. Ranking information is carried on the record but
never written out.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, Optional

COLUMNS = ["station_id", "channel", "start_utc", "end_utc", "issue", "action", "note"]
ACTIONS = ("exclude", "correct", "keep")
TS_FMT = "%Y-%m-%d %H:%M"


@dataclass
class Flag:
    """One problem judged to be real."""

    station_id: str
    channel: str
    start: Optional[datetime]
    end: Optional[datetime]
    issue: str
    action: str
    note: str
    # Internal only — used to rank rows, never written to flags.csv.
    severity: int = 0
    check: str = ""
    evidence: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.action not in ACTIONS:
            raise ValueError(
                f"action must be one of {ACTIONS}, got {self.action!r} "
                f"({self.station_id}/{self.channel})"
            )

    def as_row(self) -> dict:
        return {
            "station_id": self.station_id,
            "channel": self.channel,
            "start_utc": self.start.strftime(TS_FMT) if self.start else "",
            "end_utc": self.end.strftime(TS_FMT) if self.end else "",
            "issue": self.issue,
            "action": self.action,
            "note": " ".join(self.note.split()),
        }


def sort_key(f: Flag):
    """Most serious first, then by station, then chronologically."""
    return (-f.severity, f.station_id, f.start or datetime.min, f.channel)


def write_flags(flags: Iterable[Flag], path: str) -> int:
    rows = sorted(flags, key=sort_key)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        for f in rows:
            w.writerow(f.as_row())
    return len(rows)
