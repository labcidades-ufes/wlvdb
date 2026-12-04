"""Stream authenticated GLORIA 060 MR-SUT inputs to the WLV annual contract.

Only verified diagonal supply permits identifying corresponding products and
industries. Source observations, including signed final demand and unavailable
employment, remain intact. This exporter never estimates working hours.
"""

import argparse
import csv
import json
import os
from pathlib import Path
import re
import shutil
import time

import numpy as np
import openpyxl

from lib.gloria_source import (authenticate, DEMAND_CATEGORIES, EMPLOYMENT_IDS,
                              MONETARY_UNIT, no_links, numeric_chunks,
                              PARSER_REFERENCE, require_zero, sha256, csv_reader_provenance,
                              USD_PER_SOURCE_UNIT, VA_CODES)


ROOT = Path(__file__).resolve().parents[1]
READ_ME_SHA256 = "8840c91ec3d694706fc179c95d73de094beb4ba5f6f1c45927f631804be87134"
NODE_FIELDS = ("country", "sector", "label", "x", "people", "productive_strict",
               "productive_broad", "compensation_empe", "cfc",
               "operating_surplus_net", "mixed_income_net", "value_added")


def safe_output(path):
    campaign = no_links(os.environ["WLV_CAMPAIGN_ROOT"])
    record = json.loads((campaign / ".campaign.json").read_text(encoding="utf-8-sig"))
    if (campaign.parent != ROOT / "temp" or campaign.name == "054" or
            record.get("schema") != "wlv-campaign/1" or record.get("status") != "active" or
            record.get("id") != campaign.name):
        raise ValueError("Use an active managed campaign in this repository")
    for name in ("TEMP", "TMP", "TMPDIR"):
        if no_links(os.environ[name]) != campaign / "scratch":
            raise ValueError(f"{name} must point to the campaign scratch directory")
    path = no_links(path)
    if path == campaign or not path.is_relative_to(campaign):
        raise ValueError("Output must stay inside the active campaign")
    if path.exists() and any(path.iterdir()):
        raise ValueError("Refusing to overwrite a nonempty GLORIA output directory")
    return path


def write_json(path, value):
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    path.write_text(payload, encoding="utf-8")
    if path.read_text(encoding="utf-8") != payload:
        raise ValueError("JSON UTF-8 round trip differs")


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: ("" if isinstance(row[key], (float, np.floating)) and
                                    np.isnan(row[key]) else row[key]) for key in fields})
    with path.open(encoding="utf-8", newline="") as stream:
        recovered = list(csv.DictReader(stream))
    if len(recovered) != len(rows):
        raise ValueError("CSV row-count round trip differs")
    for original, back in zip(rows, recovered):
        for key in fields:
            if isinstance(original[key], str) and original[key] != back[key]:
                raise ValueError(f"CSV UTF-8 round trip differs: {key}")
            if isinstance(original[key], (float, np.floating)) and np.isfinite(original[key]):
                if float(back[key]) != original[key]:
                    raise ValueError(f"CSV numeric round trip differs: {key}")


def records(book, sheet, columns):
    rows = iter(book[sheet].values)
    header = next(rows)
    if not set(columns) <= set(header):
        raise ValueError(f"Official workbook header changed: {sheet}")
    positions = [header.index(name) for name in columns]
    return [tuple(row[i] for i in positions) for row in rows]


