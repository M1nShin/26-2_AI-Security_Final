"""Train the seven fixed final models and save PKL files only. Do not use Val/Eval or reselect thresholds."""
from pathlib import Path
import argparse
import json
import pickle
import sys

sys.dont_write_bytecode = True

import numpy as np
import pandas as pd
from xgboost import XGBClassifier

BASE = Path(__file__).resolve().parent
FEATURE_DIR = BASE.parent / 'feature_generation'
sys.path.insert(0, str(FEATURE_DIR))
import generate_f11
import generate_ac
from feature_common import AC, F11, binary_values, prepare


def read_config():
    return json.loads((BASE / 'model_config.json').read_text(encoding='utf-8-sig'))


def align_training_data(direct, ac, metadata, split_name):
    """Exclude context rows and align features to the existing metadata time order."""
    required = {'row_uid', 'timestamp', 'assigned_split', 'is_usable', 'is_context', 'is_attack', 'event_key'}
    if not metadata.columns.is_unique or required - set(metadata.columns):
        raise ValueError(f'Missing/duplicate training metadata columns: {split_name}')
    metadata = metadata.copy()
    for label, frame in [('F11', direct), ('A+C', ac), ('metadata', metadata)]:
        if not frame.columns.is_unique or 'row_uid' not in frame:
            raise ValueError(f'Invalid columns or row_uid: {split_name}, {label}')
        if frame.row_uid.isna().any() or frame.row_uid.duplicated().any():
            raise ValueError(f'Missing/duplicate row_uid: {split_name}, {label}')
    if not metadata.assigned_split.eq(split_name).all():
        raise ValueError(f'Rows from another split are present: {split_name}')
    timestamps = metadata.timestamp.to_numpy(float)
    if not np.isfinite(timestamps).all() or (np.diff(timestamps) <= 0).any():
        raise ValueError(f'Check the metadata time order: {split_name}')
    for column in ['is_usable', 'is_context', 'is_attack']:
        metadata[column] = binary_values(metadata[column], column)
    if (metadata.is_context & metadata.is_usable).any():
        raise ValueError(f'Context rows are marked for training: {split_name}')
    if split_name.endswith('_normal_fit') and metadata.is_attack.any():
        raise ValueError(f'Normal training data contain attack labels: {split_name}')
    attack_keys = metadata.loc[metadata.is_attack, 'event_key']
    if attack_keys.isna().any() or attack_keys.eq('').any():
        raise ValueError(f'Missing attack event IDs: {split_name}')
    metadata = metadata[metadata.is_usable & ~metadata.is_context].reset_index(drop=True)
    if metadata.empty:
        raise ValueError(f'No usable training rows: {split_name}')
    row_ids = metadata.row_uid.tolist()
    aligned = []
    for label, frame, columns in [('F11', direct, F11), ('A+C', ac, AC)]:
        if set(frame.row_uid) != set(row_ids):
            raise ValueError(f'Feature and training row sets differ: {split_name}, {label}')
        if set(columns) - set(frame.columns):
            raise ValueError(f'Required features are missing: {split_name}, {label}')
        ordered = frame.set_index('row_uid').loc[row_ids].reset_index()
        if not np.isfinite(ordered[columns].to_numpy(float)).all():
            raise ValueError(f'Features contain missing/non-finite values: {split_name}, {label}')
        aligned.append(ordered)
    return aligned[0], aligned[1], metadata


def raw_features(data, grid, split):
    split_name = grid + '_' + split
    reference_path = FEATURE_DIR / 'reference' / ('grid_' + grid + '.json')
    reference = json.loads(reference_path.read_text(encoding='utf-8-sig'))
    measurements = pd.read_parquet(Path(data) / (split_name + '.parquet'), columns=list(reference['fields']))
    metadata = pd.read_parquet(Path(data) / (split_name + '_metadata.parquet'))
    # Prepare shared residuals/behavior once while preserving the distinct F11 and A+C scales.
    prepared = prepare(measurements, metadata, reference)
    direct, _ = generate_f11.extract_prepared(prepared)
    normal_reference = FEATURE_DIR / 'reference' / ('normal_A_' + grid + '.json')
    ac, _ = generate_ac.extract_prepared(prepared, normal_reference)
    return align_training_data(direct, ac, metadata, split_name)


