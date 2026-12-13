"""A+C = F8 with grid-specific normal reference A, plus unpaired_open_count60: nine features."""
import sys
sys.dont_write_bytecode = True

import numpy as np
from feature_common import (
    AC, C, FLOOR, base_frame, c_feature, cli, finish, load_config, prepare,
    prepare_residuals, residual_maxima, validate_normal_training,
)


def fit_normal_reference(normal_measurements, normal_metadata, grid_reference):
    """Fit usable normal Train rows only, without computing behavior or ramp features."""
    validate_normal_training(normal_metadata)
    _, metadata, residuals, reference = prepare_residuals(normal_measurements, normal_metadata, grid_reference)
    quantiles = residuals.loc[metadata.is_usable].quantile(0.999)
    equipment = {column: max(float(value), FLOOR[column[:2]])
                 for column, value in quantiles.items() if np.isfinite(value)}
    scales = {quantity: float(np.median([value for column, value in equipment.items()
                                        if column.startswith(quantity + '_')])) for quantity in FLOOR}
    maxima = residual_maxima(residuals, {'scales': scales})
    upper_reference = {column: float(maxima.loc[metadata.is_usable.to_numpy(), column].quantile(0.99))
                       for column in ['zV', 'zP', 'zQ']}
    if any(not np.isfinite(value) or value <= 1e-12 for value in upper_reference.values()):
        raise ValueError('The normal q99 is zero or non-finite; review the reference data.')
    return {'grid_name': reference.get('grid_name'), 'scales': scales, 'A_q99': upper_reference,
            'normal_usable_rows': int(metadata.is_usable.sum()),
            'method': 'equipment q999 floors + median pool; aggregate zV/zP/zQ normal q99'}


def extract_prepared(prepared, normal_reference):
    """Generate A+C from validated shared intermediate data."""
    if normal_reference is None:
        raise ValueError('A+C requires a saved normal_reference.')
    normal = load_config(normal_reference)
    measurements, metadata, residuals, behavior, _ = prepared
    features = base_frame(residuals, behavior, metadata, normal)
    for column in ['zV', 'zP', 'zQ']:
        scale = float(normal['A_q99'][column])
        if not np.isfinite(scale) or scale <= 1e-12:
            raise ValueError(f'Invalid normal q99 denominator: {column}')
        features[column] /= scale
    features['zmax'] = features[['zV', 'zP', 'zQ']].max(axis=1)
    features['hot_share30'] = (features.zmax > 3).astype(float).groupby(
        metadata.segment_id.to_numpy()).transform(lambda values: values.rolling(30, min_periods=30).mean())
    # As in the final experiment, hot_bus_count retains the bus-residual criterion before second-stage A scaling.
    features[C] = c_feature(measurements, metadata).to_numpy()
    return finish(features, metadata, AC)


def extract_features(measurements, metadata, grid_reference, normal_reference=None):
    prepared = prepare(measurements, metadata, grid_reference)
    return extract_prepared(prepared, normal_reference)


if __name__ == '__main__':
    cli('A+C', extract_features, fit_normal_reference)
