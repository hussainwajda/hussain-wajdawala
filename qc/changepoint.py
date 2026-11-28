"""Finding the moment a series changed level.

Several faults in a weather network are not wrong readings but a step: a
replaced sensor reading high from the hour it was fitted, a logger whose clock
was reset, a gauge that stopped collecting. What has to be reported is when it
started and by how much, because that is what decides whether the record
before the step can still be used.

The obvious criterion - split where the two halves' medians differ most - is
wrong, and quietly so. A median does not move at all until contamination
passes half the sample and then jumps, so the difference between two medians
is largest at a degenerate split near one end rather than at the real step. On
three equal blocks it picks a boundary one place off and then keeps cutting.
The criterion used here is the one that criterion was standing in for: choose
the split that leaves the series closest to its own level on each side,
measured as total absolute deviation from the median, and accept it only if
that is a real improvement on not splitting at all.
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from .util import mad, median

# A split has to explain this share of the series' total deviation before it
# counts as a change of level rather than a convenient place to cut.
MIN_GAIN_FRACTION = 0.25


def _cost(values: Sequence[float]) -> float:
    """Total absolute deviation from the median: how un-level a run is."""
    if not values:
        return 0.0
    m = median(values)
    return sum(abs(v - m) for v in values)


def _best_split(values: Sequence[float], min_len: int
                ) -> Tuple[Optional[int], float, float]:
    """(index, cost after splitting there, level difference across it)."""
    best = (None, float("inf"), 0.0)
    for i in range(min_len, len(values) - min_len + 1):
        c = _cost(values[:i]) + _cost(values[i:])
        if c < best[1]:          # strict, so the earliest of equal splits wins
            left, right = median(values[:i]), median(values[i:])
            best = (i, c, abs(right - left))
    return best


def segment(values: Sequence[float], tolerance: float, min_len: int,
            max_depth: int = 3) -> List[Tuple[int, int]]:
    """Split ``values`` into runs of roughly constant level.

    ``tolerance`` is the smallest level change worth calling a change.
    Returns [(start, stop)) index pairs covering the whole sequence.
    """
    def go(lo: int, hi: int, depth: int) -> List[Tuple[int, int]]:
        window = values[lo:hi]
        if depth >= max_depth or len(window) < 2 * min_len:
            return [(lo, hi)]
        i, cost, delta = _best_split(window, min_len)
        if i is None or delta < tolerance:
            return [(lo, hi)]
        whole = _cost(window)
        if whole - cost < MIN_GAIN_FRACTION * whole:
            return [(lo, hi)]
        # The step also has to stand out from the scatter it sits in, or a
        # noisy stretch will keep splitting itself in half.
        spread = max(mad(window[:i]) or 0.0, mad(window[i:]) or 0.0)
        if delta < 3.0 * spread:
            return [(lo, hi)]
        return go(lo, lo + i, depth + 1) + go(lo + i, hi, depth + 1)

    return go(0, len(values), 0) if values else []
