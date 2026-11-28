"""Layer 0 - does the record make sense as a record?

These checks need nothing but one station's CSV: no neighbours, no GPS, no
physics. They describe *symptoms* and deliberately do not name causes. A block
of timestamps repeating could be a clock reset or a file appended to itself,
and this layer cannot tell the difference. Naming the cause is the
adjudicator's job, once the GPS and the neighbours have had their say.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import List

from .config import (MIN_REPORTABLE_GAP_MIN, SEV_ALL_CHANNELS, SEV_EPISODE,
                     SEV_INFO)
from .flags import Flag
from .loader import Pack, StationData
from .util import duration_words, fmt, plural


def _values_match(a, b) -> bool:
    keys = set(a) | set(b)
    return all(a.get(k) == b.get(k) for k in keys)


def check_station(sd: StationData) -> List[Flag]:
    flags: List[Flag] = []
    if not sd.rows:
        return flags

    # -- rows that could not be read at all --------------------------------
    if sd.bad_rows:
        first, why = sd.bad_rows[0]
        flags.append(Flag(
            station_id=sd.station_id, channel="all", start=None, end=None,
            issue="unreadable rows",
            action="exclude",
            note=(f"{len(sd.bad_rows)} row(s) could not be read, first at line "
                  f"{first} ({why}); they are dropped before any other check."),
            severity=SEV_EPISODE, check="structure.unreadable",
            evidence={"count": len(sd.bad_rows)},
        ))

    # -- timestamps that move backwards through the file -------------------
    by_time = defaultdict(list)
    for r in sd.rows:
        by_time[r.t].append(r)
    duplicated = {t for t, rs in by_time.items() if len(rs) > 1}
    explained = set()

    for i in range(1, len(sd.rows)):
        prev, cur = sd.rows[i - 1], sd.rows[i]
        if cur.t >= prev.t:
            continue
        # Everything from here on that repeats an earlier timestamp belongs to
        # this event. Walk forward while timestamps keep repeating.
        overlap = []
        j = i
        while j < len(sd.rows) and sd.rows[j].t in duplicated:
            overlap.append(sd.rows[j])
            explained.add(sd.rows[j].t)
            j += 1
        back = prev.t - cur.t
        if overlap:
            identical = all(
                _values_match(r.values, by_time[r.t][0].values) for r in overlap
            )
            o_start, o_end = overlap[0].t, overlap[-1].t
            if identical:
                flags.append(Flag(
                    station_id=sd.station_id, channel="all",
                    start=o_start, end=o_end,
                    issue="records repeated out of order",
                    action="correct",
                    note=(f"{len(overlap)} records repeating {fmt(o_start)}-"
                          f"{fmt(o_end)} are appended after {fmt(prev.t)} and are "
                          f"identical to the earlier copies in every column, so "
                          f"the repeat carries no new information; de-duplicate on "
                          f"timestamp and sort before use."),
                    severity=SEV_EPISODE, check="structure.repeated_block",
                    evidence={"n": len(overlap), "identical": True},
                ))
            else:
                flags.append(Flag(
                    station_id=sd.station_id, channel="all",
                    start=o_start, end=o_end,
                    issue="clock steps backwards",
                    action="correct",
                    note=(f"the logger clock jumps back {back} at {fmt(prev.t)} and "
                          f"{len(overlap)} timestamps are then reused with different "
                          f"readings, so two different moments share one label; the "
                          f"size and direction of the step must come from the GPS "
                          f"before anything here can be trusted."),
                    severity=SEV_ALL_CHANNELS, check="structure.clock_step_back",
                    evidence={"step_seconds": -back.total_seconds(),
                              "n_overlap": len(overlap)},
                ))
        else:
            flags.append(Flag(
                station_id=sd.station_id, channel="all",
                start=cur.t, end=prev.t,
                issue="timestamps out of order",
                action="correct",
                note=(f"record at line {cur.lineno} is dated {fmt(cur.t)}, "
                      f"{back} before the record above it; sort by timestamp "
                      f"before use."),
                severity=SEV_EPISODE, check="structure.out_of_order",
                evidence={"step_seconds": -back.total_seconds()},
            ))

    # -- duplicates not accounted for by a backwards step ------------------
    leftover = sorted(duplicated - explained)
    if leftover:
        n = sum(len(by_time[t]) - 1 for t in leftover)
        identical = all(
            _values_match(by_time[t][0].values, r.values)
            for t in leftover for r in by_time[t][1:]
        )
        flags.append(Flag(
            station_id=sd.station_id, channel="all",
            start=leftover[0], end=leftover[-1],
            issue="duplicate timestamps",
            action="correct" if identical else "exclude",
            note=(f"{n} extra record(s) share a timestamp with another record"
                  + (" and agree in every column, so de-duplicating is lossless."
                     if identical else
                     " and disagree, so there is no way to tell which reading "
                     "belongs to this moment.")),
            severity=SEV_EPISODE, check="structure.duplicates",
            evidence={"n": n, "identical": identical},
        ))

    # -- gaps in coverage ---------------------------------------------------
    step = sd.interval()
    if step:
        times = sd.unique_times()
        small = 0
        small_total = timedelta()
        for a, b in zip(times, times[1:]):
            d = b - a
            if d <= step:
                continue
            missing = d - step
            if missing < timedelta(minutes=MIN_REPORTABLE_GAP_MIN):
                small += 1
                small_total += missing
                continue
            n = int(missing.total_seconds() // step.total_seconds())
            flags.append(Flag(
                station_id=sd.station_id, channel="all",
                start=a + step, end=b - step,
                issue="no data",
                action="keep",
                note=(f"{duration_words(missing)} of records are absent "
                      f"({plural(n, 'interval')}); the "
                      f"readings either side are unaffected, but any total or "
                      f"average covering this window is based on less data than "
                      f"it looks."),
                severity=SEV_EPISODE, check="structure.gap",
                evidence={"missing_minutes": missing.total_seconds() / 60,
                          "intervals": n},
            ))
        if small:
            flags.append(Flag(
                station_id=sd.station_id, channel="all",
                start=times[0], end=times[-1],
                issue="scattered short dropouts",
                action="keep",
                note=(f"{plural(small, 'gap')} shorter than {MIN_REPORTABLE_GAP_MIN} "
                      f"minutes, {small_total} in total, spread across the record; "
                      f"too small to affect a daily or monthly mean."),
                severity=SEV_INFO, check="structure.small_gaps",
                evidence={"count": small},
            ))
    return flags


def run(pack: Pack) -> List[Flag]:
    out: List[Flag] = []
    for sid in sorted(pack.data):
        out.extend(check_station(pack.data[sid]))
    return out
