"""Compare complete CSV-to-float64 reading paths on a pinned source sample.

The experiment never changes the production parser or extracts the whole ZIP.
PyArrow is loaded only from the explicitly supplied campaign dependency folder.
"""
import argparse
import gc
import io
import json
import os
from pathlib import Path
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from export_gloria_wlv import safe_output, write_json
from lib.gloria_source import no_links, sha256


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--member")
    parser.add_argument("--rows", type=int, default=512)
    parser.add_argument("--columns", type=int, default=39360)
    parser.add_argument("--libs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args()
    campaign = no_links(os.environ["WLV_CAMPAIGN_ROOT"])
    libs = no_links(args.libs)
    if not libs.is_relative_to(campaign / "scratch"):
        raise ValueError("Optional dependencies must stay in campaign scratch")
    output = safe_output(args.output); output.mkdir(parents=True)
    for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[name] = str(args.threads)
    sys.path.insert(0, str(libs))
    import numpy as np
    import pandas as pd
    import pyarrow as pa
    import pyarrow.csv as pc
    pa.set_cpu_count(args.threads)
    source = no_links(args.source)
    with zipfile.ZipFile(source) as archive:
        member = args.member or next(name for name in archive.namelist() if "_TQ-Results_" in name)
        with archive.open(member) as stream:
            lines = [stream.readline() for _ in range(args.rows)]
    if any(not line or line.count(b",") != args.columns - 1 for line in lines):
        raise ValueError("Source sample has unexpected row widths")
    sample = b"".join(lines)
    names = [f"f{index}" for index in range(args.columns)]
    nulls = ["", "NA", "NaN", "nan", "N/A"]
    convert = pc.ConvertOptions(column_types={name: pa.float64() for name in names},
        null_values=nulls, strings_can_be_null=True)
    read = pc.ReadOptions(column_names=names, use_threads=True, block_size=8 * 1024 * 1024)
    parse = pc.ParseOptions(delimiter=",", quote_char=False)
    gc.collect(); start = time.perf_counter()
    reference = pd.read_csv(io.BytesIO(sample), header=None, dtype=np.float64,
        keep_default_na=False, na_values=nulls, float_precision="round_trip").to_numpy()
    pandas_seconds = time.perf_counter() - start
    records = []
    for conversion in ("to_pandas_numpy", "column_stack_numpy"):
        gc.collect(); start = time.perf_counter()
        table = pc.read_csv(pa.BufferReader(sample), read_options=read,
            parse_options=parse, convert_options=convert)
        parse_seconds = time.perf_counter() - start
        if conversion == "to_pandas_numpy":
            actual = table.to_pandas(use_threads=True).to_numpy(copy=False)
        else:
            actual = np.column_stack([column.to_numpy(zero_copy_only=False) for column in table.columns])
        total_seconds = time.perf_counter() - start
        missing_equal = np.array_equal(np.isnan(actual), np.isnan(reference))
        finite = np.isfinite(reference)
        bit_mismatches = int(np.count_nonzero(actual.view(np.uint64)[finite] != reference.view(np.uint64)[finite]))
        shape_equal = actual.shape == reference.shape == (args.rows, args.columns)
        record = dict(conversion=conversion, parse_seconds=parse_seconds,
            total_csv_to_numpy_seconds=total_seconds, speedup=pandas_seconds / total_seconds,
            shape_equal=shape_equal, missing_equal=missing_equal, finite_bit_mismatches=bit_mismatches)
        records.append(record)
        print(json.dumps(record), flush=True)
        if not shape_equal or not missing_equal or bit_mismatches:
            raise ValueError("Optional CSV reader differs from the production numerical representation")
        del actual, table
    result = dict(schema="wlv-gloria-csv-reader-benchmark/1", actual_source_sample=True,
        source={"path": str(source), "sha256": sha256(source), "member": member},
        rows=args.rows, columns=args.columns, values=args.rows * args.columns,
        sample_bytes=len(sample), threads=args.threads, pandas_version=pd.__version__,
        pyarrow_version=pa.__version__, dependency_path=str(libs),
        pandas_round_trip_csv_to_numpy_seconds=pandas_seconds, pyarrow=records,
        parser_changed=False, caveat="Satellite sample timing; monetary tables may have different density and text length")
    write_json(output / "benchmark.json", result)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
