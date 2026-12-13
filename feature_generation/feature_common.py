"""Shared F8/F11/A+C calculations using observed measurements, timestamps, and context only.

Samples within a segment are one second apart; the maximum lookback is 180 seconds.
Measurement units and connectivity follow the reference/grid_*.json format.
"""
from pathlib import Path
import argparse
import json
import sys

sys.dont_write_bytecode = True

import numpy as np
import pandas as pd

V_ALIVE = 0.5
HISTORY = 180
FLOOR = {'rV': 0.001, 'rP': 1000.0, 'rQ': 1000.0}
F8 = [
    'zV', 'zP', 'zQ', 'zmax', 'hot_share30', 'frozen_bus_pair_ratio',
    'new_dead_no_state_change_ratio', 'hot_bus_count',
]
RAMP = ['local_voltage_ramp_max120', 'local_power_ramp_max120', 'local_current_ramp_max120']
F11 = F8 + RAMP
C = 'unpaired_open_count60'
AC = F8 + [C]
SOURCE_REFERENCE = {'scales': {'rV': 0.001, 'rP': 1273.738244140728, 'rQ': 1000.0}}


def load_config(value):
    if isinstance(value, (str, Path)):
        return json.loads(Path(value).read_text(encoding='utf-8-sig'))
    if not isinstance(value, dict):
        raise TypeError('Provide a configuration dict or a JSON file path.')
    return value


def binary_values(values, name):
    if values.isna().any() or not values.isin([False, True, 0, 1]).all():
        raise ValueError(f'{name} must contain only booleans or 0/1 values.')
    return values.astype(bool)


def validate_normal_training(metadata):
    """Verify normal labels; when split assignments are available, allow normal_fit only.

    For new-grid data without assigned_split, the caller must ensure these are normal training data.
    This function does not infer Train versus Val/Eval from attack labels alone.
    """
    if 'is_attack' not in metadata:
        raise ValueError('Normal-reference fitting requires is_attack labels.')
    if binary_values(metadata.is_attack, 'is_attack').any():
        raise ValueError('The normal-reference data contain attack rows.')
    if 'assigned_split' in metadata:
        if not metadata.assigned_split.astype(str).str.endswith('_normal_fit').all():
            raise ValueError('Use normal_fit only for reference fitting; do not fit on Val/Eval.')


def normalize_metadata(metadata, grid):
    """Use timestamps, context, and row IDs only; exclude labels and event information."""
    allowed = ['timestamp', 'segment_id', 'row_uid', 'is_context', 'is_usable']
    result = metadata[[column for column in allowed if column in metadata]].copy().reset_index(drop=True)
    if 'timestamp' not in result:
        raise ValueError('timestamp is required.')
    times = result.timestamp.to_numpy(float)
    if not np.isfinite(times).all() or (np.diff(times) <= 0).any():
        raise ValueError('Timestamps must be finite, unique, and increasing.')
    if 'segment_id' not in result:
        starts = np.r_[True, np.abs(np.diff(times) - 1) > 1e-5]
        result['segment_id'] = [grid + '/test/s' + str(i) for i in np.cumsum(starts) - 1]
    if result.segment_id.isna().any():
        raise ValueError('segment_id is missing.')
    if result.segment_id.ne(result.segment_id.shift()).sum() != result.segment_id.nunique():
        raise ValueError('A segment cannot reappear after another segment.')
    adjacent = result.segment_id.eq(result.segment_id.shift()).to_numpy()
    if (adjacent[1:] & (np.abs(np.diff(times) - 1) > 1e-5)).any():
        raise ValueError('There is a time gap within a segment.')
    position = result.groupby('segment_id', sort=False).cumcount()
    if 'is_usable' not in result:
        result['is_usable'] = position >= HISTORY
    result['is_usable'] = binary_values(result.is_usable, 'is_usable')
    if (result.is_usable & (position < HISTORY)).any():
        raise ValueError('Each usable row requires 180 preceding rows in the same segment.')
    if 'is_context' in result:
        context = binary_values(result.is_context, 'is_context')
        if (context & result.is_usable).any():
            raise ValueError('Context rows cannot be used for training or evaluation.')
    if 'row_uid' not in result:
        result['row_uid'] = [grid + '/test/' + str(i) for i in range(len(result))]
    if result.row_uid.isna().any() or not result.row_uid.is_unique:
        raise ValueError('row_uid must be nonmissing and unique.')
    return result[['row_uid', 'timestamp', 'segment_id', 'is_usable']]