def read_labels(entry, expected_shape=(164, 120), expected_satellites=6130):
    book = openpyxl.load_workbook(entry["path"], read_only=True, data_only=True)
    try:
        regions = records(book, "Regions", ("Lfd_Nr", "Region_acronyms", "Region_names"))
        sectors = records(book, "Sectors", ("Lfd_Nr", "Sector_names"))
        categories = records(book, "Value added and final demand",
                             ("Lfd_Nr", "Value_added_names", "Final_demand_names"))
        satellites = records(book, "Satellites",
                             ("Lfd_Nr", "Sat_head_indicator", "Sat_indicator", "Sat_unit"))
        if (len(regions), len(sectors)) != expected_shape or len(satellites) != expected_satellites:
            raise ValueError("GLORIA release country/sector/satellite dimensions changed")
        for name, rows in (("Regions", regions), ("Sectors", sectors), ("Satellites", satellites),
                           ("Value added and final demand", categories)):
            if [r[0] for r in rows] != list(range(1, len(rows) + 1)):
                raise ValueError(f"Workbook sequential IDs changed: {name}")
        if len(categories) != 6 or [r[1].rsplit(" ", 1)[-1] for r in categories] != list(VA_CODES):
            raise ValueError("Value-added account definitions/order changed")
        fd_codes = ("P.3h", "P.3n", "P.3g", "P.51", "P.52", "P.53")
        if [r[2].rsplit(" ", 1)[-1] for r in categories] != list(fd_codes):
            raise ValueError("Six final-demand categories/order changed")
        if len(set(r[1] for r in regions)) != len(regions) or len(set(r[1] for r in sectors)) != len(sectors):
            raise ValueError("Duplicated GLORIA regions or sector labels")
        axis = [(region[1], system, str(sector[0]), sector[1])
                for region in regions for system in ("industry", "product") for sector in sectors]
        expected_t = [f"{region[2]} ({region[1]}) {sector[1]} {system}"
                      for region in regions for system in ("industry", "product") for sector in sectors]
        expected_y = [f"{region[2]} ({region[1]}) {category[2]}" for region in regions for category in categories]
        expected_v = [f"{region[2]} ({region[1]}) {category[1]}" for region in regions for category in categories]
        sequential = records(book, "Sequential region-sector labels",
                             ("Lfd_Nr", "Sequential_regionSector_labels",
                              "Sequential_finalDemand_labels", "Sequential_valueAdded_labels"))
        if [r[0] for r in sequential] != list(range(1, len(axis) + 1)):
            raise ValueError("Sequential MR-SUT label IDs changed")
        if [r[1] for r in sequential] != expected_t:
            raise ValueError("Sequential MR-SUT labels disagree with region/entity/sector order")
        for col, expected in ((2, expected_y), (3, expected_v)):
            if [r[col] for r in sequential[:len(expected)]] != expected or any(
                    r[col] is not None for r in sequential[len(expected):]):
                raise ValueError("Sequential final-demand/value-added labels changed")
        valuations = records(book, "Valuations", ("Lfd_Nr", "Valuation_names"))
        if not valuations or valuations[0] != (1, "Basic prices"):
            raise ValueError("Basic-price valuation layer changed")
        structure = list(book["MR-SUT structure"].values)
        if (structure[3][4] != "Supply region 1" or
                structure[4][3] != "Domestic use region 1" or
                structure[4][5] != "Trade region 1 to region 2"):
            raise ValueError("Official MR-SUT supply/use orientation changed")
        for account_id, expected in zip(EMPLOYMENT_IDS, (
                ("Employment", "Female", "ppl"), ("Employment", "Male", "ppl"),
                ("Employment skill", "Employment_skill_high", "ppl"),
                ("Employment skill", "Employment_skill_middle", "ppl"),
                ("Employment skill", "Employment_skill_low", "ppl"))):
            if tuple(satellites[account_id - 1][1:]) != expected:
                raise ValueError(f"Employment satellite definition/unit changed: {account_id}")
        return {"regions": regions, "sectors": sectors, "axis": axis, "categories": categories,
                "satellites": satellites, "industry": np.flatnonzero([a[1] == "industry" for a in axis]),
                "product": np.flatnonzero([a[1] == "product" for a in axis])}
    finally:
        book.close()


def read_classification(entry, labels):
    with Path(entry["path"]).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"sector", "label", "productive_strict", "productive_broad"} <= set(reader.fieldnames or []):
            raise ValueError("Classification requires sector, label, productive_strict and productive_broad")
        rows = list(reader)
    mapping = {row["sector"]: row for row in rows}
    expected = {str(number): name for number, name in labels["sectors"]}
    if len(mapping) != len(rows) or set(mapping) != set(expected):
        raise ValueError("Classification must exactly cover the native GLORIA sectors once")
    for sector, row in mapping.items():
        if row["label"] != expected[sector]:
            raise ValueError(f"Classification sector label differs from official ReadMe: {sector}")
        if row["productive_strict"] not in ("0", "1") or row["productive_broad"] not in ("0", "1"):
            raise ValueError("Productive masks must be binary")
        if int(row["productive_strict"]) > int(row["productive_broad"]):
            raise ValueError("Strict productive boundary must be a subset of broad")
    return mapping


def unit_contract(entry):
    contract = json.loads(Path(entry["path"]).read_text(encoding="utf-8-sig"))
    expected = {"source": "GLORIA", "version": "060", "monetary_unit": MONETARY_UNIT,
                "usd_per_source_unit": USD_PER_SOURCE_UNIT, "price_layer": "basic"}
    if any(contract.get(key) != value for key, value in expected.items()):
        raise ValueError("Pinned GLORIA source-unit contract disagrees with this adapter")
    provenance = contract.get("provenance")
    if not isinstance(provenance, dict) or not provenance.get("url") or not provenance.get("declaration"):
        raise ValueError("Unit contract requires a primary-source URL and exact monetary declaration")
    if contract.get("readme_sha256") != READ_ME_SHA256:
        raise ValueError("Unit contract must pin the official GLORIA 060 workbook")
    return contract


