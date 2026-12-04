"""Audit each new completed GLORIA year once, sequentially and without solves."""
import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
import traceback

for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[name] = "2"

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from export_gloria_wlv import safe_output, write_json
from lib.gloria_source import no_links, sha256

AUDITOR = ROOT / "tests/manual/audit-gloria-annual.py"
# This sole predecessor differs only in fingerprint decimal representation.
# Its original matrix proofs remain immutable; bridge exact operands per year.
FINGERPRINT_PREDECESSOR_SHA256 = "4e9aba77a92504f28aee97348ae2355e788bfcc8e45b94c95a44c4a49e71e86d"
FINGERPRINT_SUCCESSOR_SHA256 = "35395a7f13648f95f2175cef084d9c1a44935b85e912fb472381b4fe55f918f3"
spec = importlib.util.spec_from_file_location("gloria_annual_audit", AUDITOR)
annual = importlib.util.module_from_spec(spec)
spec.loader.exec_module(annual)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def plan_entries(plan, calculation_root, expected):
    require(plan["schema"] == "wlv-gloria-panel-export-plan/1", "Unknown panel plan")
    rows = {}
    for row in plan["annual"]:
        require(isinstance(row["year"], int) and not isinstance(row["year"], bool), "Invalid panel year type")
        year = int(row["year"])
        require(year in expected and year not in rows, "Duplicate or unexpected panel year")
        run = no_links(row["run_path"])
        require(run.is_relative_to(calculation_root), "Panel year is outside selected calculation")
        require(run.parent.name == str(year) and run.parent.parent.name == str(year),
                "Annual run directory year differs")
        prepared = no_links(row["source_metadata_path"]).parent
        rows[year] = {"run": run, "prepared": prepared}
    return rows


def labour_path(run):
    stage = json.loads((run.parent / "native.stage.json").read_text(encoding="utf-8"))
    require(no_links(stage["directory"]) == run, "Native stage directory differs")
    command = stage["command"]
    require(command.count("--labour") == 1, "Ambiguous labour argument in native stage")
    return no_links(command[command.index("--labour") + 1])


def audit_entry(path):
    path = no_links(path)
    result = json.loads(path.read_text(encoding="utf-8"))
    require(result["schema"] == "wlv-gloria-independent-annual-audit/1" and result["passed"] and
            result["source"] == "GLORIA" and result["version"] == "060" and
            result["mask"] == "productive_strict" and result["depreciation"] == "zero" and
            not result["additional_dense_solve"] and not result["native_policy_altered"],
            "Existing audit does not match principal GLORIA scenario")
    current_auditor = sha256(AUDITOR)
    require(result["script_sha256"] == current_auditor or
            (result["script_sha256"] == FINGERPRINT_PREDECESSOR_SHA256 and
             current_auditor == FINGERPRINT_SUCCESSOR_SHA256),
            "Existing audit used a different auditor")
    run = no_links(result["run_directory"])
    require(sha256(run / "annual-native-receipt.json") == result["receipt_sha256"],
            "Audited annual receipt changed")
    for name, digest in result["output_sha256"].items():
        require(sha256(run / name) == digest, "Audited annual output changed")
    bridge = None
    if result["script_sha256"] != current_auditor:
        journal_path = path.parent.parent / "coverage.json"
        require(journal_path.is_file(), "Predecessor audit requires its preserved journal")
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
        matching = [entry for entry in journal["annual"]
                    if no_links(entry["audit_path"]) == path]
        require(len(matching) == 1 and matching[0]["audit_sha256"] == sha256(path),
                "Predecessor annual proof changed from its preserved journal")
        receipt = json.loads((run / "annual-native-receipt.json").read_text(encoding="utf-8"))
        fingerprint = annual.lambda_fingerprint(annual.read_csv(run / "nodes.csv"), run / "nodes.csv")
        require(fingerprint == receipt["numerical_acceptance"]["lambda_fingerprint"],
                "Predecessor fingerprint representation bridge differs")
        bridge = {"predecessor_sha256": result["script_sha256"],
                  "current_auditor_sha256": current_auditor,
                  "scope": "Fingerprint decimal representation only; original numerical proof unchanged",
                  "authenticated_lexemes_match_audited_binary64": True,
                  "original_fingerprint": fingerprint, "matrix_proof_recomputed": False}
    proof = result["checks"]["original_equation"]
    return {"year": int(result["year"]), "passed": True, "audit_path": str(path),
        "audit_sha256": sha256(path), "run_directory": str(run),
        "receipt_sha256": result["receipt_sha256"], "input_sha256": result["input_sha256"],
        "output_sha256": result["output_sha256"], "labour_sha256": result["labour_sha256"],
        "numerical_acceptance_method": result["numerical_acceptance_method"],
        "auditor_sha256": result["script_sha256"], "representation_bridge": bridge,
        "original_equation": proof, "elapsed_seconds": result["elapsed_seconds"]}


