"""Prepare year-specific OECD/ILO hours and employee complements and annual jobs.

The people vector is immutable input. Hours and employee counts here are estimates
transferred from compatible source ratios, not 4,050 newly observed quantities.
Public sources are acquired by fetch_oecd_labour_series_sources.py. Years without
the global modelled-hours anchor are unsupported by default. Missing individual
anchors may use at most two years of explicit temporal transfer, never a fixed
2010 level. Fixed employment inputs and all frozen outputs are immutable.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import statistics

import openpyxl

MISSING = {"", "NA", "NAN", "NONE", "NULL", ":", ".."}
DEFAULT_EMPLOYMENT = "temp/oecd-robustness-20260911/results/employment/2022/employment.csv"
DEFAULT_COORDINATES = "temp/oecd-robustness-20260911/results/inputs/2022/strict/coordinates.csv"
DEFAULT_UNIVERSE = "temp/oecd-robustness-20260911/results/employment/2022/diagnostics.json"
SOURCE_CACHE = {}


def numeric(value):
    if value is None or str(value).strip().upper() in MISSING:
        return None
    try:
        n = float(value)
    except (ValueError, TypeError):
        return None
    return n if math.isfinite(n) else None


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def receipt(path):
    path = Path(path)
    return {"path": str(path.resolve()), "bytes": path.stat().st_size, "sha256": sha(path)}


def verify_acquisition(directory, year):
    manifest = json.loads((directory / "sources.json").read_text(encoding="utf-8"))
    if manifest["year"] != year:
        raise ValueError("Acquisition year mismatch")
    for entry in manifest["sources"]:
        path = directory / entry["filename"]
        if path.stat().st_size != entry["size_bytes"] or sha(path) != entry["sha256"]:
            raise ValueError(f"Acquired source differs from its receipt: {path.name}")
    return manifest


class SourceStore:
    """Verified annual or batched raw sources, filtered in memory without copies."""
    def __init__(self, directory):
        self.directory = Path(directory)
        self.used = {}
        index_path = self.directory / "year_index.json"
        self.index_path = index_path
        self.index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else None
        manifest_path = self.directory / "sources.json"
        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else None

    def read(self, source_id, year, optional=False):
        annual = self.directory / f"{source_id}_{year}.csv"
        if annual.exists() and self.manifest and self.manifest["year"] == year:
            entry = next(e for e in self.manifest["sources"] if e["filename"] == annual.name)
            path, expected = annual, entry["sha256"]
            time_column = "time" if source_id.startswith("ILO_") else "TIME_PERIOD"
        else:
            entry = (self.index or {}).get("years", {}).get(str(year), {}).get(source_id)
            if not entry or not entry.get("available", True) or entry.get("row_count") == 0:
                if optional:
                    return []
                raise ValueError(f"Source unavailable for year {year}: {source_id}")
            path = Path(entry["raw_path"])
            expected, time_column = entry["sha256"], entry["time_column"]
        key = str(path.resolve()), expected
        if sha(path) != expected:
            raise ValueError(f"Raw source hash mismatch: {path}")
        if key not in SOURCE_CACHE:
            groups = defaultdict(list)
            for row in read_csv(path):
                groups[row[time_column]].append(row)
            SOURCE_CACHE[key] = groups
        rows = SOURCE_CACHE[key].get(str(year), [])
        if not rows and not optional:
            raise ValueError(f"No observations in requested year {year}: {source_id}")
        self.used[(source_id, year)] = {**receipt(path), "source_id": source_id,
            "selected_year": year, "selected_rows": len(rows), "time_column": time_column}
        return rows


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    if not rows:
        raise ValueError("Empty output table")
    with Path(path).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False,
                                    allow_nan=False) + "\n", encoding="utf-8")


def macro(sector):
    return "AGR" if sector.startswith("A") else "IND" if sector[0] in "BCDEF" else "SER"


def section(sector):
    return sector[0]


def activity(code):
    """Only ISIC4 sections, compatible macro groups and all-activity totals."""
    if code in {"ECO_AGGREGATE_TOTAL", "ECO_ISIC4_TOTAL"}:
        return "TOTAL"
    for prefix in ("ECO_ISIC4_", "ECO_AGGREGATE_"):
        if code.startswith(prefix):
            tail = code[len(prefix):]
            if tail in {"AGR", "IND", "SER", "DE", "RST"} or (
                    len(tail) == 1 and tail in "ABCDEFGHIJKLMNOPQRST"):
                return tail
    return None


def lookup(profile, sector):
    for group in (section(sector), "DE" if section(sector) in "DE" else "",
                  "RST" if section(sector) in "RST" else "", macro(sector), "TOTAL"):
        if group in profile:
            return profile[group]
    return None


def paired_ratio(numerator, denominator, minimum=0, maximum=None):
    a, b = numeric(numerator), numeric(denominator)
    if a is None or b is None or b <= 0 or a < minimum:
        return None
    ratio = a / b
    return None if maximum is not None and ratio > maximum + 1e-12 else ratio


def wiod_table(path, year, variables):
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    values = iter(book["DATA"].values)
    header = next(values)
    indices = [i for i, h in enumerate(header) if str(h).lstrip("_") == str(year)]
    if not indices:
        book.close()
        return {}
    index = indices[0]
    result = {}
    for row in values:
        country, var, _description, code = row[:4]
        if var in variables:
            key = str(country), str(code), str(var)
            if key in result:
                raise ValueError(f"Duplicate WIOD key {key}")
            result[key] = numeric(row[index])
    book.close()
    return result


def wiod_profiles(table, concordance, year=2010):
    countries = sorted({k[0] for k in table})
    profiles, evidence = {}, []
    for country in countries:
        profiles[country] = {}
        for row in concordance:
            members = row["wiod16_members"].split("|")
            totals = {}
            for var in ("EMP", "EMPE", "H_EMPE"):
                values = [table.get((country, member, var)) for member in members]
                totals[var] = sum(values) if all(v is not None for v in values) else None
            p = paired_ratio(totals["EMPE"], totals["EMP"], maximum=1)
            h = paired_ratio(totals["H_EMPE"], totals["EMPE"])
            h = h * 1000 if h is not None and h > 0 else None
            profiles[country][row["sector"]] = {"share": p, "employee_hours": h,
                "source": f"WIOD2016:SEA:{year}:" + "|".join(members), "members": "|".join(members)}
            evidence.append({"country": country, "sector": row["sector"],
                "wiod_members": "|".join(members), "EMP_thousands": totals["EMP"],
                "EMPE_thousands": totals["EMPE"], "H_EMPE_millions": totals["H_EMPE"],
                "employee_share_same_source": p, "annual_employee_hours_same_source": h,
                "invalid_share": totals["EMP"] is not None and totals["EMP"] > 0 and p is None,
                "source_scope": "Merged members sum numerator and denominator; repeated broad-sector members transfer a shared ratio"})
    return profiles, evidence


def source_record(row):
    return {key: row.get(key, "") for key in ("ref_area", "source", "indicator", "sex", "classif1",
            "classif2", "time", "obs_value", "obs_status", "note_classif", "note_indicator", "note_source", "best_source")}


def choose_profiles(candidates):
    """Select one survey source per country; detailed coverage first, then best flag.

    No cross-survey numerator/denominator pair is ever constructed. Selection is
    deterministic and logged; source compatibility with OECD is not asserted.
    """
    result, choices = {}, []
    for country, sources in candidates.items():
        def rank(item):
            source, profile = item
            detailed = sum(k not in {"TOTAL", "AGR", "IND", "SER"} for k in profile)
            best = sum(str(v.get("best_source", "")).lower() in {"1", "true", "a"}
                       for v in profile.values())
            return (-detailed, -len(profile), -best, source)
        selected, values = sorted(sources.items(), key=rank)[0]
        result[country] = values
        choices.append({"country": country, "selected_source": selected,
                        "accepted_groups": sorted(values), "available_sources": sorted(sources)})
    return result, choices


def observed_shares(rows, year, source_kind="ILO_observed"):
    buckets = defaultdict(dict)
    for row in rows:
        if row.get("sex") != "SEX_T" or str(row.get("time")) != str(year):
            continue
        group = activity(row.get("classif2", ""))
        status = row.get("classif1")
        if not group or status not in {"STE_AGGREGATE_TOTAL", "STE_AGGREGATE_EES"}:
            continue
        key = row["ref_area"], row["source"], row["classif2"]
        if status in buckets[key]:
            raise ValueError(f"Duplicate ILO status source key {key} {status}")
        buckets[key][status] = row
    candidates = defaultdict(lambda: defaultdict(dict))
    evidence = []
    for (country, source, original_code), values in buckets.items():
        group = activity(original_code)
        if set(values) != {"STE_AGGREGATE_TOTAL", "STE_AGGREGATE_EES"}:
            continue
        a, b = values["STE_AGGREGATE_EES"], values["STE_AGGREGATE_TOTAL"]
        p = paired_ratio(a["obs_value"], b["obs_value"], maximum=1)
        if p is not None:
            record = {"value": p, "source": source_kind + ":" + source + ":" + group,
                      "group": group, "original_code": original_code, "best_source": b.get("best_source", ""),
                      "numerator": source_record(a), "denominator": source_record(b)}
            previous = candidates[country][source].get(group)
            if previous is None or original_code.startswith("ECO_ISIC4_"):
                candidates[country][source][group] = record
            evidence.append(record)
    profiles, choices = choose_profiles(candidates)
    return profiles, choices, evidence


def observed_hours(total_rows, employee_rows, year):
    def parse(rows):
        result = {}
        for row in rows:
            if row.get("sex") != "SEX_T" or str(row.get("time")) != str(year):
                continue
            group = activity(row.get("classif1", ""))
            value = numeric(row.get("obs_value"))
            if group is None or value is None or value <= 0:
                continue
            key = row["ref_area"], row["source"], row["classif1"]
            if key in result:
                raise ValueError(f"Duplicate observed-hour source key {key}")
            result[key] = row
        return result
    totals, employees = parse(total_rows), parse(employee_rows)
    candidates = defaultdict(lambda: defaultdict(dict))
    for (country, source, original_code), row in totals.items():
        group = activity(original_code)
        pair = employees.get((country, source, original_code))
        ratio = paired_ratio(pair["obs_value"], row["obs_value"]) if pair else None
        record = {"value": numeric(row["obs_value"]),
            "employee_ratio": ratio, "group": group,
            "source": "ILO_weekly_actual:" + source + ":" + group,
            "best_source": row.get("best_source", ""), "total_record": source_record(row),
            "employee_record": source_record(pair) if pair else None}
        previous = candidates[country][source].get(group)
        if previous is None or original_code.startswith("ECO_ISIC4_"):
            candidates[country][source][group] = record
    profiles, choices = choose_profiles(candidates)
    return profiles, choices


def national_model(rows, year, physical):
    result = {}
    for row in rows:
        if row.get("sex") != "SEX_T" or row.get("ref_area") not in physical or str(row.get("time")) != str(year):
            continue
        country = row["ref_area"]
        if country in result:
            raise ValueError(f"Duplicate ILO model national mean {country}")
        value = numeric(row.get("obs_value"))
        if value is not None and value > 0:
            result[country] = {"value": 52 * value, "source": "ILOEST_annualized_52_weeks:" + row["source"],
                               "record": source_record(row), "status": "annualized_model_weekly_actual"}
    return result


def oecd_annual(rows, year, physical):
    result = defaultdict(dict)
    for row in rows:
        country = row.get("REF_AREA")
        if country not in physical or row.get("TIME_PERIOD") != str(year):
            continue
        if row.get("UNIT_MEASURE") != "H_Y_PS" or row.get("HOURS_TYPE") != "ACTUAL" or row.get("JOB_COVERAGE") != "_T":
            continue
        category = row.get("WORKER_STATUS")
        if category not in {"_T", "ICSE93_1"}:
            continue
        n = numeric(row.get("OBS_VALUE"))
        if n is None or n <= 0:
            continue
        if category in result[country]:
            raise ValueError(f"Duplicate OECD annual mean {country} {category}")
        result[country][category] = {"value": n, "record": row}
    return result


def calibrate(people, profile, target):
    """Normalize positive relative hours to an explicit total without altering people."""
    if len(people) != len(profile) or any(p < 0 for p in people) or any(h <= 0 or not math.isfinite(h) for h in profile):
        raise ValueError("Invalid hour calibration inputs")
    if sum(people) == 0:
        if target != 0:
            raise ValueError("Positive target without people")
        return [0.0] * len(people)
    if target <= 0 or not math.isfinite(target):
        raise ValueError("Invalid target hours")
    factor = target / math.fsum(p * h for p, h in zip(people, profile))
    hours = [p * h * factor for p, h in zip(people, profile)]
    index = max(range(len(people)), key=lambda i: people[i])
    hours[index] += target - math.fsum(hours)
    return hours


def components(people, h_total, share, ratio, compensation):
    """Quantities first; inconsistent employee-hour share blocks associated rates."""
    pe = None if share is None else people * share
    he = None if pe is None or ratio is None else (h_total * share * ratio if people > 0 else 0.0)
    conflict = he is not None and he > h_total + max(1e-6, h_total * 1e-12)
    if conflict:
        he = None
    base = people > 0 and compensation is not None and compensation >= 0
    factor_p = (1 - share) / share if base and share is not None and share > 0 else None
    factor_h = (h_total - he) / he if base and he is not None and he > 0 else None
    return {"people_employees": pe, "hours_employees": he,
        "people_nonemployees": None if pe is None else people - pe,
        "hours_nonemployees": None if he is None else max(0, h_total - he),
        "income_nonemployees_per_person_factor": factor_p,
        "income_nonemployees_per_hour_factor": factor_h,
        "income_nonemployees_equal_pay_person_usd": None if factor_p is None else compensation * factor_p,
        "income_nonemployees_equal_pay_hour_usd": None if factor_h is None else compensation * factor_h,
        "employee_hours_exceed_total_conflict": conflict,
        "zero_people_positive_compensation": people == 0 and compensation is not None and compensation > 0}


def aggregate_status_ratio(hours, employee_hours, people, employees):
    """Employee/person mean-hour ratio after summing component COUNTS first."""
    if hours < 0 or employee_hours < 0 or employee_hours > hours or employees < 0 or employees > people:
        raise ValueError("Incompatible component aggregation")
    return (employee_hours / hours) / (employees / people) if hours > 0 and employees > 0 else 1.0


def reuse_frozen(args):
    out = args.campaign / "results/labour" / str(args.year) / args.output_version
    manifest = json.loads((out / "FROZEN.json").read_text(encoding="utf-8"))
    for entry in manifest["files"]:
        if sha(entry["path"]) != entry["sha256"]:
            raise ValueError("Previously frozen annual output was modified")
    diagnostic = json.loads((out / "diagnostics.json").read_text(encoding="utf-8"))
    for field, path in (("fixed_people_input", args.employment), ("coordinates", args.coordinates), ("row_universe_input", args.universe)):
        if sha(path) != diagnostic[field]["sha256"]:
            raise ValueError(f"Cannot reuse frozen year with changed {field}")
    return {"year": args.year, "path": str(out.resolve()), "status": "reused_frozen_verified",
        "files": {s: receipt(out / f"labour_{s}.csv") for s in ("operational", "alternative")},
        "summary": diagnostic["scenario_summary"], "source_year_coverage": diagnostic.get("source_year_coverage", {})}


def run_year(args):
    if Path(args.output_version).name != args.output_version or args.output_version in {".", ".."}:
        raise ValueError("Output version must be one directory name")
    out = args.campaign / "results/labour" / str(args.year) / args.output_version
    if out.exists():
        raise FileExistsError(f"Refusing to overwrite existing output version: {out}")
    src = args.campaign / "results/labour/sources"
    store = SourceStore(src)
    employment = read_csv(args.employment)
    coords = {(r["country"], r["sector"]): r for r in read_csv(args.coordinates)}
    universe_document = json.loads(args.universe.read_text(encoding="utf-8"))
    if universe_document["year"] != args.year:
        raise ValueError("Employment universe year mismatch")
    universe = universe_document["ilo_universe"]
    physical = {r["country"]: r for r in universe["countries"]}
    row_codes = universe["row_component_codes"]
    if set(row_codes) != {c for c, row in physical.items() if row["included_in_row"]}:
        raise ValueError("RoW physical-economy universe mismatch")
    pairs = [(r["country"], r["sector"]) for r in employment]
    if len(pairs) != 4050 or len(set(pairs)) != 4050 or set(pairs) != set(coords):
        raise ValueError("Fixed employment and monetary keys must match exactly (81 x 50)")
    countries = sorted({c for c, _ in pairs})
    required_countries = set(physical) | (set(countries) - {"ROW"})
    concordance_path = Path("config/concordances/oecd-icio2025-productive.csv")
    concordance = read_csv(concordance_path)
    w16path = Path("source_data/wiodr16/Socio_Economic_Accounts.xlsx")
    w13path = Path("source_data/wiodr13/Socio_Economic_Accounts_July14.xlsx")
    w16, w16evidence = wiod_profiles(wiod_table(w16path, args.year, {"EMP", "EMPE", "H_EMPE"}), concordance, args.year)
    w13 = wiod_table(w13path, args.year, {"EMP", "H_EMP"})
    def ilo(indicator):
        return store.read("ILO_" + indicator, args.year)
    model_hours = national_model(ilo("HOW_2EMP_SEX_NB_A"), args.year, required_countries)
    global_anchor_coverage = len(set(physical) & set(model_hours)) / len(physical)
    if global_anchor_coverage < .95:
        raise ValueError(f"No sufficiently covered global annual-hours anchor for {args.year}: {global_anchor_coverage:.1%}; year unsupported without a separate explicit historical-hours method")
    share_model_rows = ilo("EMP_2EMP_SEX_STE_NB_A")
    # The model status series has no activity dimension; make a local view only.
    model_shares, _model_choices, model_share_evidence = observed_shares(
        [{**row, "classif2": "ECO_AGGREGATE_TOTAL"} for row in share_model_rows], args.year,
        source_kind="ILO_modelled")
    obs_shares, share_choices, share_evidence = observed_shares(
        ilo("EMP_TEMP_SEX_STE_ECO_NB_A"), args.year)
    obs_hours, hour_choices = observed_hours(ilo("HOW_TEMP_SEX_ECO_NB_A"),
                                            ilo("HOW_XEES_SEX_ECO_NB_A"), args.year)
    oecd = oecd_annual(store.read("OECD_DSD_HW_DF_AVG_ANN_HRS_WKD", args.year), args.year, required_countries)
    model_shares_current_countries = sorted(set(model_shares) & required_countries)
    temporal_shares = {}
    missing_shares = required_countries - set(model_shares)
    for previous_year in range(args.year - 1, args.year - args.max_anchor_lag - 1, -1):
        if not missing_shares:
            break
        previous = store.read("ILO_EMP_2EMP_SEX_STE_NB_A", previous_year, optional=True)
        previous_shares, _, _ = observed_shares(
            [{**r, "classif2": "ECO_AGGREGATE_TOTAL"} for r in previous], previous_year,
            source_kind=f"ILO_modelled_temporal_transfer_from_{previous_year}")
        for country in sorted(missing_shares & set(previous_shares)):
            model_shares[country] = previous_shares[country]
            temporal_shares[country] = previous_year
        missing_shares = required_countries - set(model_shares)
    if set(row_codes) - set(model_shares):
        raise ValueError("Missing employee-share anchor in an explicit ROW component; no component may be silently zeroed")
    anchors = {}
    for country in sorted(required_countries):
        if country in oecd and "_T" in oecd[country]:
            record = oecd[country]["_T"]
            anchors[country] = {"value": record["value"], "source": "OECD_DSD_HW:actual_annual:all_workers",
                                 "status": "published_national_annual_actual", "record": record["record"]}
        else:
            ratio = paired_ratio(w13.get((country, "TOT", "H_EMP")), w13.get((country, "TOT", "EMP")))
            if ratio is not None and ratio > 0:
                anchors[country] = {"value": ratio * 1000, "source": f"WIOD2013:SEA:{args.year}:TOT:H_EMP/EMP",
                                    "status": "published_national_annual_actual_legacy"}
            elif country in model_hours:
                anchors[country] = model_hours[country]
    temporal_hours, donor_anchor_countries = {}, []
    missing_hours = required_countries - set(anchors)
    for previous_year in range(args.year - 1, args.year - args.max_anchor_lag - 1, -1):
        if not missing_hours:
            break
        previous = national_model(store.read("ILO_HOW_2EMP_SEX_NB_A", previous_year, optional=True),
                                  previous_year, required_countries)
        for country in sorted(missing_hours & set(previous)):
            anchors[country] = {**previous[country],
                "source": f"ILO_modelled_annualized_temporal_transfer_from_{previous_year}:" + previous[country]["record"]["source"],
                "status": "previous_year_annualized_national_hours_transferred", "reference_year": previous_year,
                "target_year": args.year, "lag_years": args.year - previous_year}
            temporal_hours[country] = previous_year
        missing_hours = required_countries - set(anchors)
    for country in sorted(missing_hours):
        anchors[country] = {"value": statistics.median(r["value"] for r in model_hours.values()),
            "source": f"median_same_year_ILO_modelled_national_hours:{args.year}",
            "status": "missing_national_anchor_same_year_cross_country_median_hypothesis",
            "donors": sorted(model_hours)}
        donor_anchor_countries.append(country)
    # RoW is the year-specific explicit physical-economy universe, never a residual.
    # Macro employment is the prior reconciled ILO anchor, not a global residual.
    row_components, row_h_terms, row_pe_terms, row_he_terms = [], defaultdict(list), defaultdict(list), defaultdict(list)
    for country in row_codes:
        p = model_shares[country]["TOTAL"]["value"]
        h = anchors[country]["value"]
        row = physical[country]
        for group, count in row["macro_target_persons"].items():
            n = float(count)
            row_h_terms[group].append(n * h)
            row_pe_terms[group].append(n * p)
            row_he_terms[group].append(n * h * p)
            row_components.append({"country": country, "macro": group, "people": count,
                "annual_hours_per_person": h, "hours_total": n * h, "employee_share_national_model": p,
                "people_employees_proxy": n * p, "hours_employees_proxy": n * h * p,
                "hours_source": anchors[country]["source"],
                "employee_share_source": model_shares[country]["TOTAL"]["source"],
                "scope": f"country national mean/share applied to each macro; all {len(row_codes)} year-specific components preserved"})
    row_h = {g: math.fsum(v) for g, v in row_h_terms.items()}
    row_pe = {g: math.fsum(v) for g, v in row_pe_terms.items()}
    row_he = {g: math.fsum(v) for g, v in row_he_terms.items()}
    # Country-normalized WIOD employee-hour profiles form explicit donors only for
    # missing sectors/countries, never for the immutable number of persons.
    donor_values, donor_members = defaultdict(list), defaultdict(list)
    fixed = defaultdict(list)
    for row in employment:
        fixed[row["country"]].append(row)
    for country, values in w16.items():
        valid = [(r["sector"], float(r["employment_persons"]), values[r["sector"]]["employee_hours"])
                 for r in fixed.get(country, []) if values[r["sector"]]["employee_hours"] is not None]
        denominator = sum(n for _, n, _ in valid)
        average = sum(n * h for _, n, h in valid) / denominator if denominator else None
        if not average:
            continue
        for sector, _n, h in valid:
            donor_values[sector].append(h / average)
            donor_members[sector].append(country)
    donors = {sector: statistics.median(values) for sector, values in donor_values.items()}
    sectors = sorted({s for _, s in pairs})
    donor_kinds = {sector: f"WIOD2016_same_year_{args.year}" for sector in donors}
    # After 2014 no WIOD level/profile is carried forward. Same-year ILO section
    # ratios supply coarser donors; absence of even those produces an explicit
    # neutral profile, not an invented sector observation.
    for sector in sectors:
        if sector in donors:
            continue
        values, members = [], []
        for country, profile in obs_hours.items():
            if country not in required_countries:
                continue
            total = profile.get("TOTAL")
            specific = lookup({g: r for g, r in profile.items() if g != "TOTAL"}, sector)
            if total and specific and total["value"] > 0:
                values.append(specific["value"] / total["value"])
                members.append(country + ":" + specific["source"])
        donors[sector] = statistics.median(values) if values else 1.0
        donor_members[sector] = members
        donor_kinds[sector] = f"ILO_same_year_{args.year}_section_weekly_to_total_ratio" if values else "neutral_no_same_year_sector_information"
    preliminary, national_evidence = [], []
    for country in countries:
        for row in fixed[country]:
            sector, n = row["sector"], float(row["employment_persons"])
            w = w16.get(country, {}).get(sector, {})
            ishare = lookup(obs_shares.get(country, {}), sector)
            ihour = lookup(obs_hours.get(country, {}), sector)
            if w.get("share") is not None:
                p, ps, pst = w["share"], w["source"], "source_ratio_transferred_to_fixed_people"
            elif ishare:
                p, ps, pst = ishare["value"], ishare["source"], "observed_same_survey_ratio_transferred_to_fixed_people"
            elif country != "ROW":
                if country in model_shares:
                    p, ps = model_shares[country]["TOTAL"]["value"], model_shares[country]["TOTAL"]["source"]
                    pst = "previous_year_modelled_national_share_applied_to_sector" if country in temporal_shares else "modelled_national_share_applied_to_sector"
                else:
                    p, ps, pst = None, "unavailable", "missing_employee_share_not_zero"
            else:
                total_macro = sum(float(r["employment_persons"]) for r in fixed[country] if macro(r["sector"]) == macro(sector))
                p, ps, pst = row_pe[macro(sector)] / total_macro, f"ILOEST_explicit_{len(row_codes)}_country_macro_weighted_share", "national_shares_applied_to_components_then_macro_weighted"
            if w.get("employee_hours") is not None:
                profile, hsource, hstatus = w["employee_hours"], w["source"], "employee_annual_hours_profile_transferred_and_calibrated"
            elif ihour:
                # Weekly actual means may exclude zero hours; use the SHAPE only.
                profile, hsource, hstatus = ihour["value"], ihour["source"], "conditional_weekly_profile_calibrated_to_annual_anchor"
            else:
                profile, hsource, hstatus = donors[sector], donor_kinds[sector] + ":" + "|".join(donor_members[sector]), "donor_relative_profile_calibrated_to_annual_anchor"
            # Mixing absolute profiles from multiple scales is avoided below:
            # every source family is normalized by its country mean first.
            if hstatus.startswith("employee_annual"):
                family = "WIOD"
            elif hstatus.startswith("conditional"):
                family = "ILO"
            else:
                family = "DONOR"
            eratio, ers, erst = 1.0, "assumption_equal_annual_hours_by_status", "assumed_equal"
            if ihour and ihour.get("employee_ratio") is not None:
                eratio, ers, erst = ihour["employee_ratio"], ihour["source"], "same_survey_weekly_employee_total_ratio_transferred_to_annual"
            elif country in oecd and "_T" in oecd[country] and "ICSE93_1" in oecd[country]:
                eratio = oecd[country]["ICSE93_1"]["value"] / oecd[country]["_T"]["value"]
                ers, erst = "OECD_DSD_HW:actual_annual:employees/all_workers", "national_annual_status_ratio_applied_to_sector"
            if country == "ROW":
                group = macro(sector)
                eratio = aggregate_status_ratio(row_h[group], row_he[group], total_macro, row_pe[group])
                ers = f"ILOEST_explicit_{len(row_codes)}_country_sum_people_times_hours_times_share:" + group
                erst = "derived_macro_status_ratio_preserving_country_composition"
            preliminary.append({"input": row, "country": country, "sector": sector, "people": n,
                "share": p, "share_source": ps, "share_status": pst, "profile": profile,
                "hours_source": hsource, "hours_status": hstatus, "family": family,
                "employee_ratio": eratio, "employee_ratio_source": ers, "employee_ratio_status": erst,
                "source_annual_employee_hours": w.get("employee_hours")})
        if country != "ROW":
            national_evidence.append({"country": country, "annual_hours_per_person": anchors[country]["value"],
                "hours_source": anchors[country]["source"], "hours_status": anchors[country]["status"],
                "fixed_people": sum(float(r["employment_persons"]) for r in fixed[country]),
                "oecd_annual_employee_hours": oecd.get(country, {}).get("ICSE93_1", {}).get("value"),
                "ilo_annualized_52_weeks": model_hours.get(country, {}).get("value"),
                "ilo_national_employee_share": model_shares.get(country, {}).get("TOTAL", {}).get("value"),
                "hours_temporal_reference_year": temporal_hours.get(country),
                "share_temporal_reference_year": temporal_shares.get(country)})
    # Scale each available family to a mean-one profile before combining fallback
    # sectors. This prevents 40 weekly hours being mixed directly with 2,000/year.
    families = defaultdict(list)
    for r in preliminary:
        families[(r["country"], r["family"])].append(r)
    for (country, family), values in families.items():
        if family == "DONOR":
            continue
        nsum = sum(r["people"] for r in values)
        avg = sum(r["people"] * r["profile"] for r in values) / nsum if nsum else statistics.mean(r["profile"] for r in values)
        for r in values:
            r["profile"] /= avg
    grouped = defaultdict(list)
    for r in preliminary:
        grouped[(r["country"], macro(r["sector"]) if r["country"] == "ROW" else "TOTAL")].append(r)
    outputs, target_evidence = {}, []
    for scenario in ("operational", "alternative"):
        output = []
        for (country, group), values in grouped.items():
            people = [r["people"] for r in values]
            target = row_h[group] if country == "ROW" else sum(people) * anchors[country]["value"]
            profile = [r["profile"] if scenario == "operational" else 1.0 for r in values]
            hours = calibrate(people, profile, target)
            target_evidence.append({"scenario": scenario, "country": country, "group": group,
                "target_hours": target, "result_hours": math.fsum(hours), "difference": math.fsum(hours)-target,
                "people": sum(people), "target_source": f"sum_explicit_{len(row_codes)}_country_macro_hours" if country == "ROW" else anchors[country]["source"],
                "employee_hours_target": (row_he[group] if scenario == "operational" else row_h[group] * row_pe[group] / sum(people)) if country == "ROW" else None,
                "employee_hours_target_source": ("sum_component_people_hours_shares" if scenario == "operational" else "uniform_macro_product_of_means_hypothesis") if country == "ROW" else None})
            for r, ht in zip(values, hours):
                n, sector = r["people"], r["sector"]
                coord = coords[(country, sector)]
                comp = numeric(coord["compensation"])
                eratio = r["employee_ratio"] if scenario == "operational" else 1.0
                part = components(n, ht, r["share"], eratio, comp)
                hp = ht / n if n > 0 else None
                he = hp * eratio if hp is not None and part["hours_employees"] is not None and part["people_employees"] > 0 else None
                status = "zero_people_positive_compensation" if part["zero_people_positive_compensation"] else (
                    "incompatible_employee_hour_ratio" if part["employee_hours_exceed_total_conflict"] else "estimated_transferred_ratio")
                output.append({"country": country, "sector": sector, "scenario": scenario,
                    "employment_persons": r["input"]["employment_persons"], "people_total": r["input"]["employment_persons"],
                    "labour": r["input"]["labour"], "labour_status": r["input"]["labour_status"],
                    "employment_source": r["input"]["source"], "employment_imputed": r["input"]["imputed"],
                    "annual_hours_per_person": hp, "annual_hours_per_employee": he,
                    "employee_share": r["share"], "hours_total": ht, **part,
                    "employee_hour_ratio_candidate": eratio,
                    "compensation_employees_usd": comp,
                    "hours_status": "zero_fixed_people" if n == 0 else (r["hours_status"] if scenario == "operational" else "uniform_country_annual_anchor_ROW_macro"),
                    "hours_profile_source": r["hours_source"] if scenario == "operational" else "assumption_uniform_hours_within_country_or_ROW_macro",
                    "hours_anchor_source": f"explicit_{len(row_codes)}_country_macro_sum" if country == "ROW" else anchors[country]["source"],
                    "hours_anchor_status": "model_composition_aggregate" if country == "ROW" else anchors[country]["status"],
                    "employee_share_source": r["share_source"], "employee_share_status": r["share_status"],
                    "employee_hours_status": status,
                    "employee_hour_ratio_source": r["employee_ratio_source"] if scenario == "operational" else "assumption_equal_annual_hours_by_status",
                    "employee_hour_ratio_status": r["employee_ratio_status"] if scenario == "operational" else "assumed_equal",
                    "source_annual_employee_hours_WIOD": r["source_annual_employee_hours"],
                    "income_proxy_status": "missing_compensation" if comp is None else ("blocked_zero_people_positive_compensation" if part["zero_people_positive_compensation"] else "equal_pay_hypotheses_not_observed_income"),
                    "hours_imputed": True, "employee_counts_imputed": True, "imputed": True})
        output.sort(key=lambda r: (r["country"], sectors.index(r["sector"])))
        validate(output, employment, coords)
        outputs[scenario] = output
    out.mkdir(parents=True)
    for scenario, rows in outputs.items():
        write_csv(out / f"labour_{scenario}.csv", rows)
    if w16evidence:
        write_csv(out / "wiod_source_ratios.csv", w16evidence)
    write_csv(out / "country_anchors.csv", national_evidence)
    write_csv(out / "row_components.csv", row_components)
    write_csv(out / "hour_targets.csv", target_evidence)
    conflicts = [r for r in outputs["operational"] if r["zero_people_positive_compensation"] or r["employee_hours_exceed_total_conflict"]]
    if conflicts:
        write_csv(out / "conflicts.csv", conflicts)
    write_json(out / "source_selection.json", {"shares": share_choices, "hour_profiles_and_status_ratios": hour_choices,
        "same_survey_share_pairs": share_evidence, "model_national_share_pairs": model_share_evidence,
        "temporal_model_national_share_pairs": {c: model_shares[c]["TOTAL"] for c in temporal_shares},
        "selected_hours_records": obs_hours, "national_annual_anchor_records": anchors,
        "source_selection_rule": "one source per country and measure, most accepted ISIC4 groups, then total groups, best_source flag, source lexical order"})
    diagnostic = {"schema": "wlv-oecd-hours-employees-series/1", "year": args.year,
        "created_utc": datetime.now(timezone.utc).isoformat(), "fixed_people_input": receipt(args.employment),
        "coordinates": receipt(args.coordinates), "row_universe_input": receipt(args.universe),
        "source_inputs": list(store.used.values()) + [receipt(w16path), receipt(w13path), receipt(concordance_path)],
        "implementation": receipt(__file__), "acquisition_manifest": receipt(src / "sources.json") if (src / "sources.json").exists() else None,
        "annual_source_index": receipt(store.index_path) if store.index_path.exists() else None,
        "source_year_coverage": {"ILO_global_hours_universe_fraction": global_anchor_coverage,
            "model_hours_physical_countries": sorted(set(model_hours) & set(physical)),
            "model_shares_current_countries": model_shares_current_countries,
            "temporal_hours_reference_years": temporal_hours, "temporal_share_reference_years": temporal_shares,
            "same_year_donor_national_anchor_countries": donor_anchor_countries,
            "missing_national_employee_shares": sorted(required_countries - set(model_shares)),
            "wiod16_available_in_requested_year": bool(w16), "wiod13_available_in_requested_year": bool(w13),
            "donor_profile_kinds": donor_kinds, "maximum_temporal_lag_years": args.max_anchor_lag},
        "rows_per_scenario": 4050, "countries": 81, "sectors": 50,
        "row_component_count": len(row_codes), "row_component_codes": row_codes,
        "scenario_summary": {}, "assumptions": ASSUMPTIONS,
        "units": {"people": "persons", "hours": "hours per year (estimated where noted)", "money": f"current USD, {args.year}"},
        "status": "validated_frozen"}
    for scenario, rows in outputs.items():
        total = math.fsum(r["hours_total"] for r in rows)
        diagnostic["scenario_summary"][scenario] = {"total_people": str(sum(Decimal(r["people_total"]) for r in rows)),
            "total_hours": total, "hours_employees_known_sum": math.fsum(r["hours_employees"] for r in rows if r["hours_employees"] is not None),
            "missing_hours_employees_cells": sum(r["hours_employees"] is None for r in rows),
            "employee_share_missing_cells": sum(r["employee_share"] is None for r in rows),
            "zero_people_positive_compensation_cells": sum(r["zero_people_positive_compensation"] for r in rows),
            "incompatible_employee_hours_cells": sum(r["employee_hours_exceed_total_conflict"] for r in rows),
            "hours_status_counts": dict(Counter(r["hours_status"] for r in rows)),
            "employee_share_status_counts": dict(Counter(r["employee_share_status"] for r in rows)),
            "ratio_status_counts": dict(Counter(r["employee_hour_ratio_status"] for r in rows)),
            "annual_hours_per_person_positive_people_range": [min(r["annual_hours_per_person"] for r in rows if r["annual_hours_per_person"] is not None), max(r["annual_hours_per_person"] for r in rows if r["annual_hours_per_person"] is not None)],
            "missing_compensation_cells": sum(r["compensation_employees_usd"] is None for r in rows),
            "file": receipt(out / f"labour_{scenario}.csv")}
    write_json(out / "diagnostics.json", diagnostic)
    (out / "README-PT.md").write_text(README_PT.replace("piloto 2010", f"ano {args.year}")
        .replace("emprego V2", "vetor de emprego fixado para este ano")
        .replace("109 componentes", f"{len(row_codes)} componentes"), encoding="utf-8")
    # Re-read the bytes written: quantities and identities are checked after CSV serialization.
    for scenario in outputs:
        rows = read_csv(out / f"labour_{scenario}.csv")
        for r in rows:
            for field in ("hours_total", "people_employees", "hours_employees", "employee_share", "hours_nonemployees"):
                r[field] = numeric(r[field])
        validate(rows, employment, coords)
    (out / "prepare_oecd_labour_series.executed.py").write_bytes(Path(__file__).read_bytes())
    manifest = {"schema": "wlv-frozen-artifacts/1", "status": "frozen", "created_utc": datetime.now(timezone.utc).isoformat(),
                "files": [receipt(p) for p in sorted(out.iterdir()) if p.is_file()]}
    write_json(out / "FROZEN.json", manifest)
    return {"year": args.year, "path": str(out.resolve()),
            "files": {s: receipt(out / f"labour_{s}.csv") for s in outputs},
            "summary": diagnostic["scenario_summary"], "source_year_coverage": diagnostic["source_year_coverage"]}


def validate(rows, employment, coords):
    ref = {(r["country"], r["sector"]): r for r in employment}
    if len(rows) != len(ref) or {(r["country"], r["sector"]) for r in rows} != set(ref):
        raise ValueError("Output key closure failure")
    for row in rows:
        key = row["country"], row["sector"]
        n = float(row["people_total"])
        if Decimal(str(row["people_total"])) != Decimal(ref[key]["employment_persons"]):
            raise ValueError(f"Fixed employment modified {key}")
        ht, he, pe, p = row["hours_total"], row["hours_employees"], row["people_employees"], row["employee_share"]
        if ht is None or not math.isfinite(ht) or ht < 0:
            raise ValueError(f"Invalid total hours {key}")
        if p is not None and not 0 <= p <= 1:
            raise ValueError(f"Invalid employee share {key}")
        if pe is not None and (not math.isfinite(pe) or pe < 0 or pe > n + 1e-6):
            raise ValueError(f"Invalid employee count {key}")
        if he is not None and (not math.isfinite(he) or he < 0 or he > ht + max(1e-6, ht * 1e-12)):
            raise ValueError(f"Invalid employee hours {key}")
        if n == 0 and (ht != 0 or pe not in (0, None) or he not in (0, None)):
            raise ValueError(f"Hours invented for zero fixed people {key}")
        if float(coords[key]["x"]) == 0 and ht != 0:
            raise ValueError(f"Hours at a zero-output node {key}")


ASSUMPTIONS = [
    "All 4,050 employment quantities are copied exactly from the year-specific fixed input; no zeros are replaced.",
    "No final hours or employee-count cell is claimed to be a directly observed ICIO50 quantity. Source ratios are transferred to fixed OECD/ILO persons.",
    "National annual-hours anchors: OECD actual annual all workers/all jobs, then WIOD2013 H_EMP/EMP national TOT, then ILO model weekly actual mean times 52. Weekly times 52 is an annualization hypothesis.",
    "OECD cautions that hours levels across countries have heterogeneous methods and sources; they are not harmonized cross-country productivity measurements.",
    "Operational relative profiles: same-year WIOD2016 employee annual hours when available (2000-2014), then selected same-year ILO weekly actual all-person profiles, then same-year normalized WIOD/ILO donors or an explicitly neutral profile. Each source family is mean-normalized before fallback mixing; national targets then calibrate all sectors. No 2010 or 2014 level/profile is carried into 2022.",
    "The transfer of employee hour patterns to all persons, broad-sector ratios to finer ICIO sectors, and country means to missing sectors are assumptions. ILO weekly profiles may exclude zero-hour employed persons or cover main jobs; national normalization does not remove industry-specific denominator differences.",
    "Alternative uses uniform hours within each individual country and each ROW macro, and equality of hours per person and per employee. It shares national/macro total-hours anchors and employee-share sources with operational; in ROW this deliberately replaces component hour/share covariance by the product of macro means.",
    "Employee shares: WIOD2016 same-source EMPE/EMP, then ILO same-survey same-activity employees/all-employed pairs, then ILO model national shares. Survey employee counts are never transplanted directly and shares from different sources are not paired.",
    "Operational annual employee/total-person hour ratio: selected same-survey ILO weekly pair, then OECD national annual category ratio, then equality. A weekly status ratio is only a proxy for its annual counterpart.",
    "A candidate employee-hour share greater than one is flagged and employee hours/income-hour rates left missing. No source value is clipped. A zero fixed headcount implies zero hours and employees, even if compensation is positive; income rates are blocked.",
    "ROW uses the same explicit year-specific ILO physical economies as the employment universe. Each country's national share and hours are applied to its three macro employment counts, then summed; no global residual or unobserved territory is silently assigned zero. Operational ROW employee hours preserve sum(people*annual_hours*employee_share), with equal hours by status within each component country, not the product of separately aggregated means.",
    "Nonemployee income estimates are compensation times nonemployee/employee persons or hours, requiring equal pay per person or hour respectively. They are counterfactual labour-income proxies, not observed mixed income, entrepreneurial profit, or distributed income.",
    "Missing ROW compensation is retained missing. Income proxies require positive employee persons or hours and cannot close a global income account on this source alone.",
    "The source inventory has no HOW_2EMP global modelled-hours anchor before 2005. Such years are unsupported by this preparation method; partial national observations are not relabelled as global coverage.",
    "For a missing individual national anchor, the latest available ILO model within at most two previous years may be transferred with explicit reference year and status. If still missing, the same-year median of modelled country hours is an explicit donor hypothesis; employee share remains missing when no same-year survey or bounded past model is available.",
    "Source selection is repeated each year and may change survey, classification or country coverage. The resulting annual operational series is not a constant-source homogeneous panel; source breaks must be assessed before interpreting trends.",
]

README_PT = """# Horas e assalariados — piloto 2010

