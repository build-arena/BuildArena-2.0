from __future__ import annotations

import numpy as np

from buildarena.build import Block
from buildarena.components import Vector
from buildarena.utils import format_float_array


SHORT_SIDE_LENGTH = 0.6
LONG_SIDE_LENGTH = 1.3
SURFACE_CHORD = 1.0


def descriptor(self: Block) -> str:
    """Report steering-fin long/short side directions and corner coordinates.

    The fin spans its steering axis (local Y, long side at -Y) and its chord
    points away from the mount (local +Z).
    """
    geo = self.geo
    span_unit = geo.rotation.rot_mat @ np.array([0.0, 1.0, 0.0], dtype=np.float64)
    chord_unit = geo.rotation.rot_mat @ np.array([0.0, 0.0, 1.0], dtype=np.float64)
    axis_origin = self.mount_point.virtual if self.start_point is not None else self.center_pos.virtual

    short_side = geo.stretch(SHORT_SIDE_LENGTH * span_unit)
    long_side = geo.stretch(-LONG_SIDE_LENGTH * span_unit)
    chord = geo.stretch(SURFACE_CHORD * chord_unit)

    corners = [
        ("short-axis", axis_origin + short_side),
        ("long-axis", axis_origin + long_side),
        ("short-outer", axis_origin + short_side + chord),
        ("long-outer", axis_origin + long_side + chord),
    ]
    corner_text = "; ".join(
        f"{name}={format_float_array(arr=Vector(vector=corner).real, precision=2)}"
        for name, corner in corners
    )
    return (
        f"Steering-fin short side extends {np.linalg.norm(short_side):.3g} units toward "
        f"{Vector(vector=span_unit).caption} from the mount face center; long side extends "
        f"{np.linalg.norm(long_side):.3g} units toward {Vector(vector=-span_unit).caption}. "
        f"Trapezoid fin corners: {corner_text}."
    )
