"""Tensor utilities used by the results viewer."""
import numpy as np


def symmetric_tensor(components):
    """Convert [..., xx yy zz xy xz yz] components to true tensor shear."""
    c = np.asarray(components, dtype=float)
    if c.shape[-1] != 6:
        raise ValueError("Six stress components required")
    result = np.zeros(c.shape[:-1] + (3, 3))
    result[..., 0, 0], result[..., 1, 1], result[..., 2, 2] = c[..., 0], c[..., 1], c[..., 2]
    result[..., 0, 1] = result[..., 1, 0] = c[..., 3]
    result[..., 0, 2] = result[..., 2, 0] = c[..., 4]
    result[..., 1, 2] = result[..., 2, 1] = c[..., 5]
    return result


def von_mises(stress_mpa):
    s = np.asarray(stress_mpa)
    dev = s - np.trace(s, axis1=-2, axis2=-1)[..., None, None] * np.eye(3) / 3
    return np.sqrt(1.5 * np.sum(dev * dev, axis=(-2, -1)))
