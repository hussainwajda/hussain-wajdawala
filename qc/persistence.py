"""Layer 2 - is the instrument still responding?

A sensor that has died rarely announces it. It keeps returning its last good
reading, or the value its driver falls back to, and the series stays perfectly
plausible while meaning nothing. The signature is not an impossible number but
an impossible *stillness*: the atmosphere is never exactly as it was ten
minutes ago to the resolution of the instrument.

Each quantity gets to say which value it may legitimately rest at and for how
long, because "zero" means something different to a rain gauge, an anemometer
and a pyranometer.
"""

from __future__ import annotations

from datetime import timedelta
from typing import List

from .channels import classify
from .config import SEV_CHANNEL_LONG, SEV_EPISODE, STUCK_HOURS
from .flags import Flag
from .loader import Pack, StationData
from .util import fmt


def _runs_of_equal(times, vals, step):
    """Runs of an identical, non-missing reading at genuinely adjacent times."""
    out = []
    i = 0
    n = len(vals)
    while i < n:
        if vals[i] is None:
            i += 1
            continue
        j = i + 1
        while (j < n and vals[j] is not None and vals[j] == vals[i]
               and (step is None or times[j] - times[j - 1] == step)):
            j += 1
        if j - i >= 2:
            out.append((i, j - 1, vals[i], j - i))
        i = j
    return out


def check_station(sd: StationData) -> List[Flag]:
    flags: List[Flag] = []
    step = sd.interval()
    if step is None:
        return flags
    per_hour = 3600.0 / step.total_seconds()
    stuck_min = max(2, int(round(STUCK_HOURS * per_hour)))

    for column in sd.channels:
        ch = classify(column)
        times, vals = sd.series(column)
        if len(times) < 3:
            continue

        for a, b, value, length in _runs_of_equal(times, vals, step):
            at_floor = ch is not None and ch.floor is not None and value == ch.floor
            hours = length / per_hour

            if at_floor:
                cap = ch.floor_max_hours
                if cap is None or hours <= cap:
                    continue
                flags.append(Flag(
                    station_id=sd.station_id, channel=column,
                    start=times[a], end=times[b],
                    issue=f"{ch.label} reads {value:g} continuously",
                    action="exclude",
                    note=(f"{hours:.1f} hours at {value:g} {ch.unit} without a single "
                          f"departure; {cap:g} hours is already generous for this "
                          f"quantity, so the instrument is far more likely to have "
                          f"stopped responding than the conditions are to have held "
                          f"exactly still."),
                    severity=SEV_CHANNEL_LONG, check="persistence.floor_held",
                    evidence={"value": value, "hours": hours, "cap": cap},
                ))
                continue

            on_boundary = (ch is not None and ch.hard is not None
                           and value in ch.hard
                           and ch.boundary_max_hours is not None)
            if on_boundary:
                if hours <= ch.boundary_max_hours:
                    continue
            elif length < stuck_min:
                continue
            label = ch.label if ch else column
            unit = f" {ch.unit}" if ch else ""
            why = (f"{ch.label} can genuinely sit at {value:g} {ch.unit} for a "
                   f"while, but not for {hours:.0f} hours; "
                   if on_boundary else
                   f"the readings either side move normally, so ")
            flags.append(Flag(
                station_id=sd.station_id, channel=column,
                start=times[a], end=times[b],
                issue=f"{label} stuck at one value",
                action="exclude",
                note=(f"{length} consecutive readings of exactly {value:g}{unit} "
                      f"over {hours:.1f} hours, from {fmt(times[a])} to "
                      f"{fmt(times[b])}; {why}this is the sensor holding its last "
                      f"value rather than genuinely steady conditions."),
                severity=SEV_CHANNEL_LONG if hours >= 24 else SEV_EPISODE,
                check="persistence.stuck",
                evidence={"value": value, "n": length, "hours": hours},
            ))
    return flags


def run(pack: Pack) -> List[Flag]:
    out: List[Flag] = []
    for sid in sorted(pack.data):
        out.extend(check_station(pack.data[sid]))
    return out
