"""Build synthetic data packs with known faults.

The real pack may not be committed, so the test suite cannot depend on it.
These packs are also how the "must work on a pack it has not seen" requirement
is tested: stations are named differently, the dates are different, and the
faults injected are not the faults in the pack I was given.

The weather model here is deliberately written from scratch rather than reused
from qc/ - a check that is tested against its own formula tests nothing. The
assertions that matter are relative: inject a six-hour clock shift, assert the
checker reports a six-hour clock shift.
"""

from __future__ import annotations

import math
import os
import random
from datetime import datetime, timedelta
from typing import Dict, List, Optional

CHANNELS = ["temp_c", "rh_pct", "pressure_hpa", "wind_kmh",
            "wind_dir_deg", "rain_mm", "ghi_wm2"]


def solar_elevation(t: datetime, lat: float, lon: float) -> float:
    """Radians above the horizon. Independent of qc/solar.py on purpose."""
    n = t.timetuple().tm_yday + (t.hour + t.minute / 60.0) / 24.0
    decl = math.radians(-23.44) * math.cos(2 * math.pi * (n + 10) / 365.25)
    hours = t.hour + t.minute / 60.0 + t.second / 3600.0
    hour_angle = math.radians(15.0 * (hours + lon / 15.0 - 12.0))
    la = math.radians(lat)
    s = (math.sin(la) * math.sin(decl)
         + math.cos(la) * math.cos(decl) * math.cos(hour_angle))
    return math.asin(max(-1.0, min(1.0, s)))


def barometric(elev_m: float) -> float:
    return 1013.25 * (1 - 2.25577e-5 * elev_m) ** 5.25588


class SynthStation:
    def __init__(self, sid, name, lat, lon, elev, interval_min=10):
        self.station_id = sid
        self.name = name
        self.lat = lat
        self.lon = lon
        self.elev = elev
        self.interval_min = interval_min
        # What stations.csv will claim, which a fault may make wrong.
        self.sheet_lat = lat
        self.sheet_lon = lon
        self.sheet_elev = elev


def _ar1(state: Dict[str, float], key: str, rng: random.Random,
         sigma: float, phi: float) -> float:
    """One step of a mean-reverting random walk.

    Real barometers and thermometers do not jitter independently from reading
    to reading - the atmosphere has memory. Generating white noise instead
    would make the spike check look better than it is.
    """
    prev = state.get(key, 0.0)
    nxt = phi * prev + math.sqrt(max(0.0, 1 - phi * phi)) * rng.gauss(0, sigma)
    state[key] = nxt
    return nxt


def _soft_limit(x: float, lo: float, hi: float) -> float:
    """Approach the limits of the range instead of flattening onto them.

    A humidity sensor near saturation reads 97, 99, 98, 100, 99 - it does not
    sit on exactly one number for hours. Clamping with min()/max() produced
    long flat runs that the persistence check correctly called stuck, which
    was the generator lying rather than the check misfiring.
    """
    span = (hi - lo) / 8.0
    if x > hi - span:
        return hi - span * math.exp(-(x - (hi - span)) / span)
    if x < lo + span:
        return lo + span * math.exp(-((lo + span) - x) / span)
    return x


def _weather(st: SynthStation, t: datetime, rng: random.Random,
             synoptic: Dict[datetime, float],
             state: Optional[Dict[str, float]] = None) -> Dict[str, float]:
    state = {} if state is None else state
    elev = solar_elevation(t, st.lat, st.lon)
    sin_e = max(0.0, math.sin(elev))
    day = t.timetuple().tm_yday
    cloud = synoptic[t.replace(hour=0, minute=0)]

    ghi = round(1050 * sin_e * (1 - 0.75 * cloud) * (0.97 + 0.06 * rng.random()))
    seasonal = 6.0 + 6.0 * math.sin(2 * math.pi * (day - 80) / 365.25)
    lapse = -6.5 * (st.elev - 1500) / 1000.0
    diurnal = 8.0 * sin_e - 2.0
    temp = (seasonal + lapse + diurnal * (1 - 0.5 * cloud)
            + _ar1(state, "t", rng, 0.6, 0.90))
    rh_raw = (70 - 2.2 * (temp - seasonal - lapse) + 25 * cloud
              + _ar1(state, "h", rng, 4.0, 0.92))
    rh = _soft_limit(rh_raw, 3.0, 100.0)
    pressure = (barometric(st.elev) + 6 * math.sin(2 * math.pi * day / 11.0)
                + _ar1(state, "p", rng, 0.8, 0.98))
    wind = max(0.0, 9 + 14 * cloud + 6 * sin_e
                + _ar1(state, "w", rng, 3.0, 0.85))
    wdir = (230 + 70 * math.sin(2 * math.pi * day / 9.0) + rng.gauss(0, 25)) % 360
    rain = 0.0
    if cloud > 0.72 and rng.random() < 0.18:
        rain = 0.2 * rng.randint(1, 4)
    return {
        "temp_c": round(temp, 1), "rh_pct": round(rh), "pressure_hpa": round(pressure, 1),
        "wind_kmh": round(wind, 1), "wind_dir_deg": round(wdir),
        "rain_mm": round(rain, 1), "ghi_wm2": float(ghi),
    }


