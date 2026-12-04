"""Derive a small delivery manifest from completed proofs; no model arithmetic."""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser()
parser.add_argument("--coverage", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()

def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))

def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def descriptor(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": sha(path), "bytes": path.stat().st_size}

coverage = read(args.coverage)
assert coverage["passed"] and coverage["status"] == "complete"
assert coverage["verified_years"] == list(range(1990, 2030))
assert coverage["verified_count"] == coverage["expected_count"] == 40
assert not coverage["additional_dense_solve"] and not coverage["native_policy_altered"]
manifest, receipts, totals, certificates = [], [], [], []
runtime = None
for row in coverage["annual"]:
    run = Path(row["run_directory"])
    receipt_path = run / "annual-native-receipt.json"
    assert sha(receipt_path) == row["receipt_sha256"]
    audit = read(row["audit_path"])
    assert sha(row["audit_path"]) == row["audit_sha256"]
    receipt, total = read(receipt_path), read(run / "totals.json")
    certificate = read(run / "numerical-certificate.json")
    execution_path = run.parents[1] / "execution.json"
    execution = read(execution_path)
    if runtime is None:
        runtime = execution["runtime_provenance"]
    assert execution["runtime_provenance"] == runtime
    assert receipt["depreciation"] == "zero" and receipt["source_cfc"]["signs_preserved"]
    assert receipt["cfc_used"]["zero_flow"] and receipt["cfc_used"]["total_usd"] == 0
    assert total["capital_stock_available"] is False and total["profit_rate"] is None
    with (run / "income_coverage.csv").open(encoding="utf-8", newline="") as stream:
        world = [r for r in csv.DictReader(stream) if r["country"] == "WORLD"]
    manifest.append({"year": row["year"], "receipt": descriptor(receipt_path),
        "audit": {"path": row["audit_path"], "sha256": row["audit_sha256"],
                  "auditor_sha256": row["auditor_sha256"]},
        "prepared_metadata": {"path": str(Path(audit["input_directory"]) / "metadata.json"),
                              "sha256": row["input_sha256"]["metadata.json"]},
        "labour": {"path": receipt["labour_path"], "sha256": receipt["labour_sha256"],
                   "metadata_path": receipt["labour_metadata_path"],
                   "metadata_sha256": receipt["labour_metadata_sha256"]},
        "execution": descriptor(execution_path),
        "world_rate_status": [{key: r[key] for key in
            ("population", "coverage_complete", "covered_nodes", "scope_nodes", "status")}
            for r in world]})
    receipts.append(receipt); totals.append(total); certificates.append(certificate)
first_labour = read(receipts[0]["labour_metadata_path"])
worst = max(coverage["annual"], key=lambda row: row["original_equation"]["relative_to_exact_original_solution_bound"])
changes = [{"year": row["year"], **certificate["structural_zero_reconstruction"]}
    for row, certificate in zip(coverage["annual"], certificates)
    if certificate["structural_zero_reconstruction"]["changed_components"]]
assert all(r["code_sha256"] == receipts[0]["code_sha256"] for r in receipts)
result = {"schema": "wlv-gloria-independent-delivery-summary/1", "passed": True,
    "source": "GLORIA", "version": "060", "years": coverage["verified_years"], "year_count": 40,
    "historical_modelled_years": [1990, 2023], "source_projection_years": [2024, 2029],
    "scenario": {"depreciation": "zero", "mask": "productive_strict", "currency": "USD",
        "labour_unit": "hour", "operational_source_employment": "fte_proxy",
        "annual_hours_per_source_unit": first_labour["hours_assumptions"]["hours_per_source_employment_unit"],
        "people_unit": first_labour["people_unit"], "labour_policies": first_labour["policies"]},
    "coverage": descriptor(args.coverage), "auditor_versions": coverage["annual_auditor_sha256_counts"],
    "numerical_certificate": {"norm": worst["original_equation"]["norm"], "budget": 1e-8,
        "maximum_independent_original_relative_bound": worst["original_equation"]["relative_to_exact_original_solution_bound"],
        "maximum_bound_year": worst["year"], "original_native_gate_passed_count":
            sum(r["numerical_acceptance"]["original_gate_passed"] for r in receipts),
        "scaled_native_certificate_passed_count": sum(r["numerical_acceptance"]["scaled_native_certificate_passed"] for r in receipts),
        "methods": sorted({r["numerical_acceptance"]["method"] for r in receipts}),
        "structural_reconstructions": changes, "additional_dense_solve": False},
    "capital": {"source_signed_cfc_preserved_years": 40, "used_cfc_exactly_zero_years": 40,
        "capital_stock_available_years": 0, "profit_rate_available_years": 0},
    "world_rates": {"employee_NA_years": sum(t["employee_surplus_rate"] is None for t in totals),
        "all_worker_NA_years": sum(t["all_worker_surplus_rate"] is None for t in totals),
        "policy": "Integral economic coverage; source zeros/incompatible operands and signed labour income are preserved"},
    "provenance": {"native_code_sha256": receipts[0]["code_sha256"], "runtime": runtime,
        "classification": descriptor(ROOT / "config/concordances/gloria060-productive.csv"),
        "labour_policy": descriptor(ROOT / "config/contracts/gloria060-labour-policy.json"),
        "fingerprint_bridge": descriptor(args.coverage.parent.parent.parent / "fingerprint-bridge-26-03/bridge.json"),
        "fingerprint_resolution": descriptor(args.coverage.parent.parent.parent / "real-series/history/audit-2011-fingerprint-resolution.json"),
        "summary_generator": descriptor(Path(__file__))},
    "annual_manifest": manifest, "matrix_calculations_repeated": False,
    "created_utc": datetime.now(timezone.utc).isoformat()}
payload = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
assert not args.output.exists()
args.output.write_text(payload, encoding="utf-8")
assert args.output.read_text(encoding="utf-8") == payload
print(json.dumps({"passed": True, "output": str(args.output.resolve()), "sha256": sha(args.output),
                  "bytes": args.output.stat().st_size, "year_count": 40}))
