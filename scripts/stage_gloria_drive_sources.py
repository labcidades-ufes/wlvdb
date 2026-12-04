"""Stage selected official GLORIA members from an authorized Drive mount.

The explicitly supplied source may be a mounted/reparse filesystem. All writes
are confined to an active local campaign. Selected ZIP members are streamed to
completion (including ZIP CRC validation), hashed and recorded without changing
the mounted source. A completed year is reused only after authenticating files.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
import zipfile

from export_gloria_wlv import safe_output, write_json
from lib.gloria_source import no_links, sha256


def stage_archive(source, destination, year, kinds):
    before = source.stat()
    entries = {}
    with zipfile.ZipFile(source) as archive:
        for kind in kinds:
            pattern = re.compile(r"^\d{8}_120secMother_AllCountries_002_" + kind +
                rf"-Results_{year}_060_Markup001\(full\)\.csv$")
            matches = [i for i in archive.infolist() if pattern.fullmatch(i.filename)]
            if len(matches) != 1:
                raise ValueError(f"Expected one {kind} member in {source.name}")
            info = matches[0]
            if info.is_dir() or info.flag_bits & 1:
                raise ValueError("Unsupported encrypted/directory member")
            target = no_links(destination / info.filename)
            completed = target.with_suffix(".csv.staged.json")
            if target.exists() and completed.exists():
                record = json.loads(completed.read_text(encoding="utf-8"))
                if (record["member"] != info.filename or record["bytes"] != info.file_size or
                    record["crc32"] != f"{info.CRC:08x}" or sha256(target) != record["sha256"]):
                    raise ValueError(f"Staged source changed: {target.name}")
                entries[kind] = record
                print(f"{year} {kind}: authenticated existing source", flush=True)
                continue
            if target.exists():
                raise ValueError(f"Unrecorded source exists: {target}")
            part = target.with_suffix(".csv.part")
            digest = hashlib.sha256()
            count = 0
            started = time.monotonic()
            reported = started
            print(f"{year} {kind}: staging {info.file_size} bytes", flush=True)
            with archive.open(info) as inp, part.open("wb") as out:
                while chunk := inp.read(8 * 1024 * 1024):
                    out.write(chunk)
                    digest.update(chunk)
                    count += len(chunk)
                    now = time.monotonic()
                    if now - reported >= 30:
                        print(f"{year} {kind}: {count}/{info.file_size} bytes", flush=True)
                        reported = now
            if count != info.file_size:
                raise ValueError("Incomplete ZIP member")
            part.replace(target)
            record = {"path": str(target), "sha256": digest.hexdigest(), "bytes": count,
                      "archive_path": str(source), "archive_bytes": before.st_size,
                      "archive_mtime_ns": before.st_mtime_ns, "member": info.filename,
                      "crc32": f"{info.CRC:08x}", "crc_validated": True,
                      "elapsed_seconds": time.monotonic() - started}
            write_json(completed, record)
            entries[kind] = record
            print(f"{year} {kind}: completed, SHA256 {record['sha256']}", flush=True)
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError(f"Mounted archive changed while reading: {source.name}")
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drive-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--years", default="1990:2029")
    parser.add_argument("--exclude", default="")
    args = parser.parse_args()
    first, last = map(int, args.years.split(":"))
    if not 1990 <= first <= last <= 2029:
        raise ValueError("Use the observed release bounds 1990..2029")
    excluded = {int(s) for s in args.exclude.split(",") if s}
    output = no_links(args.output)
    safe_output(output / ".validation-empty")
    output.mkdir(parents=True, exist_ok=True)
    for year in range(first, last + 1):
        if year in excluded:
            continue
        dest = output / str(year)
        dest.mkdir(exist_ok=True)
        economic = args.drive_root / "060/GLORIA_MRIO_Loop060_part_I_MRIOdatabase" / f"GLORIA_MRIOs_60_{year}.zip"
        satellite = args.drive_root / "060/GLORIA_MRIO_Loop060_part_III_satelliteaccounts" / f"GLORIA_SatelliteAccounts_060_{year}.zip"
        entries = stage_archive(economic, dest, year, ("T", "Y", "V"))
        entries.update(stage_archive(satellite, dest, year, ("TQ",)))
        write_json(dest / "source-staging-receipt.json", {
            "schema": "wlv-gloria-source-staging/1", "year": year, "version": "060",
            "source_mount": str(args.drive_root), "members": entries,
            "completed_utc": datetime.now(timezone.utc).isoformat(),
            "source_archive_sha256_available": False,
            "authentication": "Authorized mounted source, exact release members, complete ZIP CRC and local SHA256"})


if __name__ == "__main__":
    main()
