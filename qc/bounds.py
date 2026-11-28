"""Layer 1 - is the reading a possible measurement at all?

Nothing here compares stations or consults the maintenance log. Every flag
this layer raises is defensible from the reading alone, which makes them the
flags to trust most and the ones to act on first.
"""

from __future__ import annotations

from datetime import timedelta
from math import gcd
from typing import List, Optional

from .channels import classify
from .config import (BRIDGE_HOURS, PRESSURE_ELEVATION_TOLERANCE_HPA,
                     SEV_CHANNEL_LONG, SEV_EPISODE, SEV_METADATA,
                     SPIKE_NOISE_MULTIPLE)
from .flags import Flag
from .loader import Pack, StationData
from .physics import barometric_pressure
from .util import fmt, median, plural


def _bridged_runs(times, hit, bridge: timedelta):
    """Contiguous windows of True, merging windows closer than ``bridge``."""
    idx = [i for i, h in enumerate(hit) if h]
    if not idx:
        return []
    runs = [[idx[0], idx[0]]]
    for i in idx[1:]:
        if times[i] - times[runs[-1][1]] <= bridge:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return [(times[a], times[b], sum(1 for i in idx if a <= i <= b)) for a, b in runs]


def _hard_window(sd: StationData, ch, column: str):
    """Hard limits for this station, narrowed by what we know about it."""
    lo, hi = ch.hard
    if ch.kind == "pressure" and sd.station and sd.station.elevation_m is not None:
        expected = barometric_pressure(sd.station.elevation_m)
        # +/- 80 hPa is far wider than weather; this only catches a barometer
        # reporting in the wrong units or at the wrong altitude entirely.
        lo, hi = expected - 80.0, expected + 80.0
    step = sd.interval()
    if ch.accumulates and step:
        scale = step.total_seconds() / 600.0
        hi = hi * max(scale, 0.1)
    return lo, hi


