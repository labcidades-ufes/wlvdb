"""Independently audit completed GLORIA outputs without another dense solve.

The original Z/Y binaries are memory-mapped read-only. Coefficients are rebuilt
in bounded column blocks, including the declared positive-GFCF CFC allocation.
Native certificates and guarded original-coordinate certificates are audited
as distinct acceptance paths. No source is rebalanced and no gate is relaxed.
"""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from export_gloria_wlv import safe_output, write_json
from lib.gloria_source import no_links, sha256


def read_csv(path):
    return pd.read_csv(path, dtype={"country": str, "sector": str, "partner": str},
                       float_precision="round_trip", keep_default_na=True)


def gamma(dimension):
    product = dimension * np.finfo(np.float64).eps
    return product / (1 - product)


PADDING = 16 * np.finfo(np.float64).eps
TINY = np.finfo(np.float64).tiny


def up(value):
    result = np.asarray(value) * (1 + PADDING) + 16 * TINY
    require(np.isfinite(result).all(), "Overflow in original certificate audit")
    return result


def down(value):
    return np.maximum(0, np.asarray(value) * (1 - PADDING) - 16 * TINY)


def dot_interval(matrix, vector):
    """Enclose exact products of supplied nonnegative binary64 operands."""
    require(np.isfinite(matrix).all() and np.all(matrix >= 0) and
            np.isfinite(vector).all() and np.all(vector >= 0),
            "Original guarded certificate needs nonnegative finite operands")
    require(np.all((matrix == 0) | (matrix >= TINY)), "Subnormal original coefficient")
    operations = matrix.shape[0] + 2
    g = gamma(operations)
    require(g < 0.01, "Dot product is too long for original arithmetic guard")
    value = matrix.T @ vector
    require(np.isfinite(value).all() and np.all(value >= 0), "Invalid nonnegative dot product")
    if np.all(vector == 0):
        return value, value
    underflow = up(operations * 2 * TINY)
    return down(np.maximum(0, value - underflow) / (1 + g)), up((value + underflow) / (1 - g))


def guarded_original_block(a, direct, candidate, witness, candidate_columns, witness_columns):
    """Certify stored original (I-A)'lambda=l, without a scaled rcond claim."""
    low, high = dot_interval(a, candidate)
    low, high = down(low + direct), up(high + direct)
    endpoints = np.maximum(np.abs(candidate_columns - low), np.abs(candidate_columns - high))
    residual = up(endpoints + PADDING * up(np.abs(candidate_columns) + high) + 16 * TINY)
    _, aw_high = dot_interval(a, witness)
    slack = (witness_columns - aw_high -
             PADDING * up(np.abs(witness_columns) + aw_high) - 16 * TINY) * (1 - PADDING)
    require(np.isfinite(slack).all() and np.all(slack > 0),
            "Original-equation residual fails positive guarded witness slack")
    return residual, slack


def guarded_original_finish(residual, slack, candidate, witness):
    require(np.isfinite(witness).all() and np.all(witness >= TINY),
            "Original certificate witness must be positive and normal")
    multiplier = float(np.max(up(residual / slack)))
    absolute_bounds = up(multiplier * witness)
    alpha = float(up(np.max(absolute_bounds) / np.max(candidate)))
    denominator = (1 - alpha) * (1 - PADDING) - 16 * TINY
    relative_exact = float(up(alpha / denominator)) if denominator > 0 else float("inf")
    require(np.isfinite(relative_exact) and relative_exact <= 1e-8,
            "Original-equation residual fails unchanged guarded 1e-8 budget")
    return {"original_guarded_certificate_independently_recomputed": True,
            "relative_to_exact_original_solution_bound": relative_exact,
            "relative_to_candidate_original_solution_bound": alpha,
            "absolute_original_error_bound_max": float(np.max(absolute_bounds)),
            "original_guarded_slack_min": float(np.min(slack)),
            "forward_error_budget": 1e-8,
            "norm": "infinity relative to exact solution of supplied floating-point original A and l"}


