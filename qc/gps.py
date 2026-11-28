"""Layer 3a - the receiver as an independent witness.

Every other check in this program reasons about the logger's numbers using
other numbers from the same logger. The GPS file is the one place where
something outside the logger says what time it was and where the station is,
and it was written by the receiver without the logger's opinion in it. That
makes it the only evidence that can settle a clock dispute outright, which is
why a flag built on it needs no corroboration from anywhere else.

Each line is ``logger timestamp,NMEA sentence``. The logger's idea of the time
is on the left and the truth is on the right.
"""

from __future__ import annotations

import math
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from .config import (CHECKSUM_MIN_RATE, CHECKSUM_NETWORK_MULTIPLE,
                     CLOCK_MIN_SENTENCES, CLOCK_TOLERANCE_S,
                     ELEVATION_TOLERANCE_M, POSITION_TOLERANCE_M,
                     SEV_ALL_CHANNELS, SEV_INFO, SEV_METADATA)
from .flags import Flag
from .loader import Pack
from .util import fmt, median, parse_timestamp, plural


# --------------------------------------------------------------------------
# NMEA 0183
# --------------------------------------------------------------------------

def checksum_ok(sentence: str) -> Optional[bool]:
    """XOR of everything between '$' and '*'. None if there is no checksum."""
    if not sentence.startswith("$") or "*" not in sentence:
        return None
    body, _, tail = sentence[1:].partition("*")
    x = 0
    for ch in body:
        x ^= ord(ch)
    try:
        return x == int(tail[:2], 16)
    except ValueError:
        return False