def nmea(sentence_body: str) -> str:
    x = 0
    for ch in sentence_body:
        x ^= ord(ch)
    return f"${sentence_body}*{x:02X}"


def _dm(v: float, is_lat: bool) -> str:
    a = abs(v)
    d = int(a)
    m = (a - d) * 60
    return f"{d:0{2 if is_lat else 3}d}{m:07.4f}"


def build_pack(root: str, stations: List[SynthStation],
               start: datetime, days: int, faults: Optional[List] = None,
               seed: int = 7, log_lines: Optional[List[str]] = None,
               write_gps: bool = True, write_stations: bool = True) -> str:
    """Write a pack to ``root``; return ``root``. ``faults`` mutate the series."""
    faults = faults or []
    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    if write_gps:
        os.makedirs(os.path.join(root, "gps"), exist_ok=True)

    end = start + timedelta(days=days)
    synoptic = {}
    srng = random.Random(seed * 31)
    d = start.replace(hour=0, minute=0)
    c = 0.4
    while d <= end:
        c = min(0.98, max(0.02, c + srng.gauss(0, 0.28)))
        synoptic[d] = c
        d += timedelta(days=1)

    for st in stations:
        rng = random.Random(f"{seed}:{st.station_id}")
        step = timedelta(minutes=st.interval_min)
        rows = []
        state: Dict[str, float] = {}
        t = start
        while t < end:
            rows.append([t, _weather(st, t, rng, synoptic, state)])
            t += step
        gps_times = [start + timedelta(hours=h) for h in range(days * 24)]
        gps_offsets = {g: 0.0 for g in gps_times}
        meta = {"lat": st.sheet_lat, "lon": st.sheet_lon,
                "elev": st.sheet_elev}

        for fault in faults:
            if fault.get("station") != st.station_id:
                continue
            rows, gps_offsets, meta = apply_fault(fault, st, rows, gps_offsets, meta)

        header = ["timestamp_utc"] + CHANNELS
        with open(os.path.join(root, "data", f"{st.station_id}.csv"), "w",
                  newline="", encoding="utf-8") as fh:
            fh.write(",".join(header) + "\n")
            for t, v in rows:
                cells = [t.strftime("%Y-%m-%d %H:%M")]
                for c_ in CHANNELS:
                    x = v.get(c_)
                    cells.append("" if x is None else
                                 (f"{x:.1f}" if c_ not in ("wind_dir_deg", "ghi_wm2",
                                                           "rh_pct")
                                  else f"{x:.0f}"))
                fh.write(",".join(cells) + "\n")
        st.sheet_lat, st.sheet_lon = meta["lat"], meta["lon"]
        st.sheet_elev = meta["elev"]

        if write_gps:
            with open(os.path.join(root, "gps", f"{st.station_id}.nmea"), "w",
                      encoding="utf-8") as fh:
                for g in gps_times:
                    if g not in gps_offsets:
                        continue
                    logger_t = g + timedelta(seconds=gps_offsets[g])
                    lat_s, lon_s = _dm(st.lat, True), _dm(st.lon, False)
                    body = (f"GPRMC,{g:%H%M%S}.00,A,{lat_s},"
                            f"{'N' if st.lat >= 0 else 'S'},{lon_s},"
                            f"{'W' if st.lon < 0 else 'E'},0.0,0.0,{g:%d%m%y},,,A")
                    fh.write(f"{logger_t:%Y-%m-%d %H:%M:%S},{nmea(body)}\n")
                    if g.hour % 6 == 0:
                        body = (f"GPGGA,{g:%H%M%S}.00,{lat_s},"
                                f"{'N' if st.lat >= 0 else 'S'},{lon_s},"
                                f"{'W' if st.lon < 0 else 'E'},1,8,1.2,"
                                f"{st.elev:.1f},M,-17.0,M,,")
                        fh.write(f"{logger_t:%Y-%m-%d %H:%M:%S},{nmea(body)}\n")

    if write_stations:
        with open(os.path.join(root, "stations.csv"), "w", encoding="utf-8") as fh:
            fh.write("station_id,name,lat,lon,elevation_m,installed,"
                     "logger_interval_min\n")
            for st in stations:
                fh.write(f"{st.station_id},{st.name},{st.sheet_lat},{st.sheet_lon},"
                         f"{st.sheet_elev},2022-01-01,{st.interval_min}\n")

    if log_lines is not None:
        with open(os.path.join(root, "maintenance_log.md"), "w",
                  encoding="utf-8") as fh:
            fh.write("# Volunteer maintenance log\n\n")
            for line in log_lines:
                fh.write(line + "\n")
    return root


