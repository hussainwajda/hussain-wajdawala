"""What this program should find in the pack I was given.

The pack may not be committed, so this runs only when pointed at a copy:

    RIDGELINE_PACK=/path/to/ridgeline_data_pack python3 -m unittest discover -s tests

The expectations below are the twelve problems I satisfied myself are real,
each one worked out by hand from the data before any of it was automated, and
each one checked against the volunteers' maintenance log afterwards rather
than taken from it. Four of the log's twelve entries describe no fault at all;
two faults here have no log entry. This file is the record of that judgement,
so that a change to a threshold which quietly loses a finding fails loudly
instead.
"""

import os
import unittest
from datetime import datetime

import _ctx  # noqa: F401
from qc.loader import load_pack
from qc.pipeline import run as run_checks

PACK = os.environ.get("RIDGELINE_PACK")

# station, channel, check, action, the day it starts (None = no onset)
EXPECTED = [
    ("S06", "all", "gps.clock_offset", "correct", "2025-03-24",
     "logger reset to local time after a battery swap; six hours out, every "
     "channel mislabelled, and still wrong at the end of the record"),
    ("S02", "pressure_hpa", "network.step", "correct", "2025-03-22",
     "replacement pressure board, never calibrated, reads about 8 hPa high"),
    ("S07", "wind_kmh", "network.step", "exclude", "2025-03-27",
     "replacement anemometer of a different make reads about a quarter of true"),
    ("S04", "rain_mm", "network.rain_blocked", "exclude", "2025-03-23",
     "gauge blocked by leaves and a nest; collects nothing through 30 mm of rain"),
    ("S04", "rain_mm", "network.rain_burst", "exclude", "2025-04-02",
     "33 mm in half an hour as the funnel is cleared"),
    ("S05", "rh_pct", "bounds.out_of_range", "exclude", "2025-03-07",
     "humidity sensor saturated for three days, reading up to 105 %"),
    ("S03", "temp_c", "persistence.stuck", "exclude", "2025-03-18",
     "temperature held at exactly 6.5 C for 80 hours; nobody noticed, and the "
     "volunteer's next visit recorded 'All good'"),
    ("S03", "temp_c", "bounds.spike", "exclude", "2025-03-05",
     "four isolated readings of -40 and 85, the sensor's own error values"),
    ("S08", "all", "structure.gap", "keep", "2025-03-16",
     "36 hours missing while the mobile data plan was empty; the GPS file is "
     "missing the same hours, so the logger was down, not the data corrupt"),
    ("S08", "all", "structure.repeated_block", "correct", "2025-04-05",
     "a whole day repeated at the end of the file, identical in every column"),
    ("S05", "metadata", "gps.position_mismatch", "correct", None,
     "install sheet latitude 20.5 km out: 39.57 for 39.754, two digits swapped"),
    ("S02", "metadata", "gps.checksum_rate", "keep", None,
     "aerial corrupts 2.6% of GPS sentences against 0.3% network-wide; costs "
     "no reading, but the time reference depends on it"),
]

# Maintenance notes that describe work rather than a fault, and where the data
# shows nothing. No flag may exist for these at all.
SILENT = [
    ("S04", "temp_c", "the shield post was repainted on 2025-03-15 - much the "
                      "most inviting entry in the log - and the temperature "
                      "moved by 0.03 C"),
    ("S01", "all", "snow cleared on 03-02, snowed in on 03-31; the record "
                   "never breaks and nothing in it is wrong"),
]

# Notes that must never be quoted as evidence, because the faults near them in
# time have nothing to do with them. S03's temperature really is broken; what
# would be wrong is blaming it on a spider web.
NOT_EVIDENCE = [
    "Spider webs",
    "All good",
    "Nothing to report",
]


@unittest.skipUnless(PACK, "set RIDGELINE_PACK to the data pack to run these")
class TestTheSuppliedPack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.flags = run_checks(load_pack(PACK))

    def test_every_expected_problem_is_found(self):
        missing = []
        for station, channel, check, action, start, why in EXPECTED:
            hits = [f for f in self.flags
                    if f.station_id == station and f.channel == channel
                    and (f.check == check
                         or check in f.evidence.get("corroborated_by", []))]
            if not hits:
                missing.append(f"{station}/{channel} {check}: {why}")
                continue
            f = hits[0]
            if f.check == check:
                self.assertEqual(f.action, action,
                                 f"{station}/{channel} {check}: {why}")
                if start:
                    self.assertEqual(f.start.strftime("%Y-%m-%d"), start,
                                     f"{station}/{channel} starts on the wrong day")
        self.assertEqual(missing, [])

    def test_nothing_is_found_that_is_not_expected(self):
        allowed = {(s, c) for s, c, *_ in EXPECTED}
        extra = [(f.station_id, f.channel, f.issue) for f in self.flags
                 if (f.station_id, f.channel) not in allowed]
        self.assertEqual(extra, [])

    def test_maintenance_notes_describing_no_fault_produce_no_flag(self):
        for station, channel, why in SILENT:
            hit = [f.issue for f in self.flags
                   if f.station_id == station
                   and (channel == "all" or f.channel == channel)]
            self.assertEqual(hit, [], f"{station}/{channel}: {why}")

    def test_no_finding_is_blamed_on_a_note_that_explains_nothing(self):
        for phrase in NOT_EVIDENCE:
            guilty = [(f.station_id, f.issue) for f in self.flags
                      if phrase in f.note]
            self.assertEqual(guilty, [],
                             f"{phrase!r} quoted as evidence for a fault")

    def test_one_row_per_problem(self):
        self.assertEqual(len(self.flags), len(EXPECTED))

    def test_s01_is_clean_despite_looking_nothing_like_the_others(self):
        """2913 m up: 10 C colder, 120 hPa lower, markedly windier. All real."""
        self.assertEqual([f.issue for f in self.flags if f.station_id == "S01"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