def coverage(expected, entries, plan_path, status="running"):
    verified = sorted(entries)
    return {"schema": "wlv-gloria-independent-series-audit/1", "status": status,
        "passed": status == "complete", "source": "GLORIA", "version": "060",
        "mask": "productive_strict", "depreciation": "zero", "threads": 2,
        "additional_dense_solve": False, "native_policy_altered": False,
        "expected_years": sorted(expected), "verified_years": verified,
        "pending_years": sorted(expected - set(verified)), "verified_count": len(verified),
        "expected_count": len(expected), "annual": [entries[year] for year in verified],
        "panel_plan_path": str(plan_path), "panel_plan_sha256": sha256(plan_path) if plan_path.is_file() else None,
        "auditor_sha256": sha256(AUDITOR), "series_script_sha256": sha256(Path(__file__)),
        "annual_auditor_sha256_counts": {digest: sum(entry["auditor_sha256"] == digest for entry in entries.values())
            for digest in sorted({entry["auditor_sha256"] for entry in entries.values()})},
        "updated_utc": datetime.now(timezone.utc).isoformat()}


def atomic_json(path, value):
    temporary = path.with_name(path.name + ".tmp")
    write_json(temporary, value)
    os.replace(temporary, path)


def read_plan(path):
    # The source controller writes a very small JSON plan directly. A reader
    # can meet that write; retry only that transient serialization state.
    for attempt in range(3):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            if attempt == 2:
                raise
            time.sleep(0.1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--calculation-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed-audit", type=Path, action="append", default=[])
    parser.add_argument("--first-year", type=int, default=1990)
    parser.add_argument("--last-year", type=int, default=2029)
    parser.add_argument("--poll-seconds", type=float, default=20)
    parser.add_argument("--block-columns", type=int, default=128)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--wait-for-plan", action="store_true",
                        help="Wait for the selected calculation to replace an older panel plan")
    args = parser.parse_args()
    require(args.first_year <= args.last_year and 0 < args.poll_seconds <= 60, "Invalid coverage/wait")
    output = no_links(args.output)
    # An auditor can resume its own verified journal; source exporters cannot
    # overwrite nonempty outputs. Reuse the campaign/ancestor guards only.
    safe_output(output / ".audit-resume-path-validation")
    require(output != no_links(os.environ["WLV_CAMPAIGN_ROOT"]) and
            (not output.exists() or output.is_dir()), "Unsafe audit output directory")
    output.mkdir(parents=True, exist_ok=True)
    plan_path, calculation_root = no_links(args.plan), no_links(args.calculation_root)
    expected = set(range(args.first_year, args.last_year + 1))
    entries = {}
    existing = [*args.seed_audit, *sorted(output.glob("*/audit.json"))]
    for path in existing:
        entry = audit_entry(path)
        require(entry["year"] in expected, "Existing audit outside requested years")
        if entry["year"] in entries:
            require(entries[entry["year"]]["receipt_sha256"] == entry["receipt_sha256"],
                    "Different receipts supplied for the same audit year")
        entries[entry["year"]] = entry
    current_year = None
    try:
        while True:
            if args.wait_for_plan and not entries and not plan_path.is_file():
                print("Waiting for the selected calculation's first panel plan.", flush=True)
                if args.once:
                    return
                time.sleep(args.poll_seconds)
                continue
            plan = read_plan(plan_path)
            if args.wait_for_plan and plan.get("annual") and not entries and any(
                    not no_links(row["run_path"]).is_relative_to(calculation_root) for row in plan["annual"]):
                print("Waiting for the selected calculation's first panel plan.", flush=True)
                if args.once:
                    return
                time.sleep(args.poll_seconds)
                continue
            rows = plan_entries(plan, calculation_root, expected)
            for year, entry in entries.items():
                require(year in rows and no_links(entry["run_directory"]) == rows[year]["run"],
                        "Audited year disappeared or changed in panel plan")
                require(sha256(rows[year]["run"] / "annual-native-receipt.json") == entry["receipt_sha256"],
                        "Audited annual receipt changed")
            for year in sorted(set(rows) - set(entries)):
                current_year = year
                row = rows[year]
                print(f"Auditing real GLORIA {year}; no additional solve.", flush=True)
                result = annual.audit(row["prepared"], row["run"], labour_path(row["run"]),
                    args.block_columns, progress=lambda message: print(f"{year}: {message}", flush=True))
                destination = output / str(year)
                destination.mkdir(exist_ok=True)
                audit_path = destination / "audit.json"
                write_json(audit_path, result)
                entries[year] = audit_entry(audit_path)
                atomic_json(output / "coverage.json", coverage(expected, entries, plan_path))
                print(f"Passed {year}; {len(entries)}/{len(expected)} years independently audited.", flush=True)
                current_year = None
            complete = set(entries) == expected
            atomic_json(output / "coverage.json", coverage(expected, entries, plan_path,
                        "complete" if complete else "running"))
            if complete or args.once:
                return
            time.sleep(args.poll_seconds)
    except Exception as error:
        atomic_json(output / "failure.json", {"schema": "wlv-gloria-independent-series-failure/1",
            "year": current_year, "error": str(error), "traceback": traceback.format_exc(),
            "completed_years": sorted(entries), "utc": datetime.now(timezone.utc).isoformat()})
        atomic_json(output / "coverage.json", coverage(expected, entries, plan_path, "failed"))
        raise


if __name__ == "__main__":
    main()
