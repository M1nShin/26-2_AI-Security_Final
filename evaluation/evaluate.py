"""Evaluate fixed scores and thresholds without training, calibration, or threshold selection.

Combine prediction/metadata files, then align and validate them once by row_uid.
Write three CSV files: overall, event-level, and attack-type results.
"""
from pathlib import Path
import argparse
import json
import sys

sys.dont_write_bytecode = True

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

BASE = Path(__file__).resolve().parent
MODEL_CONFIG = BASE.parent / 'model' / 'model_config.json'
EVENT_COLUMNS = ['condition', 'kind', 'event_key', 'event_type', 'detected', 'ttd_s', 'already_on', 'samples']


def read(path):
    suffix = Path(path).suffix.lower()
    if suffix == '.parquet':
        return pd.read_parquet(path)
    if suffix == '.csv':
        return pd.read_csv(path, float_precision='round_trip')
    raise ValueError(f'Supported file formats are CSV and Parquet: {path}')


def bool_column(values, name):
    if values.isna().any() or not values.isin([True, False, 0, 1]).all():
        raise ValueError(f'{name} must contain booleans or 0/1 values with no missing entries.')
    return values.astype(bool)


def alarms(scores, metadata, threshold):
    """Activate an alarm after three consecutive one-second samples with score > threshold."""
    scores = np.asarray(scores, dtype=float)
    if scores.ndim != 1 or len(scores) != len(metadata):
        raise ValueError('Attack probabilities must be a one-dimensional array matching the metadata length.')
    if not np.isfinite(scores).all() or ((scores < 0) | (scores > 1)).any():
        raise ValueError('Attack probabilities must be finite values between 0 and 1.')
    active = np.zeros(len(scores), dtype=bool)
    starts = np.zeros(len(scores), dtype=bool)
    timestamps = metadata.timestamp.to_numpy(float)
    segments = metadata.segment_id.to_numpy()
    consecutive = 0
    for index, score in enumerate(scores):
        adjacent = (index > 0 and segments[index] == segments[index - 1]
                    and abs(timestamps[index] - timestamps[index - 1] - 1) < 1e-5)
        if score > threshold:
            consecutive = consecutive + 1 if adjacent else 1
        else:
            consecutive = 0
        active[index] = consecutive >= 3
        starts[index] = active[index] and not (adjacent and active[index - 1])
    return active, starts


def align(predictions, metadata):
    """Align predictions to non-context evaluation rows and validate IDs, times, and labels."""
    predictions = predictions.copy()
    metadata = metadata.copy()
    for label, frame in [('predictions', predictions), ('metadata', metadata)]:
        if not frame.columns.is_unique or 'row_uid' not in frame:
            raise ValueError(f'{label}: duplicate columns or missing row_uid')
        if frame.row_uid.isna().any() or frame.row_uid.duplicated().any():
            raise ValueError(f'{label}: missing/duplicate row_uid')
    required = {'timestamp', 'segment_id', 'is_attack', 'event_key', 'is_context', 'is_usable'}
    missing = required - set(metadata.columns)
    if missing:
        raise ValueError(f'Missing evaluation metadata: {sorted(missing)}')
    for column in ['is_context', 'is_usable']:
        metadata[column] = bool_column(metadata[column], column)
    if (metadata.is_context & metadata.is_usable).any():
        raise ValueError('Context rows are marked for evaluation.')
    metadata = metadata[metadata.is_usable & ~metadata.is_context].reset_index(drop=True)
    if metadata.empty:
        raise ValueError('No evaluation rows remain after excluding context.')
    if set(predictions.row_uid) != set(metadata.row_uid):
        raise ValueError('Prediction and evaluation row sets differ.')
    predictions = predictions.set_index('row_uid').loc[metadata.row_uid].reset_index()
    if 'score' not in predictions:
        raise ValueError('The attack-probability column score is required.')
    if metadata[['timestamp', 'segment_id']].isna().any().any() or not np.isfinite(metadata.timestamp).all():
        raise ValueError('Timestamps/segment IDs are missing or timestamps are non-finite.')
    for column in ['timestamp', 'segment_id']:
        if column in predictions:
            if column == 'timestamp':
                same = np.allclose(predictions[column], metadata[column], rtol=0, atol=1e-5)
            else:
                same = np.array_equal(predictions[column], metadata[column])
            if not same:
                raise ValueError(f'Predictions and metadata do not match: {column}')
    for _, segment in metadata.groupby('segment_id', sort=False):
        if not np.all(np.abs(np.diff(segment.timestamp) - 1) < 1e-5):
            raise ValueError('Timestamps within a segment are discontinuous or reversed.')
    block_starts = metadata.segment_id.ne(metadata.segment_id.shift())
    if metadata.loc[block_starts, 'segment_id'].duplicated().any():
        raise ValueError('Rows from different segments are interleaved.')
    metadata['is_attack'] = bool_column(metadata.is_attack, 'is_attack')
    event_rows = metadata.is_attack.copy()
    if 'is_benign_event' in metadata:
        metadata['is_benign_event'] = bool_column(metadata.is_benign_event, 'is_benign_event')
        if (metadata.is_attack & metadata.is_benign_event).any():
            raise ValueError('Benign-operation and attack labels overlap.')
        event_rows |= metadata.is_benign_event
    if metadata.loc[event_rows, 'event_key'].isna().any():
        raise ValueError('Event IDs are missing.')
    event_segments = metadata.loc[event_rows].groupby('event_key').segment_id.nunique()
    if not event_segments.le(1).all():
        raise ValueError('An event spans multiple segments.')
    return predictions, metadata


