"""The requirement the brief states outright: a pack this program has not seen.

Nothing here resembles the pack I was given. The stations have different
names, sit in the southern hemisphere at an eastern longitude, log every five
minutes instead of ten, run in a different year, and carry a different set of
faults. Two of those choices are deliberate traps for my own code: south of
the equator the sun is in the northern sky and the seasonal terms reverse, and
east of Greenwich every longitude sign flips, including inside the NMEA
parser. A checker that had quietly learned this pack would fail here.

The assertions are two-sided. Every injected fault must be found, at the right
station and the right channel - and no station given no fault may be flagged
at all, which is the half that catches a checker guessing.
"""

import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta

import _ctx  # noqa: F401
import synth
from qc.loader import load_pack
from qc.pipeline import run as run_checks

START = datetime(2027, 9, 3)
DAYS = 40


def otago_stations():
    """Five minute logging, southern hemisphere, east of Greenwich."""
    return [
        synth.SynthStation("BV01", "Tussock Flat", -45.0312, 169.1874, 340, 5),
        synth.SynthStation("BV02", "Kowhai School", -45.2201, 169.4410, 180, 5),
        synth.SynthStation("BV03", "Saddle Crossing", -44.8795, 169.0102, 1120, 5),
        synth.SynthStation("BV04", "Riverside Depot", -45.4017, 169.6688, 95, 5),
        synth.SynthStation("BV05", "Pump Station", -45.1120, 169.8033, 260, 5),
        synth.SynthStation("BV06", "Orchard Gate", -44.9640, 169.3215, 410, 5),
    ]


class TestUnseenPack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="unseen-")
        stations = otago_stations()
        # BV06 is given nothing wrong and must stay silent.
        cls.faults = [
            # A logger left on New Zealand standard time, twelve hours out.
            dict(station="BV01", kind="clock_shift",
                 at=START + timedelta(days=18), hours=12),
            # A thermometer that stops responding for two days.
            dict(station="BV02", kind="stuck", channel="temp_c",
                 start=START + timedelta(days=9),
                 end=START + timedelta(days=11), value=7.8),
            # A barometer replaced and never calibrated, reading low.
            dict(station="BV03", kind="offset", channel="pressure_hpa",
                 start=START + timedelta(days=22), delta=-6.5),
            # An anemometer over-reading by half: enough to matter, close
            # enough to one that a correction is still honest.
            dict(station="BV04", kind="scale", channel="wind_kmh",
                 start=START + timedelta(days=14), factor=1.5),
            # A gauge that blocks and is later cleared.
            dict(station="BV05", kind="blocked_gauge",
                 start=START + timedelta(days=12),
                 end=START + timedelta(days=28),
                 dump_at=START + timedelta(days=28, hours=9)),
            # And a coordinate written down wrong.
            dict(station="BV05", kind="sheet_typo", field="lon", value=169.0833),
        ]
        root = synth.build_pack(os.path.join(cls.tmp, "otago_pack"), stations,
                                START, DAYS, faults=cls.faults, seed=23,
                                log_lines=[
                                    "2027-09-25  BV03  Swapped the barometer board.",
                                    "2027-10-01  BV06  Routine check. All good.",
                                ])
        cls.flags = run_checks(load_pack(root))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def found(self, station, channel=None, check=None):
        return [f for f in self.flags
                if f.station_id == station
                and (channel is None or f.channel == channel)
                and (check is None or f.check == check)]

    # -- every injected fault is found -------------------------------------

    def test_the_twelve_hour_clock(self):
        fs = self.found("BV01", "all")
        clock = [f for f in fs if "clock" in f.issue]
        self.assertEqual(len(clock), 1, [f.issue for f in fs])
        self.assertEqual(clock[0].action, "correct")
        self.assertAlmostEqual(clock[0].evidence["correction_hours"], 12, delta=0.1)
        self.assertIn("independent checks agree", clock[0].note)

    def test_the_stuck_thermometer(self):
        fs = self.found("BV02", "temp_c", "persistence.stuck")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].action, "exclude")
        self.assertAlmostEqual(fs[0].evidence["hours"], 48, delta=1)
        self.assertEqual(fs[0].evidence["value"], 7.8)

    def test_the_uncalibrated_barometer(self):
        fs = self.found("BV03", "pressure_hpa", "network.step")
        self.assertEqual(len(fs), 1)
        self.assertAlmostEqual(fs[0].evidence["delta"], -6.5, delta=1.0)
        self.assertIn("Swapped the barometer board", fs[0].note,
                      "the log entry for that day should be quoted")

    def test_the_over_reading_anemometer(self):
        fs = self.found("BV04", "wind_kmh", "network.step")
        self.assertEqual(len(fs), 1)
        self.assertAlmostEqual(fs[0].evidence["factor"], 1.5, delta=0.15)
        self.assertEqual(fs[0].action, "correct",
                         "1.5 is close enough to one to be worth correcting")

    def test_the_blocked_gauge_and_its_dump(self):
        self.assertTrue(self.found("BV05", "rain_mm", "network.rain_blocked"))
        burst = self.found("BV05", "rain_mm", "network.rain_burst")
        self.assertEqual(len(burst), 1)

    def test_the_mistyped_longitude(self):
        fs = self.found("BV05", "metadata", "gps.position_mismatch")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].action, "correct")
        self.assertAlmostEqual(fs[0].evidence["gps_lon"], 169.8033, places=3)
        self.assertGreater(fs[0].evidence["distance_m"], 50_000)

    # -- and nothing else is ------------------------------------------------

    def test_the_healthy_station_is_silent(self):
        self.assertEqual([(f.channel, f.issue) for f in self.found("BV06")], [],
                         "a station given no fault must raise none, including "
                         "the one whose log says 'All good'")

    def test_no_station_is_flagged_on_a_channel_that_was_not_touched(self):
        injected = {
            "BV01": {"all"},
            "BV02": {"temp_c"},
            "BV03": {"pressure_hpa"},
            "BV04": {"wind_kmh"},
            "BV05": {"rain_mm", "metadata"},
        }
        for f in self.flags:
            self.assertIn(f.channel, injected.get(f.station_id, set()),
                          f"unexpected flag {f.station_id}/{f.channel}: {f.issue}")

    def test_the_southern_hemisphere_does_not_confuse_the_sun(self):
        """Sunlight checks must fire for BV01 only, not for everyone at -45."""
        lit = [f for f in self.flags if f.check == "solar.light_at_night"
               or f.check == "solar.noon_offset"]
        self.assertEqual({f.station_id for f in lit} - {"BV01"}, set())

    def test_five_minute_logging_is_not_read_as_constant_gaps(self):
        self.assertEqual([f for f in self.flags if f.check == "structure.gap"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
