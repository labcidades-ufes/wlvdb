"""Authenticated, streaming readers for the GLORIA 060 MR-SUT source.

The source supplies industries in rows / products in columns for supply and
products in rows / industries in columns for use. This orientation is checked
against the release workbook rather than inferred from numerical values.
"""

from contextlib import contextmanager
import hashlib
import io
import importlib
import json
import os
from pathlib import Path
import stat
import sys
import zipfile

import numpy as np
import pandas as pd


PARSER_REFERENCE = "https://github.com/IndEcol/pymrio/blob/master/pymrio/tools/ioparser.py"
MONETARY_UNIT = "thousand_current_USD"
USD_PER_SOURCE_UNIT = 1000.0
DEMAND_CATEGORIES = ("household", "npish", "government", "gfcf", "inventories", "valuables")
VA_CODES = ("D.1", "D.29", "D.39", "B.2n", "B.3n", "K.1")
EMPLOYMENT_IDS = (368, 369, 370, 371, 372)
ARROW_VERSION = "25.0.1"
ARROW_WHEEL_SHA256 = "8858d7bfc22e3f51529aeaa4077225029724623e4595dc9eff8c793935c34140"
_ARROW_CACHE = None


def csv_reader_provenance():
    engine = os.environ.get("WLV_GLORIA_CSV_ENGINE", "pandas")
    if engine == "pandas":
        return {"engine": "pandas", "version": pd.__version__, "float_precision": "round_trip"}
    if engine != "pyarrow":
        raise ValueError("WLV_GLORIA_CSV_ENGINE must be pandas or pyarrow")
    return _arrow_reader()[2]


def _arrow_reader():
    global _ARROW_CACHE
    dependency = no_links(os.environ.get("WLV_GLORIA_PYARROW_PATH", ""))
    campaign = no_links(os.environ["WLV_CAMPAIGN_ROOT"])
    if not dependency.is_relative_to(campaign / "scratch"):
        raise ValueError("PyArrow must be explicitly installed inside the active campaign scratch")
    threads = int(os.environ.get("ARROW_NUM_THREADS", "2"))
    if threads < 1:
        raise ValueError("ARROW_NUM_THREADS must be positive")
    key = str(dependency), threads
    if _ARROW_CACHE is not None and _ARROW_CACHE[0] == key:
        return _ARROW_CACHE[1:]
    report_path = dependency.parent / "pyarrow-install.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    installations = [entry for entry in report["install"] if entry["metadata"]["name"] == "pyarrow"]
    if len(installations) != 1:
        raise ValueError("PyArrow requires its official pinned wheel installation receipt")
    entry = installations[0]
    if (entry["metadata"]["version"] != ARROW_VERSION or
            entry["download_info"]["archive_info"]["hashes"]["sha256"] != ARROW_WHEEL_SHA256 or
            not entry["download_info"]["url"].startswith("https://files.pythonhosted.org/")):
        raise ValueError("PyArrow wheel version/hash/source differs from the validated dependency")
    sys.path.insert(0, str(dependency))
    pa = importlib.import_module("pyarrow")
    pc = importlib.import_module("pyarrow.csv")
    if pa.__version__ != ARROW_VERSION or not Path(pa.__file__).resolve().is_relative_to(dependency):
        raise ValueError("Loaded PyArrow is not the explicitly pinned campaign dependency")
    pa.set_cpu_count(threads)
    package = dependency / "pyarrow"
    assets = sorted([*package.glob("*.dll"), *package.glob("*.pyd")])
    provenance = {"engine": "pyarrow", "version": ARROW_VERSION,
        "wheel_sha256": ARROW_WHEEL_SHA256, "threads": threads,
        "dependency_path": str(dependency), "installation_receipt": {
            "path": str(report_path), "sha256": sha256(report_path)},
        "compiled_files": {str(path): sha256(path) for path in assets},
        "representation": "explicit float64; representative 512-row real T/Y/V/Q samples validated bit-for-bit against pandas round_trip; lexical/missing/invalid-value test suite passed"}
    _ARROW_CACHE = key, pa, pc, provenance
    return pa, pc, provenance


def _numeric_block(lines, columns):
    engine = os.environ.get("WLV_GLORIA_CSV_ENGINE", "pandas")
    nulls = ["", "NA", "NaN", "nan", "N/A"]
    if engine == "pandas":
        return pd.read_csv(io.StringIO("".join(lines)), header=None,
            dtype=np.float64, keep_default_na=False, na_values=nulls,
            float_precision="round_trip").to_numpy()
    if engine != "pyarrow":
        raise ValueError("WLV_GLORIA_CSV_ENGINE must be pandas or pyarrow")
    pa, pc, _ = _arrow_reader()
    names = [f"f{index}" for index in range(columns)]
    table = pc.read_csv(pa.BufferReader("".join(lines).encode("utf-8")),
        read_options=pc.ReadOptions(column_names=names, use_threads=True, block_size=8 * 1024 * 1024),
        parse_options=pc.ParseOptions(delimiter=",", quote_char=False),
        convert_options=pc.ConvertOptions(column_types={name: pa.float64() for name in names},
            null_values=nulls, strings_can_be_null=True))
    return np.column_stack([column.to_numpy(zero_copy_only=False) for column in table.columns])