def summarize_events(metadata, active, starts, condition):
    groups = [('attack', metadata.is_attack)]
    if 'is_benign_event' in metadata:
        groups.append(('benign', metadata.is_benign_event))
    records = []
    for kind, selected in groups:
        for event_key, event in metadata[selected].groupby('event_key', sort=False):
            positions = event.index.to_numpy()
            # Preserve the rule: new alarm starts for attacks, active alarms for benign operations.
            signal = starts if kind == 'attack' else active
            hits = positions[signal[positions]]
            detected = bool(len(hits))
            ttd = None
            if kind == 'attack' and detected:
                ttd = float(metadata.timestamp.iloc[hits[0]] - event.timestamp.min())
            first = positions[0]
            records.append({
                'condition': condition, 'kind': kind, 'event_key': event_key,
                'event_type': event.event_type.iloc[0] if 'event_type' in event else None,
                'detected': detected, 'ttd_s': ttd,
                'already_on': bool(active[first] and not starts[first]), 'samples': len(positions),
            })
    return pd.DataFrame(records, columns=EVENT_COLUMNS)


def summarize_metrics(predictions, metadata, active, starts, events, threshold, condition):
    attack_events = events[events.kind.eq('attack')]
    benign_events = events[events.kind.eq('benign')]
    normal = ~metadata.is_attack.to_numpy()
    normal_rows = int(normal.sum())
    normal_hours = normal_rows / 3600
    false_alarms = int((starts & normal).sum())
    normal_fraction = float(active[normal].mean()) if normal_rows else None
    false_alarms_per_hour = false_alarms / normal_hours if normal_hours else None
    delays = attack_events.ttd_s.dropna()
    benign_known = 'is_benign_event' in metadata
    # Keep the existing pr_auc column name; its value is Average Precision (AP).
    average_precision = None
    if metadata.is_attack.nunique() == 2:
        average_precision = float(average_precision_score(metadata.is_attack, predictions.score))
    return {
        'condition': condition, 'threshold': float(threshold), 'usable_rows': len(metadata),
        'detected': int(attack_events.detected.sum()), 'attack_events': len(attack_events),
        'event_recall': float(attack_events.detected.mean()) if len(attack_events) else None,
        'false_alarms': false_alarms, 'normal_hours': normal_hours, 'faph': false_alarms_per_hour,
        'normal_alarm_fraction': normal_fraction,
        'normal_alarm_percent': normal_fraction * 100 if normal_fraction is not None else None,
        'normal_ok': bool(false_alarms_per_hour <= 1 and normal_fraction <= 0.01) if normal_rows else None,
        'median_ttd_s': float(delays.median()) if len(delays) else None,
        'benign_hit': int(benign_events.detected.sum()) if benign_known else None,
        'benign_events': len(benign_events) if benign_known else None,
        'pr_auc': average_precision,
    }


def evaluate(predictions, metadata, threshold, condition='custom'):
    if not np.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError('The alarm threshold must be a finite value between 0 and 1.')
    predictions, metadata = align(predictions, metadata)
    active, starts = alarms(predictions.score, metadata, threshold)
    for column, expected in [('alarm_active', active), ('alarm_start', starts)]:
        if column in predictions and not np.array_equal(bool_column(predictions[column], column), expected):
            raise ValueError(f'Stored alarms do not match the fixed threshold/three-second rule: {column}')
    events = summarize_events(metadata, active, starts, condition)
    metrics = summarize_metrics(predictions, metadata, active, starts, events, threshold, condition)
    attacks = events[events.kind.eq('attack')]
    types = attacks.groupby('event_type', dropna=False).agg(
        attack_events=('event_key', 'size'), detected=('detected', 'sum'), median_ttd_s=('ttd_s', 'median'),
    ).reset_index()
    if not types.empty:
        types['event_recall'] = types.detected / types.attack_events
    return metrics, events, types


def read_inputs(prediction_paths, metadata_paths):
    if not prediction_paths or len(prediction_paths) != len(metadata_paths):
        raise ValueError('Provide the same number of prediction and metadata files.')
    predictions = pd.concat([read(path) for path in prediction_paths], ignore_index=True)
    metadata = pd.concat([read(path) for path in metadata_paths], ignore_index=True)
    return predictions, metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--predictions', nargs='+', required=True)
    parser.add_argument('--metadata', nargs='+', required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--condition', help='Fixed evaluation condition registered in model_config.json')
    source.add_argument('--threshold', type=float, help='Custom threshold for a separate score check')
    parser.add_argument('--output-dir', required=True)
    args = parser.parse_args()
    output = Path(args.output_dir)
    if output.exists():
        raise FileExistsError(f'Specify a new output directory: {output}')
    if args.condition:
        config = json.loads(MODEL_CONFIG.read_text(encoding='utf-8-sig'))
        if args.condition not in config['conditions']:
            parser.error(f'Unregistered evaluation condition: {args.condition}')
        model_name = config['conditions'][args.condition]['model']
        threshold = config['models'][model_name]['threshold']
    else:
        threshold = args.threshold
    predictions, metadata = read_inputs(args.predictions, args.metadata)
    metrics, events, types = evaluate(predictions, metadata, threshold, args.condition or 'custom')
    output.mkdir(parents=True)
    pd.DataFrame([metrics]).to_csv(output / 'metrics.csv', index=False, encoding='utf-8-sig')
    events.to_csv(output / 'events.csv', index=False, encoding='utf-8-sig')
    types.to_csv(output / 'attack_type_metrics.csv', index=False, encoding='utf-8-sig')
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
