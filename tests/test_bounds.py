"""Layer 1: readings that cannot be measurements, and readings that can."""

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta

import _ctx  # noqa: F401
import synth
from qc import bounds
from qc.loader import load_pack

START = datetime(2024, 6, 1)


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
        fs = bounds.run(load_pack(pack))
        if station:
            fs = [f for f in fs if f.station_id == station]
        if check:
            fs = [f for f in fs if f.check == check]
        return fs


class TestCleanPack(TempPack):
    def test_nothing_fires_on_plausible_weather(self):
        self.assertEqual(
            [(f.station_id, f.check) for f in self.flags(self.build())], [],
            "Layer 1 must stay silent on readings that are merely ordinary")


class TestHardLimits(TempPack):
    def test_humidity_above_saturation(self):
        a = START + timedelta(days=3)
        b = a + timedelta(days=2)
        pack = self.build([dict(station="N11", kind="peg", channel="rh_pct",
                                start=a, end=b, value=104)])
        fs = self.flags(pack, "N11", "bounds.out_of_range")
        self.assertEqual(len(fs), 1)
        f = fs[0]
        self.assertEqual(f.action, "exclude")
        self.assertEqual(f.channel, "rh_pct")
        self.assertEqual((f.start, f.end), (a, b))
        self.assertEqual(f.evidence["max"], 104)

    def test_pressure_window_follows_the_station_elevation(self):
        """A reading normal at sea level is impossible on a mountain."""
        pack = self.build([dict(station="N13", kind="offset",
                                channel="pressure_hpa",
                                start=START, delta=140.0)])
        fs = self.flags(pack, "N13", "bounds.out_of_range")
        self.assertEqual(len(fs), 1, "1240 m station reading ~1010 hPa is impossible")


class TestSpikes(TempPack):
    def test_sentinel_values_are_caught_without_a_sentinel_list(self):
        at = [START + timedelta(days=d, hours=4) for d in (2, 5, 8)]
        pack = self.build([dict(station="N12", kind="sentinel",
                                channel="temp_c", at=at, value=85.0)])
        fs = self.flags(pack, "N12", "bounds.spike")
        self.assertEqual(len(fs), 1, "three spikes are one problem, not three rows")
        f = fs[0]
        self.assertEqual(f.evidence["n"], 3)
        self.assertEqual(set(f.evidence["values"]), {85.0})
        self.assertIn("error code", f.note, "recurrence should be called out")

    def test_a_real_step_change_is_not_a_spike(self):
        pack = self.build([dict(station="N14", kind="offset", channel="temp_c",
                                start=START + timedelta(days=5), delta=9.0)])
        self.assertEqual(self.flags(pack, "N14", "bounds.spike"), [],
                         "a change that goes one way and stays is not a spike")

    def test_no_spike_is_invented_across_a_gap(self):
        a = START + timedelta(days=4)
        pack = self.build([dict(station="N15", kind="gap",
                                start=a, end=a + timedelta(hours=20))])
        self.assertEqual(self.flags(pack, "N15", "bounds.spike"), [],
                         "readings either side of a gap are not adjacent")

    def test_an_in_range_sentinel_is_still_caught(self):
        """-40 is a plausible temperature somewhere, but not between two 12s."""
        at = [START + timedelta(days=d, hours=7) for d in (1, 6)]
        pack = self.build([dict(station="N11", kind="sentinel",
                                channel="temp_c", at=at, value=-40.0)])
        self.assertEqual(self.flags(pack, "N11", "bounds.out_of_range"), [],
                         "-40 C is within the limits of the quantity")
        self.assertEqual(len(self.flags(pack, "N11", "bounds.spike")), 1)


class TestQuantisation(TempPack):
    def test_rain_rescaled_out_of_whole_tips(self):
        """Readings that share only a step far finer than the smallest tip."""
        pack = self.build([dict(station="N12", kind="scale", channel="rain_mm",
                                start=START, factor=1.7)])
        fs = self.flags(pack, "N12", "bounds.quantisation")
        self.assertEqual(len(fs), 1, "0.2 mm tips scaled by 1.7 are not tips")
        self.assertEqual(fs[0].action, "exclude")
        self.assertLess(fs[0].evidence["common_step"] * 2,
                        fs[0].evidence["smallest"])

    def test_interpolated_rain_is_honestly_undetectable(self):
        """Half-tips look exactly like a finer gauge; the check must not guess.

        Writing this down because it is a real limit of the method, not an
        oversight: once gap-filling has put 0.1 mm between 0.2 mm tips, the
        series is indistinguishable from a 0.1 mm bucket and nothing in the
        column can tell you otherwise.
        """
        import os
        pack = self.build()
        path = os.path.join(pack, "data", "N13.csv")
        with open(path) as fh:
            lines = fh.read().splitlines()
        out = [lines[0]]
        for i, ln in enumerate(lines[1:]):
            c = ln.split(",")
            if float(c[6]) > 0 and i % 2:
                c[6] = f"{float(c[6]) / 2:.1f}"
            out.append(",".join(c))
        with open(path, "w") as fh:
            fh.write("\n".join(out) + "\n")
        self.assertEqual(self.flags(pack, "N13", "bounds.quantisation"), [])

    def test_a_correctly_tipping_gauge_is_left_alone(self):
        self.assertEqual(self.flags(self.build(), check="bounds.quantisation"), [])


class TestElevationAgreement(TempPack):
    def test_install_sheet_elevation_contradicted_by_the_barometer(self):
        self.stations[0].sheet_elev = 120      # truth is 820 m
        pack = self.build()
        fs = self.flags(pack, "N11", "bounds.pressure_vs_elevation")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].channel, "metadata")
        self.assertAlmostEqual(fs[0].evidence["implied_elevation_m"], 820, delta=60)

    def test_correct_elevation_raises_nothing(self):
        self.assertEqual(
            self.flags(self.build(), check="bounds.pressure_vs_elevation"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestNoisyButHealthy(unittest.TestCase):
    """A sensor that is noisy is not a sensor that is broken."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="synthpack-noisy-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_jittery_station_is_not_flagged_for_spikes(self):
        import random as _r
        stations = synth.default_stations()
        pack = synth.build_pack(self.tmp, stations, START, 10, log_lines=[])
        # Add white noise to one station's temperature: ugly, but real.
        import os
        path = os.path.join(pack, "data", "N11.csv")
        with open(path) as fh:
            lines = fh.read().splitlines()
        rng = _r.Random(3)
        out = [lines[0]]
        for ln in lines[1:]:
            c = ln.split(",")
            c[1] = f"{float(c[1]) + rng.gauss(0, 1.5):.1f}"
            out.append(",".join(c))
        with open(path, "w") as fh:
            fh.write("\n".join(out) + "\n")
        fs = [f for f in bounds.run(load_pack(pack))
              if f.station_id == "N11" and f.check == "bounds.spike"]
        self.assertEqual(fs, [], "noise is not a fault; the threshold must adapt")
