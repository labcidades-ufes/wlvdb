"""Authenticate completed annual payloads and the sole auditor predecessor."""
import argparse
import difflib
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("gloria_series_bridge", ROOT / "tests/manual/audit-gloria-series.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
parser = argparse.ArgumentParser()
parser.add_argument("--calculation-root", type=Path, required=True)
parser.add_argument("--audits", type=Path, required=True)
parser.add_argument("--predecessor", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
output = module.safe_output(args.output)
output.mkdir(parents=True, exist_ok=True)
assert module.sha256(args.predecessor) == module.FINGERPRINT_PREDECESSOR_SHA256
assert module.sha256(module.AUDITOR) == module.FINGERPRINT_SUCCESSOR_SHA256
years = []
for path in sorted(args.calculation_root.glob("*/*/native-001/annual-native-receipt.json")):
    receipt = json.loads(path.read_text(encoding="utf-8"))
    run = path.parent
    for name, digest in receipt["files"].items():
        assert module.sha256(run / name) == digest, (receipt["year"], name)
    frame = module.annual.read_csv(run / "nodes.csv")
    fingerprint = module.annual.lambda_fingerprint(frame, run / "nodes.csv")
    envelope = json.loads((run / "numerical-certificate.json").read_text(encoding="utf-8"))
    assert fingerprint == receipt["numerical_acceptance"]["lambda_fingerprint"] == envelope["lambda_fingerprint"]
    years.append({"year": receipt["year"], "receipt_sha256": module.sha256(path),
                  "all_output_hashes_verified": True, "lexical_binary64_binding_verified": True,
                  "original_fingerprint": fingerprint})
previous = [module.audit_entry(path) for path in sorted(args.audits.glob("*/audit.json"))]
diff = "".join(difflib.unified_diff(args.predecessor.read_text(encoding="utf-8").splitlines(True),
    module.AUDITOR.read_text(encoding="utf-8").splitlines(True), fromfile="auditor-before", tofile="auditor-after"))
(output / "representation-only.diff").write_text(diff, encoding="utf-8")
result = {"schema": "wlv-gloria-auditor-representation-bridge/1", "passed": True,
          "predecessor_sha256": module.sha256(args.predecessor),
          "current_auditor_sha256": module.sha256(module.AUDITOR),
          "current_monitor_sha256": module.sha256(ROOT / "tests/manual/audit-gloria-series.py"),
          "scope": "Fingerprint decimal representation; all numerical equations and budgets unchanged",
          "completed_year_count": len(years), "completed_years": years,
          "predecessor_audit_count": len(previous), "preserved_audits": previous,
          "additional_dense_solve": False, "original_matrix_proofs_recomputed": False,
          "diff_sha256": module.sha256(output / "representation-only.diff")}
module.write_json(output / "bridge.json", result)
print(json.dumps({"passed": True, "completed_year_count": len(years),
                  "predecessor_audit_count": len(previous), "bridge": str(output / "bridge.json")}))