def build_residual_plan(topology, columns):
    columns = set(columns)
    voltage_pairs = {}
    for end, info in topology['ends'].items():
        if end in columns and info['bus'] + ':voltage' in columns:
            switch = f"{info['switch']}:is_closed" if info['switch'] else None
            if switch and switch not in columns:
                raise ValueError(f'The modeled switch state is not observed: {switch}')
            voltage_pairs.setdefault(info['bus'], []).append((end, switch))
    slack_buses = {bus for element, bus in topology['attach'].items() if element.startswith('external_grid')}
    elements_by_bus = {}
    for element, bus in topology['attach'].items():
        if not element.startswith('external_grid'):
            elements_by_bus.setdefault(bus, []).append(element)
    measured_buses = sorted({column.split(':')[0] for column in columns
                             if column.startswith('bus.') and column.endswith(':active_power')} - slack_buses)
    power_buses = [bus for bus in measured_buses
                   if all(element + ':active_power' in columns for element in elements_by_bus.get(bus, []))]
    return voltage_pairs, elements_by_bus, power_buses


def calculate_residuals(measurements, topology):
    """Compute residuals only for observable connections; keep non-comparable values as NaN."""
    voltage_pairs, elements_by_bus, power_buses = build_residual_plan(topology, measurements.columns)
    row_count = len(measurements)
    residuals = {}
    for bus, partners in sorted(voltage_pairs.items()):
        bus_voltage = measurements[bus + ':voltage'].to_numpy(float)
        largest = np.zeros(row_count)
        valid = np.zeros(row_count, dtype=bool)
        for end, switch in partners:
            end_voltage = measurements[end].to_numpy(float)
            closed = measurements[switch].to_numpy() > 0.5 if switch else np.ones(row_count, dtype=bool)
            comparable = closed & (bus_voltage > V_ALIVE) & (end_voltage > V_ALIVE)
            largest = np.maximum(largest, np.where(comparable, np.abs(bus_voltage - end_voltage), 0.0))
            valid |= comparable
        residuals['rV_' + bus] = np.where(valid, largest, np.nan)
    for bus in power_buses:
        active_sum = np.zeros(row_count)
        reactive_sum = np.zeros(row_count)
        elements = elements_by_bus.get(bus, [])
        for element in elements:
            sign = -1.0 if element.startswith('sgen') else 1.0
            active_sum += sign * measurements[element + ':active_power'].to_numpy(float)
            if element + ':reactive_power' in measurements:
                reactive_sum += sign * measurements[element + ':reactive_power'].to_numpy(float)
        residuals['rP_' + bus] = np.abs(measurements[bus + ':active_power'].to_numpy(float) - active_sum)
        reactive = np.abs(measurements[bus + ':reactive_power'].to_numpy(float) - reactive_sum)
        residuals['rQ_' + bus] = reactive if all(element + ':reactive_power' in measurements for element in elements) else np.full(row_count, np.nan)
    return pd.DataFrame(residuals, index=measurements.index)