def dm_to_degrees(value: str, hemisphere: str) -> Optional[float]:
    """NMEA packs latitude as ddmm.mmmm and longitude as dddmm.mmmm."""
    if not value:
        return None
    try:
        v = float(value)
    except ValueError:
        return None
    degrees = int(v // 100)
    minutes = v - degrees * 100
    out = degrees + minutes / 60.0
    return -out if hemisphere.upper() in ("S", "W") else out


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = (math.sin(dp / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


class GpsRecord:
    __slots__ = ("logger_t", "gps_t", "lat", "lon", "alt", "fix", "sats", "kind")

    def __init__(self, logger_t, gps_t=None, lat=None, lon=None, alt=None,
                 fix=None, sats=None, kind=""):
        self.logger_t = logger_t
        self.gps_t = gps_t
        self.lat = lat
        self.lon = lon
        self.alt = alt
        self.fix = fix
        self.sats = sats
        self.kind = kind


class GpsFile:
    def __init__(self, station_id: str):
        self.station_id = station_id
        self.records: List[GpsRecord] = []
        self.n_sentences = 0
        self.n_bad_checksum = 0
        self.n_unparsed = 0

    @property
    def checksum_rate(self) -> float:
        return self.n_bad_checksum / self.n_sentences if self.n_sentences else 0.0

    def offsets(self) -> List[Tuple[datetime, float]]:
        """(logger time, logger minus GPS in seconds), time-ordered."""
        out = [(r.logger_t, (r.logger_t - r.gps_t).total_seconds())
               for r in self.records if r.gps_t is not None]
        out.sort(key=lambda x: x[0])
        return out


def parse_nmea_file(path: str, station_id: str) -> GpsFile:
    gf = GpsFile(station_id)
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            prefix, _, sentence = line.partition(",$")
            if not sentence:
                gf.n_unparsed += 1
                continue
            sentence = "$" + sentence
            logger_t = parse_timestamp(prefix)
            if logger_t is None:
                gf.n_unparsed += 1
                continue
            gf.n_sentences += 1
            if checksum_ok(sentence) is False:
                # A sentence that failed its own checksum is corrupt. Counting
                # it is useful; believing its contents is not.
                gf.n_bad_checksum += 1
                continue
            f = sentence.split(",")
            try:
                if f[0].endswith("RMC") and len(f) >= 10:
                    if f[2] != "A":          # V = navigation receiver warning
                        gf.records.append(GpsRecord(logger_t, kind="RMC-void"))
                        continue
                    gps_t = datetime.strptime(f[9] + f[1].split(".")[0],
                                              "%d%m%y%H%M%S")
                    gf.records.append(GpsRecord(
                        logger_t, gps_t,
                        dm_to_degrees(f[3], f[4]), dm_to_degrees(f[5], f[6]),
                        kind="RMC"))
                elif f[0].endswith("GGA") and len(f) >= 10:
                    gf.records.append(GpsRecord(
                        logger_t, None,
                        dm_to_degrees(f[2], f[3]), dm_to_degrees(f[4], f[5]),
                        alt=float(f[9]) if f[9] else None,
                        fix=f[6] or None,
                        sats=int(f[7]) if f[7] else None,
                        kind="GGA"))
            except (ValueError, IndexError):
                gf.n_unparsed += 1
    return gf


# --------------------------------------------------------------------------
# Was the install sheet copied correctly?
# --------------------------------------------------------------------------

def transposition_explains(sheet: float, truth: float,
                           tolerance: float) -> Optional[str]:
    """Does swapping one adjacent pair of digits turn the sheet into the truth?

    Coordinates on these sheets are copied by hand. A transposition is the
    commonest copying slip there is, and it matters which kind of mistake this
    was: a slip means check the other rows of the same sheet, whereas a
    receiver that has wandered means check the hardware.
    """
    # Guard first. Swapping the last two decimals of an already-correct
    # coordinate moves it by well under a tolerance measured in kilometres, so
    # without this any correct sheet "explains" itself as a transposition.
    if abs(sheet - truth) <= tolerance:
        return None
    text = f"{sheet:.6f}"
    sign = ""
    if text.startswith("-"):
        sign, text = "-", text[1:]
    digits = [c for c in text if c.isdigit()]
    positions = [i for i, c in enumerate(text) if c.isdigit()]
    for k in range(len(digits) - 1):
        swapped = list(text)
        i, j = positions[k], positions[k + 1]
        swapped[i], swapped[j] = swapped[j], swapped[i]
        try:
            candidate = float(sign + "".join(swapped))
        except ValueError:
            continue
        # The swap has to account for most of the discrepancy, not merely
        # land inside the tolerance by luck.
        if (candidate != sheet and abs(candidate - truth) <= tolerance
                and abs(candidate - truth) < abs(sheet - truth) / 2):
            return f"{digits[k]} and {digits[k + 1]} swapped"
    return None


# --------------------------------------------------------------------------
# checks
# --------------------------------------------------------------------------

def _clock_segments(offsets, tolerance):
    """Split into stretches over which the offset is effectively constant."""
    segments = []
    for t, o in offsets:
        if segments and abs(o - segments[-1]["level"]) <= tolerance:
            s = segments[-1]
            s["end"] = t
            s["values"].append(o)
            s["level"] = median(s["values"][-25:])
            continue
        segments.append({"start": t, "end": t, "values": [o], "level": o})
    return segments


def check_clock(pack: Pack, gf: GpsFile) -> List[Flag]:
    offsets = gf.offsets()
    if len(offsets) < CLOCK_MIN_SENTENCES:
        return []
    flags = []
    for seg in _clock_segments(offsets, CLOCK_TOLERANCE_S):
        level = median(seg["values"])
        if abs(level) <= CLOCK_TOLERANCE_S or len(seg["values"]) < CLOCK_MIN_SENTENCES:
            continue
        hours = level / 3600.0
        spread = max(seg["values"]) - min(seg["values"])
        drifting = spread > CLOCK_TOLERANCE_S
        # A whole number of hours is a time-zone mistake; anything else is a
        # clock that was set by hand or has been running free.
        whole_hour = abs(hours - round(hours)) < (CLOCK_TOLERANCE_S / 3600.0)
        if drifting:
            days = max(1e-9, (seg["end"] - seg["start"]).total_seconds() / 86400.0)
            cause = (f"the offset grows by about {spread / days:.0f} s per day "
                     f"across the stretch, which is a clock running free rather "
                     f"than one set wrongly")
        elif whole_hour:
            cause = (f"the offset is exactly "
                     f"{plural(abs(round(hours)), 'hour')}, the "
                     f"signature of a logger set to local time and labelled UTC "
                     f"rather than a clock that has drifted")
        else:
            cause = "the offset is steady, so the clock was set wrongly and has held"
        direction = "ahead of" if level < 0 else "behind"
        measured = (f"{abs(level):.0f} s {direction} the logger's timestamp, which "
                    f"is {abs(round(hours)):.0f} h to within the second of jitter "
                    f"the receiver itself shows"
                    if whole_hour and abs(level) > 60
                    else f"{abs(level):.0f} s {direction} the logger's timestamp")
        correction = -round(hours) if whole_hour else -level / 3600.0
        flags.append(Flag(
            station_id=gf.station_id, channel="all",
            start=seg["start"], end=seg["end"],
            issue=f"logger clock {abs(hours):.2f} h "
                  f"{'behind' if level < 0 else 'ahead of'} UTC",
            action="correct",
            note=(f"the receiver's own sentences put the true time {measured}, "
                  f"across {len(seg['values'])} sentences from "
                  f"{fmt(seg['start'])}; {cause}. Every channel at this station is "
                  f"labelled with the wrong time for this stretch; add "
                  f"{correction:+.2f} h to each timestamp to put it back."),
            severity=SEV_ALL_CHANNELS, check="gps.clock_offset",
            evidence={"offset_s": level, "n": len(seg["values"]),
                      "whole_hour": whole_hour, "drifting": drifting,
                      "correction_hours": correction},
        ))
    return flags


def check_position(pack: Pack, gf: GpsFile) -> List[Flag]:
    st = pack.stations.get(gf.station_id)
    if st is None or st.lat is None or st.lon is None:
        return []
    lats = [r.lat for r in gf.records if r.lat is not None]
    lons = [r.lon for r in gf.records if r.lon is not None]
    if len(lats) < CLOCK_MIN_SENTENCES:
        return []
    glat, glon = median(lats), median(lons)
    scatter = median([haversine_m(glat, glon, a, b) for a, b in zip(lats, lons)])
    flags = []
    d = haversine_m(st.lat, st.lon, glat, glon)
    if d > POSITION_TOLERANCE_M:
        hint = (transposition_explains(st.lat, glat, 0.01)
                or transposition_explains(st.lon, glon, 0.01))
        how = (f" The sheet reads as the receiver's value with {hint}, so this is a "
               f"copying slip and the other rows of the same sheet are worth "
               f"re-checking." if hint else "")
        flags.append(Flag(
            station_id=gf.station_id, channel="metadata",
            start=None, end=None,
            issue=f"station position wrong by {d / 1000:.1f} km",
            action="correct",
            note=(f"stations.csv places this station at {st.lat:.4f}, {st.lon:.4f} "
                  f"but its own receiver reports {glat:.4f}, {glon:.4f} in every "
                  f"fix, {d / 1000:.1f} km away, with the fixes scattered by only "
                  f"{scatter:.0f} m. The receiver is the better record: use "
                  f"{glat:.4f}, {glon:.4f}.{how}"),
            severity=SEV_METADATA, check="gps.position_mismatch",
            evidence={"distance_m": d, "gps_lat": glat, "gps_lon": glon,
                      "scatter_m": scatter, "transposition": hint},
        ))
    alts = [r.alt for r in gf.records if r.alt is not None]
    if alts and st.elevation_m is not None:
        ga = median(alts)
        if abs(ga - st.elevation_m) > ELEVATION_TOLERANCE_M:
            flags.append(Flag(
                station_id=gf.station_id, channel="metadata",
                start=None, end=None,
                issue="station elevation disagrees with the receiver",
                action="correct",
                note=(f"the install sheet says {st.elevation_m:g} m, the receiver "
                      f"reports {ga:.0f} m, a difference of "
                      f"{ga - st.elevation_m:+.0f} m that is beyond what GPS height "
                      f"error explains."),
                severity=SEV_METADATA, check="gps.elevation_mismatch",
                evidence={"gps_alt": ga, "sheet": st.elevation_m},
            ))
    return flags


def check_fix_quality(gf: GpsFile) -> List[Flag]:
    void = [r for r in gf.records if r.kind == "RMC-void"]
    nofix = [r for r in gf.records if r.kind == "GGA" and r.fix in ("0", None)]
    n = len(void) + len(nofix)
    if n and gf.n_sentences and n / gf.n_sentences > 0.05:
        ts = sorted(r.logger_t for r in void + nofix)
        return [Flag(
            station_id=gf.station_id, channel="metadata",
            start=ts[0], end=ts[-1],
            issue="receiver often has no fix",
            action="keep",
            note=(f"{n} of {gf.n_sentences} sentences report no usable fix; the "
                  f"weather readings are unaffected, but the clock is only as good "
                  f"as the last time the receiver saw enough satellites."),
            severity=SEV_INFO, check="gps.no_fix",
            evidence={"n": n},
        )]
    return []


def run(pack: Pack) -> List[Flag]:
    files: Dict[str, GpsFile] = {}
    for sid, path in sorted(pack.gps_paths.items()):
        if sid not in pack.data:
            pack.warnings.append(f"{sid}: GPS file with no matching station data")
        files[sid] = parse_nmea_file(path, sid)

    out: List[Flag] = []
    for sid, gf in files.items():
        out.extend(check_clock(pack, gf))
        out.extend(check_position(pack, gf))
        out.extend(check_fix_quality(gf))

    # Corrupt sentences are judged against the rest of the network: every
    # receiver drops a few, and what matters is one dropping many more.
    rates = {sid: gf.checksum_rate for sid, gf in files.items() if gf.n_sentences}
    if len(rates) >= 3:
        typical = median(list(rates.values())) or 0.0
        for sid, rate in sorted(rates.items()):
            if rate >= CHECKSUM_MIN_RATE and rate > CHECKSUM_NETWORK_MULTIPLE * typical:
                gf = files[sid]
                out.append(Flag(
                    station_id=sid, channel="metadata", start=None, end=None,
                    issue="GPS link is corrupting sentences",
                    action="keep",
                    note=(f"{gf.n_bad_checksum} of {gf.n_sentences} sentences "
                          f"({rate:.1%}) fail their own checksum, against {typical:.1%} "
                          f"typical across the network; the clock is still correct "
                          f"here and no weather reading is affected, so nothing needs "
                          f"excluding, but the aerial or its cable is suspect and will "
                          f"eventually cost this station its time reference."),
                    severity=SEV_INFO, check="gps.checksum_rate",
                    evidence={"rate": rate, "network": typical,
                              "bad": gf.n_bad_checksum, "total": gf.n_sentences},
                ))
    pack.gps_files = files      # kept for the solar check and the report
    return out
