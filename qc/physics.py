"""Atmospheric relationships the checks rely on.

Kept separate so the numbers can be argued with on their own terms.
"""

from __future__ import annotations

import math
from typing import Optional

# International Standard Atmosphere, troposphere.
P0_HPA = 1013.25
LAPSE_K_PER_M = 0.0065          # standard environmental lapse rate
T0_K = 288.15


def barometric_pressure(elevation_m: float) -> float:
    """Station pressure expected at an elevation, standard atmosphere (hPa)."""
    return P0_HPA * (1 - 2.25577e-5 * elevation_m) ** 5.25588


def sea_level_pressure(station_hpa: float, elevation_m: float,
                       temp_c: Optional[float] = None) -> float:
    """Reduce station pressure to sea level so two stations can be compared.

    Raw station pressure is dominated by elevation - a 1300 m difference is
    worth about 140 hPa, far more than any weather - so comparing stations
    without reducing first compares their altitudes, not their barometers.
    """
    t = 15.0 if temp_c is None else temp_c
    return station_hpa * math.pow(
        1 - (LAPSE_K_PER_M * elevation_m) / (t + LAPSE_K_PER_M * elevation_m + 273.15),
        -5.257,
    )


def elevation_temp_offset(elevation_m: float, reference_m: float) -> float:
    """Expected temperature difference from elevation alone (degrees C)."""
    return -(LAPSE_K_PER_M * 1000.0) * (elevation_m - reference_m) / 1000.0
