"""Audit native signed margin columns against an external product-tax audit.

This is an arithmetic diagnostic, not acceptance of the prepared cost identity.
It fully streams only the four pinned local margin members with bounded memory.
"""

import argparse
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from audit_gloria_product_taxes import aggregate_layer, read_csv
from export_gloria_wlv import (bound_product, bound_sum, gamma_n, read_labels,
                              safe_output, write_csv, write_json)
from lib.gloria_source import (USD_PER_SOURCE_UNIT, authenticate,
                              csv_reader_provenance, no_links, sha256)


def check(tax_audit, output, chunk_rows=512):
    tax_audit = no_links(tax_audit)
    metadata_path = tax_audit / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if (metadata.get("schema") != "wlv-gloria-product-tax-audit/1" or
            metadata.get("source") != "GLORIA" or metadata.get("version") != "060" or
            metadata.get("cost_identity_verified") is not False):
        raise ValueError("Require the completed external GLORIA060 signed product-tax audit")
    output = safe_output(output); output.mkdir(parents=True)
    cache = {}
    readme = authenticate(metadata["readme"], tax_audit, cache)
    labels = read_labels(readme)
    fiscal_csv = tax_audit / "input_cost_tax_candidate.csv"
    authenticate({"path": str(fiscal_csv), "sha256": metadata["files"][fiscal_csv.name]["sha256"]},
                 tax_audit, cache)
    fiscal_rows = read_csv(fiscal_csv)
    expected = [(labels["axis"][i][0], labels["axis"][i][2]) for i in labels["industry"]]
    if [(row["country"], row["sector"]) for row in fiscal_rows] != expected:
        raise ValueError("Fiscal audit and native labels differ")
    sources = {}
    for kind in ("T", "Y"):
        basic = metadata["sources"][kind + "4"]
        for layer in (2, 3):
            entry = {"path": basic["path"], "sha256": basic["sha256"],
                     "member": basic["member"].replace("Markup004", f"Markup00{layer}")}
            sources[f"{kind}{layer}"] = authenticate(entry, tax_audit, cache)
    margins = {key: aggregate_layer(source, labels, key[0], metadata["accounting_policy"],
                                    output, chunk_rows, True) for key, source in sources.items()}
    # The fiscal CSV is printed at 17 digits. Carry a conservative conversion
    # bound for its USD -> source-unit round trip and the additional subtraction.
    fiscal_residual = np.array([float(row["candidate_cost_residual_usd"])
                               for row in fiscal_rows]) / USD_PER_SOURCE_UNIT
    fiscal_bound = np.array([float(row["candidate_bound_usd"])
                            for row in fiscal_rows]) / USD_PER_SOURCE_UNIT
    trade = margins["T2"]["columns"]; transport = margins["T3"]["columns"]
    residual = fiscal_residual - trade - transport
    bounds = bound_sum(fiscal_bound, margins["T2"]["column_bounds"],
        margins["T3"]["column_bounds"], bound_product(gamma_n(3), np.abs(fiscal_residual)),
        bound_product(gamma_n(2), bound_sum(np.abs(fiscal_residual), np.abs(trade), np.abs(transport))))
    if not np.isfinite(residual).all() or not np.isfinite(bounds).all():
        raise ValueError("Non-finite additional margin diagnostic")
    inside = np.abs(residual) <= bounds
    rows = []
    for i, (country, sector) in enumerate(expected):
        rows.append({"country": country, "sector": sector,
            "tax_only_candidate_residual_usd": fiscal_residual[i] * USD_PER_SOURCE_UNIT,
            "trade_margin_signed_column_usd": trade[i] * USD_PER_SOURCE_UNIT,
            "trade_margin_column_bound_usd": margins["T2"]["column_bounds"][i] * USD_PER_SOURCE_UNIT,
            "transport_margin_signed_column_usd": transport[i] * USD_PER_SOURCE_UNIT,
            "transport_margin_column_bound_usd": margins["T3"]["column_bounds"][i] * USD_PER_SOURCE_UNIT,
            "all_layers_candidate_residual_usd": residual[i] * USD_PER_SOURCE_UNIT,
            "all_layers_candidate_bound_usd": bounds[i] * USD_PER_SOURCE_UNIT,
            "all_layers_candidate_within_bound": int(inside[i])})
    filename = "input-cost-margin-candidate.csv"
    write_csv(output / filename, rows, tuple(rows[0]))
    stats = {}
    for key, layer in margins.items():
        stats[key] = {"source_precision": layer["source_precision"], "counts": layer["counts"],
            "full_stream_verified": layer["source_fully_streamed"], "full_zip_crc_verified": layer["zip_crc_verified"],
            "structural_zero_blocks_verified": layer["structural_zero_blocks_verified"], "seconds": layer["seconds"],
            "signed_total_usd": float(layer["columns"].sum()) * USD_PER_SOURCE_UNIT,
            "max_absolute_signed_column_usd": float(np.abs(layer["columns"]).max()) * USD_PER_SOURCE_UNIT,
            "columns_not_containing_zero_in_declared_interval":
                int(np.count_nonzero(np.abs(layer["columns"]) > layer["column_bounds"]))}
    receipt = {"schema": "wlv-gloria-margin-cost-diagnostic/1", "source": "GLORIA", "version": "060",
        "year": metadata["year"], "currency": "USD", "cost_identity_verified": False,
        "prepared_inputs_modified": False, "balancing_applied": False,
        "source_signs_preserved": True, "source_policy_unchanged": metadata["accounting_policy"],
        "source_assumption": "Five significant digits and exact printed zero; full observed lexemes checked",
        "tax_audit_metadata": {"path": str(metadata_path), "sha256": sha256(metadata_path)},
        "tax_audit_candidate": {"path": str(fiscal_csv), "sha256": sha256(fiscal_csv)},
        "sources": sources, "readme": readme, "layers": stats,
        "candidate_identity": "Basic input-cost gap minus source-signed T004+T005+T002+T003 columns",
        "source_identity_scope": "Release notes p6-p7 give the macro identity and request004/005; margin column totals independently checked, without promotion of per-industry identity",
        "tax_only_outside_bound": metadata["candidate_nodes_outside_bound"],
        "all_layers_candidate_nodes_outside_bound": int((~inside).sum()),
        "all_layers_max_absolute_candidate_residual_usd": float(np.abs(residual).max()) * USD_PER_SOURCE_UNIT,
        "csv_reader": csv_reader_provenance(), "producer_sha256": sha256(Path(__file__)),
        "aggregation_code_sha256": sha256(Path(__file__).resolve().parents[2] / "scripts/audit_gloria_product_taxes.py"),
        "files": {filename: {"sha256": sha256(output / filename), "bytes": (output / filename).stat().st_size}}}
    write_json(output / "metadata.json", receipt)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tax-audit", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--chunk-rows", type=int, default=512)
    args = parser.parse_args()
    receipt = check(args.tax_audit, args.output, args.chunk_rows)
    print(json.dumps({"cost_identity_verified": False,
        "tax_only_outside_bound": receipt["tax_only_outside_bound"],
        "all_layers_candidate_nodes_outside_bound": receipt["all_layers_candidate_nodes_outside_bound"],
        "layers": {key: {name: value for name, value in layer.items() if name != "source_precision"}
                   for key, layer in receipt["layers"].items()}}), flush=True)
