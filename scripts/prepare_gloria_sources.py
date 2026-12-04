"""Index downloaded GLORIA 060 annual CSV/ZIP files without copying them.

Only observed, unambiguous filenames are accepted. Downloaded files remain
unchanged; SHA-256 pins the complete archive and an exact member name.
"""

import argparse
import json
from pathlib import Path
import re
import zipfile

from export_gloria_wlv import ROOT, READ_ME_SHA256, declared_source_rounding, safe_output, write_json
from lib.gloria_source import no_links, sha256


PATTERN = re.compile(
    r"^\d{8}_120secMother_AllCountries_002_(T|Y|V|TQ)-Results_"
    r"(\d{4})_060_Markup001\(full\)\.csv$")


def index_sources(paths, year):
    matches = {kind: [] for kind in ("T", "Y", "V", "Q")}
    seen = set()
    for path in paths:
        path = no_links(path)
        candidates = sorted(path.rglob("*")) if path.is_dir() else [path]
        for candidate in candidates:
            candidate = no_links(candidate)
            if not candidate.is_file() or candidate in seen:
                continue
            seen.add(candidate)
            if candidate.suffix.lower() == ".zip":
                with zipfile.ZipFile(candidate) as archive:
                    members = archive.namelist()
                for member in members:
                    match = PATTERN.fullmatch(member.replace("\\", "/").rsplit("/", 1)[-1])
                    if match and int(match[2]) == year:
                        if members.count(member) != 1:
                            raise ValueError(f"Duplicate archive member: {member}")
                        key = "Q" if match[1] == "TQ" else match[1]
                        matches[key].append({"path": str(candidate), "member": member})
            else:
                match = PATTERN.fullmatch(candidate.name)
                if match and int(match[2]) == year:
                    key = "Q" if match[1] == "TQ" else match[1]
                    matches[key].append({"path": str(candidate)})
    invalid = {key: len(values) for key, values in matches.items() if len(values) != 1}
    if invalid:
        raise ValueError(f"Each annual source must occur exactly once; counts: {invalid}. "
                         "Point --source to only the desired annual folders/archives.")
    hashes = {}
    output = {}
    for key, values in matches.items():
        entry = values[0]
        if entry["path"] not in hashes:
            hashes[entry["path"]] = sha256(entry["path"])
        output[key] = {**entry, "sha256": hashes[entry["path"]]}
    return output


def make_manifest(paths, readme, year, quantum, classification, contract, source_significant_digits=None):
    if type(year) is not int or not 1990 <= year <= 2029:
        raise ValueError("Year must be within the documented release bounds, 1990..2029")
    if not 0 <= quantum < float("inf"):
        raise ValueError("source_quantum must be finite and nonnegative")
    accounting_policy = {"id": "strict-source-rounding", "source_quantum": quantum,
                         "cost_identity": "unverified_without_product_taxes"}
    if source_significant_digits is not None:
        accounting_policy["source_rounding"] = {
            "kind": "significant_digits", "digits": source_significant_digits,
            "zero_policy": "exact_published_zero", "assumption": True,
            "evidence": {"kind": "observed_printed_lexemes_and_full_grid_validation",
                         "reference": "docs/gloria-integration-pt.md",
                         "declared_by_release_notes": False,
                         "full_validation": "Every original T/Y/V lexeme is checked during export; any off-grid value rejects"}}
    declared_source_rounding(accounting_policy)
    readme = no_links(readme)
    if sha256(readme) != READ_ME_SHA256:
        raise ValueError("ReadMe differs from the verified official 060 workbook")
    files = index_sources(paths, year)
    if source_significant_digits is not None:
        accounting_policy["source_rounding"]["evidence"]["economic_source_sha256"] = sorted({files[k]["sha256"] for k in ("T", "Y", "V")})
    files["readme"] = {"path": str(readme), "sha256": READ_ME_SHA256}
    def pin(path):
        path = no_links(path)
        return {"path": str(path), "sha256": sha256(path)}
    return {"schema": "wlv-gloria-source-manifest/1", "source": "GLORIA",
            "version": "060", "year": year, "monetary_unit": "thousand_current_USD",
            "price_layer": "basic", "files": files,
            "classification": pin(classification), "unit_contract": pin(contract),
            "accounting_policy": accounting_policy,
            "temporal_status": "forecast" if year >= 2024 else "historical_modelled",
            "access": "Files supplied through existing authorized access; no invented download URL"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, action="append", required=True)
    parser.add_argument("--readme", type=Path, required=True)
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--source-quantum", type=float, required=True,
                        help="Declared absolute rounding quantum in source units; zero adds no source rounding allowance")
    parser.add_argument("--source-significant-digits", type=int,
                        help="Explicit rounded significant-digit assumption; requires source-quantum zero")
    parser.add_argument("--classification", type=Path,
                        default=ROOT / "config/concordances/gloria060-productive.csv")
    parser.add_argument("--unit-contract", type=Path,
                        default=ROOT / "config/contracts/gloria060-units.json")
    parser.add_argument("--output", type=Path, required=True,
                        help="New directory inside the managed campaign")
    args = parser.parse_args()
    output = safe_output(args.output)
    manifest = make_manifest(args.source, args.readme, args.year, args.source_quantum,
                             args.classification, args.unit_contract, args.source_significant_digits)
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "source-manifest.json", manifest)
    print(json.dumps({"manifest": str(output / "source-manifest.json"), "year": args.year}))


if __name__ == "__main__":
    main()
