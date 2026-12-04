"""Read-only admissibility audit before any repeated GLORIA dense solve."""
import argparse
import json
from pathlib import Path
import sys
import time
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from export_gloria_wlv import safe_output, write_json
from lib.gloria_source import no_links, sha256


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--mask', default='productive_strict', choices=['productive_strict', 'productive_broad'])
    parser.add_argument('--block-columns', type=int, default=128)
    args = parser.parse_args()
    source, output = no_links(args.input), safe_output(args.output)
    output.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    metadata = json.loads((source / 'metadata.json').read_text(encoding='utf-8'))
    for name in ('Z.bin', 'nodes.csv'):
        if sha256(source / name) != metadata['files'][name]['sha256']:
            raise ValueError(f'Original input changed: {name}')
    nodes = pd.read_csv(source / 'nodes.csv', dtype={'country': str, 'sector': str}, float_precision='round_trip')
    active = np.flatnonzero(nodes[args.mask].eq(1).to_numpy() & nodes.x.gt(0).to_numpy())
    x = nodes.x.to_numpy()[active]
    n, p = len(nodes), len(active)
    z = np.memmap(source / 'Z.bin', dtype='<f8', mode='r', shape=(n, n), order='F')
    diagonal = np.array([z[index, index] for index in active]) / x
    negative_count = zero_count = subnormal_count = 0
    smallest = np.inf
    largest = -np.inf
    row_norm_a, row_norm_b = np.zeros(p), np.zeros(p)
    for first in range(0, p, args.block_columns):
        last = min(first + args.block_columns, p)
        raw = np.asarray(z[:, active[first:last]])[active, :]
        a = raw / x[None, first:last]
        b = raw / x[:, None]
        negative_count += int(np.sum(a < 0))
        zero_count += int(np.sum(a == 0))
        subnormal_count += int(np.sum((a != 0) & (np.abs(a) < np.finfo(float).tiny)))
        smallest, largest = min(smallest, float(a.min())), max(largest, float(a.max()))
        row_norm_a += np.abs(a).sum(axis=1)
        row_norm_b += np.abs(b).sum(axis=1)
    failed = np.flatnonzero(diagonal >= 1)
    rows = [{'country': nodes.country.iloc[active[index]], 'sector': nodes.sector.iloc[active[index]],
             'x_usd': float(x[index]), 'diagonal_coefficient': float(diagonal[index])} for index in failed]
    result = {'schema': 'wlv-gloria-original-operator-audit/1', 'year': metadata['year'],
        'depreciation': 'zero', 'mask': args.mask, 'source_directory': str(source),
        'nodes_sha256': metadata['files']['nodes.csv']['sha256'], 'Z_sha256': metadata['files']['Z.bin']['sha256'],
        'active_nodes': p, 'negative_coefficient_count': negative_count, 'zero_coefficient_count': zero_count,
        'subnormal_coefficient_count': subnormal_count, 'coefficient_min': smallest, 'coefficient_max': largest,
        'gross_output_min_usd': float(x.min()), 'gross_output_max_usd': float(x.max()),
        'original_abs_row_sum_max': float(row_norm_a.max()),
        'output_scaled_abs_row_sum_max': float(row_norm_b.max()),
        'diagonal_at_least_one_count': len(rows), 'diagonal_failures': rows,
        'nonnegative_diagonal_nonconvergence_proved': negative_count == 0 and len(rows) > 0,
        'scaling_identity': 'B=diag(1/x)Z=diag(1/x)A diag(x); q=diag(x)lambda; no source changes',
        'dense_factorization_called': False, 'elapsed_seconds': time.monotonic() - started}
    write_json(output / 'operator-audit.json', result)
    print(json.dumps({key: value for key, value in result.items() if key != 'diagonal_failures'}, indent=2))
    if rows:
        print('First diagonal failures:', json.dumps(rows[:8]))


if __name__ == '__main__':
    main()
