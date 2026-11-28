"""Layer 3b: the sun as a clock the logger cannot influence."""

import shutil
import tempfile
import unittest
from collections import defaultdict
from datetime import date, datetime, timedelta

import _ctx  # noqa: F401
import synth
from qc import solar
from qc.loader import load_pack
from qc.util import median

START = datetime(2024, 6, 1)


class TestAstronomy(unittest.TestCase):
    def test_solar_noon_at_a_known_place_and_date(self):
        """S04 in the pack: 105.146 W on 20 March 2025.

        Checked by hand: 105.146 / 15 = 7.010 h west of Greenwich, so mean
        solar noon is 19:00.6 UTC, and the equation of time near the March
        equinox is about -7.4 minutes, which pushes apparent noon that much
        later. Expect roughly 19:08 UTC.
        """
        minutes = solar.solar_noon_utc_minutes(date(2025, 3, 20), -105.146)
        self.assertAlmostEqual(minutes, 19 * 60 + 8, delta=2)

    def test_equation_of_time_has_the_right_shape(self):
        # Near its minimum in mid-February and its maximum in early November.
        self.assertLess(solar.equation_of_time(datetime(2025, 2, 11)), -13)
        self.assertGreater(solar.equation_of_time(datetime(2025, 11, 3)), 15)

    def test_sun_is_up_at_local_noon_and_down_at_local_midnight(self):
        lat, lon = 39.75, -105.15
        noon = solar.solar_noon_utc_minutes(date(2025, 6, 21), lon)
        t = datetime(2025, 6, 21) + timedelta(minutes=noon)
        self.assertGreater(solar.solar_elevation_deg(t, lat, lon), 70)
        self.assertLess(solar.solar_elevation_deg(t + timedelta(hours=12),
                                                  lat, lon), -20)

    def test_local_solar_day_rolls_over_at_local_midnight(self):
        lon = -105.0            # seven hours behind UTC
        self.assertEqual(solar.local_solar_day(datetime(2025, 3, 20, 2, 0), lon),
                         date(2025, 3, 19))
        self.assertEqual(solar.local_solar_day(datetime(2025, 3, 20, 12, 0), lon),
                         date(2025, 3, 20))


class TempPack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="synthpack-")
        self.stations = synth.default_stations()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, faults=None, days=24):
        return synth.build_pack(self.tmp, self.stations, START, days,
                                faults=faults or [], log_lines=[])

    def flags(self, pack, station=None, check=None):
        fs = solar.run(load_pack(pack))
        if station:
            fs = [f for f in fs if f.station_id == station]
        if check:
            fs = [f for f in fs if f.check == check]
        return fs


class TestBinningRegression(TempPack):
    """The mistake this layer exists to not make.

    Grouping irradiance by UTC calendar day looks obviously right and is
    wrong at any longitude far from Greenwich: west of about 60 degrees the
    daylight hours straddle UTC midnight, so a "UTC day" contains the tail of
    one afternoon and all of the next. The midpoint of that window lands early
    at every station by a similar amount, which reads as a confident
    network-wide discovery and is an artefact of the grouping. Cutting days at
    local solar midnight is the whole fix.
    """

    def _utc_binned_offset(self, sd, lon):
        times, vals = sd.series("ghi_wm2")
        byday = defaultdict(list)
        for t, v in zip(times, vals):
            if v is not None:
                byday[t.date()].append((t, v))
        out = []
        for day, rows in byday.items():
            total = sum(v for _, v in rows)
            if total <= 0 or len(rows) < 140:
                continue
            obs = sum((t.hour * 60 + t.minute) * v for t, v in rows) / total
            out.append(obs - solar.solar_noon_utc_minutes(day, lon))
        return median(out)

    def test_utc_binning_invents_an_offset_that_is_not_there(self):
        # A mountain-front network in March, where daylight runs from about
        # 13:00 UTC to 01:00 UTC the next day. This is the real geometry.
        root = synth.build_pack(self.tmp, synth.western_stations(),
                                datetime(2025, 3, 1), 30, log_lines=[])
        pack = load_pack(root)

        wrong, right = {}, {}
        for sid, sd in pack.data.items():
            lon = sd.station.lon
            wrong[sid] = self._utc_binned_offset(sd, lon)
            right[sid] = median([o for _, o, _ in solar._daily_noon_offsets(
                sd, "ghi_wm2", sd.station.lat, lon)])

        # Every station is pushed early by roughly the same amount. That
        # uniformity is exactly what makes the artefact convincing: eight
        # independent loggers "agreeing" looks like corroboration.
        added = [wrong[s] - right[s] for s in wrong]
        self.assertLess(max(added) - min(added), 6,
                        "the false offset is near-identical at every station")
        self.assertLess(max(added), -12,
                        "UTC binning should push every station early")

        # And the layer itself stays silent on this clean pack.
        self.assertEqual(
            [f.check for f in solar.run(pack) if f.check == "solar.noon_offset"],
            [])

class TestClockFromSunlight(TempPack):
    def test_a_six_hour_shift_is_found_without_the_gps_file(self):
        at = START + timedelta(days=12)
        pack = synth.build_pack(
            self.tmp, self.stations, START, 24, log_lines=[], write_gps=False,
            faults=[dict(station="N12", kind="clock_shift", at=at, hours=6,
                         sort=True)])
        fs = self.flags(pack, "N12", "solar.noon_offset")
        self.assertTrue(fs, "the sun is the fallback when the receiver is gone")
        worst = max(fs, key=lambda f: abs(f.evidence["offset_min"]))
        self.assertAlmostEqual(worst.evidence["correction_hours"], 6.0, delta=0.5)
        self.assertEqual(worst.channel, "all")
        self.assertIn("no reference to the GPS file", worst.note)

    def test_only_the_shifted_station_is_flagged(self):
        at = START + timedelta(days=12)
        pack = self.build([dict(station="N12", kind="clock_shift", at=at,
                                hours=6, sort=True)])
        self.assertEqual({f.station_id for f in
                          self.flags(pack, check="solar.noon_offset")}, {"N12"})

    def test_sunlight_after_dark_is_reported(self):
        at = START + timedelta(days=12)
        pack = self.build([dict(station="N13", kind="clock_shift", at=at,
                                hours=6, sort=True)])
        self.assertTrue(self.flags(pack, "N13", "solar.light_at_night"))

    def test_a_clean_pack_records_no_sunlight_after_dark(self):
        self.assertEqual(self.flags(self.build(), check="solar.light_at_night"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
