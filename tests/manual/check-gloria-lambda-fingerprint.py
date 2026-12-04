"""Compare persisted RDS doubles with CSV parsers and decimal payloads."""
import argparse
import csv
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

parser = argparse.ArgumentParser()
parser.add_argument("run", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()
with (args.run / "nodes.csv").open(encoding="utf-8", newline="") as stream:
    rows = list(csv.DictReader(stream))
expected = np.fromfile(args.output / "lambda-rds.bin", dtype="<f8")
exact_r = np.fromfile(args.output / "lambda-csv-exact.bin", dtype="<f8")
builtin = np.array([float(row["lambda_hours_per_usd"]) for row in rows], dtype=np.float64)
pandas = pd.read_csv(args.run / "nodes.csv", float_precision="round_trip").lambda_hours_per_usd.to_numpy()
r_payload = (args.output / "lambda-r-payload.txt").read_bytes()
r_lines = r_payload.decode("utf-8").split("\n")
python_lines = [f"{row['country']} :: {row['sector']}\t{value:.17g}" for row, value in zip(rows, builtin)]
lexical_lines = [f"{row['country']} :: {row['sector']}\t{row['lambda_hours_per_usd']}" for row in rows]
bit_counts = {name: int(np.count_nonzero(value.view(np.uint64) != expected.view(np.uint64)))
              for name, value in [("exact_r", exact_r), ("builtin", builtin), ("pandas", pandas)]}
different = [i for i, (a, b) in enumerate(zip(r_lines, python_lines)) if a != b]
samples = [{"country": rows[i]["country"], "sector": rows[i]["sector"],
            "csv_token": rows[i]["lambda_hours_per_usd"],
            "r_payload": r_lines[i], "python_payload": python_lines[i],
            "double_bits": hex(int(expected.view(np.uint64)[i])),
            "exact_decimal": str(Decimal.from_float(float(expected[i])))} for i in different[:20]]
envelope = json.loads((args.run / "numerical-certificate.json").read_text(encoding="utf-8"))
result = {"nodes": len(rows), "bit_differences_against_rds": bit_counts,
          "r_payload_fingerprint": hashlib.md5(r_payload).hexdigest(),
          "python_fingerprint": hashlib.md5("\n".join(python_lines).encode("utf-8")).hexdigest(),
          "lexical_fingerprint": hashlib.md5("\n".join(lexical_lines).encode("utf-8")).hexdigest(),
          "expected_fingerprint": envelope["lambda_fingerprint"],
          "different_formatted_coordinates": len(different), "samples": samples,
          "additional_dense_solve": False}
(args.output / "python-diagnostic.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result, ensure_ascii=False, indent=2))
