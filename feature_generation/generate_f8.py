"""Generate common F8 features using the fixed 01 normal reference."""
import sys
sys.dont_write_bytecode = True

from feature_common import F8, SOURCE_REFERENCE, base_frame, cli, finish, prepare


def extract_features(measurements, metadata, grid_reference, normal_reference=None):
    _, metadata, residuals, behavior, _ = prepare(measurements, metadata, grid_reference)
    reference = SOURCE_REFERENCE if normal_reference is None else normal_reference
    features = base_frame(residuals, behavior, metadata, reference)
    return finish(features, metadata, F8)


if __name__ == '__main__':
    cli('F8', extract_features)