Os dois vetores contêm as mesmas 4.050 quantidades de pessoas do emprego V2.
Os valores publicados do TiM e os valores imputados desse ano estão preservados. As horas e
os assalariados são estimativas por transferência de razões; não constituem
4050 novas observações setoriais. O manifesto FROZEN.json autentica os arquivos.

O cenário operacional usa perfis setoriais de horas dos assalariados da WIOD2016
somente nos anos cobertos (2000–2014), perfis semanais efetivos do ILO ou doadores
do próprio ano, calibrados a horas anuais nacionais. Após2014 não são transportados
níveis ou perfis WIOD. Na ausência de informação setorial aplica-se perfil neutro.
A prioridade das âncoras é OCDE, WIOD2013 e ILO modelado vezes 52 semanas. O cenário
alternativo usa jornada uniforme no país e igualdade entre status ocupacionais.
Ambos preservam as mesmas horas totais por país; ROW é calibrado em três macros.
No operacional, horas de assalariados do ROW preservam a soma dos produtos de
pessoas, jornada e proporção de empregados de cada um dos 109 componentes. Na
alternativa, o produto das médias do macro substitui explicitamente essa
covariância, sob a hipótese de jornada uniforme entre todos os ocupados do macro.

EMPN do TiM mede ocupados, incluindo não assalariados. EMPE/EMP da WIOD e pares
empregados/ocupados da mesma pesquisa ILO fornecem proporções. Na ausência desses
pares usa-se a proporção nacional modelada ILO, explicitamente transferida para
os setores. WIOD2016 tem horas de assalariados, mas não horas totais de ocupados;
a China não tem EMPE/H_EMPE numéricos nessa edição. Razões em grupos amplos são
aplicadas aos setores correspondentes sem alegar observação na resolução ICIO50.

