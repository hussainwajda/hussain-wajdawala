"""Layer 3a: the receiver as an outside witness."""

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta

import _ctx  # noqa: F401
import synth
from qc import gps
from qc.loader import load_pack

START = datetime(2024, 6, 1)


class TestNmeaPrimitives(unittest.TestCase):
    def test_checksum(self):
        good = ("$GPRMC,000000.00,A,3953.6752,N,10533.8904,W,0.0,0.0,"
                "010325,,,A*42")
        self.assertTrue(gps.checksum_ok(good))
        self.assertFalse(gps.checksum_ok(good[:-2] + "00"))
        self.assertIsNone(gps.checksum_ok("$GPRMC,no,checksum"))

    def test_degrees_minutes_conversion(self):
        self.assertAlmostEqual(gps.dm_to_degrees("3953.6752", "N"), 39.894587, 5)
        self.assertAlmostEqual(gps.dm_to_degrees("10533.8904", "W"), -105.564840, 5)
        self.assertIsNone(gps.dm_to_degrees("", "N"))

    def test_distance(self):
        self.assertAlmostEqual(gps.haversine_m(39.57, -104.8957,
                                               39.754, -104.8957) / 1000, 20.5, 1)


class TestTransposition(unittest.TestCase):
    def test_adjacent_digit_swap_is_recognised(self):
        self.assertEqual(gps.transposition_explains(39.57, 39.754, 0.01),
                         "5 and 7 swapped")

    def test_unrelated_values_are_not_explained_away(self):
        self.assertIsNone(gps.transposition_explains(39.57, 41.233, 0.01))

    def test_a_correct_sheet_is_not_explained(self):
        """Swapping the last two decimals barely moves a coordinate."""
        self.assertIsNone(gps.transposition_explains(39.754, 39.754, 0.01))

    def test_a_small_error_is_not_blamed_on_a_transposition(self):
        """A 300 m discrepancy is a worse fix, not a copying slip."""
        self.assertIsNone(gps.transposition_explains(39.7510, 39.754, 0.01))


class TempPack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="synthpack-")
        self.stations = synth.default_stations()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, faults=None, days=10):
        return synth.build_pack(self.tmp, self.stations, START, days,
                                faults=faults or [], log_lines=[])

    def flags(self, pack, station=None, check=None):
        fs = gps.run(load_pack(pack))
        if station:
            fs = [f for f in fs if f.station_id == station]
        if check:
            fs = [f for f in fs if f.check == check]
        return fs


class TestClock(TempPack):
    def test_a_synchronised_network_raises_nothing(self):
        self.assertEqual(self.flags(self.build()), [])

    def test_a_logger_left_on_local_time(self):
        at = START + timedelta(days=5, hours=14)
        pack = self.build([dict(station="N13", kind="clock_shift",
                                at=at, hours=6)])
        fs = self.flags(pack, "N13", "gps.clock_offset")
        self.assertEqual(len(fs), 1)
        f = fs[0]
        self.assertEqual(f.channel, "all", "a wrong clock is wrong for every column")
        self.assertEqual(f.action, "correct")
        self.assertAlmostEqual(f.evidence["offset_s"], -6 * 3600, delta=2)
        self.assertEqual(f.evidence["correction_hours"], 6)
        self.assertTrue(f.evidence["whole_hour"])
        self.assertFalse(f.evidence["drifting"])
        self.assertIn("local time", f.note)

    def test_a_clock_running_free_is_described_as_drift_not_a_timezone(self):
        pack = self.build([dict(station="N14", kind="clock_drift",
                                at=START, seconds_per_day=400.0)], days=12)
        fs = self.flags(pack, "N14", "gps.clock_offset")
        self.assertTrue(fs, "a clock 80 minutes out by the end must be reported")
        self.assertTrue(any(f.evidence["drifting"] for f in fs))
        self.assertIn("running free", " ".join(f.note for f in fs))

    def test_a_few_seconds_of_jitter_is_not_a_fault(self):
        pack = self.build([dict(station="N15", kind="clock_drift",
                                at=START, seconds_per_day=2.0)], days=10)
        self.assertEqual(self.flags(pack, "N15", "gps.clock_offset"), [])


class TestPositionAndElevation(TempPack):
    def test_position_typo_on_the_install_sheet(self):
        self.stations[0].sheet_lat = 44.210          # truth is 44.12
        pack = self.build()
        fs = self.flags(pack, "N11", "gps.position_mismatch")
        self.assertEqual(len(fs), 1)
        f = fs[0]
        self.assertEqual(f.channel, "metadata")
        self.assertEqual(f.action, "correct")
        self.assertAlmostEqual(f.evidence["gps_lat"], 44.12, places=3)
        self.assertGreater(f.evidence["distance_m"], 9000)

    def test_a_transposed_coordinate_says_so(self):
        self.stations[1].sheet_lat = 44.43           # truth is 44.34
        fs = self.flags(self.build(), "N12", "gps.position_mismatch")
        self.assertEqual(len(fs), 1)
        # Named in the order they appear on the sheet: 44.43 -> 44.34.
        self.assertEqual(fs[0].evidence["transposition"], "4 and 3 swapped")
        self.assertIn("copying slip", fs[0].note)

    def test_elevation_typo(self):
        self.stations[2].sheet_elev = 1640           # truth is 1240
        fs = self.flags(self.build(), "N13", "gps.elevation_mismatch")
        self.assertEqual(len(fs), 1)
        self.assertAlmostEqual(fs[0].evidence["gps_alt"], 1240, delta=5)

    def test_a_correct_sheet_raises_nothing(self):
        self.assertEqual(self.flags(self.build(), check="gps.position_mismatch"), [])
        self.assertEqual(self.flags(self.build(), check="gps.elevation_mismatch"), [])


class TestReceiverHealth(TempPack):
    def test_one_receiver_corrupting_far_more_than_its_neighbours(self):
        import os
        import random
        pack = self.build()
        path = os.path.join(pack, "gps", "N12.nmea")
        with open(path) as fh:
            lines = fh.read().splitlines()
        rng = random.Random(1)
        out = []
        for ln in lines:
            if rng.random() < 0.06:
                ln = ln[:-2] + "00"          # break the checksum
            out.append(ln)
        with open(path, "w") as fh:
            fh.write("\n".join(out) + "\n")
        fs = self.flags(pack, "N12", "gps.checksum_rate")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].action, "keep",
                         "a noisy aerial corrupts no weather reading")
        self.assertGreater(fs[0].evidence["rate"], 0.015)

    def test_the_ordinary_stray_sentence_is_not_reported(self):
        self.assertEqual(self.flags(self.build(), check="gps.checksum_rate"), [])

    def test_a_pack_with_no_gps_at_all(self):
        pack = synth.build_pack(self.tmp, self.stations, START, 4,
                                log_lines=[], write_gps=False)
        self.assertEqual(gps.run(load_pack(pack)), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
