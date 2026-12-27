from __future__ import annotations

import numpy as np

from buildarena.build import Block
from buildarena.components import Vector
from buildarena.utils import format_float_array


def descriptor(self: Block) -> str:
    """Barrel breech/muzzle along pointer axis; aim uses the same orientation caption as other pointers."""
    fire_vec = self._pointer_direction_vector()
    fire_unit_real = fire_vec.real / max(float(np.linalg.norm(x=fire_vec.real)), 1e-9)
    pos = self.center_pos.real
    half_barrel = Vector(self.geo.stretch(Vector.from_real(fire_unit_real).virtual)).real
    breech_pos = pos - half_barrel
    muzzle_pos = pos + half_barrel
    aim_caption = fire_vec.caption
    return (
        f"Breech end near {format_float_array(arr=breech_pos)}, muzzle near {format_float_array(arr=muzzle_pos)}, "
        f"fires toward {aim_caption}."
    )