O inventário1995–2022 não contém HOW_2EMP global antes de2005; esse trecho não é
preenchido automaticamente. Para uma lacuna nacional pontual nos anos cobertos,
admite-se a última âncora ILO de até dois anos anteriores, com ano de referência
e status temporal explícitos. Persistindo a lacuna, usa-se a mediana nacional do
próprio ano para horas; a proporção de empregados permanece ausente sem fonte.
As pesquisas e classificações podem mudar entre anos. A série operacional não
é um painel homogêneo de fontes e requer diagnóstico dessas quebras.

Horas semanais usuais não são usadas. Médias semanais efetivas de pesquisas podem
excluir pessoas temporariamente com zero hora ou cobrir só o trabalho principal.
Seu perfil é reescalado à âncora anual; isso não elimina diferenças setoriais de
ausências. A OCDE também alerta para comparabilidade limitada dos níveis de horas
entre países. A multiplicação do ILO modelado por 52 é uma hipótese de anualização.

As horas anuais por assalariado incorporam, quando disponível, a razão de jornadas
empregados/ocupados da mesma pesquisa ou das categorias anuais nacionais OCDE.
Quando a combinação com a proporção de empregados implicaria horas de assalariados
superiores às totais, o conflito é registrado e o resultado correspondente fica
ausente. Nenhuma observação de fonte é ajustada silenciosamente.