def gamma_n(operations):
    """Upward bound k*u/(1-k*u), with IEEE binary64 unit roundoff u."""
    if type(operations) is not int or operations < 0:
        raise ValueError("Floating-operation count must be a nonnegative integer")
    if operations == 0:
        return 0.0
    ku = operations * (np.finfo(float).eps / 2)
    if ku >= 1:
        raise ValueError("Floating-operation count exceeds the gamma bound domain")
    return float(np.nextafter(ku / (1 - ku), np.inf))


def bound_sum(*terms):
    """Sum nonnegative error bounds with outward rounding, retaining exact zero."""
    result = np.zeros_like(np.asarray(terms[0], dtype=float))
    for term in terms:
        term = np.asarray(term, dtype=float)
        total = result + term
        result = np.where(total == 0, 0.0, np.nextafter(total, np.inf))
    return result


def bound_product(coefficient, values):
    product = coefficient * np.asarray(values, dtype=float)
    return np.where(product == 0, 0.0, np.nextafter(product, np.inf))


def upper_abs_sum(computed, operations):
    """Recover an upper bound on the exact norm from its floating sum."""
    denominator = np.nextafter(1 - gamma_n(operations), -np.inf)
    computed = np.asarray(computed, dtype=float)
    result = computed / denominator
    return np.where(computed == 0, 0.0, np.nextafter(result, np.inf))


def significant_token_pattern(digits):
    """Decimal values on a <=digits grid, allowing insignificant trailing zeroes."""
    alternatives = [r"0+(?:\.0*)?", r"\.0+",
                    rf"0*[1-9]\d{{0,{digits - 1}}}0*(?:\.0*)?",
                    rf"0*\.0*[1-9]\d{{0,{digits - 1}}}0*"]
    # If a nonzero fractional digit follows the integer part, integer zeroes
    # count toward significance too. Enumerating the decimal-point positions
    # keeps validation in the regex engine rather than a Python cell loop.
    for integer_digits in range(1, digits):
        alternatives.append(rf"0*[1-9]\d{{{integer_digits - 1}}}\."
                            rf"\d{{0,{digits - integer_digits - 1}}}[1-9]0*")
    return r"[+-]?(?:" + "|".join(alternatives) + r")(?:[eE][+-]?\d+)?"


class SourcePrecisionValidator:
    """Audit the original CSV text in C-backed regex matching during streaming."""
    def __init__(self, digits, columns, table, output, source):
        token = significant_token_pattern(digits)
        self.token = re.compile(r"(?:" + token + r"|NA|NaN|nan|N/A)?", re.ASCII)
        # CSV parsing already enforces numeric syntax. Scan for a mantissa with
        # a nonzero digit beyond the allowed significant positions, excluding
        # decimal points, leading zeroes, trailing zeroes and exponent digits.
        # Searching only violations avoids a large match object for every cell.
        self.violation = re.compile(r"(?:^|,)[ \t]*[+-]?0*\.?0*[1-9]"
                                    rf"(?:\.?\d){{{digits - 1}}}(?:\.?\d)*\.?[1-9]", re.ASCII)
        self.columns, self.table, self.output, self.source = columns, table, output, source
        self.rows = 0
        self.receipt = {"table": table, "digits": digits,
                        "method": "full original-text excess-significance scan; numeric syntax and width checked by CSV reader",
                        "rows_checked": 0, "cells_checked": 0, "grid_violation_count": 0,
                        "all_published_values_on_declared_grid": True}

    def __call__(self, line, row_number):
        if self.violation.search(line) is not None:
            violations = [{"column_one_based": i + 1, "lexeme": token}
                          for i, token in enumerate(line.rstrip("\r\n").split(","))
                          if self.token.fullmatch(token.strip()) is None]
            self.receipt.update(all_published_values_on_declared_grid=False,
                                grid_violation_count=len(violations), first_invalid_row=row_number)
            write_json(self.output / "source_precision_failure.json",
                       {"source": self.source, "validation": self.receipt,
                        "examples": violations[:10], "balancing_applied": False})
            raise ValueError(f"Published {self.table} decimal precision exceeds the declared grid at row {row_number}")
        self.rows += 1
        self.receipt.update(rows_checked=self.rows, cells_checked=self.rows * self.columns)