def prepare_residuals(measurements, metadata, grid_reference):
    """Validate inputs and compute residuals only, including for normal-statistics fitting."""
    reference = load_config(grid_reference)
    fields = reference['fields']
    forbidden = [column for column in fields if ':' not in column
                 or column.split(':')[-1] in ['closed', 'connected', 'explicit_control', 'tap_position']
                 or column.split(':')[-1].startswith('target_')]
    if forbidden:
        raise ValueError(f'The observation mapping contains command values or invalid fields: {forbidden[:5]}')
    missing = set(fields) - set(measurements)
    if missing:
        raise ValueError(f'Required measurements are missing: {sorted(missing)[:10]}')
    measurements = measurements[list(fields)].reset_index(drop=True)
    if len(measurements) != len(metadata) or measurements.empty:
        raise ValueError('Measurements/metadata are empty or have different row counts.')
    if not np.isfinite(measurements.to_numpy(dtype=float)).all():
        raise ValueError('Resolve missing or infinite measurement values first.')
    states = [column for column in fields if column.endswith((':is_closed', ':is_connected'))]
    if not states or not measurements[states].isin([0, 1]).all().all():
        raise ValueError('Observed states are missing or contain values other than 0/1.')
    for column, unit in fields.items():
        attribute = column.split(':')[1]
        for name, expected in [('voltage_angle', 'DEGREE'), ('voltage', 'PER_UNIT'),
                               ('active_power', 'WATT'), ('reactive_power', 'VAR')]:
            if attribute == name or attribute.startswith(name + '_'):
                if unit != expected:
                    raise ValueError(f'Measurement-unit mismatch: {column}')
                break
    metadata = normalize_metadata(metadata, reference.get('grid_name', 'grid'))
    if not metadata.is_usable.any():
        raise ValueError('No usable rows remain after excluding the first 180 seconds of each segment.')
    residuals = calculate_residuals(measurements, reference['topology'])
    for quantity in FLOOR:
        if not residuals.filter(regex='^' + quantity + '_').notna().any().any():
            raise ValueError(f'No valid residuals: {quantity}')
    return measurements, metadata, residuals, reference


def calculate_behavior_features(measurements, metadata, fields):
    voltage_columns = sorted(column for column, unit in fields.items()
                             if column.startswith('bus.') and column.endswith(':voltage') and unit == 'PER_UNIT')
    pairs = [(column, column.split(':')[0] + ':voltage_angle') for column in voltage_columns
             if fields.get(column.split(':')[0] + ':voltage_angle') == 'DEGREE']
    if not pairs:
        raise ValueError('Common F8 features require observed voltage/phase-angle pairs.')
    states = sorted(column for column in fields if column.endswith((':is_closed', ':is_connected')))
    parts = []
    for positions in metadata.groupby('segment_id', sort=False).indices.values():
        segment = measurements.iloc[positions]
        frozen = np.zeros(len(segment))
        eligible = np.zeros(len(segment))
        for voltage, angle in pairs:
            values = segment[[voltage, angle]].astype(float)
            moved = values.diff().ne(0).astype(float)
            moved.iloc[0] = 0
            recent = moved.rolling(60, min_periods=60).sum()
            previous = moved.rolling(120, min_periods=120).sum().shift(60)
            stopped = ((previous >= 4) & (recent <= 0.1 * previous) & values.eq(values.shift(60))).all(axis=1)
            alive = values[voltage] > V_ALIVE
            frozen += (stopped & alive).to_numpy()
            eligible += alive.to_numpy()
        frozen_ratio = np.divide(frozen, eligible, out=np.full(len(segment), np.nan), where=eligible > 0)
        changed = segment[states].diff().fillna(0).ne(0).any(axis=1).rolling(60, min_periods=60).max()
        voltage = segment[voltage_columns].astype(float)
        dead = (voltage.rolling(181, min_periods=181).max() > V_ALIVE) & (voltage < 0.1)
        dead_ratio = dead.mean(axis=1).where(changed.notna()) * (changed == 0)
        result = pd.DataFrame({'frozen_bus_pair_ratio': frozen_ratio,
                               'new_dead_no_state_change_ratio': dead_ratio}, index=segment.index)
        result.iloc[:HISTORY] = np.nan
        parts.append(result)
    return pd.concat(parts).loc[measurements.index]


def prepare(measurements, metadata, grid_reference):
    measurements, metadata, residuals, reference = prepare_residuals(measurements, metadata, grid_reference)
    behavior = calculate_behavior_features(measurements, metadata, reference['fields'])
    return measurements, metadata, residuals, behavior, reference


def scaled_residuals(residuals, normal_reference):
    reference = load_config(normal_reference)
    if any(not np.isfinite(reference['scales'][quantity]) or reference['scales'][quantity] <= 0 for quantity in FLOOR):
        raise ValueError('Residual scales must be positive and finite.')
    scales = pd.Series({column: reference['scales'][column[:2]] for column in residuals})
    return residuals / scales


