"""Layer 3b - the sun as a second clock, and as a check on the sensor.

Where a station is on the Earth fixes when the sun is highest over it to
within a minute. That makes the irradiance column a clock the logger cannot
influence, available at every station whether or not the GPS file survived -
which matters, because the GPS file is exactly the thing a dead receiver
stops producing.

The one trap, and it is a good one: days must be cut at local solar midnight,
not at UTC midnight. At 105 degrees west, daylight straddles the UTC date
boundary, so a "UTC day" holds the tail of one afternoon and the whole of the
next. Summarising irradiance over that window drags every estimate of solar
noon about half an hour early, uniformly, at every station - a result that
looks like a precise network-wide discovery and is an artefact of the binning.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

from .changepoint import segment
from .channels import classify
from .config import SEV_ALL_CHANNELS, SEV_CHANNEL_LONG
from .flags import Flag
from .loader import Pack, StationData
from .util import fmt, median


# --------------------------------------------------------------------------
# NOAA solar position
# --------------------------------------------------------------------------

def _gamma(day_of_year: int, hour: float) -> float:
    return 2 * math.pi / 365.0 * (day_of_year - 1 + (hour - 12) / 24.0)


def equation_of_time(when: datetime) -> float:
    """Apparent solar time minus mean solar time, in minutes."""
    g = _gamma(when.timetuple().tm_yday, when.hour + when.minute / 60.0)
    return 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                     - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))


def declination(when: datetime) -> float:
    """Solar declination in radians."""
    g = _gamma(when.timetuple().tm_yday, when.hour + when.minute / 60.0)
    return (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.001480 * math.sin(3 * g))


def solar_noon_utc_minutes(day: date, lon: float) -> float:
    """Minutes past 00:00 UTC at which the sun is highest over ``lon``."""
    noon = datetime(day.year, day.month, day.day, 12)
    return 720.0 - 4.0 * lon - equation_of_time(noon)


def solar_elevation_deg(when: datetime, lat: float, lon: float) -> float:
    decl = declination(when)
    minutes = when.hour * 60 + when.minute + when.second / 60.0
    true_solar = minutes + equation_of_time(when) + 4.0 * lon
    hour_angle = math.radians(true_solar / 4.0 - 180.0)
    la = math.radians(lat)
    s = (math.sin(la) * math.sin(decl)
         + math.cos(la) * math.cos(decl) * math.cos(hour_angle))
    return math.degrees(math.asin(max(-1.0, min(1.0, s))))


def local_solar_day(when: datetime, lon: float) -> date:
    """The day this moment belongs to, cut at local solar midnight.

    This single shift is the difference between a working clock check and a
    confident, uniform, entirely false half-hour error at every station.
    """
    return (when + timedelta(hours=lon / 15.0)).date()


# --------------------------------------------------------------------------
# checks
# --------------------------------------------------------------------------

def _daily_noon_offsets(sd: StationData, column: str, lat: float, lon: float,
                        shift_min: float = 0.0,
                        t_from: Optional[datetime] = None,
                        t_to: Optional[datetime] = None
                        ) -> List[Tuple[date, float, float]]:
    """(local solar day, observed-minus-expected noon in minutes, peak W/m2).

    ``shift_min`` is added to every timestamp before binning. It exists
    because a badly wrong clock breaks the day-binning that is meant to
    measure it: once the labels are six hours out, label-space daylight
    straddles local solar midnight again and the morning is cut off into the
    previous bin, which drags the estimate back toward zero. Feeding the
    current best estimate back in restores the alignment.
    """
    times, vals = sd.series(column)
    step = sd.interval() or timedelta(minutes=10)
    # The timestamp marks the end of the interval it summarises, so the
    # reading belongs half an interval earlier than its label.
    centre = step / 2
    nudge = timedelta(minutes=shift_min)
    byday: Dict[date, List[Tuple[datetime, float]]] = defaultdict(list)
    for t, v in zip(times, vals):
        if v is None:
            continue
        if (t_from and t < t_from) or (t_to and t > t_to):
            continue
        at = t - centre + nudge
        byday[local_solar_day(at, lon)].append((at, v))

    out = []
    expected_per_day = int(timedelta(days=1) / step)
    for day, rows in sorted(byday.items()):
        if len(rows) < expected_per_day * 0.9:
            continue                      # a part-day cannot place a midpoint
        total = sum(v for _, v in rows)
        peak = max(v for _, v in rows)
        if peak < 300 or total <= 0:
            continue                      # too dull to locate the sun
        # Measure straight against the moment the sun is highest, as an actual
        # instant rather than a minutes-past-midnight figure. Both quantities
        # then live on the same absolute timeline and no longitude or
        # hemisphere can put them on different days from one another.
        noon = (datetime.combine(day, datetime.min.time())
                + timedelta(minutes=solar_noon_utc_minutes(day, lon)))
        # Irradiance-weighted midpoint of the day: robust to a single cloudy
        # hour in a way that taking the single brightest reading is not.
        observed = sum(((t - noon).total_seconds() / 60.0) * v
                       for t, v in rows) / total
        out.append((day, observed, peak))
    return out


def _refine(sd: StationData, column: str, lat: float, lon: float,
            level: float, t_from: datetime, t_to: datetime) -> float:
    """Iterate the offset estimate until the binning it relies on is aligned."""
    shift = -level
    for _ in range(4):
        daily = _daily_noon_offsets(sd, column, lat, lon, shift, t_from, t_to)
        if len(daily) < 2:
            return level
        residual = median([o for _, o, _ in daily])
        if residual is None or abs(residual) < 1.0:
            break
        shift -= residual
    return -shift


def check_station(pack: Pack, sd: StationData,
                  tolerance_min: float, min_days: int) -> List[Flag]:
    st = sd.station
    if st is None or st.lat is None or st.lon is None:
        return []
    column = next((c for c in sd.channels
                   if (classify(c) or type("x", (), {"kind": None})).kind
                   == "irradiance"), None)
    if column is None:
        return []
    lat, lon = st.lat, st.lon
    daily = _daily_noon_offsets(sd, column, lat, lon)
    if len(daily) < min_days:
        return []

    flags: List[Flag] = []
    # A single cloudy afternoon moves one day's midpoint by half an hour, so
    # the record is split on a change in *level* rather than day by day.
    offsets = [o for _, o, _ in daily]
    days = [d for d, _, _ in daily]
    for lo, hi in segment(offsets, tolerance_min, min_days):
        level = median(offsets[lo:hi])
        if level is None or abs(level) <= tolerance_min or hi - lo < min_days:
            continue
        level = _refine(
            sd, column, lat, lon, level,
            datetime.combine(days[lo], datetime.min.time()) - timedelta(days=1),
            datetime.combine(days[hi - 1], datetime.min.time()) + timedelta(days=1))
        flags.append(Flag(
            station_id=sd.station_id, channel="all",
            start=datetime.combine(days[lo], datetime.min.time()),
            end=datetime.combine(days[hi - 1], datetime.min.time())
                + timedelta(hours=23, minutes=59),
            issue=f"sunlight peaks {abs(level) / 60:.2f} h "
                  f"{'early' if level < 0 else 'late'}",
            action="correct",
            note=(f"over {hi - lo} days the middle of this station's daylight falls "
                  f"{abs(level):.0f} minutes "
                  f"{'before' if level < 0 else 'after'} the time the sun is highest "
                  f"at {lat:.3f}, {lon:.3f}; the sun cannot move, so the timestamps "
                  f"are wrong by about {-level / 60.0:+.2f} h over this stretch. "
                  f"Worked out from the irradiance column and the station's position "
                  f"alone, with no reference to the GPS file."),
            severity=SEV_ALL_CHANNELS, check="solar.noon_offset",
            evidence={"offset_min": level, "days": hi - lo,
                      "correction_hours": -level / 60.0},
        ))

    # Sunlight recorded while the sun is well below the horizon, or none at
    # all while it is well up: the sensor, not the sky.
    times, vals = sd.series(column)
    step = sd.interval() or timedelta(minutes=10)
    night_lit = [(t, v) for t, v in zip(times, vals)
                 if v is not None and v > 50
                 and solar_elevation_deg(t - step / 2, lat, lon) < -8]
    if len(night_lit) > len(times) * 0.005:
        flags.append(Flag(
            station_id=sd.station_id, channel=column,
            start=night_lit[0][0], end=night_lit[-1][0],
            issue="sunlight recorded after dark",
            action="exclude",
            note=(f"{len(night_lit)} readings above 50 W/m2 while the sun is more "
                  f"than 8 degrees below the horizon at this position; either the "
                  f"timestamps or the sensor is wrong, and the other time checks "
                  f"say which."),
            severity=SEV_CHANNEL_LONG, check="solar.light_at_night",
            evidence={"n": len(night_lit)},
        ))
    return flags


def run(pack: Pack, tolerance_min: float = 25.0, min_days: int = 5) -> List[Flag]:
    out: List[Flag] = []
    for sid in sorted(pack.data):
        out.extend(check_station(pack, pack.data[sid], tolerance_min, min_days))
    return out
