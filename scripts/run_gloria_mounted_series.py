"""Pipeline authenticated GLORIA years with bounded native concurrency.

Annual workers overlap source preparation and native calculation. One native
calculation runs by default; two require an explicit, capacity-checked choice. Mounted
source acquisition is a separate, resumable stage_gloria_drive_sources process.
The panel plan includes only years whose complete native receipt was verified.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

from export_gloria_wlv import ROOT, READ_ME_SHA256, safe_output, write_json
from lib.gloria_source import no_links, sha256
from run_gloria_series import load_plan, run_stage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged-sources", type=Path, required=True)
    parser.add_argument("--reference-manifest", type=Path, required=True)
    parser.add_argument("--readme", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rscript", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--years", default="1990:2029")
    parser.add_argument("--depreciation", choices=("zero", "gfcf_positive_cfc"), required=True)
    parser.add_argument("--workers", type=int, choices=(1, 2, 3), default=3,
                        help="Annual workers overlapping preparation and native calculation")
    parser.add_argument("--native-workers", type=int, choices=(1, 2), default=1,
                        help="Concurrent native years; use 2 only with sufficient memory for both peaks")
    parser.add_argument("--prepare-only", action="store_true",
                        help="Authenticate and prepare sources only; never emit a panel calculation plan")
    parser.add_argument("--wait-for-prepared", action="store_true",
                        help="Wait for an independently running preparation phase before authenticating each year")
    parser.add_argument("--calculation-id", help="Explicit calculation attempt folder, preserving previous execution receipts")
    args = parser.parse_args()
    if args.prepare_only and args.wait_for_prepared:
        parser.error("--prepare-only and --wait-for-prepared are mutually exclusive")
    if args.native_workers > args.workers:
        parser.error("--native-workers cannot exceed --workers")
    calculation_id = args.calculation_id or args.depreciation
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", calculation_id):
        parser.error("--calculation-id must be a simple lower-case campaign-relative identifier")
    first, last = map(int, args.years.split(":"))
    if not 1990 <= first <= last <= 2029:
        raise ValueError("Invalid release years")
    output = no_links(args.output)
    safe_output(output / ".validation-empty")
    output.mkdir(parents=True, exist_ok=True)
    for folder in ("plans", "manifests", "years", "logs"):
        (output / folder).mkdir(exist_ok=True)
    if sha256(args.readme) != READ_ME_SHA256:
        raise ValueError("Unexpected release ReadMe")
    stop = threading.Event()
    native_lock = threading.BoundedSemaphore(args.native_workers)
    completed = {}

    def command(argv, log):
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run([str(value) for value in argv], cwd=ROOT,
                stdout=stream, stderr=subprocess.STDOUT, check=False)
        if result.returncode:
            stop.set()
            raise RuntimeError(f"Process failed ({result.returncode}): {log}")

    def annual_impl(year):
        if stop.is_set():
            raise RuntimeError("Stopped after an earlier annual failure")
        if args.wait_for_prepared:
            checkpoint = output / "years" / str(year) / str(year) / "prepared.stage.json"
            started = time.monotonic()
            while True:
                if checkpoint.exists():
                    try:
                        published = json.loads(checkpoint.read_text(encoding="utf-8"))
                    except json.JSONDecodeError:
                        published = None  # The producer may still be publishing its receipt.
                    if published is not None:
                        if published.get("schema") != "wlv-gloria-stage/1" or not published.get("outputs"):
                            raise ValueError(f"Invalid prepared checkpoint for {year}")
                        break
                if stop.is_set():
                    raise RuntimeError("Stopped while waiting for prepared sources")
                if time.monotonic() - started > 6 * 3600:
                    raise TimeoutError(f"Source preparation did not finish for {year}")
                stop.wait(5)
        if year == 2010:
            manifest = no_links(args.reference_manifest)
        else:
            staged = no_links(args.staged_sources / str(year))
            started = time.monotonic()
            while not (staged / "source-staging-receipt.json").exists():
                if stop.is_set():
                    raise RuntimeError("Stopped while waiting for sources")
                if time.monotonic() - started > 6 * 3600:
                    raise TimeoutError(f"Source staging did not finish for {year}")
                stop.wait(5)
            manifest_root = output / "manifests" / str(year)
            manifest = manifest_root / "source-manifest.json"
            if not manifest.exists():
                command([sys.executable, ROOT / "scripts/prepare_gloria_sources.py",
                    "--source", staged, "--readme", args.readme, "--year", year,
                    "--source-quantum", 0, "--source-significant-digits", 5,
                    "--output", manifest_root], output / "logs" / f"{year}-manifest.log")
        plan = output / "plans" / f"{year}.json"
        plan_data = {"annual": [{"year": year, "manifest": str(manifest)}],
                     "readme_path": str(no_links(args.readme)), "readme_sha256": READ_ME_SHA256}
        if plan.exists() and json.loads(plan.read_text(encoding="utf-8")) != plan_data:
            raise ValueError(f"Annual plan changed for {year}")
        if not plan.exists():
            write_json(plan, plan_data)
        validated, _ = load_plan(plan)
        _, manifest_path, source_paths = validated[0]
        year_root = output / "years" / str(year)
        target = year_root / str(year)
        target.mkdir(parents=True, exist_ok=True)
        print(f"{year}: preparing authenticated source matrices", flush=True)
        prepared = run_stage("prepared", target,
            [sys.executable, ROOT / "scripts/export_gloria_wlv.py", "--manifest", manifest_path,
             "--output", "{output}"], [manifest_path, *source_paths],
            [ROOT / "scripts/export_gloria_wlv.py", ROOT / "scripts/lib/gloria_source.py"],
            ["metadata.json"])
        if args.prepare_only:
            return year, {"year": year, "prepared_path": str(prepared)}
        with native_lock:
            if stop.is_set():
                raise RuntimeError("Stopped before starting native calculation")
            print(f"{year}: starting the annual native pipeline", flush=True)
            calculation_root = output / "calculations" / calculation_id / str(year)
            try:
                command([sys.executable, ROOT / "scripts/run_gloria_series.py", "--plan", plan,
                    "--output", calculation_root, "--rscript", args.rscript, "--threads", args.threads,
                    "--depreciation", args.depreciation, "--reuse-stages-from", year_root],
                    output / "logs" / f"{year}-{calculation_id}-pipeline.log")
            except BaseException:
                stop.set()
                raise
        annual_plan = json.loads((calculation_root / "panel-plan.json").read_text(encoding="utf-8"))
        return year, annual_plan["annual"][0]

    def annual(year):
        try:
            return annual_impl(year)
        except BaseException:
            stop.set()
            raise

    years = list(range(first, last + 1))
    if 2010 in years:
        years.remove(2010)
        years.insert(0, 2010)
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(annual, year): year for year in years}
        try:
            for future in as_completed(futures):
                year, entry = future.result()
                completed[year] = entry
                if args.prepare_only:
                    write_json(output / f"preparation-progress-{first}-{last}.json", {
                        "schema": "wlv-gloria-preparation-progress/1", "requested_years": sorted(years),
                        "prepared_years": sorted(completed), "actual_gloria_execution": False,
                        "complete": len(completed) == len(years),
                        "updated_utc": datetime.now(timezone.utc).isoformat()})
                    print(f"Prepared {year}; {len(completed)}/{len(years)} sources verified", flush=True)
                    continue
                write_json(output / "panel-plan.json", {
                    "schema": "wlv-gloria-panel-export-plan/1",
                    "annual": [completed[y] for y in sorted(completed)],
                    "readme_path": str(no_links(args.readme)), "readme_sha256": READ_ME_SHA256})
                write_json(output / "progress.json", {
                    "schema": "wlv-gloria-series-progress/1", "requested_years": sorted(years),
                    "completed_years": sorted(completed), "complete": len(completed) == len(years),
                    "depreciation": args.depreciation, "workers": args.workers,
                    "native_workers": args.native_workers,
                    "calculation_id": calculation_id,
                    "updated_utc": datetime.now(timezone.utc).isoformat()})
                print(f"Completed {year}; {len(completed)}/{len(years)} years verified", flush=True)
        except BaseException:
            stop.set()
            for future in futures:
                future.cancel()
            raise


if __name__ == "__main__":
    main()
