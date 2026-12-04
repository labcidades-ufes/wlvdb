"""GLORIA 060 orientation, source authentication, populations and accounting."""

import csv
from decimal import Decimal, localcontext
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
import uuid
import zipfile

import numpy as np
import openpyxl

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import export_gloria_wlv as gloria
from lib.gloria_source import authenticate, no_links, numeric_chunks, sha256


class GloriaAccountingBoundsTests(unittest.TestCase):
    def test_excess_precision_scan_matches_independent_decimal_digits(self):
        # Formatting/exponents do not change a Decimal coefficient's precision.
        # This independent oracle covers the faster whole-line violation scan.
        pattern = gloria.SourcePrecisionValidator(5, 1, "T", None, {}).violation
        generator = np.random.default_rng(610)
        for _ in range(3000):
            count = int(generator.integers(1, 12))
            digits = "".join(str(int(digit)) for digit in generator.integers(0, 10, size=count))
            point = int(generator.integers(0, count + 1))
            token = "-00" + digits[:point] + "." + digits[point:] + "00e-12"
            coefficient = Decimal(token).normalize().as_tuple().digits
            self.assertEqual(pattern.search(token) is not None, len(coefficient) > 5, token)

    def test_significant_digit_radius_and_power_of_ten_boundaries(self):
        values = np.array([0, 99999, 100000, -100000, 0.001, np.nextafter(100000, 0)])
        radius = gloria.significant_rounding_radius(values, 5)
        expected_minimum = [0, 0.5, 5, 5, 0.00000005, 5]
        self.assertTrue(np.all(radius >= expected_minimum))
        self.assertEqual(radius[0], 0)

    def test_declared_intervals_include_inside_and_reject_outside_without_quantum(self):
        # Decimal source rounding can account for 1e-4, but not 1e-3, in this
        # intentionally small equation. The midpoint observations never move.
        x = np.array([10.0]); z = np.array([4.0001]); y = np.array([6.0])
        errors = {"x": gloria.significant_rounding_radius(x, 5),
                  "z_rows": gloria.significant_rounding_radius(z, 5),
                  "z_columns": gloria.significant_rounding_radius(z, 5),
                  "y_rows": gloria.significant_rounding_radius(y, 5),
                  "va": gloria.significant_rounding_radius(np.array([[6.0]]), 5)}
        bounds = gloria.accounting_bounds(1, 1, x, z, z, np.abs(z), np.abs(z),
                                          y, np.abs(y), np.array([[6.0]]), 0, errors)
        inside = x - z - y
        self.assertLessEqual(abs(inside[0]), bounds["sales"][0])
        self.assertLessEqual(abs(inside[0]), bounds["costs"][0])
        self.assertGreater(abs(inside[0] - 0.001), bounds["sales"][0])
        self.assertEqual(x[0], 10); self.assertEqual(z[0], 4.0001)
        policy = {"id": "strict-source-rounding", "source_quantum": 0.1,
                  "source_rounding": {"kind": "significant_digits", "digits": 5,
                                      "zero_policy": "exact_published_zero", "assumption": True,
                                      "evidence": {}}}
        with self.assertRaisesRegex(ValueError, "cannot be combined"):
            gloria.declared_source_rounding(policy)

    def test_long_column_accumulation_uses_operations_not_fixed_epsilon(self):
        # A GLORIA-sized column with an exactly balanced decimal source. The
        # independent Decimal oracle exposes accumulated error from repeatedly
        # adding small amounts to a large one; no dense annual fixture is used.
        size = 19680
        with localcontext() as context:
            context.prec = 80
            exact_total = Decimal("100000000") + (size - 1) * Decimal("0.00000001")
            values = np.full(size, float("0.00000001")); values[0] = float("100000000")
            column = 0.0; absolute_column = 0.0
            for value in values:
                column += value; absolute_column += abs(value)
            x = np.array([float(str(exact_total))])
            residual = x[0] - column
            old_bound = 8 * np.finfo(float).eps * max(abs(x[0]) + absolute_column, 1)
            self.assertGreater(abs(residual), old_bound)
            bounds = gloria.accounting_bounds(size, 984, x, np.array([values.sum()]),
                                              np.array([column]), np.array([np.abs(values).sum()]),
                                              np.array([absolute_column]), np.zeros(1), np.zeros(1),
                                              np.zeros((6, 1)), 0)
            self.assertLessEqual(abs(residual), bounds["costs"][0])
            # This exact residual is zero in decimal source arithmetic.
            self.assertEqual(exact_total - sum((Decimal("100000000") if i == 0 else
                                                Decimal("0.00000001") for i in range(size)), Decimal(0)), 0)
            self.assertEqual(bounds["costs_source"], 0)
            self.assertFalse(bounds["policy"]["balancing_applied"])

    def test_signed_sales_and_costs_are_bounded_against_decimal_oracle(self):
        # Cancellation defeats bounds based only on the resulting total. This
        # checks both distinct algorithms against original decimal values.
        size, demands = 19680, 984
        tokens = ["100000000", "-100000000"] + ["0.00000001"] * (size - 2)
        demand_tokens = ["75000000", "-75000000"] + ["0.00000003"] * (demands - 2)
        with localcontext() as context:
            context.prec = 80
            exact_use = sum(map(Decimal, tokens), Decimal(0))
            exact_demand = sum(map(Decimal, demand_tokens), Decimal(0))
            exact_output = exact_use + exact_demand
            x = np.array([float(str(exact_output))])
            values = np.array(list(map(float, tokens)))
            demand = np.array(list(map(float, demand_tokens)))
            column = 0.0; absolute_column = 0.0
            for value in values:
                column += value; absolute_column += abs(value)
            va = np.zeros((6, 1)); va[0, 0] = float(str(exact_demand))
            bounds = gloria.accounting_bounds(size, demands, x, np.array([values.sum()]),
                                              np.array([column]), np.array([np.abs(values).sum()]),
                                              np.array([absolute_column]), np.array([demand.sum()]),
                                              np.array([np.abs(demand).sum()]), va, 0)
            sales = x[0] - values.sum() - demand.sum()
            costs = x[0] - column - va.sum(axis=0)[0]
            self.assertEqual(exact_output - exact_use - exact_demand, 0)
            self.assertLessEqual(abs(sales), bounds["sales"][0])
            self.assertLessEqual(abs(costs), bounds["costs"][0])
            self.assertTrue(np.isfinite(bounds["sales"]).all())
            self.assertTrue(np.isfinite(bounds["costs"]).all())
            self.assertEqual(bounds["sales_source"], 0)
            self.assertEqual(bounds["costs_source"], 0)
            # Real disagreement is still rejected at this scale.
            self.assertGreater(abs(sales + 1), bounds["sales"][0])


