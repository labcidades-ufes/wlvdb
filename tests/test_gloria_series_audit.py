import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gloria_series_audit", ROOT / "tests/manual/audit-gloria-series.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class GloriaSeriesAuditTests(unittest.TestCase):
    def plan(self, year=1990, calculation="zero-exact"):
        return {"schema": "wlv-gloria-panel-export-plan/1", "annual": [{"year": year,
            "run_path": str(ROOT / "temp/fixture/results" / calculation / str(year) / str(year) / "native-001"),
            "source_metadata_path": str(ROOT / "temp/fixture/results/prepared/metadata.json")} ]}

    def test_accepts_only_selected_calculation_year_axis(self):
        root = module.no_links(ROOT / "temp/fixture/results/zero-exact")
        rows = module.plan_entries(self.plan(), root, {1990, 1991})
        self.assertEqual(set(rows), {1990})
        self.assertEqual(rows[1990]["run"].name, "native-001")

    def test_superseded_calculation_cannot_enter_audit_coverage(self):
        root = module.no_links(ROOT / "temp/fixture/results/zero-exact")
        with self.assertRaisesRegex(ValueError, "outside selected calculation"):
            module.plan_entries(self.plan(calculation="zero-certified"), root, {1990})

    def test_duplicate_or_unrequested_year_cannot_be_counted(self):
        root = module.no_links(ROOT / "temp/fixture/results/zero-exact")
        plan = self.plan(); plan["annual"].append(plan["annual"][0])
        with self.assertRaisesRegex(ValueError, "Duplicate or unexpected"):
            module.plan_entries(plan, root, {1990})
        with self.assertRaisesRegex(ValueError, "Duplicate or unexpected"):
            module.plan_entries(self.plan(year=1989), root, {1990})

    def test_unknown_auditor_cannot_use_the_predecessor_bridge(self):
        if "WLV_CAMPAIGN_ROOT" not in os.environ:
            self.skipTest("Active campaign is required")
        destination = module.safe_output(Path(os.environ["TMPDIR"]) /
                                         ("gloria-export-test-" + uuid.uuid4().hex))
        destination.mkdir()
        try:
            path = destination / "audit.json"
            path.write_text(json.dumps({"schema": "wlv-gloria-independent-annual-audit/1",
                "passed": True, "source": "GLORIA", "version": "060", "mask": "productive_strict",
                "depreciation": "zero", "additional_dense_solve": False,
                "native_policy_altered": False, "script_sha256": "0" * 64}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "different auditor"):
                module.audit_entry(path)
            predecessor = json.loads(path.read_text(encoding="utf-8"))
            predecessor["script_sha256"] = module.FINGERPRINT_PREDECESSOR_SHA256
            path.write_text(json.dumps(predecessor), encoding="utf-8")
            with patch.object(module, "sha256", return_value="f" * 64):
                with self.assertRaisesRegex(ValueError, "different auditor"):
                    module.audit_entry(path)
        finally:
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                str(ROOT / "tests/remove_gloria_fixture.ps1"), "-LiteralPath", str(destination),
                "-CampaignRoot", os.environ["WLV_CAMPAIGN_ROOT"]], check=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_startup_wait_handles_archived_plan_and_nonempty_own_journal(self):
        if "WLV_CAMPAIGN_ROOT" not in os.environ:
            self.skipTest("Active campaign is required for the monitor startup fixture")
        destination = module.safe_output(Path(os.environ["TMPDIR"]) /
                                         ("gloria-export-test-" + uuid.uuid4().hex))
        destination.mkdir()
        try:
            evidence = destination / "startup-evidence.txt"
            evidence.write_text("Preserved startup evidence", encoding="utf-8")
            result = subprocess.run([sys.executable, str(ROOT / "tests/manual/audit-gloria-series.py"),
                "--plan", str(destination / "not-published-yet.json"),
                "--calculation-root", str(destination / "zero-structural"),
                "--output", str(destination), "--wait-for-plan", "--once"],
                capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Waiting for the selected calculation", result.stdout)
            self.assertEqual(evidence.read_text(encoding="utf-8"), "Preserved startup evidence")
            self.assertFalse((destination / "failure.json").exists())
        finally:
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                str(ROOT / "tests/remove_gloria_fixture.ps1"), "-LiteralPath", str(destination),
                "-CampaignRoot", os.environ["WLV_CAMPAIGN_ROOT"]], check=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)


if __name__ == "__main__":
    unittest.main()
