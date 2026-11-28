"""What each measured quantity is allowed to do.

Every number below is a statement about the instrument or about the
atmosphere, not about the pack I was given. Limits are generous on purpose:
this layer should only ever fire on readings that are impossible or
physically incoherent, so that anything it reports needs no further argument.
Merely unusual readings are the network layer's business, where there is
something to compare against.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class Channel:
    kind: str
    label: str
    unit: str
    # Outside this, the reading cannot be a measurement of the atmosphere.
    hard: Optional[Tuple[float, float]] = None
    # Largest credible change per hour; None disables the spike check.
    max_rate_per_hour: Optional[float] = None
    # A value the instrument legitimately sits at for long stretches, and how
    # long it may sit there before the instrument is more likely dead than the
    # weather is calm. None hours means "indefinitely".
    floor: Optional[float] = None
    floor_max_hours: Optional[float] = None
    # How long a reading may sit exactly on a limit of its own range. Some
    # limits are physical states a station can genuinely be in for a while -
    # saturated air is the obvious one - and a network on a foggy coast would
    # otherwise be flagged every autumn. None means the ordinary threshold.
    boundary_max_hours: Optional[float] = None
    # Readings come in whole multiples of the instrument's resolution.
    quantised: bool = False
    # Scale the hard maximum and the rate limit with the logging interval.
    accumulates: bool = False


_REGISTRY: Dict[str, Channel] = {
    "temp": Channel(
        "temp", "air temperature", "degC",
        # -89.2 C (Vostok) and 56.7 C (Furnace Creek) are the extremes ever
        # recorded on Earth; a shielded air sensor cannot read outside them.
        hard=(-90.0, 60.0),
        # The fastest documented natural temperature change is the Spearfish
        # chinook, 27 C in two minutes. 30 C/h is far beyond anything a
        # mountain-front station will see and still catches a dead sensor.
        max_rate_per_hour=30.0,
    ),
    "humidity": Channel(
        "humidity", "relative humidity", "%",
        # Relative humidity is a ratio to saturation. Above 100 is not a
        # strong reading, it is not a reading.
        hard=(0.0, 100.0),
        max_rate_per_hour=150.0,
        # Twice the longest honest spell at exactly 100 % anywhere in this
        # pack, and still far short of the three days S05 managed.
        boundary_max_hours=12.0,
        # Saturation is deliberately *not* treated as a floor. Across this
        # network the longest honest spell at exactly 100 % is two and a half
        # hours of fog; a sensor that holds it for days has stopped measuring,
        # and exempting the value would hide exactly that.
    ),
    "pressure": Channel(
        "pressure", "station pressure", "hPa",
        # Replaced per station by the elevation-derived window when the
        # install sheet gives an elevation.
        hard=(300.0, 1100.0),
        max_rate_per_hour=15.0,
    ),
    "wind_speed": Channel(
        "wind_speed", "wind speed", "km/h",
        # Highest surface gust ever measured is 408 km/h; a ten-minute mean
        # cannot approach it. No rate limit: gust fronts are genuinely abrupt.
        hard=(0.0, 200.0),
        floor=0.0, floor_max_hours=24.0,   # calm is normal, for a while
    ),
    "wind_dir": Channel(
        "wind_dir", "wind direction", "deg",
        hard=(0.0, 360.0),
        # Direction is circular: 359 to 1 is a small change that looks huge.
        max_rate_per_hour=None,
    ),
    "rain": Channel(
        "rain", "rainfall", "mm",
        # World record ten-minute rainfall is about 70 mm.
        hard=(0.0, 70.0),
        floor=0.0, floor_max_hours=None,   # a dry month is normal
        quantised=True,   # a tipping bucket can only report whole tips
        accumulates=True,
    ),
    "irradiance": Channel(
        "irradiance", "solar irradiance", "W/m2",
        # The solar constant is about 1361 W/m2 at the top of the atmosphere.
        # Cloud-edge enhancement can briefly beat clear-sky ground values, but
        # not the constant itself.
        hard=(0.0, 1400.0),
        # Zero overnight is correct. A full day of it is not: a sun that
        # never rose is a covered or dead pyranometer. The sharper test -
        # zero while the sun is demonstrably up - needs solar geometry and
        # lives in qc/solar.py; this is the backstop for packs with no GPS.
        floor=0.0, floor_max_hours=24.0,
    ),
}

# Column name -> kind. Matched on the lower-cased name, longest alias first,
# so a pack that spells a column differently still gets its physics.
_ALIASES = {
    "temp": ("temp_c", "temperature", "air_temp", "t_air", "temp"),
    "humidity": ("rh_pct", "humidity", "relative_humidity", "rh"),
    "pressure": ("pressure_hpa", "pressure", "station_pressure", "pres", "bar"),
    "wind_speed": ("wind_kmh", "wind_speed", "windspeed", "wind_ms", "wspd"),
    "wind_dir": ("wind_dir_deg", "wind_dir", "winddirection", "wdir"),
    "rain": ("rain_mm", "rainfall", "precip", "precipitation", "rain"),
    "irradiance": ("ghi_wm2", "ghi", "irradiance", "solar", "radiation"),
}


def classify(column: str) -> Optional[Channel]:
    """Return the physics for a column name, or None if it is unrecognised.

    An unrecognised column is not an error. It still gets the structural and
    persistence checks; it just gets no physical limits, because inventing
    limits for a quantity you cannot name is how false positives are made.
    """
    name = column.strip().lower()
    best = None
    for kind, aliases in _ALIASES.items():
        for a in aliases:
            if name == a or name.startswith(a) or a in name:
                if best is None or len(a) > best[1]:
                    best = (kind, len(a))
    return _REGISTRY[best[0]] if best else None
