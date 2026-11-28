"""Layer 5: one row per problem, and the log confirms rather than accuses."""

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta

import _ctx  # noqa: F401
import synth
from qc.loader import load_pack
from qc.pipeline import run as run_checks

START = datetime(2024, 6, 1)


class TempPack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="synthpack-")
        self.stations = synth.default_stations()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, faults=None, log=None, days=30):
        return load_pack(synth.build_pack(
            self.tmp, self.stations, START, days,
            faults=faults or [], log_lines=log if log is not None else []))

    def run_all(self, pack, station=None, check=None):
        fs = run_checks(pack)
        if station:
            fs = [f for f in fs if f.station_id == station]
        if check:
            fs = [f for f in fs if f.check == check]
        return fs


class TestTheLogNeverAccuses(TempPack):
    """The single rule that keeps the log from becoming the answer key."""

    def test_a_busy_maintenance_log_on_a_healthy_network_flags_nothing(self):
        log = [
            "2024-06-04  N11  Repainted the post the shield is on. Looks great.",
            "2024-06-09  N12  Pressure looked a bit off, swapped the board.",
            "2024-06-14  N13  Fitted the new anemometer from the spares box.",
            "2024-06-19  N14  Rain gauge full of leaves, cleaned it out.",
            "2024-06-24  N15  Routine check. All good.",
        ]
        self.assertEqual([(f.station_id, f.issue) for f in
                          self.run_all(self.build(log=log))], [],
                         "notes describe work, not faults; only data makes a flag")

    def test_a_fault_nobody_wrote_down_is_still_found(self):
        a = START + timedelta(days=10)
        pack = self.build(
            [dict(station="N12", kind="stuck", channel="temp_c",
                  start=a, end=a + timedelta(hours=40), value=11.0)],
            log=["2024-06-24  N12  Routine check. All good."])
        fs = self.run_all(pack, "N12", "persistence.stuck")
        self.assertEqual(len(fs), 1)
        self.assertNotIn("All good", fs[0].note,
                         "a note three weeks later is not evidence about this")


class TestMerging(TempPack):
    def test_a_wrong_clock_is_one_row_with_several_reasons(self):
        at = START + timedelta(days=14)
        pack = self.build([dict(station="N13", kind="clock_shift",
                                at=at, hours=6)])
        clock = [f for f in self.run_all(pack, "N13")
                 if "clock" in f.issue or "sunlight" in f.issue]
        self.assertEqual(len(clock), 1, [f.issue for f in clock])
        f = clock[0]
        self.assertEqual(f.channel, "all")
        self.assertEqual(f.action, "correct")
        self.assertIn("independent checks agree", f.note)
        self.assertGreaterEqual(len(f.evidence["corroborated_by"]), 2)

    def test_repeats_of_one_check_are_not_counted_as_corroboration(self):
        at = [START + timedelta(days=d, hours=5) for d in (3, 9, 17)]
        pack = self.build([dict(station="N11", kind="sentinel",
                                channel="temp_c", at=at, value=85.0)])
        fs = self.run_all(pack, "N11", "bounds.spike")
        self.assertEqual(len(fs), 1)
        self.assertIn("2 independent checks agree", fs[0].note,
                      "the spike check and the range check, not three readings")


class TestCorroboration(TempPack):
    def test_a_note_on_the_day_of_a_step_is_quoted(self):
        at = START + timedelta(days=15, hours=11)
        pack = self.build(
            [dict(station="N12", kind="offset", channel="pressure_hpa",
                  start=at, delta=8.0)],
            log=["2024-06-16  N12  Swapped the pressure board. Didnt calibrate."])
        fs = self.run_all(pack, "N12", "network.step")
        self.assertEqual(len(fs), 1)
        self.assertIn("Didnt calibrate", fs[0].note)
        self.assertEqual(fs[0].evidence["log"],
                         ["Swapped the pressure board. Didnt calibrate."])

    def test_scattered_findings_are_not_given_a_coincidental_cause(self):
        """Spikes a month apart have no onset for a note to explain."""
        at = [START + timedelta(days=d, hours=5) for d in (2, 12, 25)]
        pack = self.build(
            [dict(station="N11", kind="sentinel", channel="temp_c",
                  at=at, value=85.0)],
            log=["2024-06-03  N11  Spider webs on the shield, brushed off."])
        fs = self.run_all(pack, "N11", "bounds.spike")
        self.assertNotIn("Spider webs", fs[0].note)


class TestActionPolicy(TempPack):
    def test_an_extreme_factor_is_excluded_not_corrected(self):
        at = START + timedelta(days=16)
        pack = self.build([dict(station="N13", kind="scale",
                                channel="wind_kmh", start=at, factor=0.25)])
        fs = self.run_all(pack, "N13", "network.step")
        self.assertEqual(fs[0].action, "exclude")
        self.assertIn("off the instrument itself", fs[0].note)

    def test_a_modest_factor_is_still_correctable(self):
        at = START + timedelta(days=16)
        pack = self.build([dict(station="N13", kind="scale",
                                channel="wind_kmh", start=at, factor=0.7)])
        fs = self.run_all(pack, "N13", "network.step")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].action, "correct")


if __name__ == "__main__":
    unittest.main(verbosity=2)
