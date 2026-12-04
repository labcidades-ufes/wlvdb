import os
from pathlib import Path
import subprocess
import sys
import unittest
import uuid
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from export_gloria_wlv import safe_output
from lib.gloria_source import numeric_chunks, csv_reader_provenance


class GloriaSourceBackendTests(unittest.TestCase):
    def setUp(self):
        self.root = safe_output(Path(os.environ["TMPDIR"]) / ("gloria-export-test-" + uuid.uuid4().hex))
        self.root.mkdir()
        self.addCleanup(self.remove_fixture)
        self.libs = Path(os.environ["TMPDIR"]) / "python-libs"
        if not (self.libs / "pyarrow").is_dir():
            self.skipTest("Optional campaign PyArrow dependency is unavailable")

    def remove_fixture(self):
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
            str(Path(__file__).with_name("remove_gloria_fixture.ps1")), "-LiteralPath", str(self.root),
            "-CampaignRoot", os.environ["WLV_CAMPAIGN_ROOT"]], check=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def read(self, text, rows, columns, engine, validator=None, chunk_rows=1):
        path = self.root / (engine + ".csv")
        path.write_text(text, encoding="utf-8")
        entry = {"path": str(path)}
        if validator is not None:
            entry["_validate_numeric_line"] = validator
        with patch.dict(os.environ, WLV_GLORIA_CSV_ENGINE=engine,
            WLV_GLORIA_PYARROW_PATH=str(self.libs), ARROW_NUM_THREADS="2"):
            return list(numeric_chunks(entry, rows, columns, chunk_rows))

    def test_real_decimal_scientific_signed_zero_and_missing_tokens_preserve_bits(self):
        text = ("0,-0,969.026396503681,38250297.4039156,4.60655302474689e-05,1.93208400245825e-08\n"
                "NA,N/A,NaN,nan,,\n"
                "-1.2345e+08,+2.5, 1.25,3.5 ,1e-200,9.999999999999999\n")
        pandas = np.vstack([block for _, block in self.read(text, 3, 6, "pandas")])
        arrow = np.vstack([block for _, block in self.read(text, 3, 6, "pyarrow")])
        np.testing.assert_array_equal(np.isnan(arrow), np.isnan(pandas))
        finite = np.isfinite(pandas)
        np.testing.assert_array_equal(arrow.view(np.uint64)[finite], pandas.view(np.uint64)[finite])

    def test_invalid_tokens_overflow_nonfinite_quotes_and_width_are_rejected_by_both(self):
        for engine in ("pandas", "pyarrow"):
            for text in ("word,0\n", "NULL,0\n", "inf,0\n", "-inf,0\n", "1e309,0\n",
                         '"1",0\n', "1\n", "1,2,3\n"):
                with self.subTest(engine=engine, text=text), self.assertRaises(ValueError):
                    self.read(text, 1, 2, engine)

    def test_row_counts_and_offsets_are_exact_for_both_backends(self):
        for engine in ("pandas", "pyarrow"):
            with self.subTest(engine=engine):
                result = self.read("1,2\n3,4\n5,6\n", 3, 2, engine, chunk_rows=2)
                self.assertEqual([offset for offset, _ in result], [0, 2])
                with self.assertRaisesRegex(ValueError, "row count"):
                    self.read("1,2\n", 2, 2, engine)
                with self.assertRaisesRegex(ValueError, "Too many source rows"):
                    self.read("1,2\n3,4\n", 1, 2, engine)

    def test_private_validator_runs_before_conversion_at_global_row_numbers(self):
        for engine in ("pandas", "pyarrow"):
            seen = []
            self.read("1,2\n3,4\n5,6\n", 3, 2, engine,
                validator=lambda line, row: seen.append((line, row)), chunk_rows=2)
            self.assertEqual([row for _, row in seen], [1, 2, 3])
            def reject(line, row):
                if row == 2:
                    raise ValueError("Source precision changed at row 2")
            with self.assertRaisesRegex(ValueError, "Source precision changed at row 2"):
                self.read("1,2\n3,4\n", 2, 2, engine, validator=reject)

    def test_optional_dependency_and_thread_provenance_are_pinned(self):
        with patch.dict(os.environ, WLV_GLORIA_CSV_ENGINE="pyarrow",
            WLV_GLORIA_PYARROW_PATH=str(self.libs), ARROW_NUM_THREADS="2"):
            provenance = csv_reader_provenance()
        self.assertEqual(provenance["version"], "25.0.1")
        self.assertEqual(provenance["threads"], 2)
        self.assertEqual(provenance["wheel_sha256"], "8858d7bfc22e3f51529aeaa4077225029724623e4595dc9eff8c793935c34140")
        self.assertTrue(provenance["compiled_files"])
        with patch.dict(os.environ, WLV_GLORIA_CSV_ENGINE="pandas"):
            self.assertEqual(csv_reader_provenance()["engine"], "pandas")


if __name__ == "__main__":
    unittest.main()
