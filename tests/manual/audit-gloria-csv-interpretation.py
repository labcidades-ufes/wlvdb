"""Compare source decimal tokens with actual R conversion, without model solves."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from export_gloria_wlv import safe_output, write_json
from lib.gloria_source import sha256


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--labour", type=Path, required=True)
    parser.add_argument("--rscript", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = safe_output(args.output)
    output.mkdir(parents=True, exist_ok=True)
    script = ROOT / "tests/manual/check-gloria-csv-interpretation.R"
    subprocess.run([str(args.rscript), str(script), str(args.input), str(args.labour),
        *[str(output / f"{engine}-{kind}.csv") for engine in ("base", "readr", "json", "exact")
          for kind in ("nodes", "labour")]], cwd=ROOT, check=True)
    results = {}
    for kind, source in (("nodes", args.input / "nodes.csv"), ("labour", args.labour)):
        frame = pd.read_csv(source, dtype={"country": str, "sector": str}, float_precision="round_trip")
        for engine in ("base", "readr", "json", "exact"):
            destination = output / f"{engine}-{kind}.csv"
            recovered = pd.read_csv(destination, dtype={"country": str, "sector": str},
                                    float_precision="round_trip")
            differences = []
            for field in frame.select_dtypes(include="number").columns:
                left, right = frame[field].to_numpy(), recovered[field].to_numpy()
                unequal = (left != right) & ~(np.isnan(left) & np.isnan(right))
                for index in np.flatnonzero(unequal):
                    differences.append({"country": frame.country.iloc[index],
                        "sector": frame.sector.iloc[index], "field": field,
                        "source": float(left[index]), "interpreted": float(right[index]),
                        "source_hex": float(left[index]).hex(),
                        "interpreted_hex": float(right[index]).hex()})
            results[f"{engine}/{kind}"] = {"difference_count": len(differences),
                "binary64_identical": not differences, "differences": differences,
                "source_path": str(source.resolve()), "source_sha256": sha256(source),
                "interpreted_path": str(destination.resolve()), "interpreted_sha256": sha256(destination)}
    result = {"schema": "wlv-gloria-csv-interpretation-audit/1", "model_solve": False,
        "source_flows_changed": False, "results": results, "scripts": {
            str(script.resolve()): sha256(script), str(Path(__file__).resolve()): sha256(Path(__file__)),
            str((ROOT / "scripts/run_gloria_year.R").resolve()): sha256(ROOT / "scripts/run_gloria_year.R")},
        "rscript_path": str(args.rscript.resolve()), "rscript_sha256": sha256(args.rscript)}
    write_json(output / "audit.json", result)
    print(json.dumps({name: row["difference_count"] for name, row in results.items()}))


if __name__ == "__main__":
    main()
