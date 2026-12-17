"""Subdivide a ten-node quadratic tetrahedron for visualization."""
import numpy as np

TET10_SUBTETS = np.array([[0,4,6,7], [4,1,5,8], [6,5,2,9], [7,8,9,3],
                        [4,6,7,9], [4,6,5,9], [4,5,8,9], [4,8,7,9]])
