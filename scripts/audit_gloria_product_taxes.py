"""Audit signed GLORIA 060 product-tax layers outside the prepared calculation.

This diagnostic never rewrites the prepared input or certifies its cost identity.
Tax and subsidy components remain separate, with the source subsidy sign intact.
"""

import argparse
import csv
import json
from pathlib import Path
import time

import numpy as np

from export_gloria_wlv import (READ_ME_SHA256, ROOT, SourcePrecisionValidator,
                              bound_product, bound_sum, declared_source_rounding,
                              gamma_n, read_labels, safe_output, significant_rounding_radius,
                              upper_abs_sum, write_csv, write_json)
from lib.gloria_source import (DEMAND_CATEGORIES, authenticate, csv_reader_provenance, no_links,
                              numeric_chunks, require_zero, sha256, USD_PER_SOURCE_UNIT)


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def aggregate_layer(source, labels, kind, accounting_policy, output,
                    chunk_rows=512, log_progress=False):
    """Stream one native layer into signed use/origin and destination aggregates."""
    quantum, rounding = declared_source_rounding(accounting_policy)
    industries, products = labels["industry"], labels["product"]
    size, native = len(industries), len(labels["axis"])
    sectors, regions = len(labels["sectors"]), len(labels["regions"])
    columns = native if kind == "T" else regions * 6
    kept_columns = size if kind == "T" else columns
    inverse_product = np.full(native, -1, dtype=int)
    inverse_product[products] = np.arange(size)
    row_sum = np.zeros(size); column_sum = np.zeros(kept_columns)
    row_abs = np.zeros(size); column_abs = np.zeros(kept_columns)
    row_radius = np.zeros(size); column_radius = np.zeros(kept_columns)
    matching_origin_columns = np.zeros(kept_columns)
    counts = {"positive": 0, "negative": 0, "zero": 0}
    entry = source
    validator = None
    if rounding is not None:
        validator = SourcePrecisionValidator(rounding["digits"], columns, kind, output, source)
        entry = {**source, "_validate_numeric_line": validator}
    started = time.perf_counter(); next_progress = 2400
    for start, block in numeric_chunks(entry, native, columns, chunk_rows):
        for local, row in enumerate(block):
            position = start + local
            node = inverse_product[position]
            if node < 0:
                require_zero(row[None, :], f"{kind} product-tax industry row")
                continue
            if kind == "T":
                require_zero(row[products][None, :], "product-tax product-to-product flow")
                values = row[industries]
                width = size
                country_block = slice((node // sectors) * sectors, (node // sectors + 1) * sectors)
            else:
                values = row
                width = regions * 6
                country_block = slice((node // sectors) * 6, (node // sectors + 1) * 6)
            if not np.isfinite(values).all():
                raise ValueError("Missing/non-finite product-tax flow prevents a complete signed audit")
            row_sum[node] = values.sum(); column_sum += values
            row_abs[node] = np.abs(values).sum(); column_abs += np.abs(values)
            matching_origin_columns[country_block] += values[country_block]
            counts["positive"] += int(np.count_nonzero(values > 0))
            counts["negative"] += int(np.count_nonzero(values < 0))
            counts["zero"] += int(np.count_nonzero(values == 0))
            if rounding is not None:
                radii = significant_rounding_radius(values, rounding["digits"])
                row_radius[node] = radii.sum(); column_radius += radii
        done = start + len(block)
        if log_progress and (done >= next_progress or done == native):
            print(f"Tax audit {Path(source.get('member', source['path'])).name}: "
                  f"{done}/{native} rows ({100 * done / native:.1f}%), "
                  f"{time.perf_counter() - started:.3f} seconds", flush=True)
            next_progress = (done // 2400 + 1) * 2400
    row_norm = upper_abs_sum(row_abs, width - 1)
    column_norm = upper_abs_sum(column_abs, size)
    row_bound = bound_sum(bound_product(gamma_n(width - 1), row_norm),
                          bound_product(gamma_n(1), row_norm),
                          upper_abs_sum(row_radius, width - 1),
                          np.full(size, float(bound_product(width / 2, quantum))))
    column_bound = bound_sum(bound_product(gamma_n(size), column_norm),
                             bound_product(gamma_n(1), column_norm),
                             upper_abs_sum(column_radius, size),
                             np.full(kept_columns, float(bound_product(size / 2, quantum))))
    if not np.isfinite(row_bound).all() or not np.isfinite(column_bound).all():
        raise ValueError("Non-finite numerical/source error bound in product-tax audit")
    return {"rows": row_sum, "columns": column_sum, "row_bounds": row_bound,
            "column_bounds": column_bound, "matching_origin_columns": matching_origin_columns,
            "counts": counts, "source_precision": validator.receipt if validator is not None else None,
            "structural_zero_blocks_verified": True, "source_fully_streamed": True,
            "zip_crc_verified": source.get("member") is not None,
            "seconds": time.perf_counter() - started}


def candidate_cost_audit(accounting, taxes, subsidies):
    gap = np.array([float(row["basic_input_cost_gap_usd"]) for row in accounting]) / USD_PER_SOURCE_UNIT
    basic_bound = np.array([float(row["cost_bound_usd"]) for row in accounting]) / USD_PER_SOURCE_UNIT
    residual = gap - taxes["columns"] - subsidies["columns"]
    bound = bound_sum(basic_bound, taxes["column_bounds"], subsidies["column_bounds"],
                      bound_product(gamma_n(2), np.abs(gap)),
                      bound_product(gamma_n(2), bound_sum(np.abs(gap), np.abs(taxes["columns"]),
                                                        np.abs(subsidies["columns"]))))
    if not np.isfinite(residual).all() or not np.isfinite(bound).all():
        raise ValueError("Non-finite basic input-cost gap or tax diagnostic bound")
    return residual, bound, np.abs(residual) <= bound


def audit(prepared, manifest_path, output, chunk_rows=512, log_progress=False):
    prepared, manifest_path = no_links(prepared), no_links(manifest_path)
    metadata_path = prepared / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if (metadata.get("schema") != "wlv-gloria-prepared/1" or metadata.get("source") != "GLORIA" or
            metadata.get("version") != "060" or metadata.get("price_basis") != "basic" or
            not metadata.get("accounting", {}).get("passed")):
        raise ValueError("Audit requires a completed authenticatable basic-price GLORIA060 preparation")
    if (manifest.get("schema") != "wlv-gloria-product-tax-manifest/1" or manifest.get("source") != "GLORIA" or
            manifest.get("version") != "060" or manifest.get("year") != metadata["year"] or
            manifest.get("monetary_unit") != metadata["source_unit"] or
            set(manifest.get("files", {})) != {"T4", "T5", "Y4", "Y5"}):
        raise ValueError("Pin exactly T4,T5,Y4,Y5 for the prepared year/version/source monetary unit")
    declared_source_rounding(manifest.get("accounting_policy", {}))
    output = safe_output(output); output.mkdir(parents=True, exist_ok=True)
    cache = {}
    readme = authenticate(metadata["sources"]["readme"], prepared, cache)
    if readme["sha256"] != READ_ME_SHA256:
        raise ValueError("Product-tax audit requires the pinned official GLORIA060 workbook")
    labels = read_labels(readme)
    sources = {key: authenticate(entry, manifest_path.parent, cache) for key, entry in manifest["files"].items()}
    for key, entry in sources.items():
        suffix = f"_{key[0]}-Results_{metadata['year']}_060_Markup00{key[1]}(full).csv"
        if not entry.get("member", "").endswith(suffix):
            raise ValueError("Tax audit source must identify its exact native annual valuation layer")
        if entry["sha256"] != metadata["sources"]["T"]["sha256"]:
            raise ValueError("Tax layers must originate in the same pinned complete economic archive as the basic layer")
    prepared_receipts = {}
    for name in ("accounting.csv", "nodes.csv", "demands.csv"):
        prepared_receipts[name] = authenticate({"path": str(prepared / name),
                                               "sha256": metadata["files"][name]["sha256"]}, prepared, cache)
    accounting = read_csv(prepared / "accounting.csv")
    nodes = read_csv(prepared / "nodes.csv"); demands = read_csv(prepared / "demands.csv")
    expected_nodes = [(labels["axis"][i][0], labels["axis"][i][2]) for i in labels["industry"]]
    for rows in (nodes, accounting):
        if [(row["country"], row["sector"]) for row in rows] != expected_nodes:
            raise ValueError("Prepared accounting/node coordinates differ from the native source axis")
    expected_demands = [(region[1], category) for region in labels["regions"] for category in DEMAND_CATEGORIES]
    if [(row["country"], row["category"]) for row in demands] != expected_demands:
        raise ValueError("Prepared final-demand coordinates differ from the native source axis")
    valuations = {key: aggregate_layer(entry, labels, key[0], manifest["accounting_policy"],
                                      output, chunk_rows, log_progress) for key, entry in sources.items()}
    residual, bound, inside = candidate_cost_audit(accounting, valuations["T4"], valuations["T5"])
    rows = []
    for i, (country, sector) in enumerate(expected_nodes):
        rows.append({"country": country, "sector": sector,
                     "basic_input_cost_gap_usd": float(accounting[i]["basic_input_cost_gap_usd"]),
                     "product_use_taxes_usd": valuations["T4"]["columns"][i] * USD_PER_SOURCE_UNIT,
                     "product_use_subsidies_signed_usd": valuations["T5"]["columns"][i] * USD_PER_SOURCE_UNIT,
                     "net_product_use_taxes_usd": (valuations["T4"]["columns"][i] + valuations["T5"]["columns"][i]) * USD_PER_SOURCE_UNIT,
                     "candidate_cost_residual_usd": residual[i] * USD_PER_SOURCE_UNIT,
                     "candidate_bound_usd": bound[i] * USD_PER_SOURCE_UNIT,
                     "candidate_within_declared_bound": int(inside[i]),
                     "source_origin_matches_use_country_net_usd": (valuations["T4"]["matching_origin_columns"][i] +
                                                                    valuations["T5"]["matching_origin_columns"][i]) * USD_PER_SOURCE_UNIT})
    write_csv(output / "input_cost_tax_candidate.csv", rows, tuple(rows[0]))
    demand_rows = [{"country": row["country"], "category": row["category"],
                    "final_demand_taxes_usd": valuations["Y4"]["columns"][i] * USD_PER_SOURCE_UNIT,
                    "final_demand_subsidies_signed_usd": valuations["Y5"]["columns"][i] * USD_PER_SOURCE_UNIT,
                    "net_final_demand_product_taxes_usd": (valuations["Y4"]["columns"][i] + valuations["Y5"]["columns"][i]) * USD_PER_SOURCE_UNIT}
                   for i, row in enumerate(demands)]
    write_csv(output / "final_demand_product_taxes.csv", demand_rows, tuple(demand_rows[0]))
    receipt = {"schema": "wlv-gloria-product-tax-audit/1", "source": "GLORIA", "version": "060", "year": metadata["year"],
               "currency": "USD", "source_unit": metadata["source_unit"], "usd_per_source_unit": USD_PER_SOURCE_UNIT,
               "prepared_metadata": {"path": str(metadata_path), "sha256": sha256(metadata_path)},
               "prepared_files": prepared_receipts, "manifest": {"path": str(manifest_path), "sha256": sha256(manifest_path)},
               "sources": sources, "readme": readme, "accounting_policy": manifest["accounting_policy"],
               "signed_layer_rule": "Net product taxes = Markup004 + source-signed Markup005; subsidy sign is not reversed",
               "candidate_identity": "Published basic input-cost gap minus columns of signed product-use tax layers",
               "cost_identity_verified": False, "prepared_inputs_modified": False, "balancing_applied": False,
               "verification_limit": "External arithmetic diagnostic only; no established primary-source per-industry mapping or promotion of the prepared cost identity",
               "geography_limit": "Native product-origin and user/demand-destination labels do not identify the recipient tax authority",
               "candidate_nodes_within_bound": int(inside.sum()), "candidate_nodes_outside_bound": int((~inside).sum()),
               "max_absolute_candidate_residual_usd": float(np.abs(residual).max()) * USD_PER_SOURCE_UNIT,
               "layers": {key: {"source_precision": values["source_precision"], "counts": values["counts"],
                                 "structural_zero_blocks_verified": values["structural_zero_blocks_verified"],
                                 "source_fully_streamed": True, "zip_crc_verified": values["zip_crc_verified"],
                                 "seconds": values["seconds"], "total_usd": float(values["columns"].sum()) * USD_PER_SOURCE_UNIT}
                          for key, values in valuations.items()},
               "csv_reader": csv_reader_provenance(),
               "producer": {"scripts/audit_gloria_product_taxes.py": sha256(__file__),
                            "scripts/export_gloria_wlv.py": sha256(ROOT / "scripts/export_gloria_wlv.py"),
                            "scripts/lib/gloria_source.py": sha256(ROOT / "scripts/lib/gloria_source.py")},
               "files": {name: {"sha256": sha256(output / name), "bytes": (output / name).stat().st_size}
                         for name in ("input_cost_tax_candidate.csv", "final_demand_product_taxes.csv")}}
    write_json(output / "metadata.json", receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chunk-rows", type=int, default=512)
    args = parser.parse_args()
    receipt = audit(args.prepared, args.manifest, args.output, args.chunk_rows, True)
    print(json.dumps({"year": receipt["year"], "cost_identity_verified": False,
                      "candidate_nodes_outside_bound": receipt["candidate_nodes_outside_bound"]}))


if __name__ == "__main__":
    main()