Pessoas nulas implicam horas e assalariados nulos. Remuneração positiva nesses
casos bloqueia a imputação de renda e é listada em conflicts.csv. As 50 compensações
ausentes do ROW continuam ausentes. As duas bases de renda de não assalariados
supõem remuneração igual por pessoa ou por hora; não medem renda mista observada.

country_anchors.csv, row_components.csv e hour_targets.csv permitem reproduzir a
calibração. source_selection.json preserva pares ILO, fontes escolhidas e metadados.
wiod_source_ratios.csv, quando há dados WIOD no ano, contém os numeradores e
denominadores originais agregados.
diagnostics.json registra hipóteses, cobertura e hashes das fontes utilizadas.
Os bytes oficiais e seus recibos ficam em ../../sources; grandes planilhas WIOD
e fontes de emprego anteriores são usadas por referência, sem duplicação.
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--campaign", type=Path, default=Path("temp/oecd-integration-20260911"))
    ap.add_argument("--year", type=int, default=2022)
    ap.add_argument("--employment", type=Path, default=Path(DEFAULT_EMPLOYMENT))
    ap.add_argument("--coordinates", type=Path, default=Path(DEFAULT_COORDINATES))
    ap.add_argument("--universe", type=Path, default=Path(DEFAULT_UNIVERSE))
    ap.add_argument("--output-version", default="v1")
    ap.add_argument("--max-anchor-lag", type=int, default=2, choices=range(0, 3))
    ap.add_argument("--jobs", type=Path, help="JSON array of year, employment, coordinates, universe and optional output_version")
    ap.add_argument("--run-id", default=None, help="Optional immutable annual-job receipt name")
    ap.add_argument("--reuse-frozen", action="store_true", help="Verify hashes and identical inputs, then reuse an existing frozen year")
    args = ap.parse_args()
    if not args.jobs:
        existing = args.campaign / "results/labour" / str(args.year) / args.output_version / "FROZEN.json"
        print(json.dumps(reuse_frozen(args) if args.reuse_frozen and existing.exists() else run_year(args), indent=2))
        return
    jobs = json.loads(args.jobs.read_text(encoding="utf-8"))
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("Annual jobs must be a nonempty JSON array")
    run_id = args.run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if Path(run_id).name != run_id:
        raise ValueError("Run ID must be one filename component")
    run_path = args.campaign / "results/labour/series_runs" / (run_id + ".json")
    if run_path.exists():
        raise FileExistsError(f"Refusing to overwrite annual-job receipt {run_path}")
    result = {"schema": "wlv-labour-series-jobs/1", "input_jobs": receipt(args.jobs),
              "implementation": receipt(__file__), "completed": [], "failed": []}
    for job in jobs:
        one = argparse.Namespace(**vars(args))
        for field in ("year", "employment", "coordinates", "universe", "output_version"):
            if field in job:
                setattr(one, field, Path(job[field]) if field in {"employment", "coordinates", "universe"} else job[field])
        try:
            existing = one.campaign / "results/labour" / str(one.year) / one.output_version / "FROZEN.json"
            completed = reuse_frozen(one) if one.reuse_frozen and existing.exists() else run_year(one)
            result["completed"].append(completed)
            print(json.dumps({"year": one.year, "status": "frozen", "files": completed["files"]}), flush=True)
        except (ValueError, FileNotFoundError, FileExistsError) as exc:
            result["failed"].append({"year": one.year, "error": str(exc), "job": job})
            print(json.dumps({"year": one.year, "status": "not_prepared", "error": str(exc)}), flush=True)
    run_path.parent.mkdir(parents=True, exist_ok=True)
    result["status"] = "complete" if not result["failed"] else "partial_with_explicit_failures"
    write_json(run_path, result)
    if result["failed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
