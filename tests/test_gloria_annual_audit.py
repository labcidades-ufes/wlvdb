"""Regression proof for the independent auditor using a completed tiny fixture.

Create it with tests/manual/check-gloria-pipeline.py in the active campaign.
Real source datasets are never copied or mutated by this suite.
"""
import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
import uuid

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from export_gloria_wlv import safe_output
from lib.gloria_source import sha256

spec = importlib.util.spec_from_file_location("gloria_audit", ROOT / "tests/manual/audit-gloria-annual.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class GloriaOriginalCertificateAuditTests(unittest.TestCase):
    def fixture(self):
        x = np.array([1e-6, 1e6])
        b = np.array([[0.2, 0.15], [0.05, 0.1]])
        a = b * x[:, None] / x[None, :]
        direct = np.array([2., 3.])
        candidate = np.linalg.solve(np.eye(2) - b.T, direct * x) / x
        magnitude = candidate + a.T @ candidate + direct
        rhs = magnitude + np.max(magnitude) * np.finfo(float).eps
        witness = np.linalg.solve(np.eye(2) - b.T, x * rhs) / x
        return a, direct, candidate, witness

    def test_original_guard_accepts_reconstructed_solution_in_original_units(self):
        a, direct, candidate, witness = self.fixture()
        residual, slack = module.guarded_original_block(a, direct, candidate, witness, candidate, witness)
        result = module.guarded_original_finish(residual, slack, candidate, witness)
        self.assertLessEqual(result["relative_to_exact_original_solution_bound"], 1e-8)
        self.assertTrue(result["original_guarded_certificate_independently_recomputed"])

    def test_wrong_candidate_fails_guard_without_a_condition_number(self):
        a, direct, candidate, witness = self.fixture()
        candidate *= 2
        residual, slack = module.guarded_original_block(a, direct, candidate, witness, candidate, witness)
        with self.assertRaisesRegex(ValueError, "Original-equation residual fails"):
            module.guarded_original_finish(residual, slack, candidate, witness)

    def test_witness_in_scaled_coordinates_is_not_an_original_certificate(self):
        a, direct, candidate, witness = self.fixture()
        wrong = witness * np.array([1e-6, 1e6])
        with self.assertRaisesRegex(ValueError, "guarded witness slack"):
            module.guarded_original_block(a, direct, candidate, wrong, candidate, wrong)


class GloriaAnnualAuditTests(unittest.TestCase):
    def setUp(self):
        campaign = Path(os.environ["WLV_CAMPAIGN_ROOT"])
        fixture = Path(os.environ.get("WLV_GLORIA_AUDIT_FIXTURE",
            str(campaign / "results/fixture-openblas-csv17-01")))
        if not (fixture / "proof.json").is_file():
            self.skipTest("Create an authenticated synthetic pipeline fixture first")
        proof = json.loads((fixture / "proof.json").read_text(encoding="utf-8"))
        self.assertFalse(proof["actual_gloria_execution"])
        source = fixture / "runs/gfcf_positive_cfc"
        self.assertLess(sum(path.stat().st_size for folder in
            (fixture / "prepared", fixture / "labour", source)
            for path in folder.rglob("*") if path.is_file()), 20 * 1024 * 1024)
        self.root = safe_output(Path(os.environ["TMPDIR"]) / ("gloria-export-test-" + uuid.uuid4().hex))
        self.root.mkdir()
        self.addCleanup(self.remove_fixture)
        for name, origin in (("prepared", fixture / "prepared"),
                             ("labour", fixture / "labour"), ("run", source)):
            shutil.copytree(origin, self.root / name)
        receipt_path = self.root / "run/annual-native-receipt.json"
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if "labour_path" in receipt:
            receipt["labour_path"] = str(self.root / "labour/labour.csv")
            receipt["labour_metadata_path"] = str(self.root / "labour/labour.metadata.json")
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")

    def remove_fixture(self):
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
            str(ROOT / "tests/remove_gloria_fixture.ps1"), "-LiteralPath", str(self.root),
            "-CampaignRoot", os.environ["WLV_CAMPAIGN_ROOT"]], check=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def audit(self):
        return module.audit(self.root / "prepared", self.root / "run",
            self.root / "labour/labour.csv", block_columns=2, progress=lambda message: None)

    def test_original_equation_and_accounting_outputs_pass_without_dense_solve(self):
        result = self.audit()
        self.assertTrue(result["passed"])
        self.assertFalse(result["additional_dense_solve"])
        self.assertFalse(result["native_policy_altered"])
        self.assertTrue(result["checks"]["original_equation"]["passed"])

    def fingerprint_fixture(self):
        path = self.root / "fingerprint.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["country", "sector", "lambda_hours_per_usd"])
            writer.writerow(["SGP", "24", "4.3990097215045147e-09"])
        return path, module.read_csv(path)

    def test_literal_r_payload_matches_same_double_without_python_reprinting(self):
        path, frame = self.fingerprint_fixture()
        value = float.fromhex("0x1.2e4c328ae5aa7p-28")
        self.assertEqual(frame.lambda_hours_per_usd.iloc[0].hex(), value.hex())
        expected = hashlib.md5(b"SGP :: 24\t4.3990097215045147e-09").hexdigest()
        self.assertNotEqual(module.lambda_fingerprint(frame), expected)
        self.assertEqual(module.lambda_fingerprint(frame, path), expected)

    def test_literal_payload_cannot_certify_a_different_double(self):
        path, frame = self.fingerprint_fixture()
        frame.loc[0, "lambda_hours_per_usd"] = np.nextafter(frame.lambda_hours_per_usd.iloc[0], np.inf)
        with self.assertRaisesRegex(ValueError, "binary64 bits"):
            module.lambda_fingerprint(frame, path)

    def test_changed_output_is_rejected_before_equation(self):
        path = self.root / "run/nodes.csv"
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "Annual output changed: nodes.csv"):
            self.audit()

    def test_wrong_rehashed_lambda_is_rejected_by_independent_equation(self):
        path = self.root / "run/nodes.csv"
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            fields, rows = reader.fieldnames, list(reader)
        for row in rows:
            for field in ("lambda_hours_per_usd", "gross_output_hours", "depreciation_embodied_hours"):
                row[field] = repr(2 * float(row[field]))
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        receipt_path = self.root / "run/annual-native-receipt.json"
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        receipt["files"]["nodes.csv"] = sha256(path)
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Original-equation residual fails"):
            self.audit()


if __name__ == "__main__":
    unittest.main()
