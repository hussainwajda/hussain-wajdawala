"""Layer 5 - turning what was detected into what should be done.

The layers below are deliberately independent: each looks for its own kind of
evidence and reports what it sees without consulting the others. That is what
makes them trustworthy, and it is also why they repeat themselves. S06's
clock is reported four times over - the records step backwards, the receiver
disagrees, the sun peaks six hours early, and the pyranometer records daylight
at midnight. Those are four witnesses to one fault, and the coordinator should
get one row with four reasons, not four rows.

Three jobs here:

* Merge findings that are one problem seen from different directions, keeping
  the most decisive one as the account and the rest as corroboration.
* Read the maintenance log, which is used only to confirm. A volunteer note
  can explain a fault the data already shows; it can never create one. The log
  in this pack contains an entry reading "Routine check. All good." written
  three weeks after that station's temperature sensor had failed, and a note
  about repainting a post that moved nothing at all.
* Decide the action, and refuse to claim a correction the evidence will not
  support.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Dict, List, Optional, Tuple

from .flags import Flag
from .loader import Pack
from .util import fmt

# Findings that are one problem seen from different directions. The key is
# what the problem *is*; the value lists the checks that can see it.
TOPICS: Dict[str, Tuple[str, ...]] = {
    "clock": ("gps.clock_offset", "solar.noon_offset",
              "structure.clock_step_back", "solar.light_at_night"),
    "bad_readings": ("bounds.spike", "bounds.out_of_range"),
    "station_record": ("gps.position_mismatch", "gps.elevation_mismatch",
                       "bounds.pressure_vs_elevation"),
}

# Within a topic, the check whose evidence settles it. Lower sorts first.
AUTHORITY = {
    "gps.clock_offset": 0,        # an outside witness, to the second
    "solar.noon_offset": 1,       # independent, but only good to a few minutes
    "structure.clock_step_back": 2,
    "solar.light_at_night": 3,
    "bounds.spike": 0,            # explains the mechanism
    "bounds.out_of_range": 1,     # says only that the value is impossible
    "gps.position_mismatch": 0,
    "gps.elevation_mismatch": 1,
    "bounds.pressure_vs_elevation": 2,
}

_TOPIC_OF = {check: topic for topic, checks in TOPICS.items() for check in checks}

# A correction derived from the neighbours is a measurement with its own error
# bars. Outside this range the factor is not a calibration slip but a wrong
# constant somewhere, and the honest fix is the instrument's own
# specification, not arithmetic from five other stations.
TRUSTWORTHY_FACTOR = (0.5, 2.0)


def _brief(f: Flag) -> str:
    """One clause naming a corroborating finding and its key number."""
    e = f.evidence
    if f.check == "solar.noon_offset":
        return (f"the middle of its daylight falls {abs(e['offset_min']):.0f} "
                f"minutes out over {e['days']} days, worked out from sunlight and "
                f"the station's position with no reference to the GPS")
    if f.check == "structure.clock_step_back":
        back = abs(e["step_seconds"])
        return (f"the records themselves jump back {int(back // 3600)} h "
                f"{int(back % 3600 // 60)} min - one logging interval short of the "
                f"full step, because the record before the reset is one interval "
                f"old - and {e['n_overlap']} timestamps are reused")
    if f.check == "solar.light_at_night":
        return f"{e['n']} readings show daylight while the sun is below the horizon"
    if f.check == "bounds.out_of_range":
        span = (f"{e['min']:g}" if e["min"] == e["max"]
                else f"{e['min']:g} to {e['max']:g}")
        return (f"{e['n']} of them "
                f"{'is' if e['n'] == 1 else 'are'} outside the possible range for "
                f"the quantity ({span})")
    if f.check == "gps.elevation_mismatch":
        return (f"its receiver also puts it {e['gps_alt'] - e['sheet']:+.0f} m from "
                f"the stated elevation")
    if f.check == "bounds.pressure_vs_elevation":
        return (f"its barometer implies about {e['implied_elevation_m']:.0f} m "
                f"rather than the stated height")
    return f.issue


def _coalesce(group: List[Flag]) -> List[Flag]:
    """Fold repeats of the same check into one finding before merging.

    Two readings of 85 degC on different days are the same check firing twice,
    not two independent reasons to believe something.
    """
    by_check: Dict[str, List[Flag]] = defaultdict(list)
    for f in group:
        by_check[f.check].append(f)
    out = []
    for check, same in by_check.items():
        if len(same) == 1:
            out.append(same[0])
            continue
        same.sort(key=lambda f: f.start or f.end)
        head = same[0]
        starts = [f.start for f in same if f.start]
        ends = [f.end for f in same if f.end]
        head.start, head.end = (min(starts) if starts else None,
                                max(ends) if ends else None)
        if "n" in head.evidence:
            head.evidence["n"] = sum(f.evidence.get("n", 0) for f in same)
        for key, pick in (("min", min), ("max", max)):
            if key in head.evidence:
                head.evidence[key] = pick(f.evidence[key] for f in same
                                          if key in f.evidence)
        out.append(head)
    return out


def _merge(group: List[Flag]) -> Flag:
    group = _coalesce(group)
    if len(group) == 1:
        return group[0]
    group = sorted(group, key=lambda f: (AUTHORITY.get(f.check, 99), f.start or f.end))
    primary, rest = group[0], group[1:]
    starts = [f.start for f in group if f.start]
    ends = [f.end for f in group if f.end]
    primary.start = min(starts) if starts else None
    primary.end = max(ends) if ends else None
    primary.severity = max(f.severity for f in group)
    if rest:
        clauses = [_brief(f) for f in rest]
        joined = clauses[0] if len(clauses) == 1 else (
            ", ".join(clauses[:-1]) + " and " + clauses[-1])
        primary.note = (f"{primary.note} {len(group)} independent checks agree: "
                        f"{joined}.") if len(group) > 1 else primary.note
        primary.evidence["corroborated_by"] = [f.check for f in rest]
    return primary


# Findings that are scattered through the record rather than starting on a
# particular day. Matching a maintenance note to the first of several isolated
# spikes a month apart produces a coincidence that reads like a cause, so these
# are left uncorroborated.
SCATTERED = {"bounds.spike", "bounds.quantisation", "gps.checksum_rate",
             "structure.small_gaps", "gps.position_mismatch",
             "gps.elevation_mismatch", "bounds.pressure_vs_elevation"}


def _corroborate(pack: Pack, f: Flag) -> None:
    """Attach a maintenance note that matches, if one does.

    Matching is by station and date only. No attempt is made to read what the
    volunteer wrote: the note is quoted so the coordinator can judge it, and
    the flag stands on the data whether or not anybody wrote anything down.
    """
    if f.check in SCATTERED:
        return
    start = f.start or f.end
    if start is None:
        return
    entries = pack.log_for(f.station_id, start, start, slack_days=2)
    if not entries:
        return
    quoted = "; ".join(f'"{e.text}" ({e.date:%Y-%m-%d})' for e in entries[:2])
    f.note = f"{f.note} The volunteers' log for those days reads: {quoted}"
    f.evidence["log"] = [e.text for e in entries]


def _decide(f: Flag) -> None:
    """Last word on the action, where the evidence will not carry the claim."""
    if f.check == "network.step" and f.evidence.get("multiplicative"):
        lo, hi = TRUSTWORTHY_FACTOR
        factor = f.evidence.get("factor") or 1.0
        if not (lo <= factor <= hi):
            f.action = "exclude"
            f.note = (f"{f.note} Marked for exclusion rather than correction: a "
                      f"factor of {factor:.2f} is not a calibration drift that can "
                      f"be argued away with a multiplier taken from five other "
                      f"stations, it is the wrong constant somewhere in the "
                      f"instrument, and the number that fixes it should come off "
                      f"the instrument itself.")


def run(pack: Pack, flags: List[Flag]) -> List[Flag]:
    groups: Dict[Tuple, List[Flag]] = defaultdict(list)
    singles: List[Flag] = []
    for f in flags:
        topic = _TOPIC_OF.get(f.check)
        if topic is None:
            singles.append(f)
            continue
        # A wrong clock is wrong for every column, so clock findings group
        # across channels; everything else groups within its own channel.
        channel = "all" if topic == "clock" else f.channel
        groups[(f.station_id, topic, channel)].append(f)

    out: List[Flag] = list(singles)
    for (sid, topic, channel), group in groups.items():
        merged = _merge(group) if len(group) > 1 else group[0]
        if topic == "clock":
            merged.channel = "all"
        out.append(merged)

    for f in out:
        _decide(f)
        _corroborate(pack, f)
    return out
