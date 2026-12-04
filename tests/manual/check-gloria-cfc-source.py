"""Independently map prepared CFC to official ReadMe row/column labels and V text.

Selection uses exact workbook label lookups, not the adapter's VA index constants.
Only evidence is written; prepared inputs and computation contracts are read-only.
"""

import argparse
import csv
from decimal import Decimal, localcontext
import hashlib
import json
from pathlib import Path
import struct
import sys
import time
import zipfile

import openpyxl

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from export_gloria_wlv import READ_ME_SHA256, safe_output, write_csv, write_json
from lib.gloria_source import no_links, sha256


def workbook_records(book, sheet):
    iterator = iter(book[sheet].values)
    header = next(iterator)
    return [dict(zip(header, row)) for row in iterator]


def inspect(prepared, output):
    started = time.perf_counter()
    prepared = no_links(prepared)
    metadata_path = prepared / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
    if metadata.get("schema") != "wlv-gloria-prepared/1" or metadata.get("version") != "060":
        raise ValueError("Requires native prepared GLORIA060 data")
    nodes_path = prepared / "nodes.csv"
    if sha256(nodes_path) != metadata["files"]["nodes.csv"]["sha256"]:
        raise ValueError("Prepared nodes hash differs from the receipt")
    with nodes_path.open(encoding="utf-8-sig", newline="") as stream:
        nodes = list(csv.DictReader(stream))
    readme = no_links(metadata["sources"]["readme"]["path"])
    if sha256(readme) != READ_ME_SHA256 or metadata["sources"]["readme"]["sha256"] != READ_ME_SHA256:
        raise ValueError("Official ReadMe hash differs")
    book = openpyxl.load_workbook(readme, read_only=True, data_only=True)
    try:
        accounts = workbook_records(book, "Value added and final demand")
        regions = workbook_records(book, "Regions")
        sectors = workbook_records(book, "Sectors")
        sequential = workbook_records(book, "Sequential region-sector labels")
    finally:
        book.close()
    cfc_accounts = [row for row in accounts if row["Value_added_names"].endswith(" K.1")]
    if len(cfc_accounts) != 1:
        raise ValueError("ReadMe does not identify CFC uniquely")
    account = cfc_accounts[0]
    native_columns = {row["Sequential_regionSector_labels"]: row["Lfd_Nr"] - 1 for row in sequential}
    native_va_rows = {row["Sequential_valueAdded_labels"]: row["Lfd_Nr"] - 1 for row in sequential
                      if row["Sequential_valueAdded_labels"] is not None}
    region_by_code = {row["Region_acronyms"]: row for row in regions}
    sector_by_id = {str(row["Lfd_Nr"]): row for row in sectors}
    if len(nodes) != len(regions) * len(sectors):
        raise ValueError("Prepared node coverage differs from native region-sector labels")
    selected = {}
    for node in nodes:
        region = region_by_code[node["country"]]
        sector = sector_by_id[node["sector"]]
        region_prefix = f"{region['Region_names']} ({region['Region_acronyms']}) "
        exact_column_label = region_prefix + sector["Sector_names"] + " industry"
        exact_row_label = region_prefix + account["Value_added_names"]
        row_position = native_va_rows[exact_row_label]
        column_position = native_columns[exact_column_label]
        selected.setdefault(row_position, {})[column_position] = (node, exact_row_label, exact_column_label)
    if len(selected) != len(regions) or sum(map(len, selected.values())) != len(nodes):
        raise ValueError("CFC label lookup does not uniquely cover every native prepared node")
    source = metadata["sources"]["V"]
    source_path = no_links(source["path"])
    archive = None
    crc = None
    if source.get("member"):
        archive = zipfile.ZipFile(source_path)
        crc = f"{archive.getinfo(source['member']).CRC:08x}"
        if crc != source["member_crc32"]:
            raise ValueError("V member CRC differs from prepared source receipt")
        stream = archive.open(source["member"])
    else:
        stream = source_path.open("rb")
    source_digest = hashlib.sha256()
    negatives = []; mismatches = []
    observed = 0; row_count = 0; foreign_nonzero = 0
    negative_by_country = {}; total = Decimal(0); negative_total = Decimal(0)
    max_decimal_error = Decimal(0)
    with localcontext() as context:
        context.prec = 80
        try:
            with stream:
                for position, binary_line in enumerate(stream):
                    source_digest.update(binary_line)
                    tokens = next(csv.reader([binary_line.decode("utf-8-sig")]))
                    row_count += 1
                    if len(tokens) != len(sequential):
                        raise ValueError("Native V source width differs from official sequential labels")
                    if position not in selected:
                        continue
                    domestic = selected[position]
                    for column, token in enumerate(tokens):
                        if column not in domestic:
                            if Decimal(token) != 0:
                                foreign_nonzero += 1
                            continue
                        node, row_label, column_label = domestic[column]
                        exact_source = Decimal(token)
                        source_usd = exact_source * Decimal(1000)
                        prepared_cfc = float(node["cfc"])
                        expected_binary_usd = float(token) * 1000.0
                        equal = struct.pack("<d", prepared_cfc) == struct.pack("<d", expected_binary_usd)
                        observed += 1
                        total += source_usd
                        max_decimal_error = max(max_decimal_error, abs(Decimal.from_float(prepared_cfc) - source_usd))
                        if not equal:
                            mismatches.append({"country": node["country"], "sector": node["sector"],
                                               "source_lexeme": token, "prepared_cfc_usd": prepared_cfc,
                                               "expected_binary_usd": expected_binary_usd})
                        if exact_source < 0:
                            negative_total += source_usd
                            negative_by_country[node["country"]] = negative_by_country.get(node["country"], 0) + 1
                            negatives.append({"country": node["country"], "sector": node["sector"], "label": node["label"],
                                              "source_value_added_row_one_based": position + 1,
                                              "source_native_column_one_based": column + 1,
                                              "official_value_added_label": row_label,
                                              "official_native_column_label": column_label,
                                              "official_account_id": account["Lfd_Nr"],
                                              "official_account": account["Value_added_names"],
                                              "source_lexeme": token, "source_cfc_usd_decimal": str(source_usd),
                                              "prepared_cfc_usd": prepared_cfc, "bitwise_matches_source_times_1000": int(equal)})
        finally:
            if archive is not None:
                archive.close()
    if row_count != len(native_va_rows) or observed != len(nodes) or foreign_nonzero:
        raise ValueError("Native CFC rows do not preserve complete domestic accounting coverage")
    member_digest = source_digest.hexdigest()
    if not source.get("member") and member_digest != source["sha256"]:
        raise ValueError("Original uncompressed V source hash differs")
    if sha256(nodes_path) != metadata["files"]["nodes.csv"]["sha256"]:
        raise ValueError("Prepared nodes changed during the audit")
    negative_path = output / f"negative-cfc-source-{metadata['year']}.csv"
    fields = ("country", "sector", "label", "source_value_added_row_one_based", "source_native_column_one_based",
              "official_value_added_label", "official_native_column_label", "official_account_id", "official_account",
              "source_lexeme", "source_cfc_usd_decimal", "prepared_cfc_usd", "bitwise_matches_source_times_1000")
    write_csv(negative_path, negatives, fields)
    receipt = {"year": metadata["year"], "source": "GLORIA", "version": "060",
               "prepared_metadata": {"path": str(metadata_path), "sha256": sha256(metadata_path)},
               "prepared_nodes": {"path": str(nodes_path), "sha256": sha256(nodes_path)},
               "readme": {"path": str(readme), "sha256": READ_ME_SHA256},
               "official_account": account, "selection": "Exact ReadMe sequential VA-row and industry-column label lookup; adapter VA constants unused",
               "source": source, "source_v_uncompressed_sha256": member_digest,
               "source_zip_crc_verified": source.get("member") is not None,
               "archive_sha256_recomputed_by_this_cfc_audit": False if source.get("member") else None,
               "full_source_rows_read": row_count, "native_source_columns": len(sequential),
               "cfc_regions_checked": len(selected), "cfc_nodes_checked": observed,
               "outside_domestic_industry_cfc_nonzero": foreign_nonzero,
               "negative_cfc_nodes": len(negatives), "negative_nodes_by_country": negative_by_country,
               "source_negative_cfc_usd_decimal": str(negative_total), "source_total_cfc_usd_decimal": str(total),
               "source_to_prepared_bitwise_mismatches": len(mismatches), "mismatch_examples": mismatches[:10],
               "max_difference_from_exact_decimal_usd": str(max_decimal_error),
               "negative_values_origin": "Published signed K.1 source observations; no selection from net mixed income or net operating surplus",
               "prepared_inputs_modified": False, "negative_values_clipped": False,
               "passed": len(mismatches) == 0,
               "evidence": {"path": str(negative_path), "sha256": sha256(negative_path), "bytes": negative_path.stat().st_size},
               "seconds": time.perf_counter() - started}
    write_json(output / f"cfc-source-{metadata['year']}.json", receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", type=Path, required=True, action="append")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = safe_output(args.output); output.mkdir(parents=True, exist_ok=True)
    receipts = [inspect(path, output) for path in args.prepared]
    write_json(output / "metadata.json", {"schema": "wlv-gloria-cfc-source-audit/1", "years": receipts,
                                          "producer_sha256": sha256(__file__),
                                          "prepared_inputs_modified": False, "passed": all(r["passed"] for r in receipts)})
    for receipt in receipts:
        print(json.dumps({"year": receipt["year"], "negative_nodes": receipt["negative_cfc_nodes"],
                          "bitwise_mismatches": receipt["source_to_prepared_bitwise_mismatches"],
                          "official_account": receipt["official_account"], "seconds": receipt["seconds"]}), flush=True)


if __name__ == "__main__":
    main()
