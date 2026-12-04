import copy
import csv
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_gloria_classification as api


class GloriaClassificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with (ROOT / "config/concordances/gloria060-productive.csv").open(encoding="utf-8", newline="") as stream:
            cls.rows = list(csv.DictReader(stream))
        cls.by_id = {row["sector"]: row for row in cls.rows}

    def test_promoted_boundary_covers_exact_source_axes_and_conservative_mixed_cells(self):
        api.validate(self.rows)
        self.assertEqual(len(self.rows), 120)
        self.assertEqual(sum(int(row["productive_strict"]) for row in self.rows), 111)
        self.assertEqual(sum(int(row["productive_broad"]) for row in self.rows), 113)
        self.assertEqual([row["sector"] for row in self.rows if row["productive_strict"] != row["productive_broad"]], ["114", "120"])
        self.assertEqual(self.by_id["120"]["isic_sections"], "S|T")
        self.assertEqual(self.by_id["120"]["wiod16_members"], "R_S|T")

    def test_inherited_flags_match_registry_without_inventing_internal_allocations(self):
        registry = api.read_wiod()
        for row in self.rows:
            values = [registry[member] for member in row["wiod16_members"].split("|")]
            self.assertEqual(int(row["productive_strict"]), min(values))
            self.assertEqual(int(row["productive_broad"]), max(values))
            self.assertIn(api.README_SHA256, row["provenance"])
            self.assertIn(api.sha256(api.WIOD_PATH), row["provenance"])

    def test_service_refinements_disclose_semantic_hypotheses_and_known_exclusions(self):
        for sector, member in {"101": "H49", "102": "H49", "103": "H49", "104": "H50",
                               "105": "H51", "106": "H52", "107": "H53", "109": "J58",
                               "110": "J61", "111": "J62_J63"}.items():
            row = self.by_id[sector]
            self.assertEqual(row["wiod16_members"], member)
            self.assertEqual(row["boundary_status"], "label_refined_hypothesis")
            self.assertIn("somente a seção", row["rationale"])
        for sector in ("100", "109", "110", "112", "113", "115", "116"):
            self.assertEqual(self.by_id[sector]["productive_strict"], "0")
        for sector in ("108", "111", "117", "118", "119"):
            self.assertEqual(self.by_id[sector]["productive_strict"], "1")

    def test_utf8_is_preserved_and_missing_duplicate_or_invalid_policy_is_rejected(self):
        self.assertIn("Incidência", self.rows[0]["rationale"])
        self.assertNotIn("\ufffd", str(self.rows))
        for rows in (self.rows[:-1], self.rows + [self.rows[0]]):
            with self.assertRaises(ValueError):
                api.validate(rows)
        invalid = copy.deepcopy(self.rows); invalid[113]["productive_strict"] = "1"
        with self.assertRaises(ValueError):
            api.validate(invalid)
        invalid = copy.deepcopy(self.rows); invalid[0]["productive_broad"] = "0"
        with self.assertRaises(ValueError):
            api.validate(invalid)

    def test_source_pin_rejects_changed_workbook_before_parsing(self):
        with tempfile.TemporaryDirectory(prefix="gloria-classification-") as directory:
            path = Path(directory) / "changed.xlsx"
            path.write_bytes(b"a changed source is not the pinned official workbook")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                api.read_readme(path)

    def test_rebuild_from_promoted_official_incidence_is_deterministic(self):
        records = [dict(sector=row["sector"], label=row["label"],
                        sections=tuple(row["isic_sections"].split("|"))) for row in self.rows]
        self.assertEqual(api.classify(records, api.read_wiod(), api.README_SHA256, api.sha256(api.WIOD_PATH)), self.rows)
        records[108]["label"] = "Changed Publishing label"
        with self.assertRaisesRegex(ValueError, "Label refinement"):
            api.classify(records, api.read_wiod(), api.README_SHA256, api.sha256(api.WIOD_PATH))


if __name__ == "__main__":
    unittest.main()
