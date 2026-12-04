"""Scientific and missingness invariants for explicit GLORIA labour complements."""
import csv
from decimal import Decimal
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

MODULE = Path(__file__).resolve().parents[1] / "scripts/prepare_gloria_labour.py"
spec = importlib.util.spec_from_file_location("gloria_labour", MODULE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def node(**updates):
    return {"country": "BRA", "sector": "001", "people": "100",
            "compensation_empe": "3000", "mixed_income_net": "400", **updates}


def complement(**updates):
    return {"country": "BRA", "sector": "001", "year": "2020",
            "source": "Named compatible annual source", "status": "observed", **updates}


class GloriaLabourTests(unittest.TestCase):
    def prepare(self, nodes=None, hours=None, **policies):
        return m.prepare_labour(nodes or [node()], hours or [], 2020, **policies)

    def test_no_automatic_hours_employees_or_income(self):
        rows, audit = self.prepare()
        for field in ("hours_total", "employees", "hours_employees", "labour_income_total"):
            self.assertIsNone(rows[0][field])
        self.assertEqual(rows[0]["people_total"], Decimal("100"))
        self.assertFalse(audit["summary"]["complete"]["hours_total"])

    def test_people_and_compensation_are_preserved_exactly(self):
        source = node(people="100.00000000000000000000000001",
                      compensation_empe="1234.1234567890123456789")
        row = self.prepare([source], [complement(hours_per_person="1900")])[0][0]
        self.assertEqual(row["people_total"], Decimal(source["people"]))
        self.assertEqual(row["compensation_empe"], Decimal(source["compensation_empe"]))

    def test_annual_ratio_and_status_propagate_without_unit_scaling(self):
        row = self.prepare(hours=[complement(hours_per_person="1700", status="estimated")])[0][0]
        self.assertEqual(row["hours_total"], 170000)
        self.assertIn("hours_derived_estimated", row["labour_status"])

    def test_both_hour_forms_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "OR"):
            self.prepare(hours=[complement(hours_per_person="1700", hours_total="170000")])

    def test_estimates_need_source_and_status(self):
        for field, value in (("source", ""), ("status", ""), ("status", "unknown")):
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, "source and status"):
                self.prepare(hours=[complement(hours_total="1", **{field: value})])

    def test_per_field_provenance_overrides_shared_status(self):
        _, audit = self.prepare(hours=[complement(hours_total="100", employee_share=".7",
            employee_share_source="Separate survey", employee_share_status="imputed")])
        supplied = audit["row_provenance"][0]["supplied"]
        self.assertEqual(supplied["hours_total"]["status"], "observed")
        self.assertEqual(supplied["employee_share"]["source"], "Separate survey")
        self.assertEqual(supplied["employee_share"]["status"], "imputed")

    def test_employee_share_never_implies_equal_journeys_by_default(self):
        row = self.prepare(hours=[complement(hours_total="170000", employee_share=".7")])[0][0]
        self.assertEqual(row["employees"], 70)
        self.assertIsNone(row["hours_employees"])

    def test_explicit_proportional_policy_is_audited(self):
        rows, audit = self.prepare(hours=[complement(hours_total="170000", employee_share=".7")],
                                  employee_hours_policy="proportional")
        self.assertEqual(rows[0]["hours_employees"], 119000)
        self.assertIn("proportional_policy", rows[0]["labour_status"])
        self.assertIn("equal annual hours", audit["row_provenance"][0]["employee_hours_formula"])

    def test_observed_employee_hours_override_proportional_policy(self):
        row = self.prepare(hours=[complement(hours_total="170000", employee_share=".7",
                    hours_employees="120000")], employee_hours_policy="proportional")[0][0]
        self.assertEqual(row["hours_employees"], 120000)
        self.assertIn("employee_hours_observed", row["labour_status"])

    def test_missing_share_does_not_discard_observed_employee_hours(self):
        row = self.prepare(hours=[complement(hours_total="170000", hours_employees="120000")])[0][0]
        self.assertIsNone(row["employees"])
        self.assertEqual(row["hours_employees"], 120000)

    def test_labour_income_uses_explicit_mixed_fraction_and_not_compensation_over_share(self):
        row = self.prepare(hours=[complement(employee_share=".5")], mixed_income_labour_share=".25")[0][0]
        self.assertEqual(row["labour_income_total"], 3100)
        self.assertNotEqual(row["labour_income_total"], 6000)

    def test_signed_net_mixed_income_is_preserved_without_clipping(self):
        row = self.prepare([node(mixed_income_net="-100")], mixed_income_labour_share=".5")[0][0]
        self.assertEqual(row["labour_income_total"], 2950)

    def test_missing_income_does_not_invalidate_complete_total_hours(self):
        rows, audit = self.prepare([node(compensation_empe="NA")],
                                  [complement(hours_total="170000")], mixed_income_labour_share=".5")
        self.assertIsNone(rows[0]["labour_income_total"])
        self.assertTrue(audit["summary"]["complete"]["hours_total"])
        self.assertFalse(audit["summary"]["complete"]["labour_income_total"])

    def test_explicit_zero_fraction_excludes_missing_mixed_income(self):
        row = self.prepare([node(mixed_income_net="NA")], mixed_income_labour_share="0")[0][0]
        self.assertEqual(row["labour_income_total"], 3000)

    def test_missing_people_keeps_supplied_total_but_cannot_apply_ratio(self):
        direct = self.prepare([node(people="NA")], [complement(hours_total="100")])[0][0]
        ratio = self.prepare([node(people="NA")], [complement(hours_per_person="100")])[0][0]
        self.assertEqual(direct["hours_total"], 100)
        self.assertIsNone(ratio["hours_total"])

    def test_zero_people_never_receive_positive_hours(self):
        row = self.prepare([node(people="0")], [complement(hours_per_person="1700")])[0][0]
        self.assertEqual(row["hours_total"], 0)
        with self.assertRaisesRegex(ValueError, "zero people"):
            self.prepare([node(people="0")], [complement(hours_total="10")])

    def test_incompatible_counts_and_hours_fail_without_clipping(self):
        bad = (dict(employee_share="1.1"), dict(employee_share="-.1"),
               dict(hours_total="10", hours_employees="11"),
               dict(employee_share="0", hours_employees="1"),
               dict(employee_share="1", hours_total="10", hours_employees="9"),
               dict(hours_total="-1"), dict(hours_total="inf"))
        for values in bad:
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.prepare(hours=[complement(**values)])

    def test_fraction_bounds_and_policy_names_fail(self):
        for value in ("-.1", "1.1", "inf"):
            with self.assertRaises(ValueError):
                self.prepare(mixed_income_labour_share=value)
        with self.assertRaises(ValueError):
            self.prepare(employee_hours_policy="implicit")

    def test_duplicate_and_unmatched_keys_fail(self):
        for nodes, hours in (([node(), node()], []),
                ([node()], [complement(), complement()]),
                ([node()], [complement(country="AAA")])):
            with self.subTest(nodes=nodes, hours=hours), self.assertRaises(ValueError):
                self.prepare(nodes, hours)

    def test_year_selection_is_exact_and_audited(self):
        rows, audit = self.prepare(hours=[complement(year="2019", hours_total="999"),
                                          complement(year="2020", hours_total="100")])
        self.assertEqual(rows[0]["hours_total"], 100)
        self.assertEqual(audit["summary"]["ignored_other_year_rows"], 1)
        with self.assertRaises(ValueError):
            self.prepare(hours=[complement(year="2020.5")])
        with self.assertRaises(ValueError):
            self.prepare([node(year="2019")])

    def test_modelled_source_employment_is_not_claimed_as_observed_headcount(self):
        audit = self.prepare()[1]
        self.assertEqual(audit["people_unit"], "gloria_modelled_employment_unit")
        self.assertIn("unspecified", audit["employment_population"])
        self.assertNotIn("actually worked", audit["policies"]["hours_scope"])
        assumptions = {"schema": "wlv-gloria-hours-assumptions/1", "year": 2020,
            "people_unit": "gloria_modelled_employment", "employment_population": "modelled_GLORIA_employment_unspecified_status",
            "operational_source_employment": "fte_proxy", "population_assumption": "FTE proxy; 40 x 52 annual schedule",
            "hours_scope": "modelled_annual_hours", "hours_per_source_employment_unit": 2080}
        rows, audit = self.prepare(hours=[complement(hours_per_person="2080", status="assumed")], hours_metadata=assumptions)
        self.assertEqual(rows[0]["people_total"], 100)
        self.assertEqual(rows[0]["hours_total"], 208000)
        self.assertEqual(audit["policies"]["operational_source_employment"], "fte_proxy")
        self.assertEqual(audit["policies"]["hours_scope"], "modelled_annual_hours")
        for override in ({"year": 2019}, {"schema": "unsupported"}, {"population_assumption": ""}):
            with self.assertRaises(ValueError):
                self.prepare(hours_metadata={**assumptions, **override})
        declared = {**assumptions, "prepare_arguments": {"mixed_income_labour_share": ".5", "employee_hours_policy": "proportional", "year": 2020}}
        self.prepare(hours_metadata=declared, mixed_income_labour_share=".50", employee_hours_policy="proportional")
        with self.assertRaisesRegex(ValueError, "Employee-hours policy differs"):
            self.prepare(hours_metadata=declared, mixed_income_labour_share=".5")
        with self.assertRaisesRegex(ValueError, "Mixed-income labour share differs"):
            self.prepare(hours_metadata=declared, mixed_income_labour_share=".6", employee_hours_policy="proportional")

    @unittest.skipUnless(os.environ.get("WLV_CAMPAIGN_ROOT"), "CLI evidence needs an active campaign")
    def test_cli_utf8_inputs_outputs_and_authenticated_receipt(self):
        scratch = Path(os.environ["WLV_CAMPAIGN_ROOT"]) / "scratch"
        with tempfile.TemporaryDirectory(prefix="gloria-labour-test-", dir=scratch) as folder:
            folder = Path(folder)
            nodes_path, hours_path = folder / "nodes.csv", folder / "hours.csv"
            def save(path, rows):
                with path.open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                    writer.writeheader()
                    writer.writerows(rows)
            save(nodes_path, [node()])
            save(hours_path, [complement(hours_total="170000", source="Estat\u00edstica anual")])
            output = folder / "result"
            self.assertEqual(m.main(["--nodes", str(nodes_path), "--hours", str(hours_path),
                                     "--year", "2020", "--output", str(output)]), 0)
            meta = json.loads((output / "labour.metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["inputs"]["hours.csv"]["sha256"], hashlib.sha256(hours_path.read_bytes()).hexdigest())
            self.assertEqual(meta["inputs"]["nodes.csv"]["sha256"], hashlib.sha256(nodes_path.read_bytes()).hexdigest())
            self.assertEqual(meta["currency"], "USD")
            payload = (output / "labour.csv").read_bytes()
            self.assertEqual(meta["files"]["labour.csv"]["sha256"], hashlib.sha256(payload).hexdigest())
            self.assertEqual(meta["row_provenance"][0]["supplied"]["hours_total"]["source"], "Estat\u00edstica anual")
            rows = list(csv.DictReader(io.StringIO(payload.decode("utf-8"))))
            self.assertEqual(rows[0]["people_total"], "100")
            self.assertEqual(rows[0]["hours_employees"], "")
            self.assertEqual(tuple(rows[0]), m.OUTPUT_FIELDS)
            assumptions_path = folder / "hours.metadata.json"
            assumptions = {"schema": "wlv-gloria-hours-assumptions/1", "year": 2020,
                "people_unit": "gloria_modelled_employment", "employment_population": "modelled_GLORIA_employment_unspecified_status",
                "operational_source_employment": "fte_proxy", "population_assumption": "Hypoth\u00e8se FTE; source unit conflict remains",
                "hours_scope": "modelled_annual_hours", "files": {"hours.csv": {"sha256": hashlib.sha256(hours_path.read_bytes()).hexdigest()}}}
            assumptions_path.write_text(json.dumps(assumptions, ensure_ascii=False), encoding="utf-8")
            explicit = folder / "explicit"
            args = ["--nodes", str(nodes_path), "--hours", str(hours_path), "--hours-metadata", str(assumptions_path),
                    "--year", "2020", "--output", str(explicit)]
            self.assertEqual(m.main(args), 0)
            meta = json.loads((explicit / "labour.metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["hours_assumptions"], assumptions)
            self.assertEqual(meta["inputs"]["hours.metadata.json"]["sha256"], hashlib.sha256(assumptions_path.read_bytes()).hexdigest())
            self.assertEqual(meta["policies"]["operational_source_employment"], "fte_proxy")
            hours_path.write_text(hours_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "assumptions metadata hash"):
                m.main(args)


if __name__ == "__main__":
    unittest.main()
