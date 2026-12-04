"""Exact rational oracle for the reduced original-system R certificate proof."""

import argparse
from decimal import Decimal, localcontext
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from export_gloria_wlv import write_json
from lib.gloria_source import no_links


def binary64(token):
    return Fraction.from_float(float(token))


def decimal(value):
    with localcontext() as context:
        context.prec = 100
        return str(Decimal(value.numerator) / Decimal(value.denominator))


def solve(matrix, rhs):
    """Exact rational Gaussian elimination with nonzero pivoting."""
    n = len(rhs)
    augmented = [list(row) + [rhs[i]] for i, row in enumerate(matrix)]
    for column in range(n):
        pivot = next(row for row in range(column, n) if augmented[row][column])
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        divisor = augmented[column][column]
        augmented[column] = [value / divisor for value in augmented[column]]
        for row in range(n):
            if row != column:
                factor = augmented[row][column]
                augmented[row] = [left - factor * right
                                  for left, right in zip(augmented[row], augmented[column])]
    return [row[-1] for row in augmented]


def check(output):
    output = no_links(output)
    campaign = no_links(Path(os.environ["WLV_CAMPAIGN_ROOT"]))
    if not output.is_relative_to(campaign) or output == campaign:
        raise ValueError("Proof output must stay within the active campaign")
    reference_path = output / "binary64-inputs.json"
    proof_path = output / "proof.json"
    data = json.loads(reference_path.read_text(encoding="utf-8"))
    proof = json.loads(proof_path.read_text(encoding="utf-8"))
    n = data["n"]
    if n > 16:
        raise ValueError("This exact rational oracle is restricted to reduced proofs")
    matrices = {}
    for name in ("A", "Braw"):
        matrices[name] = [[binary64(data[f"{name}_column_major"][j * n + i])
                           for j in range(n)] for i in range(n)]
    A, B = matrices["A"], matrices["Braw"]
    x, h, l, candidate, witness, bounds = [list(map(binary64, data[name])) for name in
        ("x", "h", "l", "lambda_candidate", "witness_original", "original_component_error_bounds")]
    exact = solve([[Fraction(i == j) - A[j][i] for j in range(n)] for i in range(n)], l)
    errors = [abs(candidate[i] - exact[i]) for i in range(n)]
    assert all(errors[i] <= bounds[i] for i in range(n))
    slack = [witness[i] - sum(A[j][i] * witness[j] for j in range(n)) for i in range(n)]
    assert min(slack) > 0
    norm_error = max(errors) / max(map(abs, exact))
    certificate_upper = binary64(proof["original_error_relative_to_exact_solution_bound"])
    assert norm_error <= certificate_upper
    similarity_differences = [abs(B[i][j] - A[i][j] * x[j] / x[i])
                              for i in range(n) for j in range(n)]
    rhs_differences = [abs(h[i] - x[i] * l[i]) for i in range(n)]
    assert max(similarity_differences) > 0
    assert max(rhs_differences) > 0
    sha256 = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    receipt = {
        "schema": "wlv-gloria-original-exact-rational-reference/1",
        "arithmetic": "Exact fractions of supplied binary64 inputs; decimal strings rounded at 100 digits for display only",
        "supplied_binary64_inputs_treated_exactly": True,
        "input_sha256": sha256(reference_path), "r_proof_sha256": sha256(proof_path),
        "oracle_sha256": sha256(Path(__file__)), "actual_annual_execution": False,
        "all_original_component_errors_within_guarded_bound": True,
        "original_component_absolute_errors": list(map(decimal, errors)),
        "actual_normwise_relative_error_to_exact_original_solution": decimal(norm_error),
        "certified_normwise_relative_error_to_exact_original_solution": decimal(certificate_upper),
        "exact_original_witness_slack_min": decimal(min(slack)),
        "max_exact_rawB_vs_original_similarity_difference": decimal(max(similarity_differences)),
        "max_exact_h_vs_X_stored_l_difference_hours": decimal(max(rhs_differences)),
        "warning": "Rounded similarity/RHS may reproduce identical bits while exact supplied-input expressions differ; acceptance requires the original-system certificate",
    }
    destination = output / "exact-rational-original-reference.json"
    if destination.exists():
        raise ValueError("Preserve an existing authenticated oracle receipt")
    write_json(destination, receipt)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proof-directory", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(check(args.proof_directory)), flush=True)
