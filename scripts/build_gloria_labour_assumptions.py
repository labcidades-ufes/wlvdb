"""Build complete, explicitly modelled labour assumptions on frozen GLORIA axes.

Principal scenario: published modelled employment units treated as FTE proxies,
multiplied by a declared annual schedule. The alternate headcount_proxy transfers
same-year OECD/ILO hour profiles. Neither interpretation is observed employment.
ILO employee ratios are transferred through official GLORIA ISIC section bridges.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import statistics

from prepare_gloria_labour import campaign_output, number
from prepare_oecd_labour_series import SourceStore

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POLICY = ROOT / "config/contracts/gloria060-labour-policy.json"
SOURCE_IDS = ("ILO_EMP_TEMP_SEX_STE_ECO_NB_A", "ILO_EMP_2EMP_SEX_STE_NB_A",
              "ILO_HOW_TEMP_SEX_ECO_NB_A", "ILO_HOW_2EMP_SEX_NB_A",
              "OECD_DSD_HW_DF_AVG_ANN_HRS_WKD")
FIELDS = ("country", "sector", "year", "hours_per_person", "hours_per_person_source",
          "hours_per_person_status", "employee_share", "employee_share_source", "employee_share_status")


def receipt(path):
    path = Path(path)
    return dict(path=str(path.resolve()), bytes=path.stat().st_size,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def group_of(code):
    for prefix in ("ECO_ISIC4_", "ECO_AGGREGATE_", "ECO_SECTOR_"):
        if code.startswith(prefix):
            tail = code[len(prefix):]
            if tail in {"TOTAL", "AGR", "IND", "SER", "DE", "RST"} or (
                    len(tail) == 1 and tail in "ABCDEFGHIJKLMNOPQRST"):
                return tail
    return None


def numeric(value):
    try:
        parsed = float(value)
    except (ValueError, TypeError):
        return None
    return parsed if math.isfinite(parsed) else None


def choose_surveys(candidates):
    selected, choices = {}, []
    for country, sources in sorted(candidates.items()):
        def rank(item):
            source, profile = item
            detailed = sum(group not in {"TOTAL", "AGR", "IND", "SER"} for group in profile)
            best = sum(str(record.get("best_source", "")) in {"1", "true", "True"}
                       for record in profile.values())
            return -detailed, -len(profile), -best, source
        source, profile = min(sources.items(), key=rank)
        selected[country] = profile
        choices.append(dict(country=country, selected_source=source,
                            available_sources=sorted(sources), groups=sorted(profile)))
    return selected, choices


def shares_from_rows(rows, year, *, modelled=False):
    buckets = defaultdict(dict)
    for row in rows:
        if row.get("sex") != "SEX_T" or str(row.get("time")) != str(year):
            continue
        code = "ECO_AGGREGATE_TOTAL" if modelled else row.get("classif2", "")
        group = group_of(code); status = row.get("classif1")
        if group is None or status not in {"STE_AGGREGATE_TOTAL", "STE_AGGREGATE_EES"}:
            continue
        key = row["ref_area"], row["source"], code
        if status in buckets[key]:
            raise ValueError(f"Duplicate employment source key: {key}/{status}")
        buckets[key][status] = row
    candidates = defaultdict(lambda: defaultdict(dict))
    for (country, source, code), pair in buckets.items():
        if set(pair) != {"STE_AGGREGATE_TOTAL", "STE_AGGREGATE_EES"}:
            continue
        numerator = numeric(pair["STE_AGGREGATE_EES"].get("obs_value"))
        denominator = numeric(pair["STE_AGGREGATE_TOTAL"].get("obs_value"))
        if numerator is None or denominator is None or denominator <= 0 or not 0 <= numerator <= denominator:
            continue
        group = group_of(code)
        record = dict(value=numerator / denominator, numerator=numerator, denominator=denominator,
                      source=f"{'ILO_modelled' if modelled else 'ILO_observed'}:{source}:{group}:{year}",
                      best_source=pair["STE_AGGREGATE_TOTAL"].get("best_source", ""),
                      classification=code, source_records=pair)
        previous = candidates[country][source].get(group)
        if previous is None or code.startswith("ECO_ISIC4_"):
            candidates[country][source][group] = record
    return choose_surveys(candidates)


def hours_from_rows(rows, year):
    candidates = defaultdict(lambda: defaultdict(dict)); seen = set()
    for row in rows:
        if row.get("sex") != "SEX_T" or str(row.get("time")) != str(year):
            continue
        group = group_of(row.get("classif1", "")); value = numeric(row.get("obs_value"))
        if group is None or value is None or value <= 0:
            continue
        key = row["ref_area"], row["source"], row["classif1"]
        if key in seen:
            raise ValueError(f"Duplicate weekly-hour source key: {key}")
        seen.add(key)
        record = dict(value=value * 52, weekly_value=value,
                      source=f"ILO_weekly_observed_x52:{row['source']}:{group}:{year}",
                      best_source=row.get("best_source", ""), classification=row["classif1"], source_record=row)
        previous = candidates[row["ref_area"]][row["source"]].get(group)
        if previous is None or row["classif1"].startswith("ECO_ISIC4_"):
            candidates[row["ref_area"]][row["source"]][group] = record
    return choose_surveys(candidates)


def national_model_hours(rows, year):
    candidates = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        value = numeric(row.get("obs_value"))
        if row.get("sex") == "SEX_T" and str(row.get("time")) == str(year) and value is not None and value > 0:
            country, source = row["ref_area"], row["source"]
            if "TOTAL" in candidates[country][source]:
                raise ValueError(f"Duplicate modelled hours: {country}/{source}")
            candidates[country][source]["TOTAL"] = dict(value=value * 52,
                source=f"ILO_modelled_weekly_x52:{source}:{year}", source_record=row,
                best_source=row.get("best_source", ""))
    profiles, choices = choose_surveys(candidates)
    return {country: values["TOTAL"] for country, values in profiles.items()}, choices


def national_oecd_hours(rows, year):
    result = {}
    for row in rows:
        if row.get("TIME_PERIOD") != str(year) or row.get("UNIT_MEASURE") != "H_Y_PS" or \
                row.get("HOURS_TYPE") != "ACTUAL" or row.get("WORKER_STATUS") != "_T" or \
                row.get("JOB_COVERAGE") != "_T" or row.get("AGGREGATION_OPERATION") != "MEAN":
            continue
        value = numeric(row.get("OBS_VALUE"))
        if value is None or value <= 0 or row.get("UNIT_MULT", "") not in {"", "0"}:
            continue
        country = row["REF_AREA"]
        if country in result:
            raise ValueError(f"Duplicate OECD all-worker annual mean: {country}")
        result[country] = dict(value=value, source=f"OECD_annual_actual_total:{country}:{year}", source_record=row)
    return result


def macro_group(sections):
    macros = {"AGR" if section == "A" else "IND" if section in "BCDEF" else "SER" for section in sections}
    return next(iter(macros)) if len(macros) == 1 else None


def profile_value(profile, sections, *, share=False, include_total=True):
    """Use exact section incidence; mixed means need counts, never equal weights."""
    if all(section in profile for section in sections):
        records = [profile[section] for section in sections]
        if len(records) == 1:
            return records[0], "section"
        if share:
            numerator = sum(record["numerator"] for record in records)
            denominator = sum(record["denominator"] for record in records)
            return dict(value=numerator / denominator, numerator=numerator, denominator=denominator,
                        source="pooled_disjoint_sections:" + "|".join(record["source"] for record in records),
                        components=records), "pooled_sections"
    groups = []
    if set(sections).issubset(set("DE")): groups.append("DE")
    if set(sections).issubset(set("RST")): groups.append("RST")
    groups.append(macro_group(sections))
    if include_total: groups.append("TOTAL")
    for group in groups:
        if group in profile:
            return profile[group], "national" if group == "TOTAL" else "macro"
    return None, None


def pool_profiles(profiles, physical):
    result = {}
    groups = {group for country, profile in profiles.items() if country in physical for group in profile}
    for group in sorted(groups):
        components = [(country, profiles[country][group]) for country in sorted(physical)
                      if country in profiles and group in profiles[country]]
        numerator = math.fsum(record["numerator"] for _, record in components)
        denominator = math.fsum(record["denominator"] for _, record in components)
        if denominator > 0:
            result[group] = dict(value=numerator / denominator, numerator=numerator, denominator=denominator,
                source="global_same_year_pooled_counts:" + group,
                components=[dict(country=country, record=record) for country, record in components])
    return result


def make_assumptions(nodes, classification, source_rows, year, policy, scenario=None,
                     annual_hours=None, fallback_share=None, alpha=None):
    scenario = scenario or policy["default_scenario"]
    annual_hours = policy["annual_hours_per_fte"] if annual_hours is None else annual_hours
    fallback_share = policy["fallback_employee_share"] if fallback_share is None else fallback_share
    alpha = policy["mixed_income_labour_share"] if alpha is None else alpha
    if scenario not in {"fte_standard", "headcount_proxy"} or not math.isfinite(float(annual_hours)) or float(annual_hours) <= 0:
        raise ValueError("Invalid explicit employment scenario or annual schedule")
    if not 0 <= float(fallback_share) <= 1 or not 0 <= float(alpha) <= 1:
        raise ValueError("Employee fallback and alpha must lie in [0,1]")
    if policy.get("schema") != "wlv-gloria-labour-policy/1" or policy.get("source") != "GLORIA" or policy.get("version") != "060":
        raise ValueError("Unsupported labour assumption policy")
    sectors = {row["sector"]: tuple(row["isic_sections"].split("|")) for row in classification}
    if len(sectors) != len(classification): raise ValueError("Duplicate classification sectors")
    physical = {row["country"] for row in nodes if len(row["country"]) == 3 and not row["country"].startswith("X")}
    observed, share_choices = shares_from_rows(source_rows.get(SOURCE_IDS[0], []), year)
    modelled, model_choices = shares_from_rows(source_rows.get(SOURCE_IDS[1], []), year, modelled=True)
    weekly, hour_choices = hours_from_rows(source_rows.get(SOURCE_IDS[2], []), year)
    model_hours, model_hour_choices = national_model_hours(source_rows.get(SOURCE_IDS[3], []), year)
    oecd_hours = national_oecd_hours(source_rows.get(SOURCE_IDS[4], []), year)
    global_observed = pool_profiles(observed, physical); global_modelled = pool_profiles(modelled, physical)
    anchors = {country: oecd_hours.get(country) or weekly.get(country, {}).get("TOTAL") or model_hours.get(country)
               for country in physical}
    available_anchors = [record["value"] for record in anchors.values() if record is not None]
    global_hours = statistics.median(available_anchors) if available_anchors else None
    global_hour_record = dict(value=global_hours, source="global_same_year_national_median", components=anchors)
    standard_hour_record = dict(value=float(annual_hours), source="explicit_FTE_standard_schedule")
    fallback_hour_record = dict(value=float(annual_hours), source="explicit_schedule_fallback")
    fallback_share_record = dict(value=float(fallback_share), source="explicit_policy_fallback_employee_share")
    evidence_registry, evidence_ids = {}, {}
    def evidence_ref(record):
        identity = id(record)
        if identity not in evidence_ids:
            payload = json.dumps(record, ensure_ascii=True, sort_keys=True, allow_nan=False)
            reference = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            evidence_ids[identity] = reference
            evidence_registry[reference] = record
        return evidence_ids[identity]
    output, provenance, seen = [], [], set()
    for node in nodes:
        country, sector = node["country"], node["sector"]; key = country, sector
        if key in seen or sector not in sectors: raise ValueError("Duplicate node or missing official sector bridge")
        seen.add(key)
        people = number(node.get("people"), "GLORIA modelled employment", nonnegative=True)
        if people is None: raise ValueError(f"Missing source GLORIA employment at {key}; cannot fabricate employment")
        sections = sectors[sector]
        share_record, share_level = profile_value(observed.get(country, {}), sections, share=True)
        if share_record is not None: share_level = "country_observed_" + share_level
        if share_record is None:
            share_record = modelled.get(country, {}).get("TOTAL"); share_level = "country_ILO_modelled_national"
        if share_record is None:
            share_record, level = profile_value(global_observed, sections, share=True, include_total=False)
            share_level = "global_observed_" + str(level)
        if share_record is None:
            share_record = global_modelled.get("TOTAL"); share_level = "global_ILO_modelled_national"
        if share_record is None:
            share_record = global_observed.get("TOTAL"); share_level = "global_observed_national"
        if share_record is None:
            share_record = fallback_share_record
            share_level = "explicit_fallback_parameter"
        if scenario == "fte_standard":
            hours_record = standard_hour_record
            hours_level = "fte_schedule_assumed"
        else:
            hours_record, hours_level = profile_value(weekly.get(country, {}), sections, include_total=False)
            if hours_record is not None: hours_level = "country_weekly_observed_" + hours_level + "_x52"
            if hours_record is None:
                hours_record = oecd_hours.get(country); hours_level = "country_OECD_annual_total"
            if hours_record is None:
                hours_record = weekly.get(country, {}).get("TOTAL"); hours_level = "country_weekly_observed_total_x52"
            if hours_record is None:
                hours_record = model_hours.get(country); hours_level = "country_ILO_model_weekly_x52"
            if hours_record is None and global_hours is not None:
                hours_record = global_hour_record; hours_level = "global_national_median"
            if hours_record is None:
                hours_record = fallback_hour_record
                hours_level = "explicit_standard_schedule"
        output.append(dict(country=country, sector=sector, year=str(year),
            hours_per_person=format(hours_record["value"], ".17g"),
            hours_per_person_source=hours_record["source"],
            hours_per_person_status="assumed" if hours_level in {"fte_schedule_assumed", "explicit_standard_schedule"} else "imputed",
            employee_share=format(share_record["value"], ".17g"), employee_share_source=share_record["source"],
            employee_share_status="assumed" if share_level == "explicit_fallback_parameter" else "imputed"))
        provenance.append(dict(country=country, sector=sector, year=year, isic_sections=list(sections),
            frozen_source_employment=str(people), hours_level=hours_level, share_level=share_level,
            hours_evidence_ref=evidence_ref(hours_record), share_evidence_ref=evidence_ref(share_record),
            resulting_employee_count_status="modelled_ratio_transfer_to_GLORIA_employment"))
    metadata = dict(schema="wlv-gloria-hours-assumptions/1", source="GLORIA", version="060", year=year,
        scenario=scenario, people_unit="gloria_modelled_employment_unit",
        employment_population="modelled_GLORIA_employment_unspecified_status",
        operational_source_employment="fte_proxy" if scenario == "fte_standard" else "headcount_proxy",
        hours_scope="modelled_annual_hours", hours_per_source_employment_unit=float(annual_hours) if scenario == "fte_standard" else None,
        population_assumption=policy["employment_assumption"] if scenario == "fte_standard" else policy["headcount_proxy_basis"],
        parameters=dict(annual_hours=float(annual_hours), fallback_employee_share=float(fallback_share), mixed_income_labour_share=float(alpha)),
        prepare_arguments=dict(employee_hours_policy="proportional", mixed_income_labour_share=str(alpha), year=year),
        policies=policy, summary=dict(nodes=len(output), hours_complete=True, employee_share_complete=True,
            hours_levels=dict(Counter(row["hours_level"] for row in provenance)),
            share_levels=dict(Counter(row["share_level"] for row in provenance))),
        survey_selection=dict(observed_shares=share_choices, modelled_shares=model_choices,
                              observed_hours=hour_choices, modelled_hours=model_hour_choices),
        global_pool_countries=sorted(physical), row_provenance=provenance, evidence_registry=evidence_registry)
    return output, metadata


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nodes", type=Path, required=True)
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    parser.add_argument("--scenario", choices=("fte_standard", "headcount_proxy"))
    parser.add_argument("--annual-hours", type=float)
    parser.add_argument("--fallback-employee-share", type=float)
    parser.add_argument("--mixed-income-labour-share", type=float)
    parser.add_argument("--sources", type=Path)
    parser.add_argument("--classification", type=Path)
    args = parser.parse_args(argv)
    output = campaign_output(args.output)
    if any((output / name).exists() for name in ("hours.csv", "hours.metadata.json")):
        raise FileExistsError("Refusing to overwrite a generated assumptions bundle")
    policy = json.loads(args.policy.read_text(encoding="utf-8-sig"))
    classification_path = args.classification or ROOT / policy["classification"]
    sources_path = args.sources or ROOT / policy["sources_directory"]
    store = SourceStore(sources_path)
    raw = {source_id: store.read(source_id, args.year, optional=True) for source_id in SOURCE_IDS}
    nodes = read_csv(args.nodes); classification = read_csv(classification_path)
    rows, metadata = make_assumptions(nodes, classification, raw, args.year, policy,
        args.scenario, args.annual_hours, args.fallback_employee_share, args.mixed_income_labour_share)
    metadata["created_at_utc"] = datetime.now(timezone.utc).isoformat()
    metadata["inputs"] = {"nodes.csv": receipt(args.nodes), "policy.json": receipt(args.policy),
                          "classification.csv": receipt(classification_path),
                          "builder.py": receipt(Path(__file__)),
                          "source_reader.py": receipt(ROOT / "scripts/prepare_oecd_labour_series.py")}
    metadata["raw_sources"] = list(store.used.values())
    for (source_id, source_year), entry in store.used.items():
        metadata["inputs"][f"{source_id}:{source_year}"] = {
            "path": entry["path"], "sha256": entry["sha256"], "bytes": entry["bytes"]}
    metadata["source_directory"] = str(sources_path.resolve())
    metadata["source_directory_available"] = sources_path.exists()
    if store.index_path.exists(): metadata["inputs"]["source_index.json"] = receipt(store.index_path)
    output.mkdir(parents=True, exist_ok=True)
    path = output / "hours.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)
    if read_csv(path) != rows: raise ValueError("Hours CSV UTF-8 round trip failed")
    metadata["files"] = {"hours.csv": receipt(path)}
    payload = json.dumps(metadata, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    metadata_path = output / "hours.metadata.json"
    metadata_path.write_text(payload, encoding="utf-8")
    if json.loads(metadata_path.read_text(encoding="utf-8")) != metadata:
        raise ValueError("Hours assumption metadata round trip failed")
    for entry in metadata["inputs"].values():
        if receipt(entry["path"])["sha256"] != entry["sha256"]:
            raise ValueError("An assumption input changed while building")
    print(json.dumps(metadata["summary"], ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
