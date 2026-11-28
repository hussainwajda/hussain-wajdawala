"""Read a data pack into memory.

Everything here is discovered, never assumed: the station list comes from the
files on disk, the channel list from each CSV header, the logging interval
from stations.csv with a fall-back inferred from the data. The checker is
expected to run on a pack it has not seen, so the only thing hardcoded is the
*shape* of the pack described in the pack README - a data/ directory, an
optional gps/ directory, stations.csv and maintenance_log.md.
"""

from __future__ import annotations

import csv
import glob
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from .config import INTERVAL_INFER_MIN_SHARE
from .util import parse_float, parse_timestamp

TIMESTAMP_COLUMNS = ("timestamp_utc", "timestamp", "time_utc", "datetime", "time")


@dataclass
class Station:
    """A row of stations.csv. Fields are optional: packs arrive incomplete."""

    station_id: str
    name: str = ""
    lat: Optional[float] = None
    lon: Optional[float] = None
    elevation_m: Optional[float] = None
    installed: Optional[datetime] = None
    interval_min: Optional[float] = None
    raw: dict = field(default_factory=dict)


@dataclass
class Row:
    t: datetime
    values: Dict[str, Optional[float]]
    lineno: int


@dataclass
class StationData:
    station_id: str
    station: Optional[Station]
    rows: List[Row]                      # file order, exactly as read
    channels: List[str]                  # from the CSV header, in header order
    bad_rows: List[Tuple[int, str]] = field(default_factory=list)
    path: str = ""

    # -- views -------------------------------------------------------------
    def sorted_rows(self) -> List[Row]:
        return sorted(self.rows, key=lambda r: r.t)

    def unique_times(self) -> List[datetime]:
        return sorted({r.t for r in self.rows})

    def series(self, channel: str) -> Tuple[List[datetime], List[Optional[float]]]:
        """Time-ordered series for one channel, duplicates kept (first wins)."""
        seen: Dict[datetime, Optional[float]] = {}
        for r in self.sorted_rows():
            if r.t not in seen:
                seen[r.t] = r.values.get(channel)
        ts = sorted(seen)
        return ts, [seen[t] for t in ts]

    def interval(self) -> Optional[timedelta]:
        """Declared logging interval, else the dominant gap in the data."""
        declared = self.station.interval_min if self.station else None
        if declared and declared > 0:
            return timedelta(minutes=declared)
        times = self.unique_times()
        if len(times) < 3:
            return None
        deltas = Counter(
            (b - a).total_seconds() for a, b in zip(times, times[1:]) if b > a
        )
        if not deltas:
            return None
        secs, n = deltas.most_common(1)[0]
        if n / max(1, len(times) - 1) < INTERVAL_INFER_MIN_SHARE:
            return None
        return timedelta(seconds=secs)


@dataclass
class LogEntry:
    date: datetime
    station_id: str
    text: str


@dataclass
class Pack:
    root: str
    stations: Dict[str, Station]
    data: Dict[str, StationData]
    gps_paths: Dict[str, str]
    log_entries: List[LogEntry]
    warnings: List[str] = field(default_factory=list)
    # Filled in by the GPS layer; the solar check and the report reuse it
    # rather than parsing every NMEA file a second time.
    gps_files: dict = field(default_factory=dict)

    def log_for(self, station_id: str, start: datetime, end: datetime,
                slack_days: int = 2) -> List[LogEntry]:
        """Maintenance notes for a station near a window.

        The log is corroboration only - it is never allowed to create a flag,
        because a volunteer writing "all good" does not make a dead sensor
        healthy, and a note about repainting a post does not make a
        temperature series wrong.
        """
        lo = start - timedelta(days=slack_days)
        hi = end + timedelta(days=slack_days)
        return [e for e in self.log_entries
                if e.station_id == station_id and lo <= e.date <= hi]


def _station_id_from_path(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0]