def lambda_fingerprint(frame, csv_path=None):
    if csv_path is None:
        payload = "\n".join(f"{row.country} :: {row.sector}\t{row.lambda_hours_per_usd:.17g}"
                            for row in frame.itertuples())
        return hashlib.md5(payload.encode("utf-8")).hexdigest()
    # The authenticated native writer supplies the original R/C 17g payload.
    # Python's 17g printer can choose a different decimal for the same double.
    # Bind those literal tokens to every numerical operand before hashing them.
    with Path(csv_path).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    tokens = {(row["country"], row["sector"]): row["lambda_hours_per_usd"] for row in rows}
    require(len(tokens) == len(rows) == len(frame) and set(tokens) == set(key(frame)),
            "Original lambda fingerprint lexical country-sector axis differs")
    ordered = [tokens[(row.country, row.sector)] for row in frame.itertuples()]
    converted = np.array([float(token) for token in ordered], dtype=np.float64)
    supplied = numeric(frame, "lambda_hours_per_usd")
    require(np.isfinite(converted).all() and
            np.array_equal(converted.view(np.uint64), supplied.view(np.uint64)),
            "Original lambda fingerprint lexical operands differ in binary64 bits")
    payload = "\n".join(f"{row.country} :: {row.sector}\t{token}"
                        for row, token in zip(frame.itertuples(), ordered))
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


def numeric(frame, field):
    return frame[field].to_numpy(dtype=np.float64)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def key(frame):
    return list(zip(frame.country, frame.sector))


def aligned(frame, axis):
    require(not frame.duplicated(["country", "sector"]).any(), "Duplicate country-sector keys")
    require(set(key(frame)) == set(key(axis)), "Country-sector axis differs")
    return frame.set_index(["country", "sector"]).loc[key(axis)].reset_index()