def validate_unique_training_data(frames):
    seen_rows = set()
    seen_events = set()
    for split_name, frame in frames.items():
        metadata = frame['metadata']
        rows = set(metadata.row_uid)
        events = set(metadata.loc[metadata.is_attack, 'event_key'])
        if seen_rows & rows:
            raise ValueError(f'Duplicate rows across training datasets: {split_name}')
        if seen_events & events:
            raise ValueError(f'An attack event appears in multiple training datasets: {split_name}')
        seen_rows.update(rows)
        seen_events.update(events)


def load_training_frames(data_dir=None, prepared_dir=None):
    frames = {}
    for grid in ['01', '02']:
        for split in ['normal_fit', 'attack_train']:
            split_name = grid + '_' + split
            if prepared_dir is not None:
                folder = Path(prepared_dir)
                direct = pd.read_parquet(folder / (split_name + '_direct.parquet'))
                ac = pd.read_parquet(folder / (split_name + '_A.parquet'))
                metadata = pd.read_parquet(folder / (split_name + '_metadata.parquet'))
                direct, ac, metadata = align_training_data(direct, ac, metadata, split_name)
            else:
                direct, ac, metadata = raw_features(data_dir, grid, split)
            frames[split_name] = {'direct': direct, 'A': ac, 'metadata': metadata}
    validate_unique_training_data(frames)
    return frames


def build_training_arrays(frames, specification, model_name):
    policy = specification['input']
    if policy not in ['direct', 'A']:
        raise ValueError(f'Unknown feature policy: {policy}')
    feature_parts = []
    label_parts = []
    event_keys = set()
    # Preserve the original grid, split, row, and feature order when concatenating.
    for grid in specification['grids']:
        for split in ['normal_fit', 'attack_train']:
            frame = frames[grid + '_' + split]
            metadata = frame['metadata']
            feature_parts.append(frame[policy][specification['features']].to_numpy(float))
            label_parts.append(metadata.is_attack.to_numpy(int))
            event_keys.update(metadata.loc[metadata.is_attack, 'event_key'])
    features = np.concatenate(feature_parts)
    labels = np.concatenate(label_parts)
    actual = (len(labels), int(labels.sum()), len(event_keys))
    expected = (specification['training_rows'], specification['attack_rows'], specification['attack_events'])
    if actual != expected:
        raise ValueError(f'Final training row/attack counts do not match: {model_name}, {actual} != {expected}')
    return features, labels


def train(data_dir=None, prepared_dir=None, output_dir=None):
    if (data_dir is None) == (prepared_dir is None):
        raise ValueError('Specify exactly one of data_dir and prepared_dir.')
    config = read_config()
    output = Path(output_dir) if output_dir else BASE / 'models'
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise FileExistsError(f'The output directory is not empty. Specify a new directory: {output}')
    frames = load_training_frames(data_dir, prepared_dir)
    trained = {}
    for name, specification in config['models'].items():
        features, labels = build_training_arrays(frames, specification, name)
        estimator = XGBClassifier(**specification['xgboost'])
        estimator.fit(features, labels)
        trained[name] = estimator
        print(f'Trained: {name}, {len(labels):,} rows', flush=True)
    output.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, estimator in trained.items():
        path = output / (name + '.pkl')
        with path.open('xb') as stream:
            pickle.dump(estimator, stream, protocol=pickle.HIGHEST_PROTOCOL)
        paths[name] = str(path)
    return paths


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--data-dir', help='Directory containing raw normal_fit/attack_train split Parquet files')
    source.add_argument('--prepared-dir', help='Directory containing direct/A features and training metadata')
    parser.add_argument('--output-dir', help='New directory for trained models')
    args = parser.parse_args()
    train(args.data_dir, args.prepared_dir, args.output_dir)
