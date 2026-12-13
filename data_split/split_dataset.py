"""Reproduce the fixed Sherlock 01/02 splits from the original state.gz recordings.
Usage: python split_dataset.py --raw-root DATA_ROOT --output-dir NEW_FOLDER
"""
from pathlib import Path
from contextlib import ExitStack
import argparse
import gzip
import hashlib
import json
import sys

sys.dont_write_bytecode = True

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

BASE = Path(__file__).resolve().parent
CONTEXT_SECONDS = 180
BATCH_SIZE = 512
# Verify that the input matches the original version used for splitting.
SOURCES = {
    ('01-Basic', 'train'): ('train.n302.state.gz', 'bd0abb12970d767366fd9accfd21bb1f95c2e227326f1382f6a90c98a21b1a37'),
    ('01-Basic', 'test'): ('test.n302.state.gz', '38b2f84c21cb2ca92aa4146f9defde74a1e5c0207b616b3d8ac1faac19819e08'),
    ('02-Semiurban', 'train'): ('train.n406.state.gz', 'e22ba8eba8fd39b34252e8931851f0c8914f08082799163194a0a9819d8c5e3f'),
    ('02-Semiurban', 'test'): ('test.n406.state.gz', 'aeef678cd7b2be94041d16acfc96a7fecfcd6f4a6ece7bdec84b2a855e848248'),
}


