"""Fit median/IQR alignment parameters for F11 residuals using normal Train data.

When assigned_split is present, only normal_fit is allowed.
For new-grid data without split assignments, the caller must ensure the data are normal training data.
"""
from pathlib import Path
import argparse
import hashlib
import json
import sys

sys.dont_write_bytecode = True

import numpy as np
import pandas as pd
from feature_common import (
    SOURCE_REFERENCE, load_config, prepare_residuals, residual_maxima, validate_normal_training,
)


def normal_statistics(measurements, metadata, grid_reference):
    validate_normal_training(metadata)
    _, metadata, residuals, _ = prepare_residuals(measurements, metadata, grid_reference)
    maxima = residual_maxima(residuals, SOURCE_REFERENCE)
    statistics = {}
    for quantity in ['rV', 'rP', 'rQ']:
        # Preserve the original division-then-multiplication order to avoid rounding differences.
        values = maxima.loc[metadata.is_usable.to_numpy(), 'z' + quantity[1]] * SOURCE_REFERENCE['scales'][quantity]
        if values.empty or not np.isfinite(values).all():
            raise ValueError(f'No valid normal residuals: {quantity}')
        statistics[quantity] = {
            'median': float(values.median()),
            'IQR': float(values.quantile(0.75) - values.quantile(0.25)),
            'q99_minus_median': float(values.quantile(0.99) - values.median()),
            'rows': len(values),
        }
    return statistics


def alignment_from_statistics(source, target):
    mapping = {}
    for quantity in ['rV', 'rP', 'rQ']:
        source_stats = source[quantity]
        target_stats = target[quantity]
        if min(source_stats['IQR'], target_stats['IQR']) > 1e-12:
            factor = source_stats['IQR'] / target_stats['IQR']
            mode, basis = 'location_scale', 'IQR'
        elif min(source_stats['q99_minus_median'], target_stats['q99_minus_median']) > 1e-12:
            factor = source_stats['q99_minus_median'] / target_stats['q99_minus_median']
            mode, basis = 'location_scale', 'q99-minus-median'
        elif min(source_stats['median'], target_stats['median']) > 1e-12:
            factor = source_stats['median'] / target_stats['median']
            mode, basis = 'scale_only', 'positive-median'
        else:
            factor = 1.0
            mode, basis = 'scale_only', 'identity'
        if not np.isfinite(factor) or factor <= 0:
            raise ValueError(f'Invalid alignment factor: {quantity}')
        mapping[quantity] = {'factor': float(factor), 'mode': mode, 'basis': basis,
                             'source_median': source_stats['median'], 'target_median': target_stats['median']}
    return mapping


def file_statistics(data, metadata, reference):
    reference = load_config(reference)
    measurements = pd.read_parquet(data, columns=list(reference['fields']))
    metadata = pd.read_parquet(metadata)
    return normal_statistics(measurements, metadata, reference)


def file_hash(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-input', required=True)
    parser.add_argument('--source-metadata', required=True)
    parser.add_argument('--target-input', required=True)
    parser.add_argument('--target-metadata', required=True)
    parser.add_argument('--source-grid-reference', required=True)
    parser.add_argument('--target-grid-reference', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    output = Path(args.output)
    if output.exists():
        raise FileExistsError(output)
    source = file_statistics(args.source_input, args.source_metadata, args.source_grid_reference)
    target = file_statistics(args.target_input, args.target_metadata, args.target_grid_reference)
    inputs = [args.source_input, args.source_metadata, args.target_input, args.target_metadata,
              args.source_grid_reference, args.target_grid_reference]
    result = {
        'alignment': alignment_from_statistics(source, target),
        'statistics': {'source': source, 'target': target},
        'formula': 'location_scale: max(0, (r-target_median)*factor+source_median); scale_only: r*factor',
        'fit_scope': 'normal_fit usable rows only; no Val/Eval; context excluded',
        'inputs': {str(path): file_hash(path) for path in inputs},
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print('Saved normal Train alignment statistics:', output)


if __name__ == '__main__':
    main()
