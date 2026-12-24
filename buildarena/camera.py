"""In-game cameras: where they sit, what they look at, and their .bsg data.

A camera is mounted on a face of a block and follows that block. It has no
collider and carries no load, so it lives beside the blocks, not among them.
Its position is read from the face whenever it is needed: a camera moves with
its block without any bookkeeping.

The geometry below reproduces the game's own camera block. All vectors are
machine frame, game axes (``Vector.virtual``), unless a name says otherwise.
"""
from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np
import quaternion

from .components import Vector

if TYPE_CHECKING:
    from .build import Block

CAMERA_BLOCK_ID = 58
CAMERA_NAME_KEY = "buildarena.camera-name"

# Game menu order: Upright, True Tracking, First Person, Custom.
CAMERA_MODES = {"upright": 0, "tracking": 1, "first_person": 2, "custom": 3}
FOV_MODES = ("first_person", "custom")
# Without a field of view of its own a camera uses the player's option; this is
# the game default at 16:9.
DEFAULT_VERTICAL_FOV = 41.0
# The game cycles through cameras that share a key, so each one gets its own.
# The number keys come first, for the player; the joystick keys after them give a
# large machine (a satellite train, say) room for a camera on every part.
CAMERA_KEYS = (
    tuple(f"{group}{digit}" for group in ("Alpha", "Keypad") for digit in (1, 2, 3, 4, 5, 6, 7, 8, 9, 0))
    + tuple(f"{group}{button}" for group in ("JoystickButton", "Joystick1Button") for button in range(20))
)
MAX_ELEVATION = 89.0  # the game clamps here

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
# The game fixes a camera to its block with a trigger sphere of .258 units around the
# mounting point, and block colliders lie up to .025 units under the face. The
# sphere shrinks with the camera: below this size it touches nothing, and the
# camera stays behind where it was built when the machine moves.
MIN_SIZE = 0.12

_LIMITS = {
    "distance": (0.1, 200.0),
    "fov": (5.0, 120.0),
    "pan": (-180.0, 180.0),
    "tilt": (-180.0, 180.0),
    "roll": (-180.0, 180.0),
    "smooth": (0.0, 1.0),
    "predict": (0.0, 10.0),
    "size": (MIN_SIZE, 1.0),
}
_MODE_DEFAULTS = {
    "upright": {"distance": 20.0, "smooth": 0.5},
    "tracking": {"distance": 20.0, "smooth": 0.5},
    "first_person": {"distance": 0.1, "smooth": 0.0},
    "custom": {"distance": 20.0, "smooth": 0.5},
}


def look_rotation(forward: np.ndarray, up: np.ndarray) -> np.ndarray:
    """Unity ``Quaternion.LookRotation`` as a matrix with columns right, up, forward."""
    forward = forward / np.linalg.norm(forward)
    right = np.cross(up, forward)
    if np.linalg.norm(right) < 1e-6:
        right = np.cross([0.0, 0.0, -math.copysign(1.0, forward[1])], forward)
    right = right / np.linalg.norm(right)
    return np.column_stack([right, np.cross(forward, right), forward])


def _turn(axis: int, degrees: float) -> np.ndarray:
    return quaternion.as_rotation_matrix(
        quaternion.from_rotation_vector(math.radians(degrees) * np.eye(3)[axis]))