class GloriaExportTests(unittest.TestCase):
    def setUp(self):
        scratch = Path(os.environ["TEMP"])
        if scratch.name != "scratch" or not scratch.is_dir() or "temp" not in scratch.parts:
            self.fail("TEMP must be the managed campaign scratch directory")
        self.folder = scratch / ("gloria-export-test-" + uuid.uuid4().hex)
        self.folder.mkdir()

    def tearDown(self):
        # Native PowerShell verifies the exact target, ancestors and descendants
        # before deletion. No recursive Python removal or external temp path.
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                        str(Path(__file__).with_name("remove_gloria_fixture.ps1")),
                        "-LiteralPath", str(self.folder), "-CampaignRoot", os.environ["WLV_CAMPAIGN_ROOT"]],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_output_parent_traversal_is_canonicalized_before_containment(self):
        campaign = Path(os.environ["WLV_CAMPAIGN_ROOT"])
        traversing = campaign / ".." / ".." / "source_data" / "forbidden-gloria-output"
        with self.assertRaises(ValueError):
            gloria.safe_output(traversing)
        inside = self.folder / "unused-child" / ".." / "canonical-target"
        self.assertEqual(no_links(inside), self.folder / "canonical-target")
        self.assertEqual(gloria.safe_output(inside), self.folder / "canonical-target")

    def test_original_lexical_grid_rejects_distinct_extra_precision(self):
        valid = ("202600", "589.64", "0.0000012345", "1.234500e-6", "-100000.0", ".010003", "0", "NA")
        validator = gloria.SourcePrecisionValidator(5, len(valid), "T", self.folder, {"fixture": True})
        validator(",".join(valid) + "\r\n", 1)
        self.assertEqual(validator.receipt["cells_checked"], len(valid))
        with self.assertRaisesRegex(ValueError, "precision exceeds"):
            validator("1.234500000000001," + ",".join(valid[1:]) + "\n", 2)
        receipt = json.loads((self.folder / "source_precision_failure.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["examples"][0]["lexeme"], "1.234500000000001")
        self.assertFalse(receipt["validation"]["all_published_values_on_declared_grid"])

    def test_precision_assumption_checks_all_source_tables_during_export(self):
        path, *_ = self.fixture()
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["accounting_policy"]["source_rounding"] = {
            "kind": "significant_digits", "digits": 5, "zero_policy": "exact_published_zero",
            "assumption": True, "evidence": {"kind": "synthetic test fixture"}}
        gloria.write_json(path, manifest)
        metadata = self.export(path)
        validation = metadata["accounting"]["source_rounding_validation"]
        self.assertEqual(set(validation), {"T", "Y", "V"})
        self.assertEqual(validation["T"]["cells_checked"], 144)
        self.assertTrue(all(v["all_published_values_on_declared_grid"] for v in validation.values()))
        self.assertTrue(all(v["grid_violation_count"] == 0 for v in validation.values()))
        self.assertFalse(metadata["accounting"]["balancing_applied"])

    def fixture(self, *, coproduct=False, imbalance=False, missing_people=False,
                invalid_satellite=False, reorder_labels=False, missing_monetary=False, tax_gap=False,
                with_gfcf=False):
        regions = [(1, "AAA", "Pa\u00eds A"), (2, "ROW", "Resto do mundo")]
        sectors = [(1, "Caf\u00e9 e produ\u00e7\u00e3o"), (2, "Servi\u00e7os")]
        categories = [(1, "Compensation of employees D.1", "Household final consumption P.3h"),
                      (2, "Taxes on production D.29", "Non-profit institutions serving households P.3n"),
                      (3, "Subsidies on production D.39", "Government final consumption P.3g"),
                      (4, "Net operating surplus B.2n", "Gross fixed capital formation P.51"),
                      (5, "Net mixed income B.3n", "Changes in inventories P.52"),
                      (6, "Consumption of fixed capital K.1", "Acquisitions less disposals of valuables P.53")]
        workbook = openpyxl.Workbook(); workbook.remove(workbook.active)
        for name, header, rows in [
                ("Regions", ("Lfd_Nr", "Region_acronyms", "Region_names"), regions),
                ("Sectors", ("Lfd_Nr", "Sector_names"), sectors),
                ("Value added and final demand", ("Lfd_Nr", "Value_added_names", "Final_demand_names"), categories),
                ("Valuations", ("Lfd_Nr", "Valuation_names"), [(1, "Basic prices")])]:
            sheet = workbook.create_sheet(name); sheet.append(header)
            for row in rows: sheet.append(row)
        satellites = [(i, "Other", f"Account {i}", "kg") for i in range(1, 373)]
        satellites[367:372] = [(368, "Employment", "Female", "ppl"), (369, "Employment", "Male", "ppl"),
                               (370, "Employment skill", "Employment_skill_high", "ppl"),
                               (371, "Employment skill", "Employment_skill_middle", "ppl"),
                               (372, "Employment skill", "Employment_skill_low", "ppl")]
        if invalid_satellite: satellites[367] = (368, "Employment", "Female", "FTE")
        sheet = workbook.create_sheet("Satellites")
        sheet.append(("Lfd_Nr", "Sat_head_indicator", "Sat_indicator", "Sat_unit"))
        for row in satellites: sheet.append(row)
        tlabels = [f"{r[2]} ({r[1]}) {s[1]} {entity}"
                   for r in regions for entity in ("industry", "product") for s in sectors]
        # The actual release has more T labels than FD labels. The reduced
        # fixture therefore uses three sectors below to retain that topology.
        sectors.append((3, "Outros"))
        workbook["Sectors"].append(sectors[-1])
        tlabels = [f"{r[2]} ({r[1]}) {s[1]} {entity}"
                   for r in regions for entity in ("industry", "product") for s in sectors]
        if reorder_labels: tlabels[0], tlabels[1] = tlabels[1], tlabels[0]
        ylabels = [f"{r[2]} ({r[1]}) {c[2]}" for r in regions for c in categories]
        vlabels = [f"{r[2]} ({r[1]}) {c[1]}" for r in regions for c in categories]
        sheet = workbook.create_sheet("Sequential region-sector labels")
        sheet.append(("Lfd_Nr", "Sequential_regionSector_labels", "Sequential_finalDemand_labels", "Sequential_valueAdded_labels"))
        for i, label in enumerate(tlabels): sheet.append((i + 1, label, ylabels[i], vlabels[i]))
        sheet = workbook.create_sheet("MR-SUT structure")
        for _ in range(5): sheet.append([None] * 6)
        sheet.cell(4, 5, "Supply region 1"); sheet.cell(5, 4, "Domestic use region 1")
        sheet.cell(5, 6, "Trade region 1 to region 2")
        readme = self.folder / "GLORIA_ReadMe_060.xlsx"; workbook.save(readme)
        # A deliberately asymmetric use matrix catches row/column transposition.
        z = np.array([[1, 2, 0, 0, 1, 0], [3, 1, 0, 1, 0, 0], [0, 1, 2, 0, 0, 0],
                      [2, 0, 1, 1, 0, 1], [0, 0, 1, 0, 2, 1], [0, 2, 0, 1, 1, 1]], float)
        y = np.zeros((6, 12)); y[:, 0] = [8, 7, 4, 5, 4, 7]; y[:, 6] = [1, 2, 8, 9, 2, 4]
        y[0, 4] = -0.5; y[1, 11] = 0.75
        if with_gfcf:
            y[:, 3] = [-0.25, 2, 1, 3, 1, 1]
            y[:, 9] = [1, 1, 2, 1, 2, 3]
        x = z.sum(axis=1) + y.sum(axis=1)
        industries = np.array([0, 1, 2, 6, 7, 8]); products = np.array([3, 4, 5, 9, 10, 11])
        t = np.zeros((12, 12)); t[np.ix_(products, industries)] = z
        t[industries, products] = x
        if coproduct: t[industries[0], products[1]] = 0.25
        if imbalance: t[industries[0], products[0]] += 0.1
        yy = np.zeros((12, 12)); yy[products] = y
        if missing_monetary: yy[products[0], 0] = np.nan
        va = np.zeros((6, 6)); va[0] = 2; va[1] = 1; va[2] = -0.5; va[4] = 1; va[5] = 1
        va[3] = x - z.sum(axis=0) - va.sum(axis=0)
        if tax_gap: va[3, 0] -= 0.5
        v = np.zeros((12, 12))
        for region in range(2):
            for account in range(6):
                v[region * 6 + account, industries[region * 3:(region + 1) * 3]] = va[account, region * 3:(region + 1) * 3]
        q = np.zeros((372, 12)); female = np.array([10, 20, 30, 40, 50, 60]); male = np.array([8, 9, 10, 11, 12, 13])
        for account, values in ((367, female), (368, male), (369, np.ones(6) * 2),
                                (370, np.ones(6) * 3), (371, female + male - 5)):
            q[account, industries] = values
        if missing_people: q[367, industries[0]] = np.nan
        archive_path = self.folder / "source.zip"
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for key, values in (("T", t), ("Y", yy), ("V", v), ("Q", q)):
                stream = io.StringIO(); np.savetxt(stream, values, delimiter=",", fmt="%.17g")
                archive.writestr(key + ".csv", stream.getvalue())
        classification = self.folder / "classification.csv"
        gloria.write_csv(classification, [{"sector": str(n), "label": name,
                                           "productive_strict": int(n != 2), "productive_broad": 1} for n, name in sectors],
                         ("sector", "label", "productive_strict", "productive_broad"))
        unit = self.folder / "unit.json"
        gloria.write_json(unit, {"source": "GLORIA", "version": "060", "monetary_unit": "thousand_current_USD",
                                 "usd_per_source_unit": 1000, "price_layer": "basic", "readme_sha256": gloria.READ_ME_SHA256,
                                 "provenance": {"url": "https://example.invalid/test-fixture", "declaration": "thousands of current USD"}})
        files = {key: {"path": str(archive_path), "sha256": sha256(archive_path), "member": key + ".csv"} for key in ("T", "Y", "V", "Q")}
        files["readme"] = {"path": str(readme), "sha256": sha256(readme)}
        manifest = {"schema": "wlv-gloria-source-manifest/1", "source": "GLORIA", "version": "060", "year": 2010,
                    "price_layer": "basic", "monetary_unit": "thousand_current_USD", "files": files,
                    "classification": {"path": str(classification), "sha256": sha256(classification)},
                    "unit_contract": {"path": str(unit), "sha256": sha256(unit)},
                    "accounting_policy": {"id": "strict-source-rounding", "source_quantum": 0,
                                           "cost_identity": "six_value_added_accounts"}}
        path = self.folder / "manifest.json"; gloria.write_json(path, manifest)
        return path, z, y, x, va, female + male

    def export(self, path):
        return gloria.export_manifest(path, self.folder / "prepared", expected_shape=(2, 3), expected_satellites=372)

    def test_sut_orientation_dollars_and_people_not_hours(self):
        path, z, y, x, va, people = self.fixture()
        metadata = self.export(path); output = self.folder / "prepared"
        np.testing.assert_array_equal(np.memmap(output / "Z.bin", dtype="<f8", mode="r", shape=(6, 6), order="F"), z * 1000)
        np.testing.assert_array_equal(np.memmap(output / "Y.bin", dtype="<f8", mode="r", shape=(6, 12), order="F"), y * 1000)
        with (output / "nodes.csv").open(encoding="utf-8", newline="") as stream: nodes = list(csv.DictReader(stream))
        np.testing.assert_array_equal([float(n["x"]) for n in nodes], x * 1000)
        np.testing.assert_array_equal([float(n["people"]) for n in nodes], people)
        np.testing.assert_array_equal([float(n["value_added"]) for n in nodes], va.sum(axis=0) * 1000)
        self.assertNotIn("hours", nodes[0]); self.assertNotIn("employees", nodes[0])
        self.assertEqual(nodes[0]["label"], "Caf\u00e9 e produ\u00e7\u00e3o")
        self.assertEqual(metadata["labour"]["sex_skill_audit"]["max_absolute_difference_people"], 0)
        self.assertEqual(metadata["labour"]["unit"], "gloria_modelled_employment_unit")
        self.assertEqual(metadata["labour"]["source_workbook_unit"], "ppl")
        self.assertTrue(metadata["accounting"]["passed"])
        self.assertFalse(metadata["accounting"]["balancing_applied"])
        self.assertEqual(metadata["accounting"]["floating_arithmetic"]["id"], "ieee754-binary64-gamma-n/1")
        self.assertEqual(metadata["accounting"]["floating_arithmetic"]["source_quantum"], 0)
        self.assertEqual(metadata["accounting"]["processing"]["chunk_rows"], 512)
        self.assertEqual(metadata["binary"], {"dtype": "float64", "endian": "little", "order": "column-major"})
        self.assertEqual(metadata["schema"], "wlv-gloria-prepared/1")
        for name, receipt in metadata["files"].items(): self.assertEqual(receipt["sha256"], sha256(output / name))

    def test_coproduction_rejected_instead_of_assuming_diagonal_supply(self):
        path, *_ = self.fixture(coproduct=True)
        with self.assertRaisesRegex(ValueError, "co-production"): self.export(path)
        self.assertFalse((self.folder / "prepared/metadata.json").exists())

    def test_unbalanced_source_rejected_without_silent_balancing(self):
        path, *_ = self.fixture(imbalance=True)
        with self.assertRaisesRegex(ValueError, "source-rounding bound"): self.export(path)
        self.assertTrue((self.folder / "prepared/accounting.csv").exists())
        self.assertFalse((self.folder / "prepared/metadata.json").exists())

    def test_missing_people_preserved_not_summed_as_zero(self):
        path, *_ = self.fixture(missing_people=True)
        metadata = self.export(path)
        with (self.folder / "prepared/nodes.csv").open(encoding="utf-8", newline="") as stream: node = next(csv.DictReader(stream))
        self.assertEqual(node["people"], "")
        self.assertEqual(metadata["labour"]["sex_skill_audit"]["missing_partition_nodes"], 1)

    def test_missing_money_preserved_but_accounting_certificate_rejected(self):
        path, *_ = self.fixture(missing_monetary=True)
        with self.assertRaisesRegex(ValueError, "source-rounding bound"): self.export(path)
        y = np.memmap(self.folder / "prepared/Y.bin.part", dtype="<f8", mode="r", shape=(6, 12), order="F")
        self.assertTrue(np.isnan(y[0, 0]))

    def test_product_tax_gap_requires_explicit_policy_and_does_not_change_va(self):
        path, _, _, _, va, _ = self.fixture(tax_gap=True)
        with self.assertRaisesRegex(ValueError, "source-rounding bound"): self.export(path)
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["accounting_policy"]["cost_identity"] = "unverified_without_product_taxes"
        gloria.write_json(path, manifest)
        metadata = gloria.export_manifest(path, self.folder / "tax-gap-prepared", expected_shape=(2, 3), expected_satellites=372)
        self.assertTrue(metadata["accounting"]["passed"])
        self.assertFalse(metadata["accounting"]["cost_identity_verified"])
        self.assertEqual(metadata["accounting"]["max_cost_residual_usd"], 500)
        with (self.folder / "tax-gap-prepared/nodes.csv").open(encoding="utf-8", newline="") as stream:
            node = next(csv.DictReader(stream))
        self.assertEqual(float(node["value_added"]), va[:, 0].sum() * 1000)

    def test_labels_and_employment_unit_are_authenticated_definitions(self):
        path, *_ = self.fixture(reorder_labels=True)
        with self.assertRaisesRegex(ValueError, "labels disagree"): self.export(path)
        # A second output is unnecessary because both errors occur before writes.
        path, *_ = self.fixture(invalid_satellite=True)
        with self.assertRaisesRegex(ValueError, "definition/unit"): self.export(path)

    def test_hash_and_exact_member_fail_closed(self):
        path, *_ = self.fixture(); manifest = json.loads(path.read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            authenticate({**manifest["files"]["T"], "sha256": "0" * 64}, path.parent)
        with self.assertRaisesRegex(ValueError, "absent or duplicated"):
            authenticate({**manifest["files"]["T"], "member": "unknown.csv"}, path.parent)

    def test_stream_width_is_checked_before_parser_can_fill_na(self):
        path = self.folder / "short.csv"; path.write_text("1,2,3\n4,5\n", encoding="utf-8")
        entry = authenticate({"path": str(path), "sha256": sha256(path)}, self.folder)
        with self.assertRaisesRegex(ValueError, "width/format"): list(numeric_chunks(entry, 2, 3))

    def test_real_060_employment_decimal_and_scientific_lexemes_round_trip(self):
        # Actual lexical forms from the pinned 2010 satellite archive. This
        # small regression fixture does not represent an actual annual table.
        tokens = ("0", "969.026396503681", "38250297.4039156",
                  "4.60655302474689e-05", "3.57291867711039e-07",
                  "1.93208400245825e-08")
        member = "20240417_120secMother_AllCountries_002_TQ-Results_2010_060_Markup001(full).csv"
        path = self.folder / "real-lexemes.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(member, ",".join(tokens) + "\r\n" + ",".join(reversed(tokens)) + "\n")
        entry = authenticate({"path": str(path), "member": member, "sha256": sha256(path)}, self.folder)
        blocks = list(numeric_chunks(entry, 2, len(tokens), chunk_rows=1))
        self.assertEqual([offset for offset, _ in blocks], [0, 1])
        actual = np.vstack([block for _, block in blocks])
        expected = np.array([[float(token) for token in tokens],
                             [float(token) for token in reversed(tokens)]])
        np.testing.assert_array_equal(actual, expected)

    def test_manifest_cannot_relabel_unit_or_price_layer(self):
        path, *_ = self.fixture(); manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["price_layer"] = "purchaser"; gloria.write_json(path, manifest)
        with self.assertRaisesRegex(ValueError, "Unsupported/unpinned"): self.export(path)


if __name__ == "__main__":
    unittest.main()