def no_links(path):
    path = Path(path).absolute()
    def check_ancestors(candidate):
        for ancestor in (candidate, *candidate.parents):
            try:
                info = ancestor.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError(f"Linked/reparse path is forbidden: {ancestor}")
    # Inspect the original lexical path first: a linked component followed by
    # '..' must not disappear during canonicalization. Then validate the actual
    # canonical target used by containment checks and filesystem operations.
    check_ancestors(path)
    canonical = path.resolve(strict=False)
    check_ancestors(canonical)
    return canonical


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def authenticate(entry, base, cache=None):
    if not isinstance(entry, dict) or not {"path", "sha256"} <= set(entry):
        raise ValueError("Each source must declare path and sha256")
    path = Path(entry["path"])
    path = no_links(path if path.is_absolute() else Path(base) / path)
    expected = entry["sha256"]
    if not isinstance(expected, str) or len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise ValueError("Source sha256 must be a lowercase SHA-256 digest")
    stamp = (path.stat().st_size, path.stat().st_mtime_ns)
    cached = None if cache is None else cache.get(str(path))
    actual = cached[1] if cached and cached[0] == stamp else sha256(path)
    if cache is not None:
        cache[str(path)] = (stamp, actual)
    if actual != expected:
        raise ValueError(f"Source SHA-256 mismatch: {path.name}")
    result = {**entry, "path": str(path), "sha256": actual, "bytes": path.stat().st_size}
    member = entry.get("member")
    if member is not None:
        if not isinstance(member, str) or not member or member.startswith("/") or ".." in Path(member).parts:
            raise ValueError("A ZIP member must be an explicit relative member name")
        with zipfile.ZipFile(path) as archive:
            if archive.namelist().count(member) != 1:
                raise ValueError(f"Pinned member is absent or duplicated: {member}")
            info = archive.getinfo(member)
            if info.is_dir() or info.flag_bits & 1:
                raise ValueError("Pinned member must be an unencrypted regular file")
            result["member_bytes"] = info.file_size
            result["member_crc32"] = f"{info.CRC:08x}"
    return result


@contextmanager
def numeric_stream(entry):
    """Open only the pinned file/member; ZipFile validates CRC when fully read."""
    if entry.get("member") is None:
        with Path(entry["path"]).open("r", encoding="utf-8-sig", newline="") as stream:
            yield stream
    else:
        with zipfile.ZipFile(entry["path"]) as archive:
            with archive.open(entry["member"]) as binary:
                with io.TextIOWrapper(binary, encoding="utf-8-sig", newline="") as stream:
                    yield stream


def numeric_chunks(entry, rows, columns, chunk_rows=32):
    """Read unlabelled CSV rows with bounded memory and exact row widths.

    Empty/NA cells remain NaN. Signed values are never clipped. The pinned GLORIA
    format is numeric comma-separated records, without headers or quoted fields.
    Every row is checked before the C parser can fill a short row with NaN.
    """
    if chunk_rows < 1:
        raise ValueError("chunk_rows must be positive")
    validator = entry.get("_validate_numeric_line")
    if validator is not None and not callable(validator):
        raise ValueError("A transient numeric-line validator must be callable")
    offset = 0
    with numeric_stream(entry) as stream:
        while True:
            lines = []
            for _ in range(chunk_rows):
                line = stream.readline()
                if not line:
                    break
                if line.count(",") != columns - 1 or '"' in line or not line.strip():
                    raise ValueError(f"Invalid numeric CSV width/format at row {offset + len(lines) + 1}")
                if validator is not None:
                    validator(line, offset + len(lines) + 1)
                lines.append(line)
            if not lines:
                break
            if offset + len(lines) > rows:
                raise ValueError(f"Too many source rows; expected {rows}")
            try:
                block = _numeric_block(lines, columns)
            except (ValueError, pd.errors.ParserError) as exc:
                raise ValueError(f"Nonnumeric GLORIA record at rows {offset + 1}-{offset + len(lines)}") from exc
            if block.shape != (len(lines), columns) or np.isinf(block).any():
                raise ValueError("Invalid GLORIA source dimensions or infinite value")
            yield offset, block
            offset += len(lines)
    if offset != rows:
        raise ValueError(f"Wrong source row count: {offset}; expected {rows}")


def require_zero(values, name, row_ids=None, column_ids=None):
    """Structural zero must be observed, not guessed from missing values."""
    bad = ~np.isfinite(values) | (values != 0)
    if bad.any():
        row, column = np.argwhere(bad)[0]
        label = (row_ids[row] if row_ids is not None else int(row),
                 column_ids[column] if column_ids is not None else int(column))
        raise ValueError(f"Unexpected nonzero/missing {name} at {label}: {values[row, column]}")