def load_stations(root: str, warnings: List[str]) -> Dict[str, Station]:
    path = os.path.join(root, "stations.csv")
    out: Dict[str, Station] = {}
    if not os.path.exists(path):
        warnings.append("stations.csv is missing: position and elevation "
                        "checks will be skipped")
        return out
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for raw in csv.DictReader(fh):
            row = { (k or "").strip(): (v.strip() if isinstance(v, str) else v)
                    for k, v in raw.items() }
            sid = row.get("station_id") or row.get("id") or row.get("station")
            if not sid:
                continue
            installed = None
            if row.get("installed"):
                try:
                    installed = datetime.strptime(row["installed"][:10], "%Y-%m-%d")
                except ValueError:
                    pass
            out[sid] = Station(
                station_id=sid,
                name=row.get("name", ""),
                lat=parse_float(row.get("lat")),
                lon=parse_float(row.get("lon")),
                elevation_m=parse_float(row.get("elevation_m")),
                installed=installed,
                interval_min=parse_float(row.get("logger_interval_min")),
                raw=row,
            )
    return out


def load_station_csv(path: str, warnings: List[str]) -> StationData:
    sid = _station_id_from_path(path)
    rows: List[Row] = []
    bad: List[Tuple[int, str]] = []
    channels: List[str] = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh)
        try:
            header = next(reader)
        except StopIteration:
            warnings.append(f"{sid}: file is empty")
            return StationData(sid, None, [], [], bad, path)
        header = [h.strip() for h in header]
        ts_idx = next(
            (i for i, h in enumerate(header) if h.lower() in TIMESTAMP_COLUMNS),
            None,
        )
        if ts_idx is None:
            ts_idx = 0
            warnings.append(
                f"{sid}: no recognised timestamp column in {header!r}; "
                f"using the first column {header[0]!r}"
            )
        channels = [h for i, h in enumerate(header) if i != ts_idx]
        for lineno, rec in enumerate(reader, start=2):
            if not rec or all(not c.strip() for c in rec):
                continue
            if len(rec) != len(header):
                bad.append((lineno, f"expected {len(header)} fields, got {len(rec)}"))
                continue
            t = parse_timestamp(rec[ts_idx])
            if t is None:
                bad.append((lineno, f"unparseable timestamp {rec[ts_idx]!r}"))
                continue
            vals = {h: parse_float(rec[i])
                    for i, h in enumerate(header) if i != ts_idx}
            rows.append(Row(t=t, values=vals, lineno=lineno))
    return StationData(sid, None, rows, channels, bad, path)


LOG_LINE = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})\s+(\S+)\s+(.+?)\s*$")


def load_maintenance_log(root: str, known: set) -> List[LogEntry]:
    path = os.path.join(root, "maintenance_log.md")
    out: List[LogEntry] = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            m = LOG_LINE.match(line)
            if not m:
                continue
            date_s, sid, text = m.groups()
            if known and sid not in known:
                continue
            try:
                out.append(LogEntry(datetime.strptime(date_s, "%Y-%m-%d"), sid, text))
            except ValueError:
                continue
    return out


def load_pack(root: str) -> Pack:
    warnings: List[str] = []
    stations = load_stations(root, warnings)

    data_dir = os.path.join(root, "data")
    paths = sorted(glob.glob(os.path.join(data_dir, "*.csv")))
    if not paths:
        raise SystemExit(f"error: no station CSVs found in {data_dir!r}")

    data: Dict[str, StationData] = {}
    for p in paths:
        sd = load_station_csv(p, warnings)
        sd.station = stations.get(sd.station_id)
        if sd.station is None:
            warnings.append(f"{sd.station_id}: has data but no row in stations.csv")
        data[sd.station_id] = sd

    for sid in stations:
        if sid not in data:
            warnings.append(f"{sid}: listed in stations.csv but has no data file")

    gps = {}
    for p in sorted(glob.glob(os.path.join(root, "gps", "*.nmea"))):
        gps[_station_id_from_path(p)] = p
    if not gps:
        warnings.append("no gps/*.nmea files: the independent clock check "
                        "will be skipped")

    entries = load_maintenance_log(root, set(data) | set(stations))
    return Pack(root, stations, data, gps, entries, warnings, {})