def residual_maxima(residuals, normal_reference):
    scaled = scaled_residuals(residuals, normal_reference)
    return pd.DataFrame({'z' + quantity[1]: scaled.filter(regex='^' + quantity + '_').max(axis=1)
                         for quantity in FLOOR}, index=residuals.index)


def base_frame(residuals, behavior, metadata, normal_reference):
    scaled = scaled_residuals(residuals, normal_reference)
    features = pd.DataFrame(index=residuals.index)
    for quantity in FLOOR:
        features['z' + quantity[1]] = scaled.filter(regex='^' + quantity + '_').max(axis=1)
    features['zmax'] = features[['zV', 'zP', 'zQ']].max(axis=1)
    bus_residuals = scaled.T.groupby([column.split('_', 1)[1] for column in scaled], sort=True).max().T
    valid_count = bus_residuals.notna().sum(axis=1)
    features['hot_bus_count'] = (bus_residuals > 3).sum(axis=1).astype(float).where(valid_count > 0)
    hot = (features.zmax > 3).astype(float).where(features.zmax.notna())
    features['hot_share30'] = hot.groupby(metadata.segment_id, sort=False).transform(
        lambda values: values.rolling(30, min_periods=30).mean())
    features = features.join(behavior)
    features['row_uid'] = metadata.row_uid
    return features


def finish(features, metadata, columns):
    features = features.loc[metadata.is_usable.to_numpy(), ['row_uid'] + columns].reset_index(drop=True)
    if not np.isfinite(features[columns].to_numpy(float)).all():
        raise ValueError('Features are unavailable or non-finite; check measurement coverage, context, and energization.')
    timing = metadata.loc[metadata.is_usable, ['row_uid', 'timestamp', 'segment_id']].reset_index(drop=True)
    if features.row_uid.tolist() != timing.row_uid.tolist():
        raise ValueError('Feature and timestamp rows are not aligned.')
    return features, timing


def calculate_ramp_features(measurements, metadata, fields):
    groups = {}
    for column, unit in fields.items():
        element, attribute = column.split(':', 1)
        kind = element.split('.')[0]
        family = None
        if kind == 'bus' and attribute == 'voltage' and unit == 'PER_UNIT':
            family = 'voltage'
        elif unit in ['WATT', 'VAR'] and attribute.startswith(('active_power', 'reactive_power')) and 'loss' not in attribute:
            family = 'power'
        elif unit == 'AMPERE' and attribute.startswith('current'):
            family = 'current'
        if family:
            groups.setdefault((family, kind, attribute, unit), []).append(column)
    groups = {key: sorted(columns) for key, columns in groups.items() if len(columns) >= 3}
    counts = {family: sum(len(columns) for key, columns in groups.items() if key[0] == family)
              for family in ['voltage', 'power', 'current']}
    parts = []
    for positions in metadata.groupby('segment_id', sort=False).indices.values():
        segment = measurements.iloc[positions]
        result = pd.DataFrame(index=segment.index)
        for family in ['voltage', 'power', 'current']:
            result['local_' + family + '_ramp_max120'] = np.zeros(len(segment)) if counts[family] else np.nan
        for (family, kind, attribute, unit), columns in groups.items():
            values = segment[columns].astype(float)
            differences = values.diff(10)
            differences = differences.sub(differences.median(axis=1), axis=0)
            changes = differences.to_numpy()
            total = np.zeros_like(changes)
            positive = np.zeros_like(changes)
            negative = np.zeros_like(changes)
            largest = np.zeros_like(changes)
            tolerance = 1e-8 if family == 'voltage' else 0.01 if family == 'power' else 1e-6
            for lag in range(0, 120, 10):
                step = np.zeros_like(changes)
                if lag:
                    step[lag:] = np.nan_to_num(changes[:-lag])
                else:
                    step = np.nan_to_num(changes)
                total += step
                positive += step > tolerance
                negative += step < -tolerance
                largest = np.maximum(largest, np.abs(step))
            nonzero = positive + negative
            direction = np.divide(np.maximum(positive, negative), nonzero,
                                  out=np.zeros_like(total), where=nonzero > 0)
            net = np.abs(total)
            jump_ratio = np.divide(largest, net, out=np.full_like(total, np.inf), where=net > tolerance)
            qualifies = (nonzero >= 9) & (direction >= 0.8) & (jump_ratio <= 0.3) & (net > tolerance)
            if family == 'voltage':
                denominator = 0.001
            else:
                denominator = np.maximum(np.abs(values.shift(120).to_numpy()), 1000.0 if family == 'power' else 1.0)
            score = np.where(qualifies, np.nan_to_num(net / denominator), 0).max(axis=1)
            column = 'local_' + family + '_ramp_max120'
            result[column] = np.maximum(result[column], score)
        result.iloc[:120] = np.nan
        parts.append(result)
    return pd.concat(parts).loc[measurements.index], counts


