"""Certify the GLORIA adapter/labour/native-R interfaces with synthetic data.

This is an integrated fixture proof, never a run of the actual GLORIA database.
Every input, output and subprocess log remains in the active campaign.
"""

import argparse
import csv
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import export_gloria_wlv as gloria


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def run(command, log, env):
    with log.open("wb") as stream:
        process = subprocess.run(command, cwd=ROOT, env=env, stdout=stream,
                                 stderr=subprocess.STDOUT, timeout=300)
    if process.returncode:
        raise RuntimeError(f"Fixture subprocess failed ({process.returncode}): {log}")


def verify_native(run_dir, nodes, z, y, labour, depreciation):
    """Independently reconstruct the original equation, baskets and rates."""
    source_x = np.array([float(row["x"]) for row in nodes])
    source_cfc = np.array([float(row["cfc"]) for row in nodes])
    productive = np.array([int(row["productive_strict"]) == 1 for row in nodes])
    direct_hours = np.array([float(row["hours_total"]) for row in labour])
    actual = read_csv(run_dir / "nodes.csv")
    countries = list(dict.fromkeys(row["country"] for row in nodes))
    g = y[:, [3, 9]]
    positive = np.maximum(g, 0)
    weights = positive / positive.sum(axis=0)
    cfc = np.zeros_like(source_cfc) if depreciation == "zero" else source_cfc
    user_country = np.array([countries.index(row["country"]) for row in nodes])
    d = weights[:, user_country] * cfc
    indices = np.flatnonzero(productive)
    a = (z + d)[np.ix_(indices, indices)] / source_x[indices][None, :]
    expected = np.zeros(len(nodes))
    expected[indices] = np.linalg.solve(np.eye(len(indices)) - a.T,
                                        direct_hours[indices] / source_x[indices])
    actual_lambda = np.array([float(row["lambda_hours_per_usd"]) for row in actual])
    np.testing.assert_allclose(actual_lambda, expected, rtol=2e-13, atol=2e-12)
    np.testing.assert_array_equal([float(row["people"]) for row in actual], [float(row["people"]) for row in nodes])
    np.testing.assert_array_equal([float(row["x"]) for row in actual], source_x)
    np.testing.assert_array_equal([float(row["cfc"]) for row in actual], source_cfc)
    np.testing.assert_array_equal([float(row["compensation_empe"]) for row in actual],
                                  [float(row["compensation_empe"]) for row in nodes])
    country_results = read_csv(run_dir / "countries.csv")
    baskets = read_csv(run_dir / "baskets.csv")
    expected_baskets = expected @ y[:, [0, 6]] / y[:, [0, 6]].sum(axis=0)
    np.testing.assert_allclose([float(row["basket_hours_per_usd"]) for row in baskets], expected_baskets, rtol=2e-13)
    for result in country_results:
        country = result["country"]; selected = productive & np.array([row["country"] == country for row in nodes])
        price = expected_baskets[countries.index(country)]
        for prefix, hname, income in (("employee", "hours_employees", "compensation_empe"),
                                     ("all_worker", "hours_total", "labour_income_total")):
            h = np.array([float(row[hname]) for row in labour]); c = np.array([float(row[income]) for row in labour])
            expected_rate = h[selected].sum() / (c[selected].sum() * price) - 1
            np.testing.assert_allclose(float(result[prefix + "_surplus_rate"]), expected_rate, rtol=3e-13)
    totals = json.loads((run_dir / "totals.json").read_text(encoding="utf-8"))
    assert totals["source_flows_preserved"] and totals["numerical_policy_unchanged"]
    np.testing.assert_allclose(totals["cfc_allocated_total_usd"], cfc.sum(), rtol=1e-14)
    assert abs(totals["net_transfer_world_hours"]) < 1e-8
    completion = json.loads((run_dir / "annual-native-receipt.json").read_text(encoding="utf-8"))
    assert completion["exact_rds_round_trip"] and completion["trade_detail"]["exact_round_trip"]
    assert completion["trade_detail"]["format"] == "rds"
    assert completion["trade_detail"]["path"] == "trade-detail.rds"
    assert completion["trade_detail"]["sha256"] == completion["files"]["trade-detail.rds"]
    if depreciation == "zero":
        assert completion["cfc_used"]["zero_flow"] and completion["cfc_used"]["total_usd"] == 0
    for name, digest in completion["files"].items():
        assert gloria.sha256(run_dir / name) == digest
    return {"depreciation": depreciation, "nodes": len(nodes),
            "productive_nodes": int(productive.sum()),
            "lambda_max_absolute_difference": float(np.abs(actual_lambda - expected).max()),
            "independent_equation_passed": True, "population_and_source_money_preserved": True,
            "national_basket_and_population_rate_checks_passed": True,
            "native_completion_hashes_passed": True}