def declared_source_rounding(accounting_policy):
    if accounting_policy.get("id") != "strict-source-rounding":
        raise ValueError("Only an explicit strict-source-rounding accounting policy is supported")
    quantum = accounting_policy.get("source_quantum")
    if type(quantum) not in (int, float) or not np.isfinite(quantum) or quantum < 0:
        raise ValueError("Accounting policy requires a finite nonnegative source_quantum")
    rounding = accounting_policy.get("source_rounding")
    if rounding is not None:
        if (not isinstance(rounding, dict) or rounding.get("kind") != "significant_digits" or
                type(rounding.get("digits")) is not int or not 1 <= rounding["digits"] <= 15 or
                rounding.get("zero_policy") != "exact_published_zero" or
                rounding.get("assumption") is not True or not isinstance(rounding.get("evidence"), dict)):
            raise ValueError("Declare significant digits, exact published zero and evidence as an explicit rounding assumption")
        if quantum != 0:
            raise ValueError("Significant-digit intervals and a nonzero uniform source_quantum cannot be combined")
    return quantum, rounding


def significant_rounding_radius(values, digits):
    """Outward-rounded half-unit in the last significant decimal place.

    Decimal grid validation precedes use. Values within machine uncertainty of
    a power of ten use the larger exponent, preventing log10 boundary error
    from shrinking an interval. A published power of ten therefore gets the
    conservative interval on its larger-magnitude side. Published zero is exact.
    """
    values = np.asarray(values, dtype=float)
    radius = np.zeros_like(values)
    nonzero = np.isfinite(values) & (values != 0)
    magnitude = np.abs(values[nonzero])
    logarithm = np.log10(magnitude)
    near_integer = np.abs(logarithm - np.rint(logarithm)) <= 8 * np.finfo(float).eps * np.maximum(np.abs(logarithm), 1)
    exponent = np.where(near_integer, np.rint(logarithm), np.floor(logarithm))
    radius[nonzero] = np.nextafter(0.5 * np.power(10.0, exponent - digits + 1), np.inf)
    radius[~np.isfinite(values)] = np.nan
    return radius


def accounting_bounds(size, demands, x, z_rows, z_columns, z_abs_rows,
                      z_abs_columns, y_rows, y_abs_rows, va, source_quantum,
                      source_rounding_errors=None):
    """Bound parsing, summation and residual arithmetic without fitting a gap.

    Row reductions need at most terms-1 additions; column accumulation performs
    size additions from zero. Signed cancellations use absolute norms. Source
    quantum is a separate caller declaration, never inferred from the residual.
    gamma_1 also covers correctly rounded decimal-to-binary64 conversion.
    """
    z_row_norm = upper_abs_sum(z_abs_rows, size - 1)
    z_column_norm = upper_abs_sum(z_abs_columns, size)
    y_norm = upper_abs_sum(y_abs_rows, demands - 1)
    va_sum = va.sum(axis=0)
    va_norm = upper_abs_sum(np.abs(va).sum(axis=0), va.shape[0] - 1)
    sales_arithmetic = bound_sum(
        bound_product(gamma_n(size - 1), z_row_norm),
        bound_product(gamma_n(demands - 1), y_norm),
        bound_product(gamma_n(2), bound_sum(np.abs(x), np.abs(z_rows), np.abs(y_rows))),
        bound_product(gamma_n(1), bound_sum(np.abs(x), z_row_norm, y_norm)))
    costs_arithmetic = bound_sum(
        bound_product(gamma_n(size), z_column_norm),
        bound_product(gamma_n(va.shape[0] - 1), va_norm),
        bound_product(gamma_n(2), bound_sum(np.abs(x), np.abs(z_columns), np.abs(va_sum))),
        bound_product(gamma_n(1), bound_sum(np.abs(x), z_column_norm, va_norm)))
    if source_rounding_errors is None:
        sales_source = np.full_like(x, float(bound_product((size + demands + 1) / 2, source_quantum)))
        costs_source = np.full_like(x, float(bound_product((size + va.shape[0] + 1) / 2, source_quantum)))
    else:
        sales_source = bound_sum(source_rounding_errors["x"],
                                 upper_abs_sum(source_rounding_errors["z_rows"], size - 1),
                                 upper_abs_sum(source_rounding_errors["y_rows"], demands - 1))
        costs_source = bound_sum(source_rounding_errors["x"],
                                 upper_abs_sum(source_rounding_errors["z_columns"], size),
                                 upper_abs_sum(source_rounding_errors["va"].sum(axis=0), va.shape[0] - 1))
    return {"sales": bound_sum(sales_arithmetic, sales_source),
            "costs": bound_sum(costs_arithmetic, costs_source),
            "sales_floating": sales_arithmetic, "costs_floating": costs_arithmetic,
            "sales_source": sales_source, "costs_source": costs_source,
            "policy": {"id": "ieee754-binary64-gamma-n/1", "unit_roundoff": np.finfo(float).eps / 2,
                       "gamma_definition": "k*u/(1-k*u), rounded upwards",
                       "operations": {"use_row_sum": size - 1, "use_column_accumulation": size,
                                      "final_demand_row_sum": demands - 1,
                                      "value_added_sum": va.shape[0] - 1,
                                      "residual_subtractions": 2, "decimal_conversion": 1},
                       "absolute_norms": "Upper bounds recovered from computed absolute sums; outward-rounded error sums",
                       "final_demand": "Summed directly from source values before USD conversion",
                       "underflow_overflow": "Bounds assume finite normal arithmetic; non-finite residuals or bounds reject acceptance",
                       "source_quantum": source_quantum, "balancing_applied": False}}


