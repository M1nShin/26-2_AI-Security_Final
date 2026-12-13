"""F11 = F8 plus three voltage/power/current ramp features. Fixed residual alignment is optional."""
import sys
sys.dont_write_bytecode = True

import numpy as np
from feature_common import (
    F11, RAMP, SOURCE_REFERENCE, base_frame, calculate_ramp_features,
    cli, finish, load_config, prepare,
)


def apply_input_alignment(residuals, input_alignment):
    parameters = load_config(input_alignment)
    parameters = parameters.get('alignment', parameters)
    aligned = residuals.copy()
    for column in aligned:
        specification = parameters[column[:2]]
        factor = float(specification['factor'])
        if not np.isfinite(factor) or factor <= 0:
            raise ValueError('Input-alignment factors must be positive and finite.')
        if specification['mode'] == 'location_scale':
            aligned[column] = np.maximum(
                0, (aligned[column] - specification['target_median']) * factor + specification['source_median'])
        elif specification['mode'] == 'scale_only':
            aligned[column] *= factor
        else:
            raise ValueError('Unknown input-alignment mode.')
    return aligned


def extract_prepared(prepared, normal_reference=None, input_alignment=None):
    """Generate F11 from validated shared intermediate data."""
    measurements, metadata, residuals, behavior, reference = prepared
    if input_alignment is not None:
        residuals = apply_input_alignment(residuals, input_alignment)
    normal = SOURCE_REFERENCE if normal_reference is None else normal_reference
    features = base_frame(residuals, behavior, metadata, normal)
    ramps, channel_counts = calculate_ramp_features(measurements, metadata, reference['fields'])
    if any(count == 0 for count in channel_counts.values()):
        raise ValueError('Voltage, power, and current each require at least three measurements of the same kind.')
    for column in RAMP:
        features[column] = ramps[column].to_numpy()
    return finish(features, metadata, F11)


def extract_features(measurements, metadata, grid_reference, normal_reference=None, input_alignment=None):
    prepared = prepare(measurements, metadata, grid_reference)
    return extract_prepared(prepared, normal_reference, input_alignment)


if __name__ == '__main__':
    cli('F11', extract_features)
