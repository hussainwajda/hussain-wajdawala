"""The whole program, run the way the brief says it will be run.

These exist because the unit tests call the pipeline directly and so cannot
notice the entry point being broken, which is exactly what happened once.
"""

import csv
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

import _ctx  # noqa: F401
import synth
from qc.flags import ACTIONS, COLUMNS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK = os.path.join(ROOT, "check.py")
START = datetime(2024, 6, 1)


class TestOneCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cli-")
        self.cwd = tempfile.mkdtemp(prefix="cli-run-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.cwd, ignore_errors=True)

    def _pack(self, faults=None, root=None):
        return synth.build_pack(root or os.path.join(self.tmp, "pack"),
                                synth.default_stations(), START, 30,
                                faults=faults or [], log_lines=[])

    def _run(self, *args, cwd=None):
        return subprocess.run([sys.executable, CHECK, *args],
                              cwd=cwd or self.cwd, capture_output=True, text=True)

    def test_runs_from_any_directory_and_writes_to_the_working_directory(self):
        pack = self._pack([dict(station="N12", kind="offset",
                                channel="pressure_hpa",
                                start=START + timedelta(days=15), delta=8.0)])
        r = self._run(pack)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = os.path.join(self.cwd, "flags.csv")
        self.assertTrue(os.path.exists(out), "flags.csv goes where you ran it")
        with open(out, newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(list(rows[0].keys()), COLUMNS)
        self.assertTrue(rows)
        for row in rows:
            self.assertIn(row["action"], ACTIONS)
            for key in ("start_utc", "end_utc"):
                if row[key]:
                    datetime.strptime(row[key], "%Y-%m-%d %H:%M")

    def test_a_pack_with_no_faults_still_writes_a_valid_empty_file(self):
        r = self._run(self._pack())
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(self.cwd, "flags.csv"), newline="") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows, [COLUMNS])

    def test_pointing_at_the_parent_folder_still_works(self):
        parent = os.path.join(self.tmp, "unzipped")
        self._pack(root=os.path.join(parent, "some_data_pack"))
        self.assertEqual(self._run(parent).returncode, 0)

    def test_a_path_that_is_not_a_pack_fails_with_a_readable_message(self):
        r = self._run(self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not look like a data pack", r.stderr)

    def test_no_argument_is_a_usage_error_not_a_traceback(self):
        r = self._run()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("usage:", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_the_output_path_can_be_chosen(self):
        target = os.path.join(self.cwd, "nested", "mine.csv")
        os.makedirs(os.path.dirname(target))
        self.assertEqual(self._run(self._pack(), "-o", target).returncode, 0)
        self.assertTrue(os.path.exists(target))

    def test_it_needs_nothing_installed(self):
        """Standard library only: -I ignores site-packages entirely."""
        r = subprocess.run([sys.executable, "-I", CHECK, self._pack()],
                           cwd=self.cwd, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
