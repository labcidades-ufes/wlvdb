"""Exact-rational reduced proof for a guarded non-productivity witness.

No annual matrix is loaded, and no pipeline or numerical policy is changed.
"""

import argparse
from decimal import Decimal, localcontext
from fractions import Fraction
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from export_gloria_wlv import safe_output, write_json
from lib.gloria_source import sha256


def exact(value):
    return Fraction.from_float(float(value))


def display(value):
    with localcontext() as context:
        context.prec = 80
        return str(Decimal(value.numerator) / Decimal(value.denominator))


def exact_solve(matrix, rhs):
    n = len(rhs)
    augmented = [list(row) + [rhs[i]] for i, row in enumerate(matrix)]
    for column in range(n):
        pivot = next(row for row in range(column, n) if augmented[row][column])
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        denominator = augmented[column][column]
        augmented[column] = [entry / denominator for entry in augmented[column]]
        for row in range(n):
            if row != column:
                factor = augmented[row][column]
                augmented[row] = [a - factor * b for a, b in zip(augmented[row], augmented[column])]
    return [row[-1] for row in augmented]


def guarded_lower(A, v):
    if (A.ndim != 2 or A.shape[0] != A.shape[1] or v.shape != (A.shape[0],) or
            not np.isfinite(A).all() or not np.isfinite(v).all() or
            (A < 0).any() or (v < 0).any()):
        raise ValueError("Finite conformable nonnegative inputs are required")
    support = v > 0
    if not support.any():
        return {"proved_supercritical": False, "reason": "zero_witness", "alpha_lower": None}
    eps = np.finfo(float).eps; tiny = np.finfo(float).tiny; padding = 16 * eps
    operations = A.shape[0] + 2
    gamma = operations * eps / (1 - operations * eps)
    if not np.isfinite(gamma) or gamma >= .01:
        raise ValueError("Dimension exceeds the guarded arithmetic model")
    dot = A.T @ v
    if not np.isfinite(dot).all() or (dot < 0).any():
        raise ValueError("Invalid or overflowing nonnegative dot product")
    underflow = operations * 2 * tiny * (1 + padding) + 16 * tiny
    lower = np.maximum(0, (dot - underflow) / (1 + gamma))
    lower = np.maximum(0, lower * (1 - padding) - 16 * tiny)
    ratios = lower[support] / v[support]
    if not np.isfinite(ratios).all():
        raise ValueError("Overflowing guarded witness ratio is inconclusive")
    alpha_lower = float(np.maximum(0, ratios * (1 - padding) - 16 * tiny).min())
    # Check both guards against exact rational arithmetic of every input float.
    exact_dots = [sum(exact(A[j, i]) * exact(v[j]) for j in range(len(v))) for i in range(len(v))]
    assert all(exact(lower[i]) <= exact_dots[i] for i in range(len(v)))
    exact_alpha = min(exact_dots[i] / exact(v[i]) for i in np.flatnonzero(support))
    assert exact(alpha_lower) <= exact_alpha
    return {"proved_supercritical": alpha_lower > 1, "alpha_lower": alpha_lower,
            "exact_support_ratio_min": display(exact_alpha), "support": list(map(int, np.flatnonzero(support))),
            "exact_rational_dot_and_ratio_bounds_passed": True}


def check(output):
    output = safe_output(output); output.mkdir(parents=True)
    supercritical = np.array([[.4, .9, 0], [.9, .4, 0], [0, 0, .2]])
    critical = np.array([[.5, .5, 0], [.5, .5, 0], [0, 0, .2]])
    nearcritical = critical.copy()
    nearcritical[0, 1] = nearcritical[1, 0] = np.nextafter(.5, np.inf)
    v = np.array([2., 2., 0.])
    cases = {"supercritical_with_zero_support_component": guarded_lower(supercritical, v),
             "exactly_critical_inconclusive": guarded_lower(critical, v),
             "within_roundoff_critical_inconclusive": guarded_lower(nearcritical, v),
             "zero_witness_inconclusive": guarded_lower(critical, np.zeros(3))}
    assert cases["supercritical_with_zero_support_component"]["proved_supercritical"]
    assert all(not item["proved_supercritical"] for name, item in cases.items() if name != "supercritical_with_zero_support_component")

    A = np.array([[0., .2, 0.], [0., .3, .1], [0., .1, .2]])
    l = np.array([0., 1., 2.])
    matrix = [[Fraction(i == j) - exact(A[j, i]) for j in range(3)] for i in range(3)]
    true_solution = exact_solve(matrix, list(map(exact, l)))
    candidate = np.array(list(map(float, true_solution))); candidate[0] = -1e-9
    cases["negative_candidate_zero_column_inconclusive"] = guarded_lower(A, np.maximum(-candidate, 0))
    assert not cases["negative_candidate_zero_column_inconclusive"]["proved_supercritical"]
    zero = (A == 0).all(axis=0) & (l == 0)
    reconstructed = candidate.copy(); reconstructed[zero] = 0
    assert true_solution[0] == 0 and reconstructed[0] == 0 and zero.sum() == 1
    errors = [abs(exact(reconstructed[i]) - true_solution[i]) for i in range(3)]
    relative_error = max(errors) / max(map(abs, true_solution))
    assert relative_error < Fraction(1, 10**8)
    # Direct labour zero alone does not imply a zero labour value.
    nonzero_column = np.array([[.2, .5], [.5, .2]])
    rhs = [Fraction(0), Fraction(1)]
    matrix = [[Fraction(i == j) - exact(nonzero_column[j, i]) for j in range(2)] for i in range(2)]
    assert exact_solve(matrix, rhs)[0] > 0
    receipt = {"schema": "wlv-gloria-perron-independent-reduced-proof/1", "actual_annual_execution": False,
        "theorem": "For A>=0 and v>=0 nonzero, A^T v>=alpha*v with alpha>1 implies rho(A)>=alpha; zero components of v are allowed",
        "acceptance": "Only alpha_lower>1 proves non-productivity of the supplied fixed binary64 operator; failed guard is inconclusive",
        "arithmetic": "IEEE round-to-nearest guarded nonnegative dots, independently checked using exact fractions",
        "cases": cases,
        "structural_reconstruction": {"rule": "A original column exactly zero and l_j exactly zero imply lambda_j exactly zero; no tolerance or economic adjustment",
            "reconstructed_indices": list(map(int, np.flatnonzero(zero))),
            "exact_original_solution_zero_confirmed": True,
            "remaining_candidate_exact_norm_relative_error": display(relative_error),
            "counterexample_direct_labour_zero_is_insufficient_passed": True,
            "annual_use_requires_complete_original_certificate_after_reconstruction": True},
        "producer_sha256": sha256(Path(__file__)), "numpy_version": np.__version__}
    write_json(output / "proof.json", receipt)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(check(args.output)), flush=True)