def c_feature(measurements, metadata):
    states = sorted(column for column in measurements if column.endswith((':is_closed', ':is_connected')))
    result = pd.Series(0.0, index=measurements.index)
    for positions in metadata.groupby('segment_id', sort=False).indices.values():
        changes = measurements.iloc[positions][states].astype(int).diff().fillna(0)
        opens = changes.eq(-1).sum(axis=1)
        closes = changes.eq(1).sum(axis=1)
        unpaired = opens.where(closes.rolling(60, min_periods=1).sum().eq(0), 0)
        result.loc[measurements.index[positions]] = unpaired.rolling(60, min_periods=1).sum().to_numpy()
    return result


def save_reference(reference, path):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(reference, stream, ensure_ascii=False, indent=2)


def cli(variant, extractor, fit_reference=None):
    import pyarrow.parquet as pq
    parser = argparse.ArgumentParser(description=variant + ' common feature extraction')
    parser.add_argument('--input', required=True, help='Measurement Parquet file')
    parser.add_argument('--metadata', required=True, help='Timestamp/context metadata in the same row order')
    parser.add_argument('--grid-reference', required=True, help='Observed units and connectivity JSON')
    parser.add_argument('--normal-reference', help='Saved normal reference; F8/F11 default to the fixed 01 reference')
    parser.add_argument('--output', help='Output feature CSV or Parquet file')
    if fit_reference is not None:
        parser.add_argument('--fit-normal-reference', help='Fit a normal Train reference and exit')
    if variant == 'F11':
        parser.add_argument('--input-alignment', help='Fixed input-alignment JSON applied to residuals')
    args = parser.parse_args()
    fitting = getattr(args, 'fit_normal_reference', None)
    output = Path(fitting or args.output) if fitting or args.output else None
    if output is None:
        parser.error('Specify --output or --fit-normal-reference.')
    if output.exists():
        raise FileExistsError(output)
    if not fitting and output.suffix.lower() not in ['.parquet', '.csv']:
        parser.error('Output must be a .parquet or .csv file.')
    reference = load_config(args.grid_reference)
    measurements = pd.read_parquet(args.input, columns=list(reference['fields']))
    allowed = ['timestamp', 'segment_id', 'row_uid', 'is_context', 'is_usable']
    if fitting:
        allowed += ['is_attack', 'assigned_split']
    available = pq.read_schema(args.metadata).names
    metadata = pd.read_parquet(args.metadata, columns=[column for column in allowed if column in available])
    if fitting:
        save_reference(fit_reference(measurements, metadata, reference), output)
        print('Saved normal reference:', output)
        return
    kwargs = {}
    if getattr(args, 'input_alignment', None):
        kwargs['input_alignment'] = args.input_alignment
    features, _ = extractor(measurements, metadata, reference, args.normal_reference, **kwargs)
    if output.suffix.lower() == '.parquet':
        features.to_parquet(output, index=False)
    else:
        features.to_csv(output, index=False, encoding='utf-8-sig', float_format='%.17g')
    print('Saved:', output, len(features), 'rows,', len(features.columns) - 1, 'features')