@dataclass
class Camera:
    """One camera. ``None`` in an optional setting means the default of its mode."""

    name: str
    block_id: str
    face: str
    look: list[float]                 # [East, North, Up], the viewing direction
    key: str
    mode: str = "upright"
    distance: float | None = None
    fov: float | None = None
    pan: float = 0.0                  # degrees to the right
    tilt: float = 0.0                 # degrees up
    roll: float = 0.0                 # degrees clockwise, as the native slider
    smooth: float | None = None
    predict: float = 0.0
    size: float = 1.0                 # of the visible camera body; the view does not change
    guid: str = field(default_factory=lambda: str(uuid.uuid4()))

    def __post_init__(self):
        if not isinstance(self.name, str) or not _NAME.fullmatch(self.name):
            raise ValueError("A camera name starts with a letter and has up to 32 letters, digits, '_' or '-'.")
        if self.mode not in CAMERA_MODES:
            raise ValueError(f"Unknown camera mode {self.mode!r}. Choose one of: {', '.join(CAMERA_MODES)}.")
        if self.fov is not None and self.mode not in FOV_MODES:
            raise ValueError(
                f"The game ignores the field of view of a camera in {self.mode} mode. "
                "Use mode 'custom' or 'first_person' to set fov, or change the distance instead.")
        for name, (low, high) in _LIMITS.items():
            value = getattr(self, name)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError(f"{name} must be a number between {low:g} and {high:g}; got {value!r}.")
        look = self.look
        if (not isinstance(look, (list, tuple)) or len(look) != 3
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in look)
                or np.linalg.norm(look) < 1e-6):
            raise ValueError("look must be a direction [East, North, Up] that is not all zero.")

    def setting(self, name: str) -> float:
        value = getattr(self, name)
        return float(_MODE_DEFAULTS[self.mode][name] if value is None else value)

    @property
    def vertical_fov(self) -> float:
        if self.mode not in FOV_MODES:
            return DEFAULT_VERTICAL_FOV
        if self.fov is not None:
            return float(self.fov)
        return 60.0 if self.mode == "first_person" else DEFAULT_VERTICAL_FOV

    # Geometry
    def target(self, block: "Block") -> np.ndarray:
        """The mount point: the camera looks at it from ``distance`` away."""
        return block.faces[self.face].center.virtual

    def _mount_axes(self, block: "Block", spawn: np.ndarray) -> np.ndarray:
        """World axes the game measures its height and rotation sliders from."""
        mount = spawn @ quaternion.as_rotation_matrix(block.faces[self.face].normal.quat)
        up = spawn[:, 1]
        forward = -mount[:, 2]
        if abs(float(forward @ up)) > math.cos(math.radians(45.0)):
            return look_rotation(-mount[:, 1], np.array([0.0, 1.0, 0.0]))
        return look_rotation(forward, up)

    def orbit_angles(self, block: "Block", spawn: np.ndarray | None = None) -> tuple[float, float]:
        """The game's height and rotation sliders, in degrees, for this viewing direction."""
        spawn = np.eye(3) if spawn is None else spawn
        look = spawn @ Vector.from_real(self.look).virtual
        x, y, z = self._mount_axes(block, spawn).T @ (look / np.linalg.norm(look))
        height = -math.degrees(math.asin(max(-1.0, min(1.0, y))))
        rotation = math.degrees(math.atan2(x, z)) if math.hypot(x, z) > 1e-6 else 0.0
        return max(-MAX_ELEVATION, min(MAX_ELEVATION, height)), rotation

    def pose(self, block: "Block") -> tuple[np.ndarray, np.ndarray]:
        """Position and rotation matrix (right, up, forward) as built, before the machine moves."""
        height, rotation = self.orbit_angles(block)
        axes = self._mount_axes(block, np.eye(3))
        direction = axes @ _turn(1, rotation) @ _turn(0, height) @ np.array([0.0, 0.0, 1.0])
        view = look_rotation(direction, np.array([0.0, 1.0, 0.0]))
        view = view @ _turn(0, -self.tilt) @ _turn(1, self.pan) @ _turn(2, -self.roll)
        return self.target(block) - self.setting("distance") * direction, view

    # Text
    def caption(self, block: "Block") -> str:
        position, view = self.pose(block)
        parts = [
            f"Camera {self.name}: {self.mode}, on Build ID {self.block_id} ({block.name}) face {self.face}",
            f"position (build [East, North, Up]) {Vector(position).coordinates}, "
            f"looking {Vector(view[:, 2]).caption}",
            f"distance {self.setting('distance'):g}, vertical fov {self.vertical_fov:g} deg"
            + ("" if self.mode in FOV_MODES else " (the player's game option)")
            + f", smooth {self.setting('smooth'):g}, manual key {self.key}",
        ]
        return "; ".join(parts)

    # Export
    def to_xml_node(self, block: "Block", rotation: list[float]):
        from .xml_builder import XmlNode, block_node, transform_node

        face = block.faces[self.face]
        spawn = quaternion.as_rotation_matrix(
            quaternion.quaternion(rotation[3], rotation[0], rotation[1], rotation[2]).normalized())
        height, turn = self.orbit_angles(block, spawn)
        quat = face.normal.quat
        data = XmlNode(tag="Data")

        def add(tag: str, key: str, value) -> None:
            data.add(XmlNode(tag=tag, attrs={"key": key}, text=str(value)))

        add("StringArray", "bmt-activate", self.key)
        add("Integer", "bmt-mode", CAMERA_MODES[self.mode])
        add("Boolean", "bmt-advanced-options", True)
        add("Boolean", "bmt-limit-to-terrain", True)
        for key, value in (
            ("distance", self.setting("distance")), ("height", height), ("rotation", turn),
            ("pitch", self.tilt), ("roll", self.roll), ("yaw", -self.pan),
            ("smooth", self.setting("smooth")), ("fov", self.vertical_fov), ("predict", self.predict),
        ):
            add("Single", f"bmt-{key}", round(float(value), 6))
        # Not a game setting; the control tools read the camera name from it.
        add("String", CAMERA_NAME_KEY, self.name)
        return block_node(
            block_id=CAMERA_BLOCK_ID, guid=self.guid,
            transform=transform_node(
                pos=tuple(face.center.virtual), rot=(quat.x, quat.y, quat.z, quat.w), scale=(self.size,) * 3),
            data=data)