def check_station(sd: StationData) -> List[Flag]:
    flags: List[Flag] = []
    step = sd.interval()
    bridge = timedelta(hours=BRIDGE_HOURS)

    for column in sd.channels:
        ch = classify(column)
        if ch is None:
            continue
        times, vals = sd.series(column)
        if not times:
            continue

        # -- outside the limits of the physical quantity --------------------
        if ch.hard:
            lo, hi = _hard_window(sd, ch, column)
            hit = [v is not None and not (lo <= v <= hi) for v in vals]
            for a, b, n in _bridged_runs(times, hit, bridge):
                bad = [v for t, v in zip(times, vals)
                       if a <= t <= b and v is not None and not (lo <= v <= hi)]
                flags.append(Flag(
                    station_id=sd.station_id, channel=column,
                    start=a, end=b,
                    issue=f"{ch.label} outside physical limits",
                    action="exclude",
                    note=(f"{plural(n, 'reading')} between {min(bad):g} and "
                          f"{max(bad):g} "
                          f"{ch.unit}, outside the possible range "
                          f"{lo:g} to {hi:g}; a reading that cannot exist "
                          f"cannot be averaged with ones that can."),
                    severity=SEV_CHANNEL_LONG if n > 50 else SEV_EPISODE,
                    check="bounds.out_of_range",
                    evidence={"n": n, "min": min(bad), "max": max(bad),
                              "limit_lo": lo, "limit_hi": hi},
                ))

        # -- single readings that jump out and straight back ----------------
        if ch.max_rate_per_hour and step:
            physical = ch.max_rate_per_hour * (step.total_seconds() / 3600.0)
            # A station with a noisy sensor is not a station with a broken
            # one. Requiring the jump to beat this station's own 99th
            # percentile step as well means the check adapts to the instrument
            # instead of assuming every site is as quiet as the quietest.
            adjacent = [abs(b - a)
                        for (ta, a), (tb, b) in zip(zip(times, vals),
                                                    zip(times[1:], vals[1:]))
                        if a is not None and b is not None and tb - ta == step]
            scale = 0.0
            if len(adjacent) >= 100:
                adjacent.sort()
                scale = SPIKE_NOISE_MULTIPLE * adjacent[int(len(adjacent) * 0.99)]
            limit = max(physical, scale)
            spikes = []
            for i in range(1, len(times) - 1):
                a, b, c = vals[i - 1], vals[i], vals[i + 1]
                if a is None or b is None or c is None:
                    continue
                # Only compare readings that really are one interval apart;
                # across a gap, any change looks instantaneous.
                if times[i] - times[i - 1] != step or times[i + 1] - times[i] != step:
                    continue
                d_in, d_out = b - a, c - b
                if abs(d_in) > limit and abs(d_out) > limit and d_in * d_out < 0:
                    spikes.append((times[i], b))
            if spikes:
                vs = [v for _, v in spikes]
                distinct = sorted(set(vs))
                repeat = (f" The same {plural(len(distinct), 'value')} "
                          f"({', '.join(f'{v:g}' for v in distinct)}) recur, which is "
                          f"what a sensor's own error code looks like, not weather."
                          if len(distinct) < len(vs) else "")
                flags.append(Flag(
                    station_id=sd.station_id, channel=column,
                    start=spikes[0][0], end=spikes[-1][0],
                    issue=f"{ch.label} single-reading spikes",
                    action="exclude",
                    note=(f"{plural(len(spikes), 'isolated reading')} jump by "
                          f"more than "
                          f"{limit:g} {ch.unit} and return to the previous value at "
                          f"the next reading, which the atmosphere cannot do."
                          + repeat
                          + f" Affected: {', '.join(fmt(t) for t, _ in spikes[:6])}"
                          + (" ..." if len(spikes) > 6 else "") + "."),
                    severity=SEV_EPISODE, check="bounds.spike",
                    evidence={"n": len(spikes), "values": vs,
                              "times": [fmt(t) for t, _ in spikes]},
                ))

        # -- a quantised instrument reporting values it cannot produce ------
        if ch.quantised:
            nz = sorted({round(v, 4) for v in vals if v})
            if len(nz) >= 4:
                # A tipping bucket can only ever report whole multiples of one
                # tip, so every non-zero reading shares a common step and the
                # smallest reading *is* that step. If instead the readings only
                # share something much finer, they did not come from a bucket:
                # they have been rescaled into other units, averaged, or
                # interpolated. Comparing the common step with the smallest
                # reading is what separates those two worlds.
                units = [int(round(v * 1000)) for v in nz]
                g = units[0]
                for u in units[1:]:
                    g = gcd(g, u)
                step_mm, smallest = g / 1000.0, nz[0]
                if step_mm * 2 <= smallest:
                    flags.append(Flag(
                        station_id=sd.station_id, channel=column,
                        start=times[0], end=times[-1],
                        issue=f"{ch.label} is not whole tips",
                        action="exclude",
                        note=(f"the smallest non-zero reading is {smallest:g} "
                              f"{ch.unit}, so one tip should be {smallest:g}, but the "
                              f"readings only share a common step of {step_mm:g} "
                              f"{ch.unit}; a tipping bucket cannot report a part of a "
                              f"tip, so this series has been rescaled or averaged "
                              f"somewhere upstream and its totals are not tip counts."),
                        severity=SEV_CHANNEL_LONG, check="bounds.quantisation",
                        evidence={"smallest": smallest, "common_step": step_mm,
                                  "distinct_values": nz[:10]},
                    ))

    # -- does the barometer agree with the station's stated altitude? -------
    if sd.station and sd.station.elevation_m is not None:
        for column in sd.channels:
            ch = classify(column)
            if not ch or ch.kind != "pressure":
                continue
            _, vals = sd.series(column)
            med = median([v for v in vals if v is not None])
            if med is None:
                continue
            expected = barometric_pressure(sd.station.elevation_m)
            if abs(med - expected) > PRESSURE_ELEVATION_TOLERANCE_HPA:
                implied = (1 - (med / 1013.25) ** (1 / 5.25588)) / 2.25577e-5
                flags.append(Flag(
                    station_id=sd.station_id, channel="metadata",
                    start=None, end=None,
                    issue="pressure disagrees with stated elevation",
                    action="correct",
                    note=(f"typical pressure is {med:.1f} hPa but {expected:.1f} hPa "
                          f"is expected at the {sd.station.elevation_m:g} m on the "
                          f"install sheet, a gap of {med - expected:+.1f} hPa that "
                          f"weather cannot explain; the readings imply about "
                          f"{implied:.0f} m, so either the elevation or the "
                          f"barometer's calibration is wrong."),
                    severity=SEV_METADATA, check="bounds.pressure_vs_elevation",
                    evidence={"median": med, "expected": expected,
                              "implied_elevation_m": implied},
                ))
    return flags


def run(pack: Pack) -> List[Flag]:
    out: List[Flag] = []
    for sid in sorted(pack.data):
        out.extend(check_station(pack.data[sid]))
    return out
