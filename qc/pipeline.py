"""The order the checks run in, defined once.

Cheapest and most certain first, so a pack that barely parses still produces
something useful, and so that by the time the network layer runs the obvious
faults have already been named.
"""

from __future__ import annotations

from typing import Callable, List, Tuple

from . import adjudicate, bounds, gps, network, persistence, solar, structure
from .flags import Flag
from .loader import Pack

LAYERS: List[Tuple[str, Callable[[Pack], List[Flag]]]] = [
    ("structure", structure.run),     # is it a record at all?
    ("bounds", bounds.run),           # is the reading possible?
    ("persistence", persistence.run),  # is the sensor still responding?
    ("gps", gps.run),                 # what does the outside witness say?
    ("solar", solar.run),             # what does the sun say?
    ("network", network.run),         # what were the neighbours doing?
]


def run(pack: Pack, on_layer=None) -> List[Flag]:
    findings: List[Flag] = []
    for name, layer in LAYERS:
        found = layer(pack)
        if on_layer:
            on_layer(name, len(found))
        findings.extend(found)
    problems = adjudicate.run(pack, findings)
    if on_layer:
        on_layer("adjudicate", len(problems), len(findings))
    return problems
