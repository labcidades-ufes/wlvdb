"""Run authenticated annual GLORIA sources through labour, WLV and panel export.

The plan contains annual [{year, manifest}], readme_path and readme_sha256.
Outputs and subprocess logs remain in the active campaign. Completed stages
are reusable only while every pinned input, code file and output still matches.
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

from export_gloria_wlv import ROOT, safe_output, write_json
from lib.gloria_source import authenticate, no_links, sha256


def file_pins(paths):
    return {str(no_links(path)): sha256(no_links(path)) for path in paths}


def verify_pins(pins):
    return all(Path(path).is_file() and sha256(no_links(path)) == digest
               for path, digest in pins.items())


def runtime_provenance(rscript, threads=2):
    rscript = no_links(rscript)
    if type(threads) is not int or threads < 1:
        raise ValueError("BLAS thread count must be a positive integer")
    names = ("Rscript.exe", "R.dll", "Rblas.dll", "Rlapack.dll")
    files = [rscript.parent / name for name in names]
    if rscript.name != names[0] or not all(path.is_file() for path in files):
        raise ValueError("Expected the complete Windows R runtime beside Rscript.exe")
    return {"schema": "wlv-gloria-runtime/1", "rscript": str(rscript),
            "files": file_pins(files), "threads": threads,
            "environment": {name: str(threads) for name in
                ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")}}


def run_stage(name, output_root, command, inputs, code, artifact_names, *, runtime=None, reuse_root=None):
    checkpoint = output_root / f"{name}.stage.json"
    if runtime is not None and not verify_pins(runtime["files"]):
        raise ValueError(f"Runtime changed before execution: {name}")
    pins = file_pins([*inputs, *code, *(runtime["files"] if runtime else [])])
    if not checkpoint.exists() and reuse_root is not None:
        if name not in ("prepared", "assumptions", "labour"):
            raise ValueError("Only source and labour stages may be reused across scenarios")
        origin = no_links(reuse_root) / f"{name}.stage.json"
        if origin.exists():
            previous = json.loads(origin.read_text(encoding="utf-8"))
            if (previous.get("schema") != "wlv-gloria-stage/1" or
                    previous.get("inputs") != pins or
                    not verify_pins(previous.get("external_inputs", {})) or
                    not previous.get("outputs") or not verify_pins(previous["outputs"])):
                raise ValueError(f"Cannot reuse changed stage: {name}")
            previous["reused_checkpoint"] = {"path": str(origin), "sha256": sha256(origin)}
            write_json(checkpoint, previous)
    if checkpoint.exists():
        previous = json.loads(checkpoint.read_text(encoding="utf-8"))
        if (previous.get("schema") != "wlv-gloria-stage/1" or
                previous.get("inputs") != pins or
                (runtime is not None and previous.get("runtime_provenance") != runtime) or
                not verify_pins(previous.get("external_inputs", {})) or
                not verify_pins(previous.get("outputs", {})) or not previous.get("outputs")):
            raise ValueError(f"Stage changed since completion: {name}. Use a new explicit output root.")
        # Native receipt additionally pins all dynamically loaded R definitions.
        receipt = Path(previous["directory"]) / "annual-native-receipt.json"
        if receipt.exists():
            native = json.loads(receipt.read_text(encoding="utf-8"))
            if not verify_pins({str(ROOT / p): h for p, h in native["code_sha256"].items()}):
                raise ValueError(f"Native runtime changed since completion: {name}")
        print(f"Verified completed stage: {name}", flush=True)
        return Path(previous["directory"])
    attempt = 1
    while (output_root / f"{name}-{attempt:03d}").exists():
        attempt += 1
    destination = output_root / f"{name}-{attempt:03d}"
    argv = [str(destination) if part == "{output}" else str(part) for part in command]
    log = output_root / f"{name}-{attempt:03d}.log"
    print(f"Running {name}; log: {log}", flush=True)
    environment = os.environ.copy()
    if runtime is not None:
        environment.update(runtime["environment"])
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(argv, cwd=ROOT, env=environment, stdout=stream,
                                stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        raise RuntimeError(f"Stage {name} failed ({result.returncode}); inspect {log}")
    if not verify_pins(pins):
        raise ValueError(f"Input/code changed during {name}")
    files = [destination / name for name in artifact_names]
    if not all(path.is_file() for path in files):
        raise ValueError(f"Stage {name} has incomplete outputs")
    # Pin every generated file, not merely a success marker.
    outputs = file_pins(sorted(path for path in destination.rglob("*") if path.is_file()))
    external_inputs = {}
    hours_metadata = destination / "hours.metadata.json"
    if hours_metadata.exists():
        provenance = json.loads(hours_metadata.read_text(encoding="utf-8"))
        for entry in provenance.get("inputs", {}).values():
            if isinstance(entry, dict) and "path" in entry and "sha256" in entry:
                external_inputs[str(no_links(entry["path"]))] = entry["sha256"]
        if not verify_pins(external_inputs):
            raise ValueError(f"Labour-source provenance differs after {name}")
    stage = {"schema": "wlv-gloria-stage/1", "directory": str(destination),
                           "command": argv, "inputs": pins, "external_inputs": external_inputs,
                           "outputs": outputs,
                           "completed_utc": datetime.now(timezone.utc).isoformat()}
    if runtime is not None:
        stage["runtime_provenance"] = runtime
    write_json(checkpoint, stage)
    return destination


def load_plan(path):
    plan = json.loads(path.read_text(encoding="utf-8-sig"))
    annual = plan.get("annual")
    if not isinstance(annual, list) or not annual:
        raise ValueError("The plan requires a nonempty annual list")
    years = [item.get("year") for item in annual]
    if any(type(year) is not int for year in years) or len(set(years)) != len(years):
        raise ValueError("Annual years must be unique integers")
    prepared = []
    for item in sorted(annual, key=lambda item: item["year"]):
        manifest_path = no_links(path.parent / item["manifest"])
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        if manifest.get("year") != item["year"] or manifest.get("version") != "060":
            raise ValueError("Plan and source manifest differ")
        cache = {}
        entries = [*manifest["files"].values(), manifest["classification"], manifest["unit_contract"]]
        sources = [Path(authenticate(entry, manifest_path.parent, cache)["path"]) for entry in entries]
        prepared.append((item["year"], manifest_path, sources))
    readme = authenticate({"path": plan["readme_path"], "sha256": plan["readme_sha256"]}, path.parent)
    return prepared, readme


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rscript", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=2, help="Declared BLAS/OMP thread count (default: 2)")
    parser.add_argument("--policy", type=Path, default=ROOT / "config/contracts/gloria060-labour-policy.json")
    parser.add_argument("--mask", choices=("productive_strict", "productive_broad"), default="productive_strict")
    parser.add_argument("--depreciation", choices=("gfcf_positive_cfc", "zero"), default="zero")
    parser.add_argument("--sources", type=Path, help="Optional authenticated labour-source directory")
    parser.add_argument("--reuse-stages-from", type=Path,
                        help="Prior annual output root; authenticate and reference prepared/labour files without copying")
    args = parser.parse_args()
    output = no_links(args.output)
    # safe_output accepts only empty targets; a harmless sibling validates the
    # same active campaign and scratch contract during a resumed execution.
    safe_output(output / ".validation-empty")
    output.mkdir(parents=True, exist_ok=True)
    plan_path = no_links(args.plan)
    annual, readme = load_plan(plan_path)
    runtime = runtime_provenance(args.rscript, args.threads)
    os.environ.update(runtime["environment"])
    config = {"plan": sha256(plan_path), "policy": sha256(args.policy), "mask": args.mask,
              "depreciation": args.depreciation, "sources": str(args.sources) if args.sources else None,
              "orchestrator": sha256(__file__), "runtime_provenance": runtime}
    if args.reuse_stages_from:
        config["reuse_stages_from"] = str(no_links(args.reuse_stages_from))
    execution = output / "execution.json"
    if execution.exists() and json.loads(execution.read_text(encoding="utf-8")) != config:
        raise ValueError("Execution arguments changed; use a new explicit output root")
    write_json(execution, config)
    panel_annual = []
    for year, manifest_path, source_paths in annual:
        target = output / str(year)
        target.mkdir(exist_ok=True)
        reuse = no_links(args.reuse_stages_from) / str(year) if args.reuse_stages_from else None
        exported = run_stage("prepared", target,
            [sys.executable, ROOT / "scripts/export_gloria_wlv.py", "--manifest", manifest_path,
             "--output", "{output}"], [manifest_path, *source_paths],
            [ROOT / "scripts/export_gloria_wlv.py", ROOT / "scripts/lib/gloria_source.py"], ["metadata.json"],
            reuse_root=reuse)
        assumptions_command = [sys.executable, ROOT / "scripts/build_gloria_labour_assumptions.py",
            "--nodes", exported / "nodes.csv", "--year", year, "--policy", args.policy,
            "--output", "{output}"]
        if args.sources:
            assumptions_command.extend(["--sources", args.sources])
        assumptions = run_stage("assumptions", target, assumptions_command,
            [exported / "nodes.csv", args.policy], [ROOT / "scripts/build_gloria_labour_assumptions.py"],
            ["hours.csv", "hours.metadata.json"], reuse_root=reuse)
        metadata = json.loads((assumptions / "hours.metadata.json").read_text(encoding="utf-8"))
        parameters = metadata["prepare_arguments"]
        labour = run_stage("labour", target,
            [sys.executable, ROOT / "scripts/prepare_gloria_labour.py", "--nodes", exported / "nodes.csv",
             "--hours", assumptions / "hours.csv", "--year", year, "--output", "{output}",
             "--hours-metadata", assumptions / "hours.metadata.json",
             "--employee-hours-policy", parameters["employee_hours_policy"],
             "--mixed-income-labour-share", parameters["mixed_income_labour_share"]],
            [exported / "nodes.csv", assumptions / "hours.csv", assumptions / "hours.metadata.json"],
            [ROOT / "scripts/prepare_gloria_labour.py"], ["labour.csv", "labour.metadata.json"], reuse_root=reuse)
        native = run_stage("native", target,
            [args.rscript, ROOT / "scripts/run_gloria_year.R", "--input", exported, "--output", "{output}",
             "--labour", labour / "labour.csv", "--mask", args.mask, "--depreciation", args.depreciation],
            [exported / "metadata.json", labour / "labour.csv", labour / "labour.metadata.json"],
            [ROOT / "scripts/run_gloria_year.R", ROOT / "scripts/lib/gloria_calculation.R",
             ROOT / "scripts/lib/gloria_solver.R", ROOT / "scripts/lib/eora_schur_certificate.R"],
            ["annual-native-receipt.json"], runtime=runtime)
        panel_annual.append({"year": year, "run_path": str(native),
                             "source_metadata_path": str(exported / "metadata.json")})
    panel_plan = output / "panel-plan.json"
    write_json(panel_plan, {"schema": "wlv-gloria-panel-export-plan/1",
                            "annual": panel_annual, "readme_path": readme["path"],
                            "readme_sha256": readme["sha256"]})
    print(json.dumps({"completed_years": [item["year"] for item in panel_annual],
                      "panel_plan": str(panel_plan),
                      "next": "export_gloria_panel.R --plan FILE --output DIR; then import-gloria-results.R in wlvpanel"}))


if __name__ == "__main__":
    main()