def verify_panel(run_dir, output, rscript, env, nodes, z, y):
    """Check native RDS -> panel with independent origin/destination totals."""
    script = output / "panel-interface.R"
    script.write_text('''options(encoding = "UTF-8")
args <- commandArgs(trailingOnly = TRUE)
root <- args[[1L]]; run <- args[[2L]]; destination <- args[[3L]]
Sys.setenv(RENV_PROJECT = root)
source(file.path(root, "renv/activate.R"), local = TRUE)
if (.Platform$OS.type == "windows") suppressWarnings(Sys.setlocale("LC_CTYPE", ".UTF-8"))
e <- new.env(parent = baseenv())
sys.source(file.path(root, "scripts/export_gloria_panel.R"), e)
n <- read.csv(file.path(run, "nodes.csv"), check.names = FALSE, encoding = "UTF-8")
c <- read.csv(file.path(run, "countries.csv"), check.names = FALSE, encoding = "UTF-8")
receipt <- jsonlite::fromJSON(file.path(run, "annual-native-receipt.json"), simplifyVector = FALSE)
d <- e$wlv_gloria_panel_read_detail(run, receipt)
v <- e$wlv_gloria_panel_values(n, d, c, e$wlv_gloria_panel_dictionary(receipt$depreciation))
ids <- c("exports.s.us", "imports.s.us", "exports.s.mv", "imports.s.mv", "trade_transfers.p.s.mv")
out <- list(countries = v$countries, sectors = v$sectors,
  sector = setNames(lapply(ids, function(id) as.numeric(v$sector[id, , ])), ids),
  national = setNames(lapply(ids, function(id) as.numeric(v$national[id, ])), ids),
  lambda_national = as.numeric(v$national["gloria_lambda.s.hr_usd", ]),
  employee_rate_national = as.numeric(v$national["surplus_value.empe_p.r.pc", ]))
jsonlite::write_json(out, destination, auto_unbox = TRUE, digits = 17, pretty = TRUE)
''', encoding="utf-8")
    result_path = output / "panel-interface.json"
    run([str(rscript), "--vanilla", str(script), str(ROOT), str(run_dir), str(result_path)],
        output / "panel-interface.log", env)
    actual = json.loads(result_path.read_text(encoding="utf-8"))
    solved = read_csv(run_dir / "nodes.csv")
    totals = json.loads((run_dir / "totals.json").read_text(encoding="utf-8"))
    countries = list(dict.fromkeys(row["country"] for row in nodes))
    sectors = list(dict.fromkeys(row["sector"] for row in nodes))
    ncountry, nsector = len(countries), len(sectors)
    assert actual["countries"] == countries and actual["sectors"] == sectors
    country_index = np.array([countries.index(row["country"]) for row in nodes])
    lambdas = np.array([float(row["lambda_hours_per_usd"]) for row in solved])
    productive = np.array([int(row["productive_strict"]) for row in nodes])
    money = np.column_stack([z[:, country_index == c].sum(axis=1) + y[:, c * 6:(c + 1) * 6].sum(axis=1)
                             for c in range(ncountry)])
    money[np.arange(len(nodes)), country_index] = 0
    embodied = money * lambdas[:, None]
    transfer = (totals["beta_hours_per_usd"] * money - embodied) * productive[:, None]
    expected = {}
    for currency, flows in (("us", money), ("mv", embodied)):
        expected["exports.s." + currency] = flows.sum(axis=1)
        expected["imports.s." + currency] = flows.reshape(ncountry, nsector, ncountry).sum(axis=0).T.ravel()
    incoming_transfer = transfer.reshape(ncountry, nsector, ncountry).sum(axis=0).T.ravel()
    expected["trade_transfers.p.s.mv"] = transfer.sum(axis=1) - incoming_transfer
    for indicator, values in expected.items():
        np.testing.assert_allclose(actual["sector"][indicator], values, rtol=3e-13, atol=2e-12)
        np.testing.assert_allclose(actual["national"][indicator], values.reshape(ncountry, nsector).sum(axis=1),
                                   rtol=3e-13, atol=2e-12)
    x = np.array([float(row["x"]) for row in nodes])
    expected_coefficient = (x * lambdas).reshape(ncountry, nsector).sum(axis=1) / x.reshape(ncountry, nsector).sum(axis=1)
    np.testing.assert_allclose(actual["lambda_national"], expected_coefficient, rtol=3e-13)
    native_countries = read_csv(run_dir / "countries.csv")
    np.testing.assert_allclose(actual["employee_rate_national"],
                               [float(row["employee_surplus_rate"]) for row in native_countries], rtol=3e-13)
    return {"native_rds_field_interface_passed": True, "independent_import_and_export_totals_passed": True,
            "productive_transfer_and_world_conservation_passed": True,
            "national_coefficients_and_rates_passed": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rscript", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = gloria.safe_output(args.output)
    output.mkdir(parents=True)
    fixture_spec = importlib.util.spec_from_file_location("gloria_export_fixture", ROOT / "tests/test_gloria_export.py")
    fixture_module = importlib.util.module_from_spec(fixture_spec); fixture_spec.loader.exec_module(fixture_module)
    fixture = fixture_module.GloriaExportTests()
    fixture.folder = output / "sources"; fixture.folder.mkdir()
    manifest, original_z, original_y, _, _, _ = fixture.fixture(with_gfcf=True)
    prepared = output / "prepared"
    gloria.export_manifest(manifest, prepared, expected_shape=(2, 3), expected_satellites=372)
    nodes = read_csv(prepared / "nodes.csv")
    hours_path = output / "synthetic-hours.csv"
    hours = [{"country": node["country"], "sector": node["sector"], "year": 2010,
              "hours_per_person": 1600 + 50 * i, "employee_share": 0.8,
              "source": "Synthetic integrated fixture only", "status": "assumed"} for i, node in enumerate(nodes)]
    gloria.write_csv(hours_path, hours, tuple(hours[0]))
    hours_metadata = output / "synthetic-hours.metadata.json"
    gloria.write_json(hours_metadata, {"schema": "wlv-gloria-hours-assumptions/1", "year": 2010,
        "people_unit": "gloria_modelled_employment_unit", "employment_population": "synthetic_fixture_all_workers",
        "operational_source_employment": "headcount_proxy",
        "population_assumption": "Artificial fixture headcount only; no GLORIA population interpretation is asserted",
        "hours_scope": "Synthetic annual hours per artificial fixture person",
        "hours_csv_sha256": gloria.sha256(hours_path)})
    env = os.environ.copy()
    env.update(PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="2", OMP_NUM_THREADS="2")
    labour_dir = output / "labour"
    run([sys.executable, str(ROOT / "scripts/prepare_gloria_labour.py"),
         "--nodes", str(prepared / "nodes.csv"), "--hours", str(hours_path), "--year", "2010",
         "--output", str(labour_dir), "--mixed-income-labour-share", "0.5",
         "--employee-hours-policy", "proportional", "--hours-metadata", str(hours_metadata)],
        output / "labour.log", env)
    labour = read_csv(labour_dir / "labour.csv")
    evidence = []
    for depreciation in ("zero", "gfcf_positive_cfc"):
        destination = output / "runs" / depreciation
        run([str(args.rscript), "--vanilla", str(ROOT / "scripts/run_gloria_year.R"),
             "--input", str(prepared), "--output", str(destination), "--labour", str(labour_dir / "labour.csv"),
             "--mask", "productive_strict", "--depreciation", depreciation],
            output / (depreciation + ".log"), env)
        evidence.append(verify_native(destination, nodes, original_z * 1000, original_y * 1000, labour, depreciation))
    panel_evidence = verify_panel(output / "runs/gfcf_positive_cfc", output, args.rscript, env,
                                 nodes, original_z * 1000, original_y * 1000)
    receipt = {"schema": "wlv-gloria-integrated-fixture-proof/1", "passed": True,
               "actual_gloria_execution": False, "fixture": "two synthetic economies / three synthetic sectors",
               "interfaces": ["export_gloria_wlv", "prepare_gloria_labour", "run_gloria_year.R", "export_gloria_panel.R pure conversion"],
               "manifest_sha256": gloria.sha256(manifest), "scenarios": evidence,
               "panel_interface": panel_evidence}
    gloria.write_json(output / "proof.json", receipt)
    print(json.dumps(receipt, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
