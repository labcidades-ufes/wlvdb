"""Attach explicit, auditable annual hours to the unchanged GLORIA people grid.

Hours CSV: country,sector,year and hours_per_person OR hours_total; optionally
employee_share and hours_employees. Hours are annual hours in the explicitly
declared population; observed and modelled quantities remain distinguished.
GLORIA source employment is modelled: ReadMe declares ppl while release notes
describe FTE. The source number is preserved without claiming observed headcount.
Optional --hours-metadata declares and authenticates an operational population
interpretation, including an FTE proxy and a modelled annual schedule.
Each supplied quantity needs source and status, either shared columns or
<quantity>_source / <quantity>_status. Accepted statuses are observed, estimated,
modelled, imputed and assumed. No missing quantity receives a default schedule.

Employee hours use an explicitly supplied value by default. The opt-in policy
proportional uses H_E = p * H, assuming equal annual hours per employed person
for employees and non-employees. All-worker labour income needs an explicit
labour fraction alpha of net mixed income: C_E + alpha * M_n. No C_E/p
extrapolation is performed. Missing hours and income remain independently NA.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
import hashlib
import io
import json
import os
from pathlib import Path


OUTPUT_FIELDS = (
    "country", "sector", "people_total", "hours_total", "employees",
    "hours_employees", "compensation_empe", "labour_income_total", "labour_status",
)
QUANTITIES = ("hours_per_person", "hours_total", "employee_share", "hours_employees")
STATUSES = {"observed", "estimated", "modelled", "imputed", "assumed"}
MISSING = {"", "NA", "N/A", "NAN", "NONE", "NULL", ":", ".."}


def number(value, label, *, nonnegative=False, share=False):
    """Parse exact decimal input; missing is distinct from invalid or zero."""
    if value is None or str(value).strip().upper() in MISSING:
        return None
    try:
        result = Decimal(str(value).strip())
    except InvalidOperation as error:
        raise ValueError(f"Invalid numeric {label}: {value!r}") from error
    if not result.is_finite():
        raise ValueError(f"Non-finite {label}")
    if nonnegative and result < 0:
        raise ValueError(f"Negative {label}")
    if share and not 0 <= result <= 1:
        raise ValueError(f"{label} must lie in [0, 1]")
    return result


def key_of(row, label):
    key = tuple(str(row.get(field) or "").strip() for field in ("country", "sector"))
    if not all(key):
        raise ValueError(f"Missing country or sector in {label}")
    return key


def year_of(value, label):
    result = number(value, label)
    if result is None or result != result.to_integral_value() or not 1 <= result <= 9999:
        raise ValueError(f"Invalid year in {label}")
    return int(result)


def evidence(row, field, value):
    if value is None:
        return None
    source = str(row.get(field + "_source") or row.get("source") or "").strip()
    status = str(row.get(field + "_status") or row.get("status") or "").strip().lower()
    if not source or status not in STATUSES:
        raise ValueError(f"{field} needs a source and status in {sorted(STATUSES)}")
    return {"value": str(value), "source": source, "status": status}


def prepare_labour(nodes, hours, year, mixed_income_labour_share=None,
                   employee_hours_policy="require-observed", hours_metadata=None):
    """Pure transformation returning (Decimal-valued output rows, JSON audit).

    Input rows are mappings; grid order and all source people and compensation
    values are preserved. Supplemental keys must match exactly and cannot be
    duplicated. A missing supplemental row is an explicit missing complement.
    Missing mixed income is permitted when the explicit policy alpha=0 excludes
    it; otherwise both compensation and mixed income must be known.
    """
    year = year_of(year, "requested year")
    semantics = {
        "people_unit": "gloria_modelled_employment_unit",
        "employment_population": "modelled_GLORIA_employment_unspecified_status",
        "operational_source_employment": "unspecified_requires_explicit_interpretation",
        "population_assumption": "Source number preserved; ReadMe ppl conflicts with release-note FTE; no observed headcount claimed",
        "hours_scope": "supplied or modelled annual hours for the declared source-employment interpretation",
    }
    if hours_metadata is not None:
        if not isinstance(hours_metadata, dict) or hours_metadata.get("schema") != "wlv-gloria-hours-assumptions/1":
            raise ValueError("Invalid hours metadata schema")
        if "year" in hours_metadata and year_of(hours_metadata["year"], "hours metadata") != year:
            raise ValueError("Hours metadata year differs from requested year")
        for field in semantics:
            value = hours_metadata.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Hours metadata requires explicit {field}")
            semantics[field] = value.strip()
    if employee_hours_policy not in {"require-observed", "proportional"}:
        raise ValueError("Unknown employee-hours policy")
    alpha = number(mixed_income_labour_share, "mixed-income labour share", share=True)
    declared = hours_metadata.get("prepare_arguments", {}) if hours_metadata is not None else {}
    if not isinstance(declared, dict):
        raise ValueError("Hours metadata prepare_arguments must be an object")
    if "year" in declared and year_of(declared["year"], "declared prepare year") != year:
        raise ValueError("Requested year differs from declared hours preparation policy")
    if "employee_hours_policy" in declared and declared["employee_hours_policy"] != employee_hours_policy:
        raise ValueError("Employee-hours policy differs from declared hours preparation policy")
    if "mixed_income_labour_share" in declared and number(declared["mixed_income_labour_share"], "declared mixed-income labour share", share=True) != alpha:
        raise ValueError("Mixed-income labour share differs from declared hours preparation policy")
    grid, seen = [], set()
    for index, node in enumerate(nodes, 2):
        key = key_of(node, f"nodes row {index}")
        if key in seen:
            raise ValueError(f"Duplicate node {key}")
        seen.add(key)
        if node.get("year") not in (None, "") and year_of(node["year"], "node year") != year:
            raise ValueError(f"Node year differs from requested year for {key}")
        for required in ("people", "compensation_empe", "mixed_income_net"):
            if required not in node:
                raise ValueError(f"Nodes require column {required}")
        grid.append((key, node, index))
    if not grid:
        raise ValueError("Empty node grid")
    supplements = {}
    ignored_other_year_rows = 0
    for index, row in enumerate(hours, 2):
        key = key_of(row, f"hours row {index}")
        row_year = year_of(row.get("year"), f"hours row {index}")
        if row_year != year:
            ignored_other_year_rows += 1
            continue
        if key in supplements:
            raise ValueError(f"Duplicate hours key {key} in {year}")
        if key not in seen:
            raise ValueError(f"Hours key outside GLORIA node grid: {key}")
        values = {field: number(row.get(field), field, nonnegative=True,
                                share=field == "employee_share") for field in QUANTITIES}
        if values["hours_per_person"] is not None and values["hours_total"] is not None:
            raise ValueError(f"Supply hours_per_person OR hours_total for {key}")
        supplied = {field: evidence(row, field, values[field]) for field in QUANTITIES}
        supplements[key] = (values, supplied, index)

    output, row_provenance = [], []
    with localcontext() as context:
        context.prec = 50
        for key, node, node_index in grid:
            people = number(node["people"], "people", nonnegative=True)
            compensation = number(node["compensation_empe"], "compensation_empe")
            mixed = number(node["mixed_income_net"], "mixed_income_net")
            values, supplied, hours_index = supplements.get(
                key, ({field: None for field in QUANTITIES},
                      {field: None for field in QUANTITIES}, None))
            total = values["hours_total"]
            hourly_ratio = values["hours_per_person"]
            hours_formula = "supplied hours_total" if total is not None else None
            if hourly_ratio is not None and people is not None:
                total = people * hourly_ratio
                hours_formula = "people_total * hours_per_person"
            share = values["employee_share"]
            employees = people * share if people is not None and share is not None else None
            employee_hours = values["hours_employees"]
            employee_formula = "supplied hours_employees" if employee_hours is not None else None
            if (employee_hours is None and employee_hours_policy == "proportional"
                    and total is not None and share is not None and people is not None):
                employee_hours = total * share
                employee_formula = "hours_total * employee_share (equal annual hours policy)"
            if people == 0 and (total is not None and total > 0
                                or employee_hours is not None and employee_hours > 0):
                raise ValueError(f"Positive hours with zero people for {key}")
            if employee_hours is not None and total is not None and employee_hours > total:
                raise ValueError(f"Employee hours exceed total hours for {key}")
            if employees == 0 and employee_hours is not None and employee_hours > 0:
                raise ValueError(f"Positive employee hours with zero employees for {key}")
            if (share == 1 and total is not None and employee_hours is not None
                    and employee_hours != total):
                raise ValueError(f"All workers are employees but hours differ for {key}")
            income = None
            if alpha is not None and compensation is not None and (mixed is not None or alpha == 0):
                income = compensation + alpha * mixed if alpha != 0 else compensation
            status = ["people_known" if people is not None else "people_missing"]
            if total is None:
                status.append("hours_missing")
            else:
                field = "hours_per_person" if hourly_ratio is not None else "hours_total"
                prefix = "hours_derived_" if hourly_ratio is not None else "hours_"
                status.append(prefix + supplied[field]["status"])
            status.append("employees_derived_" + supplied["employee_share"]["status"]
                          if employees is not None else "employees_missing")
            if employee_hours is None:
                status.append("employee_hours_missing")
            elif values["hours_employees"] is not None:
                status.append("employee_hours_" + supplied["hours_employees"]["status"])
            else:
                status.append("employee_hours_proportional_policy")
            status.append("labour_income_mixed_share_policy" if income is not None
                          else "labour_income_missing")
            output.append(dict(zip(OUTPUT_FIELDS, (*key, people, total, employees,
                employee_hours, compensation, income, "|".join(status)))))
            row_provenance.append({"country": key[0], "sector": key[1],
                "nodes_row": node_index, "hours_row": hours_index, "supplied": supplied,
                "hours_formula": hours_formula, "employees_formula":
                    "people_total * employee_share" if employees is not None else None,
                "employee_hours_formula": employee_formula,
                "net_mixed_income": None if mixed is None else str(mixed),
                "labour_income_formula": "compensation_empe + alpha * mixed_income_net"
                    if income is not None else None})

    counts = Counter(flag for row in output for flag in row["labour_status"].split("|"))
    complete = {field: all(row[field] is not None for row in output)
                for field in ("people_total", "hours_total", "employees", "hours_employees",
                              "compensation_empe", "labour_income_total")}
    audit = {"schema": "wlv-gloria-labour/1", "year": year,
        "source": "GLORIA", "version": "060", "currency": "USD",
        "hours_unit": "hour", "people_unit": semantics["people_unit"],
        "employment_population": semantics["employment_population"],
        "monetary_unit": "USD (inherited unchanged from the GLORIA nodes export)",
        "policies": {"employee_hours_policy": employee_hours_policy,
            "mixed_income_labour_share": None if alpha is None else str(alpha),
            "missing_values": "retained as NA; no automatic working schedule",
            "employment_scope": "employee_share is conditional on the explicitly assumed source-employment population",
            "operational_source_employment": semantics["operational_source_employment"],
            "population_assumption": semantics["population_assumption"],
            "hours_scope": semantics["hours_scope"]},
        "summary": {"nodes": len(output), "matched_hours_rows": len(supplements),
            "missing_hours_rows": len(output) - len(supplements),
            "ignored_other_year_rows": ignored_other_year_rows,
            "complete": complete, "status_counts": dict(sorted(counts.items()))},
        "row_provenance": row_provenance}
    return output, audit


def read_csv_payload(payload, required, label):
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""))
    headers = reader.fieldnames or []
    if len(headers) != len(set(headers)) or not set(required).issubset(headers):
        raise ValueError(f"Invalid or missing columns in {label}: expected {required}")
    rows = list(reader)
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError(f"Malformed CSV row in {label}")
    return rows


def receipt(path, payload):
    return {"path": str(Path(path).resolve()), "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest()}


def campaign_output(path):
    root_value = os.environ.get("WLV_CAMPAIGN_ROOT")
    if not root_value:
        raise ValueError("Set WLV_CAMPAIGN_ROOT to an active repository campaign")
    root = Path(root_value).resolve()
    expected_parent = Path(__file__).resolve().parents[1] / "temp"
    if root.parent != expected_parent.resolve() or root.name == "054":
        raise ValueError("Campaign must be a direct child of repository temp/ and cannot be 054")
    manifest = json.loads((root / ".campaign.json").read_text(encoding="utf-8-sig"))
    if manifest.get("status") != "active":
        raise ValueError("An active campaign is required")
    output = Path(path).resolve()
    if not output.is_relative_to(root) or output == root:
        raise ValueError("Labour output directory must stay inside the active campaign")
    scratch = root / "scratch"
    scratch.mkdir(exist_ok=True)
    for variable in ("TEMP", "TMP", "TMPDIR"):
        os.environ[variable] = str(scratch)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nodes", type=Path, required=True)
    parser.add_argument("--hours", type=Path, help="Omit to preserve every complement as missing")
    parser.add_argument("--hours-metadata", type=Path, help="Explicit population and annual-hours assumptions JSON")
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True, help="Directory inside WLV_CAMPAIGN_ROOT")
    parser.add_argument("--mixed-income-labour-share", help="Explicit alpha in [0,1] for net mixed income")
    parser.add_argument("--employee-hours-policy", choices=("require-observed", "proportional"),
                        default="require-observed")
    args = parser.parse_args(argv)
    output = campaign_output(args.output)
    input_paths = {args.nodes.resolve()}
    if args.hours is not None:
        input_paths.add(args.hours.resolve())
    if args.hours_metadata is not None:
        if args.hours is None:
            raise ValueError("Hours metadata requires an hours CSV")
        input_paths.add(args.hours_metadata.resolve())
    filenames = ("labour.csv", "labour.metadata.json")
    for name in filenames:
        destination = output / name
        for candidate in (destination, destination.with_suffix(destination.suffix + ".tmp")):
            if candidate.is_symlink() or candidate.resolve() != candidate:
                raise ValueError("Output files cannot follow symbolic links")
    if any((output / name).resolve() in input_paths for name in filenames):
        raise ValueError("Output cannot overwrite an input")
    nodes_payload = args.nodes.read_bytes()
    hours_payload = args.hours.read_bytes() if args.hours is not None else None
    assumptions_payload = args.hours_metadata.read_bytes() if args.hours_metadata is not None else None
    assumptions = json.loads(assumptions_payload.decode("utf-8-sig")) if assumptions_payload is not None else None
    if assumptions is not None:
        expected = assumptions.get("files", {}).get("hours.csv", {}).get("sha256")
        if expected is not None and expected != hashlib.sha256(hours_payload).hexdigest():
            raise ValueError("Hours CSV differs from its assumptions metadata hash")
    nodes = read_csv_payload(nodes_payload,
        ("country", "sector", "people", "compensation_empe", "mixed_income_net"), "nodes")
    hours = read_csv_payload(hours_payload, ("country", "sector", "year"), "hours") \
        if hours_payload is not None else []
    rows, metadata = prepare_labour(nodes, hours, args.year,
        args.mixed_income_labour_share, args.employee_hours_policy, assumptions)
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=OUTPUT_FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    labour_payload = stream.getvalue().encode("utf-8")
    metadata["created_at_utc"] = datetime.now(timezone.utc).isoformat()
    metadata["inputs"] = {"nodes.csv": receipt(args.nodes, nodes_payload),
        "hours.csv": receipt(args.hours, hours_payload) if hours_payload is not None else None}
    if assumptions_payload is not None:
        metadata["inputs"]["hours.metadata.json"] = receipt(args.hours_metadata, assumptions_payload)
        metadata["hours_assumptions"] = assumptions
    metadata["files"] = {"labour.csv": {"bytes": len(labour_payload),
        "sha256": hashlib.sha256(labour_payload).hexdigest()}}
    metadata_payload = (json.dumps(metadata, ensure_ascii=False, allow_nan=False, indent=2)
                        + "\n").encode("utf-8")
    if json.loads(metadata_payload) != metadata:
        raise ValueError("Metadata UTF-8 round-trip failed")
    output.mkdir(parents=True, exist_ok=True)
    for name, payload in zip(filenames, (labour_payload, metadata_payload)):
        path = output / name
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_bytes(payload)
        if temporary.read_bytes() != payload:
            raise ValueError(f"Output verification failed: {name}")
        temporary.replace(path)
        if path.read_bytes() != payload:
            raise ValueError(f"Published output verification failed: {name}")
    print(json.dumps(metadata["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