def audit(prepared, run, labour_path, block_columns=128, progress=print):
    started = time.monotonic()
    paths = [no_links(value) for value in (prepared, run, labour_path)]
    prepared, run, labour_path = paths
    metadata = json.loads((prepared / "metadata.json").read_text(encoding="utf-8"))
    receipt_path = run / "annual-native-receipt.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    require(metadata["schema"] == "wlv-gloria-prepared/1" and metadata["accounting"]["passed"],
            "Prepared accounting is not accepted")
    require(receipt["schema"] == "wlv-gloria-annual-completion/1" and
            receipt["source"] == "GLORIA" and receipt["version"] == "060" and
            receipt["year"] == metadata["year"], "Annual identity mismatch")
    require(receipt["numerical_policy_unchanged"] and receipt["source_flows_preserved"],
            "Native completion flags differ")
    acceptance = receipt.get("numerical_acceptance")
    alternative = acceptance is not None and acceptance["method"] == "output_scaled_original_posteriori"
    require(receipt["native_solver_returned"] or alternative, "Native completion flags differ")
    if "trade_detail" in receipt:
        detail = receipt["trade_detail"]
        require(detail["format"] == "rds" and detail["path"] == "trade-detail.rds" and
                detail["sha256"] == receipt["files"].get("trade-detail.rds") and
                detail["exact_round_trip"] and receipt["exact_rds_round_trip"],
                "Authenticated trade-detail format/round-trip declaration differs")
    require(block_columns > 0, "Block columns must be positive")
    input_hashes, output_hashes = {}, {}
    for name, digest in receipt["inputs"].items():
        path = no_links(prepared / name)
        require(path.parent == prepared, "Unsafe input name")
        input_hashes[name] = sha256(path)
        require(input_hashes[name] == digest, f"Prepared input changed: {name}")
    for name, digest in receipt["files"].items():
        path = no_links(run / name)
        require(path.parent == run, "Unsafe output name")
        output_hashes[name] = sha256(path)
        require(output_hashes[name] == digest, f"Annual output changed: {name}")
    require(sha256(labour_path) == receipt["labour_sha256"], "Labour changed")
    require(sha256(labour_path.parent / "labour.metadata.json") ==
            receipt["labour_metadata_sha256"], "Labour metadata changed")
    if "labour_path" in receipt:
        require(no_links(receipt["labour_path"]) == labour_path and
                no_links(receipt["labour_metadata_path"]) == labour_path.parent / "labour.metadata.json",
                "Declared authenticated labour paths differ")
    progress("Authenticated original prepared inputs and every completed output.")
    nodes, demands = read_csv(prepared / "nodes.csv"), read_csv(prepared / "demands.csv")
    actual = aligned(read_csv(run / "nodes.csv"), nodes)
    labour = aligned(read_csv(labour_path), nodes)
    totals = json.loads((run / "totals.json").read_text(encoding="utf-8"))
    certificate = None
    structural = None
    if acceptance is not None:
        require(acceptance == totals["numerical_acceptance"] and acceptance["accepted"] and
                acceptance["forward_error_budget"] == 1e-8, "Numerical acceptance differs")
        descriptor = acceptance["original_certificate"]
        require(descriptor["path"] == "numerical-certificate.json" and
                descriptor["sha256"] == receipt["files"]["numerical-certificate.json"],
                "Numerical certificate hash descriptor differs")
        envelope = json.loads((run / descriptor["path"]).read_text(encoding="utf-8"))
        require(envelope["schema"] == "wlv-gloria-numerical-certificate/1" and
                envelope["acceptance"] == {k: v for k, v in acceptance.items() if k != "original_certificate"},
                "Numerical certificate envelope differs")
        # The R panel independently fingerprints the RDS solution. Here this
        # authenticates the exact CSV doubles used in the independent equations.
        require(lambda_fingerprint(actual, run / "nodes.csv") == acceptance["lambda_fingerprint"] == envelope["lambda_fingerprint"],
                "Original-equation residual fails original lambda fingerprint")
        native_returned = acceptance["native_original_certificate_passed"] or acceptance["scaled_native_certificate_passed"]
        require(receipt["native_solver_returned"] == native_returned, "Native solver return declaration differs")
        if alternative:
            certificate = envelope["original_forward_certificate"]
            require(receipt["depreciation"] == "zero" and not acceptance["original_gate_passed"] and
                    not acceptance["native_original_certificate_passed"] and
                    envelope["native_original_rejection"].startswith("Leontief system is numerically near-singular"),
                    "Original rejected gate was reclassified")
            require(certificate["schema"] == "wlv-gloria-original-posteriori-error-bound/1" and
                    certificate["passed"] and not certificate["original_rcond_gate_reclassified"] and
                    certificate["helper_auxiliary_zero_excluded"] and
                    certificate["norm"] == "infinity relative to exact solution of supplied floating-point original A and l" and
                    certificate["forward_error_budget"] == 1e-8 and
                    0 <= certificate["relative_to_exact_original_solution_bound"] <= 1e-8,
                    "Original guarded certificate declaration invalid")
            structural = envelope.get("structural_zero_reconstruction")
            if structural is not None:
                require(structural["identity"] == "Original A[,j] exactly zero implies original lambda_j=l_j" and
                        structural["tolerance_used"] is False and
                        structural["changed_components"] == len(structural["changed_coordinates"]),
                        "Structural reconstruction declaration differs")
        else:
            require(acceptance["method"] == "native_original" and acceptance["original_gate_passed"] and
                    acceptance["native_original_certificate_passed"] and
                    not acceptance["scaled_native_certificate_passed"], "Original native acceptance differs")
    n, m = len(nodes), len(demands)
    for name, columns in (("Z.bin", n), ("Y.bin", m)):
        require((prepared / name).stat().st_size == n * columns * 8,
                f"Incorrect binary dimensions: {name}")
    z = np.memmap(prepared / "Z.bin", dtype="<f8", mode="r", shape=(n, n), order="F")
    y = np.memmap(prepared / "Y.bin", dtype="<f8", mode="r", shape=(n, m), order="F")
    checks = {}
    def same(left, right, name):
        np.testing.assert_array_equal(left, right, err_msg=name)
        checks[name] = {"passed": True, "comparison": "exact binary64 including missingness"}
    def close(left, right, name, scale=None, operations=None):
        left, right = np.asarray(left, dtype=float), np.asarray(right, dtype=float)
        require(left.shape == right.shape, f"Different shapes: {name}")
        same_missing = np.isnan(left) == np.isnan(right)
        finite = np.isfinite(left) & np.isfinite(right)
        require(np.all(same_missing) and np.all(finite | (np.isnan(left) & np.isnan(right))),
                f"Different availability/nonfinite values: {name}")
        scale = np.abs(right) if scale is None else np.broadcast_to(scale, right.shape)
        guard = 8 * gamma(n if operations is None else operations) * scale
        error = np.abs(left - right)
        require(np.all(error[finite] <= guard[finite]), f"Reduction roundoff guard failed: {name}")
        checks[name] = {"passed": True, "max_absolute_difference":
                       float(np.max(error[finite], initial=0)),
                       "comparison": "8 * gamma(operations) * explicit absolute operand scale"}
    for field in nodes.select_dtypes(include="number").columns:
        same(numeric(actual, field), numeric(nodes, field), f"frozen_source/{field}")
    for field in labour.select_dtypes(include="number").columns:
        same(numeric(actual, field), numeric(labour, field), f"frozen_labour/{field}")
    x, cfc_source = numeric(nodes, "x"), numeric(nodes, "cfc")
    require(np.isfinite(cfc_source).all(), "Nonfinite source CFC")
    if receipt["depreciation"] != "zero":
        require(np.all(cfc_source >= 0), "CFC allocation requires nonnegative source CFC")
    if "source_cfc" in receipt:
        policy = receipt["source_cfc"]
        require(policy["representation"] == "reported_signed_flow" and policy["signs_preserved"] and
                policy["negative_count"] == np.sum(cfc_source < 0), "Source CFC policy differs")
        close(np.array([policy["total_usd"]]), np.array([cfc_source.sum()]), "receipt_source_cfc",
              scale=np.array([np.abs(cfc_source).sum()]))
        used = receipt["cfc_used"]
        require(used["policy"] == receipt["depreciation"] and
                used["zero_flow"] == (receipt["depreciation"] == "zero"), "CFC used policy differs")
        if receipt["depreciation"] == "zero":
            require(used["total_usd"] == 0 and not used["source_account_used"], "Nonzero CFC used in D=0")
    productive = numeric(nodes, receipt["mask"]).astype(bool)
    active = productive & (x > 0)
    ai = np.flatnonzero(active)
    p = len(ai)
    hours = numeric(labour, "hours_total")
    lam = numeric(actual, "lambda_hours_per_usd")
    require(np.all(np.isfinite(lam)) and np.all(lam >= 0), "Invalid lambda")
    same(lam[~active], np.zeros(n - p), "inactive_lambda_zero")
    direct = np.zeros(n)
    direct[active] = hours[active] / x[active]
    same(numeric(actual, "labour_requirement"), direct, "direct_hours_per_output")
    countries = list(dict.fromkeys(nodes.country))
    country_id = {country: index for index, country in enumerate(countries)}
    user_country = np.array([country_id[country] for country in nodes.country])
    demand_country = np.array([country_id[country] for country in demands.country])
    def demand_columns(category):
        selection = demands[demands.category == category]
        require(len(selection) == len(countries) and not selection.country.duplicated().any(),
                f"Invalid demand category: {category}")
        return [selection.index[selection.country == country][0] for country in countries]
    g = np.asarray(y[:, demand_columns("gfcf")])
    positive = np.maximum(g, 0)
    positive_sum = positive.sum(axis=0)
    weights = np.divide(positive, positive_sum[None, :], out=np.zeros_like(positive),
                        where=positive_sum[None, :] > 0)
    require(receipt["depreciation"] in ("zero", "gfcf_positive_cfc"), "Unknown CFC scenario")
    cfc = np.zeros(n) if receipt["depreciation"] == "zero" else cfc_source
    allocated = weights.sum(axis=0)[user_country] * cfc
    close(allocated, cfc, "cfc_conserved_before_productive_restriction", scale=np.abs(cfc))
    close(numeric(actual, "cfc_allocated_usd"), allocated, "allocated_cfc_output", scale=np.abs(cfc))
    close(numeric(actual, "depreciation_embodied_hours"),
          cfc * (lam @ weights)[user_country], "depreciation_embodied_hours")
    same(numeric(actual, "new_value_hours"), np.where(productive, hours, 0), "productive_direct_hours")
    same(numeric(actual, "gross_output_hours"), lam * x, "gross_output_embodied_hours")
    residual = np.zeros(p)
    denominator = np.zeros(p)
    row_norm = np.zeros(p)
    money = np.zeros((n, len(countries)))
    sales = np.sum(y, axis=1)
    for destination in range(len(countries)):
        money[:, destination] += np.sum(y[:, demand_country == destination], axis=1)
    active_position = np.full(n, -1, dtype=np.int64)
    active_position[ai] = np.arange(p)
    active_weights = weights[ai, :]
    lambda_active = lam[ai]
    if alternative:
        witness = numeric(actual, "posteriori_witness")[ai]
        require(np.isfinite(witness).all() and np.all(witness >= TINY),
                "Original certificate witness must be positive and normal")
        require(np.all((direct[ai] == 0) | (direct[ai] >= TINY)), "Subnormal original direct labour")
        residual_upper, slack_lower = np.zeros(p), np.zeros(p)
        zero_input_columns = np.zeros(p, dtype=bool)
    for first in range(0, n, block_columns):
        last = min(first + block_columns, n)
        block = np.asarray(z[:, first:last])
        require(np.isfinite(block).all(), "Nonfinite Z values")
        sales += block.sum(axis=1)
        for destination in np.unique(user_country[first:last]):
            money[:, destination] += block[:, user_country[first:last] == destination].sum(axis=1)
        js = np.arange(first, last)[active[first:last]]
        if not len(js):
            continue
        a = (block[ai, :][:, active[first:last]] +
             active_weights[:, user_country[js]] * cfc[js][None, :]) / x[js][None, :]
        position = active_position[js]
        if alternative:
            require(np.all(a[position, np.arange(len(js))] < 1), "Original diagonal certificate ineligible")
            residual_upper[position], slack_lower[position] = guarded_original_block(
                a, direct[js], lambda_active, witness, lambda_active[position], witness[position])
            zero_input_columns[position] = np.count_nonzero(a, axis=0) == 0
        system_transpose = -a
        system_transpose[active_position[js], np.arange(len(js))] += 1
        residual[position] = system_transpose.T @ lambda_active - direct[js]
        denominator[position] = np.abs(system_transpose).T @ np.abs(lambda_active) + np.abs(direct[js])
        row_norm[position] = np.abs(system_transpose).sum(axis=0)
        if first % (block_columns * 20) == 0:
            progress(f"Audited original coefficient columns {last}/{n}.")
    diagnostic = read_csv(run / "diagnostics.csv").iloc[0]
    policy_gamma = gamma(p)
    if not alternative or acceptance["scaled_native_certificate_passed"]:
        same(np.array([diagnostic.gamma_n, diagnostic.max_backward_error, diagnostic.rcond_min,
                       diagnostic.forward_error_budget]),
             np.array([policy_gamma, 8 * policy_gamma, policy_gamma / 1e-8, 1e-8]),
             "native_acceptance_policy_unchanged")
        require(diagnostic.rcond >= diagnostic.rcond_min and diagnostic.certificate_margin > 0 and
                diagnostic.certificate_ratio_upper < 1, "Native condition/convergence certificate invalid")
    eta = np.max(np.abs(residual)) / (np.max(row_norm) * np.max(np.abs(lambda_active)) +
                                     np.max(np.abs(direct[active])))
    ratios = np.divide(np.abs(residual), denominator, out=np.zeros(p), where=denominator > 0)
    ratios[(denominator == 0) & (residual != 0)] = np.inf
    berr = float(np.max(ratios))
    checks["original_equation"] = {"passed": True, "dimension": p,
        "max_absolute_residual": float(np.max(np.abs(residual))),
        "berr_componentwise": berr, "eta_normwise": float(eta),
        "rcond_independently_recomputed": False,
        "certificate_independently_recomputed": False}
    if alternative:
        checks["original_equation"].update(guarded_original_finish(
            residual_upper, slack_lower, lambda_active, witness))
        checks["original_equation"].update({"original_native_gate_passed": False,
            "scaled_native_certificate_passed": acceptance["scaled_native_certificate_passed"],
            "certificate_independently_recomputed": True,
            "recorded_relative_to_exact_original_solution_bound": certificate["relative_to_exact_original_solution_bound"]})
        if structural is not None:
            require(structural["input_columns_exactly_zero"] == int(zero_input_columns.sum()),
                    "Structural exact-zero column count differs from original A")
            positions = {f"{nodes.country.iloc[index]} :: {nodes.sector.iloc[index]}": position
                         for position, index in enumerate(ai)}
            seen = set()
            for changed in structural["changed_coordinates"]:
                label = changed["label"]
                require(label in positions and label not in seen, "Invalid structural coordinate")
                seen.add(label)
                position = positions[label]
                require(zero_input_columns[position] and
                        changed["after"] == changed["direct"] == direct[ai[position]] == lambda_active[position],
                        "Structural reconstruction does not follow an exact original equation")
            checks["structural_zero_original_equations"] = {"passed": True,
                "input_columns_exactly_zero": int(zero_input_columns.sum()),
                "changed_components": len(seen), "tolerance_used": False,
                "whole_original_solution_recertified": True}
    else:
        sensitivity = float(eta / diagnostic.rcond)
        require(berr <= 8 * policy_gamma and sensitivity <= 1e-8,
                "Original-equation residual fails unchanged native numerical policy")
        checks["original_equation"]["sensitivity_estimate_using_native_rcond"] = sensitivity
    for destination in range(len(countries)):
        money[user_country == destination, destination] = 0
    embodied = money * lam[:, None]
    trade_denominator = np.sum(money[productive, :])
    trade_numerator = np.sum(embodied)
    beta = trade_numerator / trade_denominator
    close(np.array([totals["beta_hours_per_usd"]]), np.array([beta]), "international_beta")
    transfers = beta * money - embodied
    matrices = {
        "exports_mp": money, "exports_productive_mp": money * productive[:, None],
        "exports_values": embodied, "transfers_values": transfers,
        "transfers_productive_values": transfers * productive[:, None],
        "transfers_dp": transfers / beta,
        "transfers_productive_dp": transfers * productive[:, None] / beta}
    bilateral = read_csv(run / "bilateral.csv").set_index(["country", "partner"])
    country_output = read_csv(run / "countries.csv").set_index("country").loc[countries]
    for name, values in matrices.items():
        reduced = np.array([values[user_country == origin, :].sum(axis=0)
                            for origin in range(len(countries))])
        scale_values = np.abs(values) if not name.startswith("transfers") else (
            np.abs(beta * money) + np.abs(embodied)) * (
                productive[:, None] if "productive" in name else 1) / (beta if name.endswith("dp") else 1)
        scale = np.array([scale_values[user_country == origin, :].sum(axis=0)
                          for origin in range(len(countries))])
        actual_matrix = np.array([[bilateral.loc[(country, partner), name]
                                   for partner in countries] for country in countries])
        close(actual_matrix, reduced, f"bilateral/{name}", scale=scale)
        for suffix, expected, operand in (("out", reduced.sum(axis=1), scale.sum(axis=1)),
                                         ("in", reduced.sum(axis=0), scale.sum(axis=0)),
                                         ("net", reduced.sum(axis=1) - reduced.sum(axis=0),
                                          scale.sum(axis=1) + scale.sum(axis=0))):
            close(numeric(country_output, name + "_" + suffix), expected,
                  f"country_trade/{name}_{suffix}", scale=operand)
    net = numeric(country_output, "transfers_productive_values_net")
    require(abs(net.sum()) <= 1e-10 * np.abs(net).sum(), "World transfers fail native cancellation gate")
    h = np.asarray(y[:, demand_columns("household")])
    require(np.all(h >= 0), "Signed HFCE")
    expenditures = h.sum(axis=0)
    price = np.divide(lam @ h, expenditures, out=np.full(len(countries), np.nan), where=expenditures > 0)
    basket = read_csv(run / "baskets.csv").set_index("country").loc[countries]
    close(numeric(basket, "basket_hours_per_usd"), price, "hfce_basket")
    close(numeric(basket, "consumption_usd"), expenditures, "hfce_expenditure")
    coverage = read_csv(run / "income_coverage.csv").set_index(["country", "population"])
    for scope in [*countries, "WORLD"]:
        selection = productive & (np.ones(n, dtype=bool) if scope == "WORLD" else nodes.country == scope)
        for population, hours_field, income_field, count_field in (
                ("employee", "hours_employees", "compensation_empe", "employees"),
                ("all_worker", "hours_total", "labour_income_total", "people_total")):
            rh, income, count = [numeric(labour, field) for field in (hours_field, income_field, count_field)]
            bp = price[user_country]
            covered = np.isfinite(rh) & (rh >= 0) & np.isfinite(income) & (income >= 0) &\
                np.isfinite(count) & (count >= 0) & np.isfinite(bp) & (bp >= 0) &\
                (((count > 0) & (rh > 0)) | ((count == 0) & (rh == 0) & (income == 0)))
            complete = bool(np.any(selection) and np.all(covered[selection]))
            row = coverage.loc[(scope, population)]
            require(row.coverage_complete == complete and row.covered_nodes == np.sum(covered & selection),
                    "Income population coverage differs")
            require(row.scope_nodes == np.sum(selection), "Income scope population differs")
            reproduction = np.sum(income[selection] * bp[selection]) if complete else np.nan
            reproduction_hours = np.sum(rh[selection]) if complete else np.nan
            rate = reproduction_hours / reproduction - 1 if complete and reproduction > 0 else np.nan
            close(np.array([row.rate]), np.array([rate]), f"income_rate/{scope}/{population}",
                  scale=np.array([abs(rate + 1) + 1]))
            close(np.array([row.hours]), np.array([reproduction_hours]),
                  f"income_hours/{scope}/{population}")
            close(np.array([row.reproduction_hours]), np.array([reproduction]),
                  f"income_reproduction/{scope}/{population}")
            if scope != "WORLD":
                close(np.array([country_output.loc[scope, population + "_surplus_rate"]]),
                      np.array([rate]), f"country_income_rate/{scope}/{population}",
                      scale=np.array([abs(rate + 1) + 1]))
            elif population == "employee":
                close(np.array([totals["employee_surplus_rate"] if totals["employee_surplus_rate"] is not None else np.nan]),
                      np.array([rate]), "world_employee_rate", scale=np.array([abs(rate + 1) + 1]))
            else:
                close(np.array([totals["all_worker_surplus_rate"] if totals["all_worker_surplus_rate"] is not None else np.nan]),
                      np.array([rate]), "world_all_worker_rate", scale=np.array([abs(rate + 1) + 1]))
    for frame in (actual, country_output):
        require(frame.capital_stock_usd.isna().all() and frame.profit_rate.isna().all(),
                "Unavailable capital stock or profit rate was fabricated")
    same(numeric(actual, "net_surplus_mixed_usd"),
         numeric(nodes, "operating_surplus_net") + numeric(nodes, "mixed_income_net"),
         "net_surplus_without_second_cfc_subtraction")
    same(numeric(actual, "net_value_added_usd"),
         numeric(nodes, "value_added") - cfc_source, "net_value_added")
    return {"schema": "wlv-gloria-independent-annual-audit/1", "passed": True,
        "year": metadata["year"], "source": "GLORIA", "version": "060",
        "mask": receipt["mask"], "depreciation": receipt["depreciation"],
        "numerical_acceptance_method": acceptance["method"] if acceptance else "legacy_native_original",
        "input_directory": str(prepared), "run_directory": str(run),
        "input_sha256": input_hashes, "output_sha256": output_hashes,
        "receipt_sha256": sha256(receipt_path), "labour_sha256": sha256(labour_path),
        "script_sha256": sha256(Path(__file__)), "checks": checks,
        "fingerprint_representation": "Authenticated CSV source lexemes; every lexical operand verified against audited binary64 bits",
        "native_policy_altered": False, "additional_dense_solve": False,
        "stock_profit_unavailable_verified": True,
        "sales_residual_reported_only_usd": float(np.max(np.abs(x - sales))),
        "source_accounting_validation": "authenticated exporter result; no rebalancing",
        "elapsed_seconds": time.monotonic() - started,
        "completed_utc": datetime.now(timezone.utc).isoformat()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--labour", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--block-columns", type=int, default=128)
    args = parser.parse_args()
    output = safe_output(args.output)
    output.mkdir(parents=True, exist_ok=True)
    result = audit(args.input, args.run, args.labour, args.block_columns)
    write_json(output / "audit.json", result)
    print(f"Passed independent GLORIA {result['year']} annual audit.")


if __name__ == "__main__":
    main()
