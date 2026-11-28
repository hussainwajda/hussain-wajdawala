"""Layer 2: stillness that an instrument cannot honestly produce.

The interesting tests here are the negatives. A rain gauge reading zero for a
month and a pyranometer reading zero every night are the two longest runs of
identical readings in any weather record, and both are correct.
"""

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta

import _ctx  # noqa: F401
import synth
from qc import persistence
from qc.loader import load_pack

START = datetime(2024, 6, 1)


class TempPack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="synthpack-")
        self.stations = synth.default_stations()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, faults=None, days=10, stations=None):
        return synth.build_pack(self.tmp, stations or self.stations, START, days,
                                faults=faults or [], log_lines=[])

    def flags(self, pack, station=None, check=None):
        fs = persistence.run(load_pack(pack))
        if station:
            fs = [f for f in fs if f.station_id == station]
        if check:
            fs = [f for f in fs if f.check == check]
        return fs


class TestNormalStillness(TempPack):
    def test_a_clean_pack_is_silent(self):
        self.assertEqual([(f.station_id, f.channel, f.issue)
                          for f in self.flags(self.build())], [])

    def test_a_dry_month_is_not_a_broken_rain_gauge(self):
        """The longest run of identical readings in any record, and it is fine."""
        pack = self.build([dict(station="N11", kind="peg", channel="rain_mm",
                                start=START, end=START + timedelta(days=10),
                                value=0.0)])
        self.assertEqual(self.flags(pack, "N11", "persistence.stuck"), [])
        self.assertEqual(self.flags(pack, "N11", "persistence.floor_held"), [])

    def test_night_after_night_of_zero_sunlight_is_not_a_fault(self):
        self.assertEqual(self.flags(self.build(days=14), check="persistence.floor_held"),
                         [])


class TestStuckSensor(TempPack):
    def test_a_held_value_is_caught_with_its_window(self):
        a = START + timedelta(days=3, hours=2)
        b = a + timedelta(hours=30)
        pack = self.build([dict(station="N12", kind="stuck", channel="temp_c",
                                start=a, end=b, value=6.5)])
        fs = self.flags(pack, "N12", "persistence.stuck")
        self.assertEqual(len(fs), 1)
        f = fs[0]
        self.assertEqual(f.action, "exclude")
        self.assertEqual(f.evidence["value"], 6.5)
        self.assertAlmostEqual(f.evidence["hours"], 30, delta=0.2)
        self.assertEqual((f.start, f.end), (a, b))

    def test_a_short_hold_is_left_alone(self):
        a = START + timedelta(days=3)
        pack = self.build([dict(station="N12", kind="stuck", channel="temp_c",
                                start=a, end=a + timedelta(hours=3), value=6.5)])
        self.assertEqual(self.flags(pack, "N12", "persistence.stuck"), [],
                         "three hours is within what steady conditions can do")


class TestFloorHeldTooLong(TempPack):
    def test_a_pyranometer_that_never_sees_the_sun(self):
        a = START + timedelta(days=4)
        pack = self.build([dict(station="N13", kind="peg", channel="ghi_wm2",
                                start=a, end=a + timedelta(days=2), value=0.0)])
        fs = self.flags(pack, "N13", "persistence.floor_held")
        self.assertEqual(len(fs), 1)
        self.assertGreater(fs[0].evidence["hours"], 24)

    def test_an_anemometer_that_never_turns(self):
        a = START + timedelta(days=2)
        pack = self.build([dict(station="N14", kind="peg", channel="wind_kmh",
                                start=a, end=a + timedelta(days=3), value=0.0)])
        self.assertEqual(len(self.flags(pack, "N14", "persistence.floor_held")), 1)


class TestIntervalIndependence(TempPack):
    """The threshold is a duration, so a faster logger is not more suspicious."""

    def _five_minute(self, hold_hours):
        stations = synth.default_stations()
        for s in stations:
            s.interval_min = 5
        a = START + timedelta(days=2)
        return self.build(
            [dict(station="N11", kind="stuck", channel="temp_c",
                  start=a, end=a + timedelta(hours=hold_hours), value=4.0)],
            days=6, stations=stations)

    def test_four_hours_at_five_minutes_is_not_flagged(self):
        self.assertEqual(self.flags(self._five_minute(4), "N11",
                                    "persistence.stuck"), [],
                         "48 identical rows is still only four hours")

    def test_eight_hours_at_five_minutes_is_flagged(self):
        fs = self.flags(self._five_minute(8), "N11", "persistence.stuck")
        self.assertEqual(len(fs), 1)
        self.assertAlmostEqual(fs[0].evidence["hours"], 8, delta=0.2)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestSaturationIsARealState(TempPack):
    """Air really does saturate; a foggy coast must not be flagged every week."""

    def test_half_a_day_at_saturation_is_allowed(self):
        a = START + timedelta(days=3)
        pack = self.build([dict(station="N11", kind="peg", channel="rh_pct",
                                start=a, end=a + timedelta(hours=10),
                                value=100.0)])
        self.assertEqual(self.flags(pack, "N11", "persistence.stuck"), [])

    def test_three_days_at_saturation_is_not(self):
        a = START + timedelta(days=3)
        pack = self.build([dict(station="N11", kind="peg", channel="rh_pct",
                                start=a, end=a + timedelta(days=3),
                                value=100.0)])
        fs = self.flags(pack, "N11", "persistence.stuck")
        self.assertEqual(len(fs), 1)
        self.assertIn("can genuinely sit at", fs[0].note)

    def test_a_mid_range_value_still_gets_the_ordinary_threshold(self):
        a = START + timedelta(days=3)
        pack = self.build([dict(station="N11", kind="peg", channel="rh_pct",
                                start=a, end=a + timedelta(hours=10),
                                value=62.0)])
        self.assertEqual(len(self.flags(pack, "N11", "persistence.stuck")), 1)
