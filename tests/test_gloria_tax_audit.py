"""Independent signed-flow checks for the external product-tax diagnostic."""

import os
from pathlib import Path
import subprocess
import sys
import unittest
import uuid

import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import audit_gloria_product_taxes as audit
from lib.gloria_source import authenticate, sha256


class GloriaTaxAuditTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(os.environ["TMPDIR"]) / ("gloria-export-test-" + uuid.uuid4().hex)
        self.folder.mkdir()
        self.labels = {"industry": np.array([0, 1, 4, 5]), "product": np.array([2, 3, 6, 7]),
                       "regions": [(1, "AAA", "A"), (2, "BBB", "B")], "sectors": [(1, "One"), (2, "Two")],
                       "axis": [(country, kind, sector, sector) for country in ("AAA", "BBB")
                                for kind in ("industry", "product") for sector in ("1", "2")]}
        self.policy = {"id": "strict-source-rounding", "source_quantum": 0,
                       "source_rounding": {"kind": "significant_digits", "digits": 5,
                                           "zero_policy": "exact_published_zero", "assumption": True,
                                           "evidence": {"kind": "synthetic fixture"}}}

    def tearDown(self):
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                        str(Path(__file__).with_name("remove_gloria_fixture.ps1")), "-LiteralPath", str(self.folder),
                        "-CampaignRoot", os.environ["WLV_CAMPAIGN_ROOT"]], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def source(self, kind, name, values):
        path = self.folder / (name + ".csv")
        np.savetxt(path, values, delimiter=",", fmt="%.17g")
        return authenticate({"path": str(path), "sha256": sha256(path)}, self.folder)

    def layer(self, kind, name, values):
        return audit.aggregate_layer(self.source(kind, name, values), self.labels, kind,
                                     self.policy, self.folder, chunk_rows=3)

    def matrix(self, use):
        native = np.zeros((8, 8))
        native[np.ix_(self.labels["product"], self.labels["industry"])] = use
        return native

    def test_signed_subsidies_are_added_once_and_source_origin_is_preserved(self):
        taxes = np.array([[10, 1, 2, 0], [0, 2, 0, 1], [3, 0, 4, 0], [0, 0, 1, 5]], float)
        subsidies = np.array([[-1, 0, -0.5, 0], [0, -0.5, 0, 0], [-0.5, 0, -1, 0], [0, 0, 0, -2]], float)
        t4 = self.layer("T", "taxes", self.matrix(taxes))
        t5 = self.layer("T", "subsidies", self.matrix(subsidies))
        # Independent destination totals from the four source rows.
        np.testing.assert_array_equal(t4["columns"], [13, 3, 7, 6])
        np.testing.assert_array_equal(t5["columns"], [-1.5, -0.5, -1.5, -2])
        np.testing.assert_array_equal(t4["matching_origin_columns"], [10, 3, 5, 5])
        self.assertEqual(t5["counts"]["negative"], 6)
        self.assertEqual(t5["counts"]["positive"], 0)
        accounting = [{"basic_input_cost_gap_usd": str(value * 1000), "cost_bound_usd": "0"}
                      for value in [11.5, 2.5, 5.5, 4]]
        residual, bound, inside = audit.candidate_cost_audit(accounting, t4, t5)
        np.testing.assert_array_equal(residual, np.zeros(4))
        self.assertTrue(inside.all())
        self.assertTrue((bound > 0).all())
        accounting[0]["basic_input_cost_gap_usd"] = "21500"
        _, _, inside = audit.candidate_cost_audit(accounting, t4, t5)
        self.assertFalse(inside[0])
        self.assertTrue(t4["source_fully_streamed"])
        self.assertEqual(t4["source_precision"]["cells_checked"], 64)

    def test_final_demand_keeps_six_category_destination_order(self):
        values = np.zeros((8, 12))
        values[2, 0] = 3; values[2, 6] = 2; values[3, 1] = 1; values[6, 0] = 4
        layer = self.layer("Y", "demand-tax", values)
        np.testing.assert_array_equal(layer["rows"], [5, 1, 4, 0])
        np.testing.assert_array_equal(layer["columns"], [7, 1, 0, 0, 0, 0, 2, 0, 0, 0, 0, 0])
        np.testing.assert_array_equal(layer["matching_origin_columns"], [3, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
        self.assertEqual(layer["source_precision"]["cells_checked"], 96)

    def test_unexpected_supply_and_missing_tax_flow_block_complete_audit(self):
        values = self.matrix(np.zeros((4, 4)))
        values[0, 2] = 1
        with self.assertRaisesRegex(ValueError, "industry row"):
            self.layer("T", "unexpected-supply", values)
        values[0, 2] = 0; values[2, 0] = np.nan
        with self.assertRaisesRegex(ValueError, "Missing/non-finite"):
            self.layer("T", "missing-tax", values)


if __name__ == "__main__":
    unittest.main()
