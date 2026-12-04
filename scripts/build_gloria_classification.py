"""Build the GLORIA 060 productive boundary from pinned official sections.

The provider supplies section incidences, not productive flags or a detailed
WIOD equivalence. Uniform sections inherit the existing WIOD16 policy. Label
refinements are disclosed hypotheses; mixed sections retain min/max scenarios.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import re

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
README_SHA256 = "8840c91ec3d694706fc179c95d73de094beb4ba5f6f1c45927f631804be87134"
WIOD_PATH = ROOT / "methods/wiodr16/_sectors.csv"
POLICY = "gloria060-wiod16-section-inheritance-v1"
FIELDS = ("sector", "label", "isic_sections", "wiod16_members", "productive_strict",
          "productive_broad", "boundary_status", "provenance", "rationale")
REFINEMENTS = {
    "101": ("Road transport", "H", ("H49",)),
    "102": ("Rail transport", "H", ("H49",)),
    "103": ("Transport via pipeline", "H", ("H49",)),
    "104": ("Water transport", "H", ("H50",)),
    "105": ("Air transport", "H", ("H51",)),
    "106": ("Services to transport", "H", ("H52",)),
    "107": ("Postal and courier services", "H", ("H53",)),
    "109": ("Publishing", "J", ("J58",)),
    "110": ("Telecommunications", "J", ("J61",)),
    "111": ("Information services", "J", ("J62_J63",)),
}


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_wiod(path: Path = WIOD_PATH) -> dict[str, int]:
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter=";"))
    result = {row["sector.source"]: int(row["productive"]) for row in rows}
    if len(result) != len(rows) or len(result) != 56 or set(result.values()) != {0, 1}:
        raise ValueError("WIOD16 must contain 56 unique sectors with binary productive flags.")
    return result


def read_readme(path: Path, expected_sha256: str = README_SHA256) -> list[dict]:
    """Preserve exact Sector_names and verify all official section incidences."""
    if sha256(path) != expected_sha256:
        raise ValueError("GLORIA 060 ReadMe SHA-256 mismatch; source revision needs an explicit review.")
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sectors = list(workbook["Sectors"].values)
        concordance = list(workbook["GLORIA to ISIC concordance"].values)
        if tuple(sectors[0]) != ("Lfd_Nr", "Sector_names"):
            raise ValueError("Unexpected official GLORIA sector metadata header.")
        if tuple(concordance[0][1:]) != tuple("ABCDEFGHIJKLMNOPQRST"):
            raise ValueError("Unexpected official ISIC section axes.")
        if len(sectors) != 121 or len(concordance) != 122:
            raise ValueError("GLORIA 060 must describe exactly 120 sectors.")
        records = []
        for index, ((sector, label), row) in enumerate(zip(sectors[1:], concordance[2:]), 1):
            if sector != index or row[0] != label or not isinstance(label, str) or not label:
                raise ValueError(f"Official label/order mismatch at sector {index}.")
            if len(row) != 21 or any(value not in (0, 1) for value in row[1:]):
                raise ValueError(f"Invalid official binary section incidences at sector {index}.")
            sections = tuple(section for section, value in zip("ABCDEFGHIJKLMNOPQRST", row[1:]) if value)
            if not sections:
                raise ValueError(f"Missing official ISIC incidence at sector {index}.")
            records.append(dict(sector=str(sector), label=label, sections=sections))
        return records
    finally:
        workbook.close()


def classify(records: list[dict], wiod: dict[str, int], readme_sha256: str,
             wiod_sha256: str) -> list[dict]:
    """Section incidence is exact; label narrowing is explicitly interpretive."""
    rows = []
    for record in records:
        sector, label, sections = record["sector"], record["label"], record["sections"]
        members = tuple(code for code in wiod if set(re.findall(r"[A-U]", code)).intersection(sections))
        status = "section_uniform"
        rationale = "Incidência oficial por seção; todos os membros WIOD16 têm a mesma decisão produtiva."
        if sector in REFINEMENTS:
            expected_label, section, members = REFINEMENTS[sector]
            if label != expected_label or sections != (section,):
                raise ValueError(f"Label refinement no longer matches official sector {sector}.")
            status = "label_refined_hypothesis"
            rationale = ("Hipótese explícita de correspondência do rótulo ao agregado WIOD16 indicado; "
                         "a concordância oficial confirma somente a seção ISIC, não essa equivalência detalhada.")
        if not members or any(member not in wiod for member in members):
            raise ValueError(f"No inherited WIOD16 policy for GLORIA sector {sector}.")
        flags = [wiod[member] for member in members]
        strict, broad = min(flags), max(flags)
        if strict != broad:
            status = "section_mixed_conservative"
            rationale = ("Agregado com membros WIOD16 produtivos e improdutivos: strict=min e broad=max; "
                         "não há alocação de produção ou trabalho entre atividades internas.")
        rows.append(dict(sector=sector, label=label, isic_sections="|".join(sections),
            wiod16_members="|".join(members), productive_strict=str(strict), productive_broad=str(broad),
            boundary_status=status,
            provenance=(f"{POLICY}; official GLORIA_ReadMe_060.xlsx SHA256={readme_sha256}; "
                        f"Sectors!A{int(sector)+1}:B{int(sector)+1}; "
                        f"GLORIA to ISIC concordance!A{int(sector)+2}:U{int(sector)+2}; "
                        f"methods/wiodr16/_sectors.csv SHA256={wiod_sha256}"),
            rationale=rationale))
    validate(rows)
    return rows


def validate(rows: list[dict]) -> None:
    if [row["sector"] for row in rows] != [str(index) for index in range(1, 121)]:
        raise ValueError("Classification must contain exact ordered sector IDs 1..120.")
    for row in rows:
        if tuple(row) != FIELDS or any(not str(row[field]) for field in FIELDS):
            raise ValueError("Incomplete classification/provenance fields.")
        strict, broad = row["productive_strict"], row["productive_broad"]
        if strict not in {"0", "1"} or broad not in {"0", "1"} or int(strict) > int(broad):
            raise ValueError("Strict boundary must be a binary subset of broad.")
    by_id = {row["sector"]: row for row in rows}
    if by_id["114"]["isic_sections"] != "M" or by_id["120"]["isic_sections"] != "S|T":
        raise ValueError("Mixed-sector official incidences changed.")
    if any((by_id[sector]["productive_strict"], by_id[sector]["productive_broad"]) != ("0", "1")
           for sector in ("114", "120")):
        raise ValueError("Mixed sectors require both conservative boundary scenarios.")


def build(readme: Path, output: Path) -> dict:
    records = read_readme(readme)
    wiod_hash = sha256(WIOD_PATH)
    rows = classify(records, read_wiod(), README_SHA256, wiod_hash)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)
    with output.open(encoding="utf-8", newline="") as stream:
        restored = list(csv.DictReader(stream))
    if restored != rows or "\ufffd" in output.read_text(encoding="utf-8"):
        raise ValueError("UTF-8 classification round trip failed.")
    return dict(schema="wlv-gloria-classification/1", policy=POLICY,
                source="GLORIA", version="060", source_readme_sha256=README_SHA256,
                wiod16_sha256=wiod_hash, output_sha256=sha256(output), sectors=len(rows),
                productive_strict=sum(int(row["productive_strict"]) for row in rows),
                productive_broad=sum(int(row["productive_broad"]) for row in rows),
                mixed_sector_ids=[row["sector"] for row in rows if row["productive_strict"] != row["productive_broad"]],
                label_refinement_ids=[row["sector"] for row in rows if row["boundary_status"] == "label_refined_hypothesis"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--readme", type=Path, required=True, help="Pinned official GLORIA 060 XLSX")
    parser.add_argument("--output", type=Path, required=True, help="UTF-8 classification CSV; versioned output is permitted")
    args = parser.parse_args()
    print(json.dumps(build(args.readme, args.output), ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