def file_hash(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def unique_json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate JSON keys found; refusing to discard them.')
    return result


def validate_assignments(assignments):
    required = {
        'sample_id', 'timestamp', 'malicious_json', 'row_uid', 'dataset',
        'source_split', 'assigned_split', 'segment_id', 'is_context',
        'is_usable', 'is_attack', 'event_key',
    }
    missing = required - set(assignments.columns)
    if missing:
        raise ValueError(f'Missing split-assignment columns: {sorted(missing)}')
    if assignments.empty or assignments.row_uid.isna().any() or assignments.row_uid.duplicated().any():
        raise ValueError('The assignments are empty or contain missing/duplicate row_uid values.')
    for column in ['is_context', 'is_usable', 'is_attack']:
        if assignments[column].isna().any() or not assignments[column].isin([False, True]).all():
            raise ValueError(f'Invalid binary flag in the assignments: {column}')
    if (assignments.is_context & assignments.is_usable).any():
        raise ValueError('Context rows are marked as usable.')
    labeled = assignments[assignments.event_key.notna()]
    if not labeled.is_usable.all() or not labeled.groupby('event_key').assigned_split.nunique().eq(1).all():
        raise ValueError('An event spans multiple splits or includes excluded/context rows.')
    for source_key, metadata in assignments.groupby(['dataset', 'source_split'], sort=False):
        if source_key not in SOURCES:
            raise ValueError(f'Unsupported source: {source_key}')
        if not np.array_equal(metadata.sample_id, np.arange(len(metadata))):
            raise ValueError(f'Source row numbers are not consecutive: {source_key}')
        if not np.all(np.diff(metadata.timestamp) == 1):
            raise ValueError(f'Source timestamps are not spaced one second apart: {source_key}')
        grid = source_key[0].split('-')[0]
        allowed = {f'{grid}_normal_fit', f'{grid}_normal_val'} if source_key[1] == 'train' else {
            f'{grid}_attack_train', f'{grid}_attack_val', f'{grid}_attack_eval',
        }
        if not set(metadata.assigned_split).issubset(allowed | {'excluded'}):
            raise ValueError(f'Unknown split assignment: {source_key}')
    for segment_id, metadata in assignments.groupby('segment_id', sort=False):
        if metadata.assigned_split.nunique() != 1 or not np.all(np.diff(metadata.sample_id) == 1):
            raise ValueError(f'Rows from different segments are interleaved: {segment_id}')
        context = np.zeros(len(metadata), dtype=bool)
        usable = np.zeros(len(metadata), dtype=bool)
        if metadata.assigned_split.iloc[0] != 'excluded':
            context[:CONTEXT_SECONDS] = True
            usable = ~context
        if not np.array_equal(metadata.is_context, context) or not np.array_equal(metadata.is_usable, usable):
            raise ValueError(f'The 180-second context/boundary exclusion rule does not match: {segment_id}')


def read_references(dataset=None, source_split=None):
    assignments = pd.read_parquet(BASE / 'row_assignments.parquet')
    policy = pd.read_csv(BASE / 'column_policy.csv')
    manifest = pd.read_csv(BASE / 'split_manifest.csv', float_precision='round_trip')
    validate_assignments(assignments)
    if dataset:
        assignments = assignments[assignments.dataset.eq(dataset)]
    if source_split:
        assignments = assignments[assignments.source_split.eq(source_split)]
    if assignments.empty:
        raise ValueError('No sources match the selection.')
    manifest = manifest[manifest.segment_id.isin(assignments.segment_id)]
    if set(manifest.segment_id) != set(assignments.segment_id) or manifest.segment_id.duplicated().any():
        raise ValueError('Row-level assignments do not match the segment manifest.')
    for segment in manifest.itertuples():
        rows = assignments[assignments.segment_id.eq(segment.segment_id)]
        expected = (len(rows), int(rows.sample_id.iloc[0]), int(rows.sample_id.iloc[-1]) + 1,
                    int(rows.is_context.sum()), int(rows.is_usable.sum()), rows.assigned_split.iloc[0])
        actual = (segment.rows, segment.source_row_start, segment.source_row_stop_exclusive,
                  segment.context_rows, segment.usable_rows, segment.assigned_split)
        if actual != expected:
            raise ValueError(f'Segment manifest mismatch: {segment.segment_id}')
    return assignments, policy, manifest


def convert_states(states, definitions):
    """Standardize types only; do not drop measurements, impute values, or normalize distributions."""
    frame = pd.DataFrame(states, columns=definitions.field)
    for field in definitions.itertuples():
        values = frame[field.field]
        if field.kind == 'binary':
            if values.dtype.kind not in 'biuO' or not values.isin([False, True, 0, 1]).all():
                raise ValueError(f'Invalid binary state: {field.field}')
            if values.dtype.kind == 'O' and not values.map(lambda value: type(value) in (bool, int)).all():
                raise ValueError(f'Invalid state-value type: {field.field}')
        elif field.kind in {'integer', 'continuous'}:
            if values.dtype.kind not in 'biuf':
                raise ValueError(f'Non-numeric measurement: {field.field}')
            if field.kind == 'integer' and not (values == np.trunc(values)).all():
                raise ValueError(f'Non-integer measurement: {field.field}')
        else:
            raise ValueError(f'Unknown column kind: {field.kind}')
    frame = frame.astype(dict(zip(definitions.field, definitions.dtype)))
    if not np.isfinite(frame.to_numpy(dtype=float)).all():
        raise ValueError('Measurements contain missing or non-finite values.')
    return pa.Table.from_pandas(frame, preserve_index=False)


def read_state_batches(path, definitions, metadata):
    fields = set(definitions.field)
    states = []
    offset = 0
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        for row_number, line in enumerate(stream):
            if row_number >= len(metadata):
                raise ValueError(f'The source has more rows than the assignments: {path.name}')
            record = json.loads(line, object_pairs_hook=unique_json_object)
            state = record['state']
            if fields - set(state) or set(state) - fields - {'test'}:
                raise ValueError(f'Measurement-field mismatch: {path.name}, row {row_number}')
            expected = metadata.iloc[row_number]
            if record['timestamp'] != expected.timestamp or json.dumps(record['malicious']) != expected.malicious_json:
                raise ValueError(f'Timestamp/label mismatch: {path.name}, row {row_number}')
            states.append(state)
            if len(states) == BATCH_SIZE:
                yield offset, convert_states(states, definitions)
                offset += len(states)
                states = []
        if states:
            yield offset, convert_states(states, definitions)
            offset += len(states)
    if offset != len(metadata):
        raise ValueError(f'Source and assignment row counts differ: {path.name}')


def write_source(source_path, metadata, definitions, output_dir):
    writers = {}
    counts = {}
    with ExitStack() as stack:
        for offset, table in read_state_batches(source_path, definitions, metadata):
            batch_metadata = metadata.iloc[offset:offset + len(table)]
            for split_name in batch_metadata.assigned_split.unique():
                if split_name == 'excluded':
                    continue
                if split_name not in writers:
                    writer = pq.ParquetWriter(output_dir / f'{split_name}.parquet', table.schema,
                                             compression='zstd', compression_level=5)
                    writers[split_name] = stack.enter_context(writer)
                    counts[split_name] = 0
                selected = table.filter(pa.array(batch_metadata.assigned_split.eq(split_name).to_numpy()))
                writers[split_name].write_table(selected)
                counts[split_name] += len(selected)
    for split_name, rows in metadata.groupby('assigned_split', sort=False):
        if split_name == 'excluded':
            continue
        if counts.get(split_name, 0) != len(rows):
            raise ValueError(f'Output row count does not match the split: {split_name}')
        rows.to_parquet(output_dir / f'{split_name}_metadata.parquet', index=False, compression='zstd')


def split_dataset(raw_root, output_dir, dataset=None, source_split=None):
    """1. Read assignments. 2. Verify sources. 3. Write splits."""
    assignments, policy, manifest = read_references(dataset, source_split)
    raw_root = Path(raw_root)
    output_dir = Path(output_dir)
    if output_dir.exists():
        raise FileExistsError(f'Specify a new output directory: {output_dir}')
    sources = []
    for key, rows in assignments.groupby(['dataset', 'source_split'], sort=False):
        filename, expected_hash = SOURCES[key]
        source_path = raw_root / key[0] / key[0] / filename
        if not source_path.is_file():
            raise FileNotFoundError(source_path)
        if file_hash(source_path) != expected_hash:
            raise ValueError(f'Source version/hash mismatch: {source_path}')
        definitions = policy[policy.dataset.eq(key[0])]
        if definitions.empty or definitions.field.duplicated().any():
            raise ValueError(f'Missing/duplicate column definitions: {key[0]}')
        sources.append((source_path, rows.reset_index(drop=True), definitions))
    output_dir.mkdir(parents=True)
    incomplete = output_dir / 'INCOMPLETE.txt'
    incomplete.write_text('Incomplete run: do not use these splits while this file is present.', encoding='utf-8')
    for source_path, rows, definitions in sources:
        write_source(source_path, rows, definitions, output_dir)
        print(f'{source_path.parent.name}/{source_path.name}: split complete', flush=True)
    manifest.to_csv(output_dir / 'split_manifest.csv', index=False, encoding='utf-8-sig')
    incomplete.unlink()
    summary = assignments.groupby('assigned_split', sort=False).agg(
        rows=('row_uid', 'size'), usable_rows=('is_usable', 'sum'), attack_rows=('is_attack', 'sum'),
    )
    print(summary.to_string())
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--raw-root', required=True, help='Directory containing the original Sherlock folders')
    parser.add_argument('--output-dir', required=True, help='Output directory that does not yet exist')
    parser.add_argument('--dataset', choices=['01-Basic', '02-Semiurban'], help='Reproduce both grids if omitted')
    parser.add_argument('--source-split', choices=['train', 'test'], help='Process both original Train/Test recordings if omitted')
    args = parser.parse_args()
    split_dataset(args.raw_root, args.output_dir, args.dataset, args.source_split)
