"""Layer 0 against injected faults, and against packs that are simply broken."""

import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta

import _ctx  # noqa: F401
import synth
from qc import structure
from qc.loader import load_pack

START = datetime(2024, 6, 1)


def build(tmp, faults=None, **kw):
    return synth.build_pack(tmp, synth.default_stations(), START, 10,
                            faults=faults or [], log_lines=[], **kw)


class TempPack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="synthpack-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def flags_for(self, pack, station=None, check=None):
        fs = structure.run(load_pack(pack))
        if station:
            fs = [f for f in fs if f.station_id == station]
        if check:
            fs = [f for f in fs if f.check == check]
        return fs


class TestCleanPack(TempPack):
    def test_clean_pack_raises_nothing(self):
        self.assertEqual(self.flags_for(build(self.tmp)), [],
                         "a clean pack must produce no structural flags")


class TestRepeatedBlock(TempPack):
    def test_identical_repeat_is_correctable(self):
        a, b = START + timedelta(days=4), START + timedelta(days=5) - timedelta(minutes=10)
        pack = build(self.tmp, [dict(station="N12", kind="repeat_block", start=a, end=b)])
        fs = self.flags_for(pack, "N12")
        self.assertEqual(len(fs), 1, [f.issue for f in fs])
        f = fs[0]
        self.assertEqual(f.check, "structure.repeated_block")
        self.assertEqual(f.action, "correct")
        self.assertTrue(f.evidence["identical"])
        self.assertEqual(f.evidence["n"], 144)
        self.assertEqual((f.start, f.end), (a, b))

    def test_only_the_faulty_station_is_flagged(self):
        a, b = START + timedelta(days=4), START + timedelta(days=5) - timedelta(minutes=10)
        pack = build(self.tmp, [dict(station="N12", kind="repeat_block", start=a, end=b)])
        self.assertEqual([f.station_id for f in self.flags_for(pack)], ["N12"])


class TestClockStep(TempPack):
    def test_backward_clock_step_is_distinguished_from_a_repeat(self):
        at = START + timedelta(days=5, hours=14)
        pack = build(self.tmp, [dict(station="N13", kind="clock_shift",
                                     at=at, hours=6)])
        fs = self.flags_for(pack, "N13", "structure.clock_step_back")
        self.assertEqual(len(fs), 1, [f.issue for f in self.flags_for(pack, "N13")])
        f = fs[0]
        self.assertEqual(f.action, "correct")
        # Negative means the clock moved backwards. The observed step is the
        # injected shift less one logging interval, because the record before
        # the reset is one interval old.
        self.assertEqual(f.evidence["step_seconds"], -(6 * 3600 - 600))
        self.assertEqual(f.evidence["n_overlap"], 36)
        self.assertEqual(f.channel, "all")


class TestGap(TempPack):
    def test_gap_is_reported_with_the_missing_window(self):
        a = START + timedelta(days=3, hours=2)
        b = a + timedelta(hours=8)
        pack = build(self.tmp, [dict(station="N14", kind="gap", start=a, end=b)])
        fs = self.flags_for(pack, "N14", "structure.gap")
        self.assertEqual(len(fs), 1)
        f = fs[0]
        self.assertEqual((f.start, f.end), (a, b))
        self.assertEqual(f.action, "keep", "absent rows are not rows to exclude")
        self.assertAlmostEqual(f.evidence["missing_minutes"], 8 * 60 + 10)

    def test_short_dropouts_are_summarised_not_listed(self):
        faults = [dict(station="N15", kind="gap",
                       start=START + timedelta(days=2, hours=h),
                       end=START + timedelta(days=2, hours=h, minutes=20))
                  for h in (1, 5, 9)]
        pack = build(self.tmp, faults)
        fs = self.flags_for(pack, "N15")
        self.assertEqual([f.check for f in fs], ["structure.small_gaps"])
        self.assertEqual(fs[0].evidence["count"], 3)


class TestDegradedPacks(TempPack):
    """A pack can be missing pieces; the checker must say so and carry on."""

    def test_missing_stations_csv(self):
        pack = build(self.tmp, write_stations=False)
        p = load_pack(pack)
        self.assertTrue(any("stations.csv is missing" in w for w in p.warnings))
        self.assertEqual(structure.run(p), [],
                         "interval should fall back to the data's own spacing")

    def test_missing_gps_directory(self):
        p = load_pack(build(self.tmp, write_gps=False))
        self.assertTrue(any("no gps/" in w for w in p.warnings))
        self.assertEqual(p.gps_paths, {})

    def test_five_minute_logger_is_not_all_gaps(self):
        sts = synth.default_stations()
        for s in sts:
            s.interval_min = 5
        pack = synth.build_pack(self.tmp, sts, START, 4, log_lines=[])
        self.assertEqual(structure.run(load_pack(pack)), [])

    def test_unreadable_rows_are_reported_then_dropped(self):
        pack = build(self.tmp)
        p = os.path.join(pack, "data", "N11.csv")
        with open(p) as fh:
            lines = fh.read().splitlines()
        lines.insert(50, "not-a-timestamp,1,2,3,4,5,6,7")
        lines.insert(80, "2024-06-01 00:00")            # too few fields
        with open(p, "w") as fh:
            fh.write("\n".join(lines) + "\n")
        fs = self.flags_for(pack, "N11", "structure.unreadable")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].evidence["count"], 2)

    def test_crlf_and_bom_are_tolerated(self):
        pack = build(self.tmp)
        p = os.path.join(pack, "data", "N11.csv")
        with open(p, encoding="utf-8") as fh:
            body = fh.read().replace("\n", "\r\n")
        with open(p, "w", encoding="utf-8-sig", newline="") as fh:
            fh.write(body)
        sd = load_pack(pack).data["N11"]
        self.assertEqual(len(sd.rows), 10 * 24 * 6)
        self.assertIn("temp_c", sd.channels)

    def test_empty_station_file(self):
        pack = build(self.tmp)
        open(os.path.join(pack, "data", "N11.csv"), "w").close()
        p = load_pack(pack)
        self.assertTrue(any("N11: file is empty" in w for w in p.warnings))
        self.assertEqual(self.flags_for(pack, "N11"), [])

    def test_station_present_in_data_but_not_on_the_sheet(self):
        pack = build(self.tmp)
        shutil.copy(os.path.join(pack, "data", "N11.csv"),
                    os.path.join(pack, "data", "N99.csv"))
        p = load_pack(pack)
        self.assertTrue(any("N99" in w for w in p.warnings))
        self.assertIsNone(p.data["N99"].station)
        self.assertIsNotNone(p.data["N99"].interval(),
                             "interval must be inferable without stations.csv")


if __name__ == "__main__":
    unittest.main(verbosity=2)
