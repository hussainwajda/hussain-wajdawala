"""Small shared helpers. Standard library only."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable, List, Optional, Sequence

TS_FMT = "%Y-%m-%d %H:%M"
# Formats seen in the wild for the logger timestamp column, most likely first.
TS_FORMATS = (
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%d/%m/%Y %H:%M",
)


def parse_timestamp(s: str) -> Optional[datetime]:
    s = (s or "").strip().rstrip("Z")
    if not s:
        return None
    for fmt in TS_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def parse_float(s) -> Optional[float]:
    """Return a float, or None for blanks and the usual 'no data' spellings.

    Note: numeric sentinels such as -999 are *not* treated as missing here.
    They are real numbers the logger wrote, and silently dropping them would
    hide a fault instead of reporting it. The bounds check deals with them.
    """
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = s.strip()
    if t == "" or t.lower() in {"nan", "na", "n/a", "null", "none", "-"}:
        return None
    try:
        return float(t)
    except ValueError:
        return None


def median(xs: Sequence[float]) -> Optional[float]:
    v = sorted(x for x in xs if x is not None)
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2.0


def mad(xs: Sequence[float]) -> Optional[float]:
    """Median absolute deviation: a spread estimate that outliers cannot drag."""
    m = median(xs)
    if m is None:
        return None
    return median([abs(x - m) for x in xs if x is not None])


def fmt(t: Optional[datetime]) -> str:
    return t.strftime(TS_FMT) if t else ""


def contiguous_runs(flags: Sequence[bool], times: Sequence[datetime],
                    min_len: int = 1):
    """Yield (start_time, end_time, length) for each run of True."""
    out = []
    start = None
    for i, f in enumerate(flags):
        if f and start is None:
            start = i
        elif not f and start is not None:
            if i - start >= min_len:
                out.append((times[start], times[i - 1], i - start))
            start = None
    if start is not None and len(flags) - start >= min_len:
        out.append((times[start], times[-1], len(flags) - start))
    return out


def plural(n: int, singular: str, plural_form: Optional[str] = None) -> str:
    """"1 reading" / "451 readings" - notes are read by people, not parsers."""
    word = singular if n == 1 else (plural_form or singular + "s")
    return f"{n} {word}"


def duration_words(td) -> str:
    """A length of time as somebody would say it, not as a timedelta prints."""
    minutes = int(round(td.total_seconds() / 60))
    if minutes < 60:
        return plural(minutes, "minute")
    hours = minutes / 60.0
    if hours < 48:
        return (f"{hours:.0f} hours" if abs(hours - round(hours)) < 0.05
                else f"{hours:.1f} hours")
    return f"{hours / 24:.1f} days"