def apply_fault(f, st, rows, gps_offsets, meta):
    """Mutate one station's series. Each kind mirrors a real failure mode."""
    kind = f["kind"]

    if kind == "clock_shift":
        # Logger reset to local time: from `at`, every label is `hours` late.
        at, hours = f["at"], f["hours"]
        out, shifted = [], timedelta(hours=hours)
        for t, v in rows:
            out.append([t - shifted, v] if t >= at else [t, v])
        rows = sorted(out, key=lambda r: r[0]) if f.get("sort") else out
        gps_offsets = {g: (-hours * 3600 if g >= at else 0.0) for g in gps_offsets}

    elif kind == "stuck":
        a, b, val = f["start"], f["end"], f.get("value")
        for t, v in rows:
            if a <= t <= b:
                if val is None:
                    val = v[f["channel"]]
                v[f["channel"]] = val

    elif kind == "peg":
        a, b = f["start"], f["end"]
        for t, v in rows:
            if a <= t <= b:
                v[f["channel"]] = f["value"]

    elif kind == "scale":
        a = f["start"]
        for t, v in rows:
            if t >= a:
                v[f["channel"]] = round(v[f["channel"]] * f["factor"], 1)

    elif kind == "offset":
        a = f["start"]
        for t, v in rows:
            if t >= a:
                v[f["channel"]] = round(v[f["channel"]] + f["delta"], 1)

    elif kind == "blocked_gauge":
        a, b, dump_at = f["start"], f["end"], f["dump_at"]
        held = 0.0
        for t, v in rows:
            if a <= t <= b:
                held += v["rain_mm"]
                v["rain_mm"] = 0.0
            elif t == dump_at:
                v["rain_mm"] = round(v["rain_mm"] + held, 1)

    elif kind == "sentinel":
        for t, v in rows:
            if t in f["at"]:
                v[f["channel"]] = f["value"]

    elif kind == "gap":
        a, b = f["start"], f["end"]
        rows = [[t, v] for t, v in rows if not (a <= t <= b)]
        gps_offsets = {g: o for g, o in gps_offsets.items() if not (a <= g <= b)}

    elif kind == "repeat_block":
        a, b = f["start"], f["end"]
        rows = rows + [[t, dict(v)] for t, v in rows if a <= t <= b]

    elif kind == "clock_drift":
        # A free-running clock: the logger slips steadily against GPS.
        keys = sorted(gps_offsets)
        base = f.get("at", keys[0])
        span = max(1e-9, (keys[-1] - base).total_seconds() / 86400.0)
        gps_offsets = {g: (f["seconds_per_day"] * (g - base).total_seconds() / 86400.0
                           if g >= base else 0.0) for g in keys}

    elif kind == "sheet_typo":
        meta[f["field"]] = f["value"]

    else:
        raise ValueError(f"unknown fault kind {kind!r}")

    return rows, gps_offsets, meta


def default_stations() -> List[SynthStation]:
    """Deliberately not S01..S08, and not the real coordinates."""
    return [
        SynthStation("N11", "Birch Hill", 44.1200, -72.5500, 820),
        SynthStation("N12", "Lakeside School", 44.3400, -72.9100, 410),
        SynthStation("N13", "Quarry Road", 44.0100, -72.3300, 1240),
        SynthStation("N14", "Mill Bridge", 44.5600, -72.7700, 300),
        SynthStation("N15", "Pine Flats", 44.2200, -72.1500, 650),
    ]


def western_stations() -> List[SynthStation]:
    """A mountain-front network like the real one: far west, so that daylight
    straddles the UTC date boundary and the binning artefact is visible."""
    return [
        SynthStation("W21", "Ridge Hut", 39.8946, -105.5649, 2210),
        SynthStation("W22", "Mesa School", 40.0352, -105.2308, 1623),
        SynthStation("W23", "Valley Library", 40.1757, -105.1472, 1523),
        SynthStation("W24", "Garden", 39.7540, -105.1460, 1763),
        SynthStation("W25", "Rec Centre", 39.5700, -104.8957, 1644),
    ]
