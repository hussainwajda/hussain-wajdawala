"""Layer 4: faults that are only visible against the neighbours."""

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta

import _ctx  # noqa: F401
import synth
from qc import network
from qc.loader import load_pack

START = datetime(2024, 6, 1)
DAYS = 30


class TempPack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="synthpack-")
        self.stations = synth.default_stations()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, faults=None, days=DAYS, stations=None):
        return synth.build_pack(self.tmp, stations or self.stations, START, days,
                                faults=faults or [], log_lines=[])

    def flags(self, pack, station=None, check=None):
        fs = network.run(load_pack(pack))
        if station:
            fs = [f for f in fs if f.station_id == station]
        if check:
            fs = [f for f in fs if f.check == check]
        return fs


class TestCleanNetwork(TempPack):
    def test_stations_at_different_heights_do_not_flag_each_other(self):
        """300 m to 1240 m: a 6 degC and 110 hPa spread, all of it correct."""
        self.assertEqual([(f.station_id, f.channel, f.issue)
                          for f in self.flags(self.build())], [])


class TestStepChanges(TempPack):
    def test_an_uncalibrated_replacement_barometer(self):
        at = START + timedelta(days=15, hours=11)
        pack = self.build([dict(station="N12", kind="offset",
                                channel="pressure_hpa", start=at, delta=8.0)])
        fs = self.flags(pack, "N12", "network.step")
        self.assertEqual(len(fs), 1, [f.issue for f in self.flags(pack)])
        f = fs[0]
        self.assertEqual(f.channel, "pressure_hpa")
        self.assertAlmostEqual(f.evidence["delta"], 8.0, delta=0.8)
        self.assertLessEqual(abs((f.start - at).days), 1,
                             "the step should be dated to the day it happened")

    def test_an_anemometer_with_the_wrong_calibration_constant(self):
        at = START + timedelta(days=16)
        pack = self.build([dict(station="N13", kind="scale",
                                channel="wind_kmh", start=at, factor=0.25)])
        fs = self.flags(pack, "N13", "network.step")
        self.assertEqual(len(fs), 1)
        f = fs[0]
        self.assertTrue(f.evidence["multiplicative"])
        self.assertAlmostEqual(f.evidence["factor"], 0.25, delta=0.04)
        self.assertIn("only as good as the neighbours", f.note)

    def test_a_step_too_small_to_matter_is_left_alone(self):
        at = START + timedelta(days=15)
        pack = self.build([dict(station="N14", kind="offset",
                                channel="pressure_hpa", start=at, delta=0.8)])
        self.assertEqual(self.flags(pack, "N14", "network.step"), [])

    def test_only_the_faulty_station_moves(self):
        at = START + timedelta(days=15)
        pack = self.build([dict(station="N12", kind="offset",
                                channel="temp_c", start=at, delta=3.0)])
        self.assertEqual({f.station_id for f in
                          self.flags(pack, check="network.step")}, {"N12"})


class TestKnownLimit(TempPack):
    """A fault present from the first reading cannot be seen this way.

    Written as a test rather than a comment because it is a real hole and the
    coordinator is entitled to know about it. With no good stretch to compare
    against, a barometer 8 hPa out for the whole record is indistinguishable
    from a station that simply reads 8 hPa differently, and nothing in the
    data settles it - only a reference instrument can.
    """

    def test_a_bias_present_throughout_is_not_detected(self):
        pack = self.build([dict(station="N12", kind="offset",
                                channel="pressure_hpa", start=START, delta=8.0)])
        self.assertEqual(self.flags(pack, "N12", "network.step"), [])


class TestRain(TempPack):
    def test_a_blocked_gauge_and_the_dump_when_it_is_cleared(self):
        a = START + timedelta(days=12)
        b = START + timedelta(days=24)
        dump = b + timedelta(hours=10)
        pack = self.build([dict(station="N14", kind="blocked_gauge",
                                start=a, end=b, dump_at=dump)])
        blocked = self.flags(pack, "N14", "network.rain_blocked")
        self.assertTrue(blocked, "a gauge collecting nothing through rain")
        self.assertLess(blocked[0].evidence["station_mm"],
                        0.2 * blocked[0].evidence["network_mm"])
        burst = self.flags(pack, "N14", "network.rain_burst")
        self.assertEqual(len(burst), 1, "the dump is one event, not many rows")
        self.assertGreater(burst[0].evidence["mm"], 3.0)

    def test_a_dry_spell_everyone_shares_is_not_a_blocked_gauge(self):
        self.assertEqual(self.flags(self.build(), check="network.rain_blocked"), [])

    def test_ordinary_rain_is_not_a_burst(self):
        self.assertEqual(self.flags(self.build(), check="network.rain_burst"), [])


class TestTooFewStations(TempPack):
    def test_a_three_station_pack_makes_no_comparisons(self):
        pack = self.build(stations=synth.default_stations()[:3],
                          faults=[dict(station="N12", kind="offset",
                                       channel="pressure_hpa",
                                       start=START + timedelta(days=15),
                                       delta=8.0)])
        self.assertEqual(self.flags(pack), [],
                         "with no majority there is no reference to compare to")


if __name__ == "__main__":
    unittest.main(verbosity=2)
