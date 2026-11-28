"""Layer 4 - what the neighbours were doing at the time.

The faults left after the first three layers break no physical limit, repeat
no value and contradict no clock. A barometer reading eight hectopascals high
is a perfectly ordinary pressure. An anemometer reporting a quarter of the
true wind reports perfectly ordinary wind speeds. A blocked rain gauge
reports the commonest reading in the whole record, zero. Nothing inside the
column is wrong; what is wrong is the column against the weather that was
actually happening, and the only record of that weather is the other stations.

Everything here is a *change* in how a station compares with its neighbours,
never the comparison itself. A station that sits a degree warm for six weeks
is a siting difference and not a fault, and telling those apart from the data
alone is not possible. A station that sits level with its neighbours for three
weeks and then steps away from them in an afternoon is a different matter, and
the record says exactly which afternoon.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

from .changepoint import segment
from .channels import classify
from .config import (NETWORK_MIN_DAYS, NETWORK_MIN_STATIONS, NETWORK_STEP,
                     RAIN_BLOCKED_RATIO, RAIN_MIN_NETWORK_MM,
                     RAIN_WINDOW_DAYS, SEV_CHANNEL_LONG, SEV_EPISODE)
from .flags import Flag
from .loader import Pack
from .physics import elevation_temp_offset, sea_level_pressure
from .util import fmt, median

# How a channel is made comparable between stations standing at different
# heights, and whether a fault would show up as a difference or as a factor.
MULTIPLICATIVE = {"wind_speed", "irradiance"}


def _normalise(kind: str, value: float, elev: Optional[float],
               temp: Optional[float], reference_elev: float) -> Optional[float]:
    if value is None:
        return None
    if kind == "pressure":
        if elev is None:
            return None
        return sea_level_pressure(value, elev, temp)
    if kind == "temp":
        if elev is None:
            return value
        # Undo the height difference, so what is left is weather and siting.
        return value - elevation_temp_offset(elev, reference_elev)
    return value


def _daily_residuals(pack: Pack, column: str, kind: str
                     ) -> Dict[str, List[Tuple[date, float]]]:
    """Per station, the daily median of (station minus the other stations)."""
    sids = [s for s in sorted(pack.data) if column in pack.data[s].channels]
    if len(sids) < NETWORK_MIN_STATIONS:
        return {}
    elevs = [pack.stations[s].elevation_m for s in sids
             if s in pack.stations and pack.stations[s].elevation_m is not None]
    reference = median(elevs) if elevs else 0.0

    at: Dict[datetime, Dict[str, float]] = defaultdict(dict)
    for sid in sids:
        sd = pack.data[sid]
        st = pack.stations.get(sid)
        elev = st.elevation_m if st else None
        times, vals = sd.series(column)
        _, temps = sd.series(next((c for c in sd.channels
                                   if (classify(c) or type("x", (), {"kind": ""})).kind
                                   == "temp"), column))
        for t, v, tc in zip(times, vals, temps if len(temps) == len(vals)
                            else [None] * len(vals)):
            n = _normalise(kind, v, elev, tc, reference)
            if n is not None:
                at[t][sid] = n

    daily: Dict[str, Dict[date, List[float]]] = defaultdict(lambda: defaultdict(list))
    multiplicative = kind in MULTIPLICATIVE
    for t, row in at.items():
        if len(row) < NETWORK_MIN_STATIONS:
            continue
        for sid, v in row.items():
            # Leave-one-out, so a station can never vote on its own residual.
            others = [x for s2, x in row.items() if s2 != sid]
            ref = median(others)
            if ref is None:
                continue
            if multiplicative:
                # Compare only where there is something to compare: a ratio
                # between two near-zero wind speeds is noise, not evidence.
                if ref < 3.0 or v <= 0:
                    continue
                daily[sid][t.date()].append(math.log(v / ref))
            else:
                daily[sid][t.date()].append(v - ref)

    return {sid: [(d, median(vs)) for d, vs in sorted(days.items()) if len(vs) >= 6]
            for sid, days in daily.items()}


def _check_channel(pack: Pack, column: str, kind: str) -> List[Flag]:
    residuals = _daily_residuals(pack, column, kind)
    step_size = NETWORK_STEP.get(kind)
    if not residuals or step_size is None:
        return []
    multiplicative = kind in MULTIPLICATIVE
    ch = classify(column)
    unit = ch.unit if ch else ""
    label = ch.label if ch else column

    flags: List[Flag] = []
    for sid, series in sorted(residuals.items()):
        if len(series) < 2 * NETWORK_MIN_DAYS:
            continue
        days = [d for d, _ in series]
        values = [v for _, v in series]
        parts = segment(values, step_size, NETWORK_MIN_DAYS)
        if len(parts) < 2:
            continue                      # no change: a standing difference
        levels = [median(values[a:b]) for a, b in parts]
        # The stretch that agrees best with the neighbours is this station
        # working properly; everything measured is measured against it.
        base_i = min(range(len(levels)), key=lambda i: abs(levels[i]))
        for i, (a, b) in enumerate(parts):
            if i == base_i:
                continue
            delta = levels[i] - levels[base_i]
            if abs(delta) < step_size:
                continue
            start = datetime.combine(days[a], datetime.min.time())
            end = (datetime.combine(days[b - 1], datetime.min.time())
                   + timedelta(hours=23, minutes=50))
            if multiplicative:
                factor = math.exp(delta)
                amount = (f"reads {factor:.2f} times the rest of the network "
                          f"({(factor - 1) * 100:+.0f}%)")
                fix = (f"dividing by {factor:.2f} would line it up again, but the "
                       f"factor is only as good as the neighbours it was measured "
                       f"from")
            else:
                amount = f"sits {delta:+.1f} {unit} from the rest of the network"
                fix = f"subtracting {delta:+.1f} {unit} would line it up again"
            flags.append(Flag(
                station_id=sid, channel=column, start=start, end=end,
                issue=f"{label} steps away from the network",
                action="correct",
                note=(f"from {fmt(start)} this station {amount}, having tracked "
                      f"them to within {abs(levels[base_i]):.2f} for the "
                      f"{parts[base_i][1] - parts[base_i][0]} days before; the step "
                      f"happens in one day, which weather does not do and a "
                      f"replaced or disturbed sensor does. {fix[0].upper()}{fix[1:]}."),
                severity=SEV_CHANNEL_LONG, check="network.step",
                evidence={"delta": delta, "multiplicative": multiplicative,
                          "factor": math.exp(delta) if multiplicative else None,
                          "baseline": levels[base_i], "days": b - a},
            ))
    return flags


def _check_rain(pack: Pack, column: str) -> List[Flag]:
    """Rain needs its own treatment: it is mostly zero, and zero is correct."""
    sids = [s for s in sorted(pack.data) if column in pack.data[s].channels]
    if len(sids) < NETWORK_MIN_STATIONS:
        return []
    daily: Dict[str, Dict[date, float]] = {}
    per_interval: Dict[str, List[Tuple[datetime, float]]] = {}
    for sid in sids:
        times, vals = pack.data[sid].series(column)
        acc: Dict[date, float] = defaultdict(float)
        wet = []
        for t, v in zip(times, vals):
            if v is None:
                continue
            acc[t.date()] += v
            if v > 0:
                wet.append((t, v))
        daily[sid] = acc
        per_interval[sid] = wet
    all_days = sorted({d for a in daily.values() for d in a})

    flags: List[Flag] = []
    for sid in sids:
        # --- a gauge collecting nothing while the network collects rain ---
        blocked_days = []
        for i, day in enumerate(all_days):
            window = all_days[i:i + RAIN_WINDOW_DAYS]
            if len(window) < RAIN_WINDOW_DAYS:
                break
            others = [sum(daily[s2].get(d, 0.0) for d in window)
                      for s2 in sids if s2 != sid]
            reference = median(others) or 0.0
            mine = sum(daily[sid].get(d, 0.0) for d in window)
            if reference >= RAIN_MIN_NETWORK_MM and mine <= RAIN_BLOCKED_RATIO * reference:
                blocked_days.append((day, mine, reference))
        if blocked_days:
            runs = [[blocked_days[0]]]
            for entry in blocked_days[1:]:
                if (entry[0] - runs[-1][-1][0]).days <= 1:
                    runs[-1].append(entry)
                else:
                    runs.append([entry])
            for run in runs:
                a = run[0][0]
                b = run[-1][0] + timedelta(days=RAIN_WINDOW_DAYS - 1)
                b = min(b, all_days[-1])
                mine = sum(daily[sid].get(d, 0.0)
                           for d in all_days if a <= d <= b)
                others = median([sum(daily[s2].get(d, 0.0)
                                     for d in all_days if a <= d <= b)
                                 for s2 in sids if s2 != sid]) or 0.0
                flags.append(Flag(
                    station_id=sid, channel=column,
                    start=datetime.combine(a, datetime.min.time()),
                    end=datetime.combine(b, datetime.min.time())
                        + timedelta(hours=23, minutes=50),
                    issue="rain gauge collecting nothing",
                    action="exclude",
                    note=(f"{mine:.1f} mm recorded here between {a} and {b} while "
                          f"the rest of the network averaged {others:.1f} mm; a "
                          f"gauge reading zero through rain everyone else measured "
                          f"is blocked, not dry, so the zeros are missing data "
                          f"rather than an absence of rain."),
                    severity=SEV_CHANNEL_LONG, check="network.rain_blocked",
                    evidence={"station_mm": mine, "network_mm": others},
                ))

        # --- more rain in one interval than the network saw all day ---
        for t, v in per_interval[sid]:
            others_day = median([daily[s2].get(t.date(), 0.0)
                                 for s2 in sids if s2 != sid]) or 0.0
            if v >= 2.0 and v > max(3.0 * others_day, 2.0):
                flags.append(Flag(
                    station_id=sid, channel=column, start=t, end=t,
                    issue="impossible burst of rain",
                    action="exclude",
                    note=(f"{v:g} mm in a single interval, while the rest of the "
                          f"network recorded {others_day:.1f} mm across the whole "
                          f"day; this is a gauge emptying itself, not rainfall."),
                    severity=SEV_EPISODE, check="network.rain_burst",
                    evidence={"mm": v, "network_day_mm": others_day},
                ))
    return _merge_bursts(flags)


def _merge_bursts(flags: List[Flag]) -> List[Flag]:
    """Consecutive intervals of a gauge emptying are one event, not three."""
    out, bursts = [], defaultdict(list)
    for f in flags:
        (bursts[(f.station_id, f.channel)] if f.check == "network.rain_burst"
         else out).append(f)
    for (sid, column), group in bursts.items():
        group.sort(key=lambda f: f.start)
        run = [group[0]]
        for f in group[1:]:
            if (f.start - run[-1].start) <= timedelta(hours=1):
                run.append(f)
            else:
                out.append(_collapse(run))
                run = [f]
        out.append(_collapse(run))
    return out


def _collapse(run: List[Flag]) -> Flag:
    if len(run) == 1:
        return run[0]
    total = sum(f.evidence["mm"] for f in run)
    first = run[0]
    first.end = run[-1].end
    first.issue = "impossible burst of rain"
    first.note = (f"{total:g} mm across {len(run)} consecutive intervals "
                  f"({fmt(run[0].start)} to {fmt(run[-1].end)}), while the rest of "
                  f"the network recorded "
                  f"{first.evidence['network_day_mm']:.1f} mm across the whole day; "
                  f"that is a blocked funnel being cleared and the water running "
                  f"through at once, not rainfall.")
    first.evidence["mm"] = total
    first.evidence["intervals"] = len(run)
    return first


def run(pack: Pack) -> List[Flag]:
    out: List[Flag] = []
    columns: Dict[str, str] = {}
    for sd in pack.data.values():
        for c in sd.channels:
            ch = classify(c)
            if ch:
                columns[c] = ch.kind
    for column, kind in sorted(columns.items()):
        if kind == "rain":
            out.extend(_check_rain(pack, column))
        elif kind != "wind_dir":       # a circular quantity needs other tools
            out.extend(_check_channel(pack, column, kind))
    return out