def parse_sut(sources, labels, output, accounting_policy, chunk_rows=512, log_progress=False):
    if type(chunk_rows) is not int or chunk_rows < 1:
        raise ValueError("chunk_rows must be a positive integer")
    timings = {}
    def stage_start(name, rows):
        if log_progress:
            print(f"Reading {name}: {rows} source rows, chunks of {chunk_rows}", flush=True)
        return time.perf_counter()
    def stage_finish(name, started):
        timings[name] = time.perf_counter() - started
        if log_progress:
            print(f"Finished {name}: {timings[name]:.3f} seconds", flush=True)
    industries, products = labels["industry"], labels["product"]
    size, native = len(industries), len(labels["axis"])
    regions, sectors = len(labels["regions"]), len(labels["sectors"])
    demands = regions * 6
    quantum, rounding = declared_source_rounding(accounting_policy)
    precision = {}
    def chunks(table, rows, columns):
        entry = sources[table]
        if rounding is not None and table in ("T", "Y", "V"):
            validator = SourcePrecisionValidator(rounding["digits"], columns, table, output, entry)
            entry = {**entry, "_validate_numeric_line": validator}
            precision[table] = validator.receipt
        return numeric_chunks(entry, rows, columns, chunk_rows)
    needed = 8 * size * (size + demands) + 4096 * size
    if shutil.disk_usage(output).free < needed:
        raise ValueError(f"Insufficient space in the campaign volume; need at least {needed} output bytes")
    z = np.memmap(output / "Z.bin.part", mode="w+", dtype="<f8", shape=(size, size), order="F")
    y = np.memmap(output / "Y.bin.part", mode="w+", dtype="<f8", shape=(size, demands), order="F")
    inverse_i = np.full(native, -1, dtype=int); inverse_i[industries] = np.arange(size)
    inverse_p = np.full(native, -1, dtype=int); inverse_p[products] = np.arange(size)
    x = np.empty(size); z_rows = np.empty(size); z_columns = np.zeros(size)
    z_abs_rows = np.empty(size); z_abs_columns = np.zeros(size)
    rounding_errors = {"x": np.zeros(size), "z_rows": np.zeros(size), "z_columns": np.zeros(size),
                       "y_rows": np.zeros(size), "va": np.zeros((6, size))} if rounding is not None else None
    started = stage_start("T", native); next_progress = 2400
    for start, block in chunks("T", native, native):
        for local, row in enumerate(block):
            position = start + local
            if inverse_i[position] >= 0:
                node = inverse_i[position]
                require_zero(row[industries][None, :], "industry-to-industry flow")
                supply = row[products].copy()
                x[node] = supply[node]
                if rounding_errors is not None:
                    rounding_errors["x"][node] = significant_rounding_radius(supply[node], rounding["digits"])
                supply[node] = 0
                if np.any(~np.isfinite(supply) | (supply != 0)):
                    other = int(np.flatnonzero(~np.isfinite(supply) | (supply != 0))[0])
                    raise ValueError(f"Supply is not diagonal (co-production): industry {node}, product {other}")
                if not np.isfinite(x[node]) or x[node] < 0:
                    raise ValueError(f"Unavailable/negative native supply output at node {node}")
            else:
                node = inverse_p[position]
                require_zero(row[products][None, :], "product-to-product flow")
                use = row[industries]
                z[node, :] = use * USD_PER_SOURCE_UNIT
                z_rows[node] = use.sum(); z_columns += use
                z_abs_rows[node] = np.abs(use).sum(); z_abs_columns += np.abs(use)
                if rounding_errors is not None:
                    radii = significant_rounding_radius(use, rounding["digits"])
                    rounding_errors["z_rows"][node] = radii.sum()
                    rounding_errors["z_columns"] += radii
        done = start + len(block)
        if log_progress and (done >= next_progress or done == native):
            print(f"T progress: {done}/{native} rows ({100 * done / native:.1f}%), "
                  f"{time.perf_counter() - started:.3f} seconds", flush=True)
            next_progress = (done // 2400 + 1) * 2400
    stage_finish("T", started)
    y_rows = np.empty(size); y_abs_rows = np.empty(size)
    started = stage_start("Y", native)
    for start, block in chunks("Y", native, demands):
        for local, row in enumerate(block):
            position = start + local
            if inverse_i[position] >= 0:
                require_zero(row[None, :], "industry final demand")
            else:
                node = inverse_p[position]
                y[node, :] = row * USD_PER_SOURCE_UNIT
                y_rows[node] = row.sum(); y_abs_rows[node] = np.abs(row).sum()
                if rounding_errors is not None:
                    rounding_errors["y_rows"][node] = significant_rounding_radius(row, rounding["digits"]).sum()
    stage_finish("Y", started)
    va = np.zeros((6, size), dtype=float)
    started = stage_start("V", regions * 6)
    for start, block in chunks("V", regions * 6, native):
        for local, row in enumerate(block):
            position = start + local; region, account = divmod(position, 6)
            require_zero(row[products][None, :], "value-added product column")
            by_industry = row[industries].copy()
            domestic = slice(region * sectors, (region + 1) * sectors)
            va[account, domestic] = by_industry[domestic]
            if rounding_errors is not None:
                rounding_errors["va"][account, domestic] = significant_rounding_radius(by_industry[domestic], rounding["digits"])
            by_industry[domestic] = 0
            require_zero(by_industry[None, :], "foreign value-added origin")
    stage_finish("V", started)
    employment = np.full((5, size), np.nan)
    started = stage_start("Q", len(labels["satellites"]))
    for start, block in chunks("Q", len(labels["satellites"]), native):
        for local, row in enumerate(block):
            position = start + local
            require_zero(row[products][None, :], "satellite product column")
            if position + 1 in EMPLOYMENT_IDS:
                employment[EMPLOYMENT_IDS.index(position + 1), :] = row[industries]
    stage_finish("Q", started)
    started = time.perf_counter()
    sales_residual = x - z_rows - y_rows
    costs_residual = x - z_columns - va.sum(axis=0)
    bounds = accounting_bounds(size, demands, x, z_rows, z_columns, z_abs_rows,
                               z_abs_columns, y_rows, y_abs_rows, va, quantum, rounding_errors)
    sales_bound, cost_bound = bounds["sales"], bounds["costs"]
    cost_identity = accounting_policy.get("cost_identity", "six_value_added_accounts")
    if cost_identity not in ("six_value_added_accounts", "unverified_without_product_taxes"):
        raise ValueError("Unknown declared GLORIA input-cost accounting policy")
    sales_passed = np.isfinite(sales_residual).all() and np.isfinite(sales_bound).all() and np.all(np.abs(sales_residual) <= sales_bound)
    costs_passed = np.isfinite(costs_residual).all() and np.isfinite(cost_bound).all() and np.all(np.abs(costs_residual) <= cost_bound)
    passed = sales_passed and (costs_passed if cost_identity == "six_value_added_accounts" else np.isfinite(va).all())
    audit = {"passed": bool(passed), "policy": accounting_policy,
             "sales_identity": "supply diagonal = sum(use row) + sum(final demand row)",
             "cost_identity": "supply diagonal = sum(basic-price use column) + sum(six signed VA accounts) + net product taxes",
             "cost_identity_verified": bool(costs_passed and cost_identity == "six_value_added_accounts"),
             "cost_gap_interpretation": "Unclosed basic-price input-cost gap; net product taxes are not inferred or added to VA",
             "supply_diagonal_verified": True, "structural_zero_blocks_verified": True,
             "source_unit": MONETARY_UNIT, "balancing_applied": False,
             "floating_arithmetic": bounds["policy"],
             "source_rounding_validation": precision,
             "source_rounding_interpretation": "Declared cell intervals only; preserved published observations are not rebalanced",
             "max_sales_residual_usd": float(np.nanmax(np.abs(sales_residual)) * USD_PER_SOURCE_UNIT),
             "max_cost_residual_usd": float(np.nanmax(np.abs(costs_residual)) * USD_PER_SOURCE_UNIT),
             "sales_outside_bound": int(np.count_nonzero(~np.isfinite(sales_residual) | (np.abs(sales_residual) > sales_bound))),
             "costs_outside_bound": int(np.count_nonzero(~np.isfinite(costs_residual) | (np.abs(costs_residual) > cost_bound)))}
    accounting_rows = [{"country": labels["axis"][industries[i]][0], "sector": labels["axis"][industries[i]][2],
                        "sales_residual_usd": sales_residual[i] * USD_PER_SOURCE_UNIT,
                        "basic_input_cost_gap_usd": costs_residual[i] * USD_PER_SOURCE_UNIT,
                        "sales_bound_usd": sales_bound[i] * USD_PER_SOURCE_UNIT,
                        "cost_bound_usd": cost_bound[i] * USD_PER_SOURCE_UNIT,
                        "sales_floating_bound_usd": bounds["sales_floating"][i] * USD_PER_SOURCE_UNIT,
                        "cost_floating_bound_usd": bounds["costs_floating"][i] * USD_PER_SOURCE_UNIT,
                        "sales_source_rounding_bound_usd": bounds["sales_source"][i] * USD_PER_SOURCE_UNIT,
                        "cost_source_rounding_bound_usd": bounds["costs_source"][i] * USD_PER_SOURCE_UNIT} for i in range(size)]
    write_csv(output / "accounting.csv", accounting_rows, tuple(accounting_rows[0]))
    z.flush(); y.flush()
    del z, y
    stage_finish("accounting_and_flush", started)
    audit["processing"] = {"chunk_rows": chunk_rows, "stage_seconds": timings}
    if not passed:
        raise ValueError("GLORIA supply/use identities fail the explicit source-rounding bound; see accounting.csv")
    (output / "Z.bin.part").replace(output / "Z.bin")
    (output / "Y.bin.part").replace(output / "Y.bin")
    return {"x": x * USD_PER_SOURCE_UNIT, "va": va * USD_PER_SOURCE_UNIT,
            "employment": employment, "accounting": audit}


def export_manifest(manifest_path, output, classification_path=None, *,
                    expected_shape=(164, 120), expected_satellites=6130,
                    chunk_rows=512, log_progress=False):
    if type(chunk_rows) is not int or chunk_rows < 1:
        raise ValueError("chunk_rows must be a positive integer")
    authentication_started = time.perf_counter()
    if log_progress:
        print("Authenticating source hashes, units, labels and classification", flush=True)
    manifest_path = no_links(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if (manifest.get("schema") != "wlv-gloria-source-manifest/1" or manifest.get("source") != "GLORIA" or
            manifest.get("version") != "060" or manifest.get("price_layer") != "basic" or
            manifest.get("monetary_unit") != MONETARY_UNIT or
            not isinstance(manifest.get("year"), int) or not 1990 <= manifest["year"] <= 2030):
        raise ValueError("Unsupported/unpinned GLORIA source manifest")
    if set(manifest.get("files", {})) != {"readme", "T", "Y", "V", "Q"}:
        raise ValueError("Manifest must explicitly pin ReadMe, T, Y, V and Q")
    source_hash_cache = {}
    sources = {key: authenticate(entry, manifest_path.parent, source_hash_cache) for key, entry in manifest["files"].items()}
    contract_source = authenticate(manifest.get("unit_contract"), manifest_path.parent, source_hash_cache)
    contract = unit_contract(contract_source)
    if expected_shape == (164, 120) and sources["readme"]["sha256"] != READ_ME_SHA256:
        raise ValueError("ReadMe does not match the pinned GLORIA 060 release")
    labels = read_labels(sources["readme"], expected_shape, expected_satellites)
    source_classification = authenticate(manifest.get("classification"), manifest_path.parent, source_hash_cache)
    if classification_path and no_links(classification_path) != Path(source_classification["path"]):
        raise ValueError("CLI classification must equal the authenticated manifest classification")
    classification = read_classification(source_classification, labels)
    if "accounting_policy" not in manifest:
        raise ValueError("An explicit accounting policy is required")
    if expected_shape == (164, 120) and "cost_identity" not in manifest["accounting_policy"]:
        raise ValueError("Declare the net-product-tax/input-cost identity policy explicitly for the basic-price release")
    for key in ("T", "Y", "V", "Q"):
        filename = sources[key].get("member", Path(sources[key]["path"]).name)
        if expected_shape == (164, 120):
            kind = {"T": "T", "Y": "Y", "V": "V", "Q": "TQ"}[key]
            suffix = f"_120secMother_AllCountries_002_{kind}-Results_{manifest['year']}_060_Markup001(full).csv"
            if not filename.endswith(suffix):
                raise ValueError(f"Pinned {key} member does not identify the declared year/version/basic-price layer")
    output = safe_output(output); output.mkdir(parents=True, exist_ok=True)
    authentication_seconds = time.perf_counter() - authentication_started
    if log_progress:
        print(f"Source authentication finished: {authentication_seconds:.3f} seconds", flush=True)
    data = parse_sut(sources, labels, output, manifest["accounting_policy"], chunk_rows, log_progress)
    data["accounting"]["processing"]["stage_seconds"]["authentication"] = authentication_seconds
    output_started = time.perf_counter()
    if log_progress:
        print("Writing metadata, audit tables and output hashes", flush=True)
    employment = data["employment"]
    sex_total = employment[:2].sum(axis=0); skill_total = employment[2:].sum(axis=0)
    complete = np.isfinite(sex_total) & np.isfinite(skill_total)
    difference = sex_total - skill_total
    skill_audit = []; nodes = []
    for i, native_position in enumerate(labels["industry"]):
        country, _, sector, label = labels["axis"][native_position]
        rule = classification[sector]
        skill_audit.append({"country": country, "sector": sector, "female": employment[0, i],
                           "male": employment[1, i], "skill_high": employment[2, i],
                           "skill_middle": employment[3, i], "skill_low": employment[4, i],
                           "sex_total": sex_total[i], "skill_total": skill_total[i],
                           "difference": difference[i], "status": "complete" if complete[i] else "missing_partition"})
        nodes.append({"country": country, "sector": sector, "label": label, "x": data["x"][i],
                      "people": sex_total[i], "productive_strict": int(rule["productive_strict"]),
                      "productive_broad": int(rule["productive_broad"]),
                      "compensation_empe": data["va"][0, i], "cfc": data["va"][5, i],
                      "operating_surplus_net": data["va"][3, i], "mixed_income_net": data["va"][4, i],
                      "value_added": data["va"][:, i].sum()})
    write_csv(output / "nodes.csv", nodes, NODE_FIELDS)
    final_demands = [{"country": region[1], "category": category} for region in labels["regions"] for category in DEMAND_CATEGORIES]
    write_csv(output / "demands.csv", final_demands, ("country", "category"))
    write_csv(output / "employment_partitions.csv", skill_audit, tuple(skill_audit[0]))
    named_files = ("Z.bin", "Y.bin", "nodes.csv", "demands.csv", "accounting.csv", "employment_partitions.csv")
    metadata = {"schema": "wlv-gloria-prepared/1", "source": "GLORIA", "version": "060", "year": manifest["year"],
                "currency": "USD", "price_basis": "basic", "source_unit": MONETARY_UNIT,
                "employment_population": "modelled_GLORIA_employment_unspecified_status",
                "usd_per_source_unit": USD_PER_SOURCE_UNIT,
                "binary": {"dtype": "float64", "endian": "little", "order": "column-major"},
                "dimensions": {"regions": len(labels["regions"]), "sectors": len(labels["sectors"]),
                               "nodes": len(nodes), "demands": len(final_demands)},
                "source_manifest": {"path": str(manifest_path), "sha256": sha256(manifest_path)},
                "sources": sources, "unit_contract": {**contract_source, "contract": contract},
                "classification": source_classification, "parser_reference": PARSER_REFERENCE,
                "csv_reader": csv_reader_provenance(),
                "orientation": "Supply: industry rows/product columns; use: product rows/industry columns",
                "conversion": "Diagonal supply checked exactly; Z=use, Y=product final demand; all native regions preserved",
                "household_category": "household", "gfcf_category": "gfcf", "accounting": data["accounting"],
                "value_added_identity": "Sum of six source-signed accounts D.1,D.29,D.39,B.2n,B.3n,K.1; product taxes excluded",
                "labour": {"concept": "modelled_GLORIA_employment_unspecified_status", "unit": "gloria_modelled_employment_unit", "construction": "Female + Male",
                           "employment_population": "modelled_GLORIA_employment_unspecified_status",
                           "source_workbook_unit": "ppl", "release_notes_describes": "FTE estimated from compensation / annual wage",
                           "population_interpretation": "Preserved source vector; neither observed occupied persons nor an identified employee count",
                           "employment_satellite_ids": list(EMPLOYMENT_IDS), "not_employee_count": True,
                           "sex_skill_audit": {"complete_nodes": int(complete.sum()),
                                              "missing_partition_nodes": int((~complete).sum()),
                                              "max_absolute_difference_people": float(np.abs(difference[complete]).max()) if complete.any() else None},
                           "working_hours_available": False},
                "unavailable": ["hours", "hours_employees", "employees", "capital_stock"],
                "producer": {"scripts/export_gloria_wlv.py": sha256(__file__),
                             "scripts/lib/gloria_source.py": sha256(ROOT / "scripts/lib/gloria_source.py")},
                "missingness_policy": "Preserve missing employment as empty CSV fields; never sum across overlapping sex and skill partitions",
                "files": {name: {"sha256": sha256(output / name), "bytes": (output / name).stat().st_size} for name in named_files}}
    write_json(output / "metadata.json", metadata)
    if log_progress:
        print(f"Output receipt finished: {time.perf_counter() - output_started:.3f} seconds", flush=True)
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--classification", type=Path)
    parser.add_argument("--chunk-rows", type=int, default=512,
                        help="Source rows per numeric parser chunk (default: 512)")
    args = parser.parse_args()
    metadata = export_manifest(args.manifest, args.output, args.classification,
                               chunk_rows=args.chunk_rows, log_progress=True)
    print(json.dumps({"source": metadata["source"], "year": metadata["year"],
                      "dimensions": metadata["dimensions"], "accounting_passed": metadata["accounting"]["passed"]}))


if __name__ == "__main__":
    main()
