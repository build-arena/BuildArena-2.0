import os
from typing import Annotated, List, Dict, Literal, Union, Any
import uuid
import json
import tomllib
import numpy as np
import quaternion
import copy
from datetime import datetime
import re

from pathlib import Path

import trimesh
from trimesh.collision import CollisionManager
from trimesh import Trimesh

from .camera import CAMERA_KEYS, Camera
from .components import Vector, Geometry, describe_spin, Orientation
from .text_render import block_structure, machine_overview, scale_lines, section, issue
from .utils import *
from .definitions_loader import load_runtime_blocks
from .block_authoring import load_block_authoring
from .descriptor_loader import bind_block_descriptor
from .paths import get_block_registry_path, resolve_project_path

# Blocks whose custom descriptor string already includes ``describe_spin`` output
# (must not append the default spin line again to avoid duplication).
_BLOCK_IDS_WITH_DESCRIPTOR_INCLUDING_SPIN: frozenset[int] = frozenset({48, 80})

# Blocks that visually spin but whose dump behaviour tags don't expose a
# spinning controller, so the registry generator emits ``spin = false``.
# We still want the caption to read the default rotating-body line, so we
# inject a fallback spin config used *only* by ``Block.caption``.  The
# real ``self.spin`` field is left untouched so save-game payloads that
# don't include a ``flipped`` boolean for these blocks remain accurate.
_BLOCK_IDS_FORCING_DEFAULT_SPIN_CAPTION: dict[int, dict[str, Any]] = {
    17: {"axis": [0.0, 0.0, 1.0], "handedness": "left"},  # Circular Saw
}

# Full length, in grid cells, of the blocks the game can shorten. A save that does not
# state the length makes the game probe one world unit ahead of the block while loading and
# cut its last cell off when anything is there, so a finished machine would lose the ends of
# its beams. The game always saves this value itself.
_FULL_LENGTH_BY_BLOCK_ID: dict[int, int] = {1: 2, 41: 2, 63: 3}  # Double Wooden Block, Wooden Pole, Log

# Mirrors control/controller_sdk/protocol.py. Tests keep these values aligned.
TOOLKIT_MOD_ID = "9f0b7f40-7a36-48b7-8b18-7e0fbb5a4e00"
TOOLKIT_MOD_VERSION = "2.0.9"
TOOLKIT_MOD_NAME = "BuildArena ToolKit"
TELEMETRY_SAMPLE_RATE_HZ = 25.0


def besiege_required_mod_entry(*, mod_id: str, version: str, name: str) -> str:
    return f"{mod_id}~L~{version}~{name}"


def _resolve_registry_path(registry_path: Path | None) -> Path:
    if registry_path is None:
        return get_block_registry_path()
    return Path(registry_path)


_runtime_blocks_cache: dict[str, dict] = {}


def _runtime_blocks(*, registry_path: Path | None = None) -> dict:
    resolved = _resolve_registry_path(registry_path)
    cache_key = str(resolved.resolve())
    cached = _runtime_blocks_cache.get(cache_key)
    if cached is None:
        cached = load_runtime_blocks(registry_path=resolved)
        _runtime_blocks_cache[cache_key] = cached
    return cached


def _available_block_names(*, registry_path: Path | None = None) -> list[str]:
    return [
        key
        for key, value in _runtime_blocks(registry_path=registry_path).items()
        if value["type"] in ["basic", "pointer"] and key != "Starting Block" and not value["disable"]
    ]


def _available_connector_names(*, registry_path: Path | None = None) -> list[str]:
    return [
        key
        for key, value in _runtime_blocks(registry_path=registry_path).items()
        if value["type"] == "connection" and not value["disable"]
    ]


def __getattr__(name: str):
    if name == "DEFAULT_REGISTRY_PATH":
        return get_block_registry_path()
    if name == "DEFAULT_CATEGORY_PATH":
        return get_block_registry_path().parent / "block_categories.toml"
    if name == "registry_path":
        return get_block_registry_path()
    if name == "all_blocks":
        return _runtime_blocks()
    if name == "AvailableBlocks":
        return _available_block_names()
    if name == "AvailableConnectors":
        return _available_connector_names()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


AvailableKeys = [
    'UpArrow', 'DownArrow', 'LeftArrow', 'RightArrow', 
    'Alpha0 to Alpha9, for example, Alpha1', 
    'Keypad0 to Keypad9, for example, Keypad1', 
    ]


MIN_SCALE, MAX_SCALE = 0.05, 50.0


def parse_scale(scale: Union[float, List[float]]) -> list[float]:
    """Return a scale as [x, y, z]; a single number means the same on all axes."""
    values = list(scale) if isinstance(scale, (list, tuple, np.ndarray)) else [scale] * 3
    if len(values) != 3 or any(isinstance(v, bool) or not isinstance(v, (int, float, np.number)) for v in values):
        raise ValueError("Scale must be one number or a list of three numbers [x, y, z].")
    values = [float(v) for v in values]
    if not all(MIN_SCALE <= v <= MAX_SCALE for v in values):
        raise ValueError(f"Each scale factor must be between {MIN_SCALE:g} and {MAX_SCALE:g}; got {values}.")
    return values


def _block_category_index() -> dict[str, list[tuple[str, str]]]:
    category_index: dict[str, list[tuple[str, str]]] = {}
    for block_name, block_data in _runtime_blocks().items():
        if bool(block_data.get("disable", False)):
            continue

        summary = str(block_data.get("summary", "")).strip()
        if summary == "":
            raise ValueError(f"Block '{block_name}' is missing summary metadata.")

        raw_categories = block_data.get("category", [])
        if not isinstance(raw_categories, list) or not all(
            isinstance(category, str) and category.strip() != ""
            for category in raw_categories
        ):
            raise ValueError(f"Block '{block_name}' has invalid category metadata.")

        for category in raw_categories:
            category_index.setdefault(category, []).append((block_name, summary))

    return {
        category: sorted(block_summaries)
        for category, block_summaries in sorted(category_index.items())
    }


def _format_available_categories(*, category_index: dict[str, list[tuple[str, str]]]) -> str:
    return ", ".join(category_index.keys())


def _load_block_categories() -> dict[str, dict[str, str | bool]]:
    category_path = get_block_registry_path().parent / "block_categories.toml"
    if not category_path.is_file():
        raise FileNotFoundError(f"Block category summary file not found: {category_path}")

    with open(category_path, "rb") as file:
        loaded = tomllib.load(file)

    categories_raw = loaded.get("categories", {})
    if not isinstance(categories_raw, dict):
        raise ValueError("Block category summary file must define a [categories] table.")

    categories: dict[str, dict[str, str | bool]] = {}
    for category_name, category_entry in categories_raw.items():
        if not isinstance(category_name, str) or category_name.strip() == "":
            raise ValueError("Block category names must be non-empty strings.")
        if category_name != category_name.strip():
            raise ValueError(f"Block category name has edge whitespace: {category_name!r}")
        if not isinstance(category_entry, dict):
            raise ValueError(f"Block category '{category_name}' must be a table.")

        enabled = category_entry.get("enable")
        if not isinstance(enabled, bool):
            raise ValueError(f"Block category '{category_name}' requires boolean enable.")

        summary = str(category_entry.get("summary", "")).strip()
        if summary == "":
            raise ValueError(f"Block category '{category_name}' requires a non-empty summary.")
        categories[category_name] = {
            "enable": enabled,
            "summary": summary,
        }

    runtime_categories = set(_block_category_index().keys())
    authored_categories = set(categories.keys())
    missing_categories = sorted(runtime_categories - authored_categories)
    disabled_runtime_categories = sorted(
        category
        for category in runtime_categories & authored_categories
        if categories[category]["enable"] is not True
    )
    enabled_extra_categories = sorted(
        category
        for category in authored_categories - runtime_categories
        if categories[category]["enable"] is not False
    )
    if missing_categories:
        raise ValueError(
            "Block category summary file is missing runtime categories: "
            f"{', '.join(missing_categories)}."
        )
    if disabled_runtime_categories:
        raise ValueError(
            "Runtime categories must be enabled in the block category summary file: "
            f"{', '.join(disabled_runtime_categories)}."
        )
    if enabled_extra_categories:
        raise ValueError(
            "Categories without enabled runtime blocks must set enable = false: "
            f"{', '.join(enabled_extra_categories)}."
        )

    return {category: categories[category] for category in sorted(categories)}


def _format_category_summary_lines(*, category_summaries: dict[str, dict[str, str | bool]]) -> list[str]:
    return [
        f"- Category: {category_name}; Enabled: {category_entry['enable']}; "
        f"Summary: {category_entry['summary']}"
        for category_name, category_entry in category_summaries.items()
    ]


def _format_category_module_lines(
    *,
    category_name: str,
    block_summaries: list[tuple[str, str]],
) -> list[str]:
    return [
        f"- Category: {category_name}; Block: {block_name}; Summary: {summary}"
        for block_name, summary in block_summaries
    ]


def _block_authoring_by_name() -> dict[str, tuple[int, dict[str, str]]]:
    authoring = load_block_authoring()
    by_name: dict[str, tuple[int, dict[str, str]]] = {}
    for block_id, entry in authoring.items():
        block_name = str(entry.get("block_name", "")).strip()
        if block_name == "":
            raise ValueError(f"Block authoring entry for id={block_id} requires block_name.")
        if block_name in by_name:
            previous_id = by_name[block_name][0]
            raise ValueError(
                f"Duplicate block authoring name '{block_name}' for ids {previous_id} and {block_id}."
            )
        by_name[block_name] = (block_id, entry)
    return by_name

class Block:
    # Basic Block class for managing the block's geometry, collider, faces, and caption
    def __init__(self, block_dict: Dict, local_id: str, start_point: Face, collider_scale: int = 0.8, note: str = None, registry_path: Path | None = None):
        self.id = str(block_dict['id'])
        self.local_id = local_id
        self.name: str = block_dict['name']
        self.type: str = block_dict['type']
        self.scale_axes: List[str] = block_dict['scale_axes']
        self.mesh_key: str | None = block_dict.get('mesh_key')
        self.registry_path = _resolve_registry_path(registry_path)
        self.geo = Geometry(block_dict['vec_base'], block_dict['shape'], block_dict['root'], block_dict['scale'] if 'scale' in block_dict.keys() else None)
        self.root = Vector(block_dict['root'])
        self.center_offset: float = block_dict['center_offset']
        self.root_offset: float = float(block_dict.get('root_offset', 0.0))
        self.start_point = start_point
        if self.start_point is not None:
            self.geo.position = self.mounted_position()
            self.geo.rotation = Orientation(rot=self.start_point.normal.quat, vec_base=Vector(block_dict['vec_base']))
        
        self.wiki: str = block_dict['wiki']
        self.summary: str = block_dict.get("summary", "")
        self.description: str = block_dict['description']
        self.note: str = note
        
        # Collider
        self.collider_scale = collider_scale
        self.collider_mode: str = block_dict.get('collider_mode', 'obb')
        self.collider_shrink: float = float(block_dict.get('collider_shrink', 0.85))
        self.init_collider(registry_path=registry_path)
        
        # Attachable Faces
        self.init_faces(block_dict['faces'])
        self._mark_start_mount_faces()
        
        # Spin config for powered rotating blocks:
        # {'axis': [x, y, z], 'handedness': 'left'|'right'}
        self.spin: Dict = block_dict['spin'] if 'spin' in block_dict else None
        self.flipped = False
        
        # Shoot direction
        self.shoot: Dict = block_dict['shoot'] if 'shoot' in block_dict else None
        self.pointer_axis = block_dict.get("pointer_axis", False)
        
        # Locomotion
        self.locomotion: Dict[str, List[str]] = block_dict['locomotion']
        self.data: str = block_dict['data']
        
        # Connector specific
        self.end_point: Face = None
        self.projection: Vector = None
        
        # Customized descriptor (managed by blocks/block_authoring.toml)
        self.descriptor = bind_block_descriptor(
            block=self,
            block_id=int(self.id),
        )
        
        # Cost
        self.cost = block_dict['cost']

        # Simulation
        self.tracking = False
        self.change_mass = False
        self.guid = str(uuid.uuid4())
        ref_name = self.name
        self.ref_key = f"{ref_name.replace(' ', '').replace('_', '')}_{self.guid.split('-')[0]}"
    
    @property
    def mount_point(self) -> Vector:
        """Global point where the block sits on the face it is mounted to"""
        return self.start_point.seat(self.geo)

    def _above_mount(self, offset: float) -> Vector:
        """Global point ``offset`` unscaled units above the mount, along its normal"""
        geo = self.geo
        offset = offset * float(np.linalg.norm(geo.scale.virtual * geo.rotation.vec_base.virtual))
        return Vector.from_real(self.mount_point.real + offset * self.start_point.normal.vec_abs.real)

    def mounted_position(self) -> Vector:
        """Origin the mount face gives this block, before any manual shift"""
        return self._above_mount(max(self.root_offset, 0.0))

    @property
    def center_pos(self) -> Vector:
        if self.start_point is None:
            # Starting block
            return self.geo.position
        # Other blocks
        return self._above_mount(self.center_offset)

    @property
    def solid_size(self) -> np.ndarray | None:
        """Extents of the solid colliders along the block's local axes, scale included"""
        if self.type == "connection":
            return None
        from .collider_loader import build_collider_mesh
        return build_collider_mesh(block_id=int(self.id), block_scale=self.geo.scale.virtual).extents

    def _spin_rotation_vector(self, *, spin_config: dict | None = None) -> Vector:
        config = spin_config if spin_config is not None else self.spin
        if not isinstance(config, dict):
            raise ValueError("Spin config must be a dict with axis/handedness.")

        axis_value = config.get("axis")
        handedness_value = str(config.get("handedness", "")).strip().lower()
        if not isinstance(axis_value, list) or len(axis_value) != 3:
            raise ValueError(f"Invalid spin axis for block '{self.name}' (id={self.id}).")
        if handedness_value not in {"left", "right"}:
            raise ValueError(
                f"Invalid spin handedness for block '{self.name}' (id={self.id}): {handedness_value}"
            )

        axis_local = np.asarray(axis_value, dtype=np.float64)
        axis_norm = np.linalg.norm(axis_local)
        if axis_norm <= 1e-9:
            raise ValueError(f"Spin axis cannot be zero for block '{self.name}' (id={self.id}).")
        axis_local = axis_local / axis_norm
        axis_world = self.geo.rotation.rot_mat @ axis_local

        handedness_sign = 1.0 if handedness_value == "left" else -1.0
        flipped_sign = -1.0 if self.flipped else 1.0
        rotation_vector = handedness_sign * flipped_sign * axis_world
        return Vector(vector=rotation_vector)

    def _pointer_direction_vector(self) -> Vector:
        if self.type != "pointer":
            raise ValueError(f"Block '{self.name}' is not a pointer block.")
        if not isinstance(self.pointer_axis, list) or len(self.pointer_axis) != 3:
            raise ValueError(f"Pointer block '{self.name}' must define pointer_axis=[x,y,z].")

        axis_local = np.asarray(self.pointer_axis, dtype=np.float64)
        axis_norm = np.linalg.norm(axis_local)
        if axis_norm <= 1e-9:
            raise ValueError(f"Pointer axis cannot be zero for block '{self.name}' (id={self.id}).")
        axis_local = axis_local / axis_norm
        axis_world = self.geo.rotation.rot_mat @ axis_local
        return Vector(vector=axis_world)

    def caption(self, finished=False, prefix: str = None):
        """Return face captions if not finished"""
        message = [block_structure(self, prefix=prefix)]

        if self.descriptor:
            description = self.descriptor()
            message.append(section('Description (build)', [description]))

        spin_for_caption = self.spin or _BLOCK_IDS_FORCING_DEFAULT_SPIN_CAPTION.get(
            int(self.id)
        )
        if spin_for_caption and int(self.id) not in _BLOCK_IDS_WITH_DESCRIPTOR_INCLUDING_SPIN:
            rotation_vector = self._spin_rotation_vector(spin_config=spin_for_caption)
            message.append(describe_spin(rotation_vector=rotation_vector))
        
        if not finished and len([face for face in self.faces.values() if face.sticky and face.role != "joint"]) > 0:
            message.append('Attachable Faces:')
            for face in self.faces.values():
                if face.sticky and face.role != "joint":
                    message.append('  ' + face.caption)
        
        message = '\n'.join(message)
        return str(message)
    
    def init_faces(self, faces_dict: Dict):
        # Initialize the faces of the block
        self.faces : Dict[str, Face] = {}
        self.joint_faces : Dict[str, Face] = {}
        if faces_dict is None:
            from .collider_loader import infer_addpoint_faces_from_dump, infer_joint_faces_from_dump
            inferred_addpoint_faces = infer_addpoint_faces_from_dump(
                block_id=int(self.id),
                shape=self.geo.base_shape.virtual,
            )
            inferred_joint_faces = infer_joint_faces_from_dump(
                block_id=int(self.id),
                shape=self.geo.base_shape.virtual,
            )
            merged = {}
            if inferred_addpoint_faces is not None:
                merged.update(inferred_addpoint_faces)
            if inferred_joint_faces is not None:
                for key, value in inferred_joint_faces.items():
                    merged[f"J_{key}"] = value
            faces_dict = merged if len(merged) > 0 else None
        if faces_dict is not None:
            for name, face in faces_dict.items():
                if isinstance(face, dict):
                    rel_pos = face.get("rel_pos", [0.0, 0.0, 0.0])
                    normal = face.get("normal", [0.0, 0.0, 1.0])
                    role = face.get("role", "unknown")
                    clearance = face.get("clearance", 0.0)
                else:
                    rel_pos = face[0]
                    normal = face[1]
                    role = "unknown"
                    clearance = 0.0
                face_obj = Face(
                    name,
                    rel_pos,
                    normal,
                    self.geo,
                    self.local_id,
                    self.name,
                    role=role,
                    clearance=clearance,
                )
                if role == "joint":
                    face_obj.sticky = False
                    self.joint_faces[name] = face_obj
                    continue
                self.faces[name] = face_obj

    def _mark_start_mount_faces(self):
        """Mark the mounted side of an attached block as occupied."""
        if self.start_point is None:
            return

        start_normal = self.start_point.normal.vec_abs.virtual
        candidates = []
        for face in self.faces.values():
            if face.role == "joint":
                continue
            if not bool(face.sticky):
                continue
            face_normal = face.normal.vec_abs.virtual
            if float(np.dot(face_normal, start_normal)) >= -0.9:
                continue
            projection = float(
                np.dot(face.center.virtual - self.start_point.center.virtual, start_normal)
            )
            candidates.append((projection, face))

        if len(candidates) == 0:
            return

        attached_faces = [
            face
            for _, face in candidates
            if face_is_attached(face_a=self.start_point, face_b=face)
        ]
        if len(attached_faces) > 0:
            for face in attached_faces:
                face.sticky = False
                face.att_to = self.start_point
                if self.start_point.att_to is None:
                    self.start_point.att_to = face
            return

        min_projection = min(item[0] for item in candidates)
        for projection, face in candidates:
            if not np.isclose(a=projection, b=min_projection, atol=1e-4):
                continue
            face.sticky = False
            face.att_to = self.start_point
            if self.start_point.att_to is None:
                self.start_point.att_to = face
    
    def init_collider(self, registry_path: Path | None = None):
        from .mesh_loader import load_aligned_game_mesh
        from .collider_loader import build_collider_mesh, get_visual_transform

        block_id = int(self.id)
        visual_transform = get_visual_transform(block_id=block_id)

        if self.type != 'connection':
            real_collider = build_collider_mesh(block_id=block_id, block_scale=self.geo.scale.virtual)
            if real_collider is None:
                raise RuntimeError(
                    f"No solid colliders found in dump for block '{self.name}' "
                    f"(id={block_id}). Dump data is required."
                )
            self.collider = real_collider

            try:
                aligned_mesh = load_aligned_game_mesh(
                    mesh_key=self.mesh_key,
                    visual_transform=visual_transform,
                    registry_path=registry_path,
                )
            except FileNotFoundError as exc:
                missing_skin = (
                    "Skin directory not found" in str(exc)
                    or "No .obj file found" in str(exc)
                )
                if not missing_skin:
                    raise
                # Missing Skins/Template OBJ. Outline falls back to the solid
                # collider; documented in README, not warned on each placement.
                aligned_mesh = build_collider_mesh(block_id=block_id)
            self.outline = aligned_mesh
        else:
            self.collider = None
            self.outline = trimesh.Trimesh(
                vertices=np.empty(shape=(0, 3)),
                faces=np.empty(shape=(0, 3), dtype=np.int64),
            )

        self.update_collider()
        
    def update_collider(self):
        # Refresh the collider and outline
        T = np.eye(4)
        T[:3, :3] = self.geo.rotation.rot_mat
        T[:3, 3] = self.geo.position.virtual
        if self.collider is not None:
            # Colliders are already built at the block's scale
            self.collider.apply_transform(T)
        T[:3, :3] = self.geo.rotation.rot_mat * self.geo.scale.virtual
        self.outline.apply_transform(T)
    
    def update_faces(self):
        # Refresh the faces
        for face in self.faces.values():
            face.update_block_geo(self.geo)
        for face in self.joint_faces.values():
            face.update_block_geo(self.geo)
            
    def rotate(self, yaw, pitch, roll):
        """Rotate the block using Z-Y-X (yaw-pitch-roll) angles in degrees"""
        R = rotation_matrix(yaw, pitch, roll)
        self.geo.rotation = self.geo.rotation.rotate(R)
        # Update the collider
        self.init_collider(registry_path=self.registry_path)
        # Update the faces
        self.update_faces()
    
    def twist(self, angle: float):
        """Twist the block clockwise relative to its rooted surface, angles in degrees"""
        # Map the angle to the range of -180 to 180
        angle = np.mod(angle, 360)
        if angle > 180:
            angle -= 360
        # Compute the rotation matrix
        angle = np.deg2rad(angle)
        # Compute the rotation vector
        norm = self.start_point.normal.vec_abs.norm
        axis_angle_quat = quaternion.from_rotation_vector(angle * norm.virtual)
        # Compute the rotation matrix relative to the normal vector
        R = quaternion.as_rotation_matrix(axis_angle_quat)
        # Update the block's rotation
        self.geo.rotation = self.geo.rotation.rotate(R)
        # Update the collider
        self.init_collider(registry_path=self.registry_path)
        # Update the faces
        self.update_faces()
        
    def shift(self, shift_real: List):
        """Shift the block by [x, y, z] (real coordinates)"""
        shift = Vector.from_real(shift_real)
        pos_old = self.geo.position.virtual
        pos_new = pos_old + shift.virtual
        self.geo.position = Vector(pos_new)
        # Update the collider
        self.init_collider(registry_path=self.registry_path)
        # Update the faces
        self.update_faces()
    
    # Machine export
    def to_xml_node(self) -> "XmlNode":
        from .xml_builder import XmlNode, transform_node, block_node
        pos = self.geo.position.virtual
        rot = self.geo.rotation.quat
        scale = self.geo.scale.virtual

        tr = transform_node(
            pos=(pos[0], pos[1], pos[2]),
            rot=(rot.x, rot.y, rot.z, rot.w),
            scale=(scale[0], scale[1], scale[2]),
        )

        data_node = XmlNode(tag="Data")
        data_text = self._render_data_payload()
        if data_text:
            data_node.text = data_text

        return block_node(
            block_id=self.id,
            guid=self.guid,
            transform=tr,
            data=data_node,
        )

    def _render_data_payload(self) -> str:
        if self.type == "connection":
            return self._render_connection_payload()
        if self.spin:
            if isinstance(self.data, str) and self.data.strip() != "":
                return self.data.format(flipped=self.flipped)
            return f"<Boolean key=\"flipped\">{self.flipped}</Boolean>"
        if self.shoot:
            return self.data.format(
                hold_to_fire="".join(f"<String>{key}</String>" for key in set(self.locomotion['hold_to_fire']))
            )
        full_length = _FULL_LENGTH_BY_BLOCK_ID.get(int(self.id))
        if full_length:
            return f'<Integer key="length">{full_length}</Integer>' + (self.data or "")
        return self.data or ""

    def _render_connection_payload(self) -> str:
        """Serialize connector endpoint payload using a fixed, shared schema."""
        if self.end_point is None or self.start_point is None or self.projection is None:
            return ""

        # The game reads endpoints in the connector's own scaled frame
        projection = self.projection.virtual / self.geo.scale.virtual
        start_euler = self.start_point.normal.euler.virtual
        end_euler = self.end_point.normal.euler.virtual

        return (
            "<Vector3 key=\"start-position\">\n"
            "<X>0</X>\n"
            "<Y>0</Y>\n"
            "<Z>0</Z>\n"
            "</Vector3>\n"
            "<Vector3 key=\"end-position\">\n"
            f"<X>{projection[0]}</X>\n"
            f"<Y>{projection[1]}</Y>\n"
            f"<Z>{projection[2]}</Z>\n"
            "</Vector3>\n"
            "<Vector3 key=\"start-rotation\">\n"
            f"<X>{start_euler[0]}</X>\n"
            f"<Y>{start_euler[1]}</Y>\n"
            f"<Z>{start_euler[2]}</Z>\n"
            "</Vector3>\n"
            "<Vector3 key=\"end-rotation\">\n"
            f"<X>{end_euler[0]}</X>\n"
            f"<Y>{end_euler[1]}</Y>\n"
            f"<Z>{end_euler[2]}</Z>\n"
            "</Vector3>"
        )

    def to_xml(self, indent_level: int = 0) -> list[str]:
        """Legacy list-of-lines interface kept for backward compatibility."""
        raw = self.to_xml_node().render(depth=indent_level)
        return raw.rstrip("\n").splitlines(keepends=True)
    
class Connector(Block):
    # Connector class for managing the connector's geometry and caption
    def __init__(self, block_dict: Dict, local_id, start_point: Face = None, end_point: Face = None, note: str = None, registry_path: Path | None = None):
        super().__init__(block_dict, local_id, start_point, note=note, registry_path=registry_path)
        self.end_point = end_point
        self.fit_span()

    def fit_span(self):
        """Stretch the connector between its two faces, wherever they are now"""
        point_a = self.start_point.seat(self.geo).virtual
        point_b = self.end_point.seat(self.geo).virtual
        if np.linalg.norm(point_b - point_a) < 0.01:
            raise ValueError("The two faces are too close to each other, please try again.")
        # Compute the projection vector in the local coordinate system of starting face
        R = self.start_point.normal.rot_mat
        self.projection = Vector(R.T @ (point_b - point_a))
        self.outline = create_connector_mesh(
            point_a=point_a,
            point_b=point_b,
            radius=0.05 * float(self.geo.scale.virtual[0]))
    
    def caption(self, finished, prefix: str = None):
        message = [block_structure(self, prefix=prefix)]

        if self.descriptor:
            description = self.descriptor()
            message.append(section('Description (build)', [description]))
            
        message = '\n'.join(message)
        return str(message)
    
class Pointer(Block):
    # Pointer class for managing the pointer's geometry and caption (different from the basic block)
    def __init__(self, block_dict: Dict, local_id, start_point: Face = None, note: str = None, registry_path: Path | None = None):
        super().__init__(block_dict, local_id, start_point, note=note, registry_path=registry_path)
        
    def caption(self, finished, prefix: str = None):
        message = [block_structure(self, prefix=prefix)]
        pointer_direction = self._pointer_direction_vector()
        message.append(f'Pointing at {pointer_direction.caption}')
        
        if self.descriptor:
            description = self.descriptor()
            message.append(section('Description (build)', [description]))

        message = '\n'.join(message)
        return str(message)
    
class Blocks:
    # Initialize all blocks and for system prompt
    def __init__(self, registry_path: Path | None = None):
        resolved_registry = _resolve_registry_path(registry_path)
        self.blocks: Dict[str, Dict] = load_runtime_blocks(registry_path=resolved_registry)

        self.available_blocks = [key for key, value in self.blocks.items() if (value['type'] == 'basic' or value['type'] == 'pointer') and key != 'Starting Block']
        self.available_connectors = [key for key, value in self.blocks.items() if value['type'] == 'connection']
        self.registry_path = resolved_registry

    def __call__(self):
        # Return the caption of all available blocks and connectors
        message = []
        message.append(f"\n{len(self.available_blocks)} kinds of available blocks: ")
        for key in self.available_blocks:
            if self.blocks[key]["disable"]:
                continue
            message.append(f'<{key}> shape: {self.blocks[key]["shape"]}, mass: {self.blocks[key]["weight"]}')
            message.append(f'Description: {self.blocks[key]["description"]}')
        message.append(f"\n{len(self.available_connectors)} kinds of available connectors: ")
        message.append(f'Important: Connectors can not be attached to other blocks, it can only be used to connect two blocks. Connectors does not have physical volume nor collider.')
        for key in self.available_connectors:
            if self.blocks[key]["disable"]:
                continue
            message.append(f'<{key}> mass: {self.blocks[key]["weight"]}')
            message.append(f'Description: {self.blocks[key]["description"]}')
        
        message = '\n'.join(message)
        return str(message)

    def available_connector_names(self) -> list[str]:
        return [
            name
            for name in self.available_connectors
            if not self.blocks[name]["disable"]
        ]

    def has_available_connector(self, *, connector_name: str) -> bool:
        block_data = self.blocks.get(connector_name)
        if block_data is None:
            return False
        return block_data["type"] == "connection" and not block_data["disable"]
    
    def get(self, block_name: str, local_id: str, start_point: Face = None, end_point: Face = None, note: str = None, scale: List[float] | None = None):
        # Get an instance of the specific block
        block_data = self.blocks.get(block_name)
        if scale is not None:
            block_data = {**block_data, 'scale': scale}
        if block_data['type'] == 'connection':
            block = Connector(block_data, local_id, start_point=start_point, end_point=end_point, note=note, registry_path=self.registry_path)
        elif block_data['type'] == 'basic':
            block = Block(block_data, local_id, start_point=start_point, note=note, registry_path=self.registry_path)
        elif block_data['type'] == 'pointer':
            block = Pointer(block_data, local_id, start_point=start_point, note=note, registry_path=self.registry_path)
        return block

class Machine:
    # Machine class for managing the machine's geometry, collider, blocks, and caption
    def __init__(self, 
                 name: str | None = None, 
                 save_dir: str = './.local/default/machine', 
                 note: str | None = None, 
                 do_collision: bool = True, 
                 collision_tolerance: float = 0.01,
                 tmp_dir: str = None,
                 registry_path: Path | None = None,
                 write_full_history: bool = True):
        if name is None or str(name).strip() == "":
            raise ValueError("Machine name must be a non-empty string.")
        self.name = name
        self.save_dir = save_dir
        self.note = note
        self.write_full_history = write_full_history
        self.blocks_storage = Blocks(registry_path=registry_path)
        
        # NOTE: Collision detection switch
        self.do_collision = do_collision
        self.collision_tolerance = float(collision_tolerance)
        self.collision_manager = CollisionManager()

        # ToolKit telemetry is opt-in and explicitly targeted.
        self.telemetry_config: dict[str, Any] | None = None
        
        # Record Operations
        self.blocks: Dict[str, Block] = {}
        self.cameras: Dict[str, Camera] = {}
        self.operation_history = []
        self.full_op_history_path = os.path.join(self.save_dir, f"{self.name}_full.json")
        self.init_full_op_history()
        self.uid = 1
        self.machines: Dict[str, Machine] = {}
        
        # Register operations
        self.record_op = False
        self.operations = {}
        for attr_name in dir(self):
            attr = getattr(self, attr_name)
            if callable(attr) and getattr(attr, "_is_operation", False):
                self.operations[attr_name] = attr
        self.tools = {}
        self.started = False

        for operation in self.operations.values():
            if operation._group not in self.tools.keys():
                self.tools[operation._group] = []
            self.tools[operation._group].append(operation)
            
        self.local_index = None
            
    def log_failed_operation(self, func_name: str, message: str):
        self.operation_history_full.append({
            "op": "failed",
            "params": {"func_name": func_name, "message": message}
        })
        self.save_full_op_history()
    
    @property
    def cost(self):
        return sum([block.cost for block in self.blocks.values()])
    
    @property
    def num_blocks(self):
        return len(self.blocks)

    @property
    def has_spinful(self):
        return any([block.spin for block in self.blocks.values()])

    def add_collider(self, block: Block):
        if not isinstance(block, Connector):
            self.collision_manager.add_object(block.local_id, block.collider)
        else:
            pass
    
    def clean_colliders(self):
        obj_names = [name for name in self.collision_manager._objs.keys()]
        for obj in obj_names:
            self.collision_manager.remove_object(name=obj)
        
    def refresh_colliders(self):
        """Clean all colliders and add all blocks back to the collision manager"""
        self.clean_colliders()
        for block in self.blocks.values():
            self.add_collider(block)
            
    def refresh_collider(self, block: Block):
        """Remove the original block and add the new block after twisting or rotating"""
        # Check if the block in the collision manager
        if block.local_id in self.collision_manager._objs.keys():
            # Remove the collider from the collision manager    
            self.collision_manager.remove_object(block.local_id)
        # Add the collider back to the collision manager
        self.add_collider(block)

    @operation(group="build")
    def start(self, init_shift: List[float] = [0, 0, 0], init_rotation: List[float] = [0, 0, 0], note: str = None):
        """
        Start to build the machine by creating and positioning the starting block.
        
        Args:
            init_shift (List[float]): Initial position offset [x, y, z] in real coordinates
            init_rotation (List[float]): Initial rotation [yaw, pitch, roll] in degrees
            note (str): Description about the machine you want to build
            
        Returns:
            str: Status message about the starting block
        """
        if self.started:
            error_message = "Machine already exists"
            self.update_prompt(pre_msg=issue("start", error_message, "Continue editing the active machine; start is only needed once."))
            self.log_failed_operation("start", error_message)
            return self.prompt
        starting_block = self.blocks_storage.get('Starting Block', '1', start_point=None, note="The starting block")
        starting_block.shift(init_shift)
        starting_block.rotate(init_rotation[0], init_rotation[1], init_rotation[2])
        collision_msg = self._add_block(starting_block)
        self.record_op = True
        self.started = True
        self.note = note
        
        return self.prompt

    @operation(group="build")
    def reset(self):
        """
        Reset the machine to its initial state without any blocks.
        
        Args:
            None
            
        Returns:
            None
        """
        self.save_full_op_history()
        self.__init__(name=self.name, 
                      save_dir=self.save_dir, 
                      note=self.note, 
                      do_collision=self.do_collision,
                      collision_tolerance=self.collision_tolerance,
                      write_full_history=self.write_full_history)
        return "The machine has been reset, please start again."

    def update_prompt(self, pre_msg = None, complete = False, return_summary = False, locomotion = False, prefix: str = None):
        """
        Update the machine prompt message.
        
        Args:
        - pre_msg: str, the message to be displayed before the summary.
        - complete: bool, whether to display the complete summary of the machine. If True, all blocks will be displayed but without face captions. If False, only the last block will be displayed with face captions.
        - return_summary: bool, whether to return the machine state message. If False, only the pre_msg will be displayed.
        """
        message = []
        if pre_msg:
            message.append(section("Operation result", [pre_msg]))
        if return_summary:
            message.append(machine_overview(self))
            if complete:
                message.append(section("Build structure", [
                    block.caption(finished=True, prefix=prefix) for block in self.blocks.values()
                ] or ["No blocks. Use start to create the root block."]))
                if self.cameras:
                    message.append(section("Cameras", [
                        camera.caption(self.blocks[camera.block_id]) for camera in self.cameras.values()]))
                message.append("Details: get_block_details(block_id) for configuration, directions and attachable faces.")
            elif self.blocks:
                block = next(reversed(self.blocks.values()))
                message.append(section("Affected block", [block.caption(finished=False, prefix=prefix)]))
        if locomotion:
            message.append(self.review_powered_blocks())
        self.prompt = '\n\n'.join(message)

    @operation(log=False)
    def get_machine_summary(self):
        """
        Get the latest state of the machine without face captions, provide the overview of the machine.
        If the block and face details are needed for further operations, use get_block_details.
        Source: current authoring state, reconstructed from build history when loaded.
        This is not runtime telemetry. For attachable faces use get_block_details.
        Example: get_machine_summary().
        
        Args:
            None
            
        Returns:
            str: Overview, compact build structure and a pointer to block details
        """
        self.update_prompt(complete=True, return_summary=True)
        return self.prompt
    
    @operation(log=False)
    def get_block_details(self, block_id: Union[str, int]):
        """
        Get authoring details of one block: attachment, position, orientation, configuration and faces.
        Coordinates are labeled; values are not runtime observations.
        Example: get_block_details(block_id="1").
        
        Args:
            block_id (Union[str, int]): ID of the block to get details for

        Returns:
            str: The details of the block
        """
        if isinstance(block_id, int):
            block_id = str(block_id)
        if block_id in self.blocks.keys():
            block = self.blocks[block_id]
            return block.caption(finished=False) + "\n" + section(
                "Scale axes (local, turn with the block)", scale_lines(block))
        else:
            return issue(f"Build ID {block_id}", "Block not found in the current authoring state.",
                         "Use get_machine_summary() to find an existing build ID.")

    @operation(group="query")
    def list_block_categories(self) -> str:
        """
        List available block categories with their high-level summaries.

        Args:
            None

        Returns:
            str: Text entries containing category names and summary descriptions.
        """
        category_summaries = _load_block_categories()
        if len(category_summaries) == 0:
            raise RuntimeError("No block category summaries were found.")

        lines = [f"Available block categories ({len(category_summaries)}):"]
        lines.extend(_format_category_summary_lines(category_summaries=category_summaries))
        return "\n".join(lines)

    @operation(group="query")
    def list_blocks_by_category(self, category: str) -> str:
        """
        List available blocks in one exact registry category.

        Args:
            category (str): Exact category name returned by list_block_categories.

        Returns:
            str: Text entries containing category, block name, and summary.
        """
        category_index = _block_category_index()
        if len(category_index) == 0:
            raise RuntimeError("No enabled block modules were found in the block registry.")

        if not isinstance(category, str):
            raise TypeError("category must be a string.")
        if category != category.strip() or category == "":
            raise ValueError("category must be a non-empty exact category name without edge whitespace.")
        if category not in category_index:
            category_summaries = _load_block_categories()
            if category in category_summaries:
                raise ValueError(
                    f"Block category '{category}' is authored but has no enabled blocks in the runtime registry."
                )
            available_categories = ", ".join(category_summaries.keys())
            raise ValueError(
                f"Unknown block category '{category}'. Available categories: {available_categories}."
            )

        block_summaries = category_index[category]
        lines = [f"Category '{category}' blocks ({len(block_summaries)}):"]
        lines.extend(
            _format_category_module_lines(
                category_name=category,
                block_summaries=block_summaries,
            )
        )
        return "\n".join(lines)

    @operation(group="query")
    def get_block_description(self, module_name: str) -> str:
        """
        Get the authored description text for a block module.

        Args:
            module_name (str): Exact block module name returned by list_blocks_by_category.

        Returns:
            str: Text containing the block name and authored description.
        """
        if not isinstance(module_name, str):
            raise TypeError("module_name must be a string.")
        if module_name != module_name.strip() or module_name == "":
            raise ValueError("module_name must be a non-empty exact module name without edge whitespace.")

        authoring_by_name = _block_authoring_by_name()
        if module_name not in authoring_by_name:
            raise ValueError(
                f"Unknown module_name '{module_name}'. Use list_blocks_by_category first "
                "and pass one of the returned module names exactly."
            )

        _block_id, entry = authoring_by_name[module_name]
        description = str(entry.get("description", "")).strip()
        if description == "":
            raise ValueError(f"Block authoring entry for '{module_name}' is missing description.")

        lines = [
            f"Block Name: {module_name}",
            f"Description: {description}",
        ]
        if entry["scale_axes"]:
            lines.append("Scale axes: " + "; ".join(
                f"{axis} = {meaning}" for axis, meaning in zip("XYZ", entry["scale_axes"])))
        return "\n".join(lines)

    # Machine reuse
    def shift(self, shift_real: List):
        """
        Shift the entire machine by a specified offset.
        
        Args:
            shift_real (List[float]): Offset vector [x, y, z]
            
        Returns:
            None
        """
        shift = Vector.from_real(shift_real)
        for i, op in enumerate(self.operation_history):
            if op['params'].get('init_shift') is not None:
                shift_old: List[float] = self.operation_history[i]['params']['init_shift']
                shift_new = shift_old + shift.virtual
                self.operation_history[i]['params']['init_shift'] = shift_new.tolist()
        
        self.rebuild_from_history(self.operation_history)
        self.record_op = False
        
    def rotate(self, yaw, pitch, roll):
        """
        Rotate the entire machine using Z-Y-X (yaw-pitch-roll) angles.
        
        Args:
            yaw (float): Rotation around Z axis in degrees
            pitch (float): Rotation around Y axis in degrees
            roll (float): Rotation around X axis in degrees
            
        Returns:
            None
        """
        R = rotation_matrix(yaw, pitch, roll)
        for i, op in enumerate(self.operation_history):
            if op['params'].get('init_rotation') is not None:
                rot_old: List[float] = self.operation_history[i]['params']['init_rotation']
                R_old = rotation_matrix(rot_old[0], rot_old[1], rot_old[2])
                R_new = R @ R_old
                rot_new = [
                    np.degrees(np.arctan2(R_new[1,0], R_new[0,0])),  # yaw
                    np.degrees(np.arcsin(-R_new[2,0])),  # pitch 
                    np.degrees(np.arctan2(R_new[2,1], R_new[2,2]))   # roll
                ]
                self.operation_history[i]['params']['init_rotation'] = [rot_new[1], rot_new[2], -rot_new[0]]
        
        self.rebuild_from_history(self.operation_history)
        self.record_op = False

    # Machine construction
    def _add_block(self, block: Block, return_summary=True, replacing=False):
        """Add a block to the machine and the collision manager"""
        self.blocks[str(self.uid)] = block
        
        self.add_collider(block)

        # Check for collision if more than one block
        collision_msg = self.collision_detect() if self.do_collision else None

        if collision_msg:
            # Failed to add new block
            self._remove_block(block.local_id)
            self.update_prompt(pre_msg=collision_msg)
        else:
            self.record_op = True
            if not replacing:
                # In case of in-place replacing (twist and shift), the uid should not be updated
                # Update counter if adding successes
                self.update_prompt(pre_msg=f"Added Build ID {block.local_id}: {block.name}.",
                                return_summary=return_summary, 
                                complete=False)
                self.uid += 1
        
        return collision_msg
        
    @operation(placeholder="authored unique connector names from the registry", group="build")
    def connect_blocks(self, block_a: Union[str, int], face_a: str, block_b: Union[str, int], face_b: str, connector: str, note: str = None):
        """
        Connect two blocks using a connector. 
        The connection will not be successful if the two faces are too close to each other.
        Use the exact face label returned by get_block_details; labels depend on the block definition.
        
        Args:
            block_a (Union[str, int]): ID of the first block
            face_a (str): Face of the first block to connect from
            block_b (Union[str, int]): ID of the second block
            face_b (str): Face of the second block to connect to
            connector (str): Type of connector block to use, available types: {placeholder}
            note (str): Conceptual note or description about the connection
            
        Returns:
            str: Status message about the connection operation
        """
        if connector in _available_block_names(registry_path=self.blocks_storage.registry_path):
            self.update_prompt(pre_msg="Basic blocks can not be used as connectors, please try again.")
            return self.prompt
        if not self.blocks_storage.has_available_connector(connector_name=connector):
            available_connectors = ", ".join(self.blocks_storage.available_connector_names())
            error_message = (
                f"Connector {connector} does not exist or is not available, "
                f"please choose one of: {available_connectors}."
            )
            self.update_prompt(pre_msg=issue("connect_blocks", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
            self.log_failed_operation("connect_blocks", error_message)
            return self.prompt
        if isinstance(block_a, int):
            block_a = str(block_a)
        if isinstance(block_b, int):
            block_b = str(block_b)
        if block_a in self.blocks.keys() and block_b in self.blocks.keys():
            block_a: Block = self.blocks.get(block_a)
            block_b: Block = self.blocks.get(block_b)
            
            # Check if the specified faces exist and attachable
            if face_a in block_a.faces.keys() and face_b in block_b.faces.keys():
                face_a: Face = block_a.faces.get(face_a)
                face_b: Face = block_b.faces.get(face_b)
                if np.linalg.norm(face_a.center.virtual - face_b.center.virtual) < 0.01:
                    error_message = "The two faces are too close to each other, please try again."
                    self.update_prompt(pre_msg=issue("connect_blocks", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
                    self.log_failed_operation("connect_blocks", error_message)
                    return self.prompt
                else:
                    # Get the specified new block
                    local_id = str(self.uid)
                    connector: Connector = self.blocks_storage.get(block_name=connector, local_id=local_id, start_point=face_a, end_point=face_b, note=note)
                    collision_msg = self._add_block(block=connector)
                    if collision_msg:
                        error_message = collision_msg
                        self.update_prompt(pre_msg=issue("connect_blocks", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
                        self.log_failed_operation("connect_blocks", error_message)
                        return self.prompt
            elif face_a not in block_a.faces.keys():
                if len(block_a.faces.keys()) == 0:
                    error_message = f"Block {block_a.local_id} {block_a.name} does not have any faces, please try again."
                    self.update_prompt(pre_msg=issue("connect_blocks", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
                    self.log_failed_operation("connect_blocks", error_message)
                    return self.prompt
                else:
                    error_message = f"Block {block_a.local_id} {block_a.name} does not have face {face_a}, please try again."
                    self.update_prompt(pre_msg=issue("connect_blocks", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
                    self.log_failed_operation("connect_blocks", error_message)
                    return self.prompt
            elif face_b not in block_b.faces.keys():
                if len(block_b.faces.keys()) == 0:
                    error_message = f"Block {block_b.local_id} {block_b.name} does not have any faces, please try again."
                    self.update_prompt(pre_msg=issue("connect_blocks", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
                    self.log_failed_operation("connect_blocks", error_message)
                    return self.prompt
                else:
                    error_message = f"Block {block_b.local_id} {block_b.name} does not have face {face_b}, please try again."
                    self.update_prompt(pre_msg=issue("connect_blocks", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
                    self.log_failed_operation("connect_blocks", error_message)
                    return self.prompt
        elif block_a not in self.blocks.keys():
            error_message = f"Block {block_a} not found, please try again."
            self.update_prompt(pre_msg=issue("connect_blocks", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
            self.log_failed_operation("connect_blocks", error_message)
            return self.prompt
        elif block_b not in self.blocks.keys():
            error_message = f"Block {block_b} not found, please try again."
            self.update_prompt(pre_msg=issue("connect_blocks", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
            self.log_failed_operation("connect_blocks", error_message)
            return self.prompt
        
        return self.prompt
    
    @operation(group="build")
    def remove_block(self, block_id: Union[str, int]):
        """
        Remove a block from the machine and the collision manager.
        
        Args:
            block_id (Union[str, int]): ID of the block to remove
            
        Returns:
            str: Status message about the removal operation
        """
        if isinstance(block_id, int):
            block_id = str(block_id)
        if block_id == '0':
            error_message = 'The Starting Block can not be removed'
            self.update_prompt(pre_msg=issue("remove_block", error_message, "Use get_machine_summary() to check the build ID, then get_block_details(block_id) before retrying."))
            self.log_failed_operation("remove_block", error_message)
            return self.prompt
        else:
            if block_id in self.blocks.keys():
                # Update machine prompt
                remove_msg = self._remove_block(block_id)
                self.update_prompt(pre_msg=remove_msg, return_summary=False)
                self.record_op = True
                return self.prompt
            else:
                error_message = f"Specified block {block_id} not found, please try again."
                self.update_prompt(pre_msg=issue("remove_block", error_message, "Use get_machine_summary() to check the build ID, then get_block_details(block_id) before retrying."))
                self.log_failed_operation("remove_block", error_message)
                return self.prompt
            
    def _remove_block(self, block_id: int):
        """
        Remove a block from the machine and the collision manager.
        """
        # Remove block from blocks dict
        block = self.blocks.pop(block_id)
        # Remove collider from collision manager
        self.collision_manager.remove_object(block.local_id)
        # Set exposed face back to attachable
        if block.start_point is not None:
            block.start_point.sticky = True
            block.start_point.att_to = None
        for face in (face for face in block.faces.values() if face.att_to):
            face.att_to.sticky = True
            face.att_to.att_to = None
        # Update machine prompt
        remove_msg = f"You have successfully removed <ID {block.local_id}: {block.name}>."
        lost = [name for name, camera in self.cameras.items() if camera.block_id == block.local_id]
        for name in lost:
            del self.cameras[name]
        if lost:
            remove_msg += f" Its cameras were removed with it: {', '.join(lost)}."
        
        return remove_msg
    
    @operation(placeholder="authored unique block names from the registry", group="build")
    def attach_block_to(self, base_block: Union[str, int], face: str, new_block: str, note: str = None, scale: Union[float, List[float], None] = None):
        """
        Attach a new block to a face of an existing block.
        Use the exact face label returned by get_block_details; labels depend on the block definition.
        
        Args:
            base_block (Union[str, int]): ID of the existing block to attach to
            face (str): Face of the base block to attach to
            new_block (str): Type of block to attach, available types: {placeholder}
            note (str): Conceptual note or description about the new block
            scale (float | List[float]): Optional size factor(s) [x, y, z] along the new block's own axes, default 1. See rescale_block.
            
        Returns:
            str: Status message about the attachment operation
        """
        if not self.started:
            error_message = "The machine has not been started, please start the machine first."
            self.update_prompt(pre_msg=issue("attach_block_to", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
            self.log_failed_operation("attach_block_to", error_message)
            return self.prompt  
        if new_block in _available_connector_names(registry_path=self.blocks_storage.registry_path):
            error_message = "Connectors can not be attached to a single face. Use 'connect_blocks' to connect two faces instead."
            self.update_prompt(pre_msg=issue("attach_block_to", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
            self.log_failed_operation("attach_block_to", error_message)
            return self.prompt
        if new_block not in _available_block_names(registry_path=self.blocks_storage.registry_path):
            error_message = f"Block {new_block} not available, please try again."
            self.update_prompt(pre_msg=issue("attach_block_to", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
            self.log_failed_operation("attach_block_to", error_message)
            return self.prompt
        else:
            if scale is not None:
                try:
                    scale = parse_scale(scale)
                except ValueError as exc:
                    self.update_prompt(pre_msg=issue("attach_block_to", str(exc), "Correct the scale, or leave it out for the original size."))
                    self.log_failed_operation("attach_block_to", str(exc))
                    return self.prompt
            if isinstance(base_block, int):
                base_block = str(base_block)
            if base_block in self.blocks.keys():
                base_block: Block = self.blocks.get(base_block)
                
                # Check if the specified face exists and attachable
                if face in base_block.faces.keys() and base_block.faces.get(face).role == "joint":
                    error_message = f"Face {face} of base block {base_block.local_id} {base_block.name} is a joint face and can not attach a block, please try again."
                    self.update_prompt(pre_msg=issue("attach_block_to", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
                    self.log_failed_operation("attach_block_to", error_message)
                elif face in base_block.faces.keys() and base_block.faces.get(face).sticky:
                    # Get the center position of the specified face
                    # bb: base block, nb: new block
                    bb_face = base_block.faces.get(face)

                    # Get the specified new block
                    local_id = str(self.uid)
                    new_block: Block = self.blocks_storage.get(new_block, local_id, start_point=bb_face, note=note, scale=scale)

                    # Delete occupied face
                    bb_face.sticky = False
                    
                    for nb_face in new_block.faces.values():
                        if face_is_attached(bb_face, nb_face):
                            nb_face.sticky = False
                            nb_face.att_to = bb_face
                            bb_face.att_to = nb_face
                    
                    collision_msg = self._add_block(new_block)
                    if collision_msg:
                        error_message = collision_msg
                        self.log_failed_operation("attach_block_to", error_message)
                elif face not in base_block.faces.keys():
                    error_message = f"Base block {base_block.local_id} {base_block.name} does not have face {face}, please try again."
                    self.update_prompt(pre_msg=issue("attach_block_to", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
                    self.log_failed_operation("attach_block_to", error_message)
                else:
                    error_message = f"Face {face} of base block {base_block.local_id} {base_block.name} is already occupied, please try again."
                    self.update_prompt(pre_msg=issue("attach_block_to", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
                    self.log_failed_operation("attach_block_to", error_message)
            else:
                error_message = f"Base block {base_block} not found, please try again."
                self.update_prompt(pre_msg=issue("attach_block_to", error_message, "Check the reported block/name; use get_block_details for exact face labels and list_blocks_by_category for available names."))
                self.log_failed_operation("attach_block_to", error_message)
        
        return self.prompt
    
    def refresh_block(self, block: Block):
        """Remove the original block and add the new block after twisting or rotating"""
        # Save the original block in case the operation does not pass the collision detection
        original_block = self.blocks.pop(block.local_id)
        self.blocks[block.local_id] = block
        self.refresh_colliders()
        collision_msg = self.collision_detect(target_block_id=block.local_id) if self.do_collision else None
        if collision_msg:
            _ = self.blocks.pop(block.local_id)
            self.blocks[original_block.local_id] = original_block
            self.refresh_colliders()
            return collision_msg
        else:
            return None

    @operation(group="refine")
    def twist_block(self, block_id: Union[str, int], angle: float):
        """
        Twist a block clockwise relative to its rooted surface, angles in degrees.
        Especially useful for changing the direction of the pointer block.
        For example, if the pointer block is attached to a vertical face and points upwards, twisting it 180 degrees will make it point downwards.
        For example, if the pointer block is attached to a horizontal top face and points towards the north, twisting it 90 degrees will make it point towards the east.
        Try with multiple twists to get the desired direction.
        
        Args:
            block_id (Union[str, int]): ID of the block to twist
            angle (float): Angle in degrees to twist the block by
            
        Returns:
            str: Status message about the twist operation
        """
        if isinstance(block_id, int):
            block_id = str(block_id)
        if block_id in self.blocks.keys():
            block = self.blocks.get(block_id)
            block.twist(angle)
            collision_msg = self.refresh_block(block)
            if collision_msg:
                error_message = collision_msg
                self.update_prompt(pre_msg=issue("twist_block", error_message, "Use get_machine_summary() to check the build ID, then get_block_details(block_id) before retrying."))
                self.log_failed_operation("twist_block", error_message)
                block.twist(angle * -1)
                self.refresh_colliders()
                return self.prompt
            self.update_prompt(pre_msg=f'The block {block_id} <{block.name}> is twisted by {angle} degrees. \n {block.caption(finished=False)}')
            self.record_op = True
        else:
            error_message = f"Specified block {block_id} not found, please try again."
            self.update_prompt(pre_msg=issue("twist_block", error_message, "Use get_machine_summary() to check the build ID, then get_block_details(block_id) before retrying."))
            self.log_failed_operation("twist_block", error_message)
        return self.prompt

    @operation(group="refine")
    def shift_block(self, block_id: Union[str, int], shift_real: List):
        """
        Shift a block by a specified offset. 
        Use it to fine-tune a block after it is attached, for example when an attachment fails due to overlap, or to carry a block to a distant place. Only this block moves; blocks mounted on it stay where they are.
        
        Args:
            shift_real (List[float]): Offset vector [x, y, z] in the 3D space, relative to where the block is now. More than about 0.5 usually takes the block off its base block. That is allowed, but only overlap is checked, not contact: make sure that the block touches another block at its new place or is tied to one with connect_blocks, or it falls off in the game.
            
        Returns:
            None
        """
        if isinstance(block_id, int):
            block_id = str(block_id)
        if block_id in self.blocks.keys():
            block = self.blocks.get(block_id)
            block.shift(shift_real)
            collision_msg = self.refresh_block(block)
            if collision_msg:
                error_message = collision_msg
                self.update_prompt(pre_msg=issue("shift_block", error_message, "Use get_machine_summary() to check the build ID, then get_block_details(block_id) before retrying."))
                self.log_failed_operation("shift_block", error_message)
                block.shift([shift * -1 for shift in shift_real])
                self.refresh_colliders()
                return self.prompt
            self.update_prompt(pre_msg=f'The block {block_id} <{block.name}> is shifted by {shift_real}. \n {block.caption(finished=False)}')
            self.record_op = True
        else:
            error_message = f"Specified block {block_id} not found, please try again."
            self.update_prompt(pre_msg=issue("shift_block", error_message, "Use get_machine_summary() to check the build ID, then get_block_details(block_id) before retrying."))
            self.log_failed_operation("shift_block", error_message)
        return self.prompt
    
    def _carried_by(self, block: Block) -> List[Block]:
        """The block and everything mounted on it, directly or not, parents first."""
        carried = [block]
        for parent in carried:
            carried += [
                child for child in self.blocks.values()
                if child.start_point is not None and child.start_point.local_id == parent.local_id
            ]
        return carried

    def _set_scale(self, block: Block, scale: List[float]):
        """Scale a block. Whatever is mounted on it rides along on the moved faces."""
        carried = self._carried_by(block)
        mounted = [item for item in carried if item.start_point is not None]
        offsets = {
            item.local_id: item.geo.position.virtual - item.mounted_position().virtual
            for item in mounted
        }
        block.geo.scale = Vector(scale)
        for item in mounted:
            item.geo.position = Vector(item.mounted_position().virtual + offsets[item.local_id])
        for item in carried:
            item.init_collider(registry_path=item.registry_path)
        carried_ids = {item.local_id for item in carried}
        for item in self.blocks.values():
            if isinstance(item, Connector) and carried_ids & {item.local_id, item.start_point.local_id, item.end_point.local_id}:
                item.fit_span()
        self.refresh_colliders()

    @operation(group="refine")
    def rescale_block(self, block_id: Union[str, int], scale: Union[float, List[float]]):
        """
        Set the size of a block along its own X, Y and Z axes, as factors of its original size.
        The axes belong to the block and turn with it. Z always points away from the face the block is mounted on.
        get_block_details names what X, Y and Z mean for that block (thrust axis, span, rolling radius, ...),
        where each one points now, and the solid size in units. Read it before choosing the factors.
        Factors are absolute, not cumulative: scaling by 2 twice still gives 2, and [1, 1, 1] restores the original.
        The block grows from its mount. Its collision volume and attachable faces follow, and everything
        mounted on it moves along with its face. Blocks attached later use the new face positions.
        Scaling changes size and reach, not strength: in game tests mass, engine thrust, wing force and balloon
        lift stayed the same at every size. To get more thrust or lift, add blocks or raise their sliders.
        A connector takes a single factor, its thickness; both ends stay on their faces.
        If the result overlaps another block, nothing changes.
        Example, a flat plate from a cube mounted on a top face: rescale_block(block_id="2", scale=[5, 5, 0.5]).

        Args:
            block_id (Union[str, int]): ID of the block to scale
            scale (Union[float, List[float]]): [x, y, z] factors, or one number for all three axes

        Returns:
            str: Resulting size and direction of each axis, the updated faces, and the blocks that moved along
        """
        block_id = str(block_id)
        block = self.blocks.get(block_id)
        error_message, moved = None, []
        if block is None:
            error_message = f"Specified block {block_id} not found, please try again."
        else:
            old_scale = block.geo.scale.virtual.tolist()
            try:
                factors = parse_scale(scale)
                if isinstance(block, Connector) and len(set(factors)) > 1:
                    raise ValueError("A connector only has a thickness: use one number, or three equal ones.")
                carried = self._carried_by(block)[1:]
                positions = {item.local_id: item.geo.position.virtual for item in carried}
                self._set_scale(block, factors)
                error_message = self.collision_detect(target_block_id=block_id) if self.do_collision else None
                moved = [
                    f"{item.local_id} ({item.name})" for item in carried
                    if not np.allclose(item.geo.position.virtual, positions[item.local_id])
                ]
            except ValueError as exc:
                error_message = str(exc)
            if error_message and block.geo.scale.virtual.tolist() != old_scale:
                self._set_scale(block, old_scale)
        if error_message:
            self.update_prompt(pre_msg=issue("rescale_block", error_message, "Use get_block_details(block_id) to check the size, scale axes and neighbours before retrying."))
            self.log_failed_operation("rescale_block", error_message)
            return self.prompt

        self.update_prompt(pre_msg="\n".join([
            f"The block {block_id} <{block.name}> now has this size:",
            *scale_lines(block),
            f"Moved along with it: {', '.join(moved) or 'none'}.",
            block.caption(finished=False),
        ]))
        self.record_op = True
        return self.prompt

    @operation(group="refine")
    def flip_spin(self, block_id: Union[str, int]):
        """
        Flip the spin direction of a block. The flip operation will not be successful if the block does not spin.
        
        Args:
            block_id (Union[str, int]): ID of the block to flip
            
        Returns:
            str: Status message about the flip operation
        """
        if isinstance(block_id, int):
            block_id = str(block_id)
        if block_id in self.blocks.keys():
            block = self.blocks.get(block_id)
            if block.spin:
                block.flipped = not block.flipped 
                self.update_prompt(pre_msg=f'The block {block_id} <{block.name}> is flipped. \n {block.caption(finished=False)}')
                self.record_op = True
            else: 
                error_message = f'The block {block_id} <{block.name}> does not spin, please try again.'
                self.update_prompt(pre_msg=issue("flip_spin", error_message, "Use get_machine_summary() to check the build ID, then get_block_details(block_id) before retrying."))
                self.log_failed_operation("flip_spin", error_message)
        else: 
            error_message = f"Specified block {block_id} not found, please try again."
            self.update_prompt(pre_msg=issue("flip_spin", error_message, "Use get_machine_summary() to check the build ID, then get_block_details(block_id) before retrying."))
            self.log_failed_operation("flip_spin", error_message)
            
        return self.prompt
    
    # Collision detection
    @operation(group="camera")
    def place_camera(
        self,
        name: str,
        block_id: Union[str, int, None] = None,
        face: str | None = None,
        look: List[float] | None = None,
        mode: Literal["upright", "tracking", "first_person", "custom"] | None = None,
        distance: float | None = None,
        fov: float | None = None,
        pan: float | None = None,
        tilt: float | None = None,
        roll: float | None = None,
        smooth: float | None = None,
        predict: float | None = None,
        size: float | None = None,
    ):
        """
        Add an in-game camera, or change one that already has this name.
        A camera is mounted on a face of a block and follows that block during the simulation. It has no
        collision volume or mass, and the face stays free. A machine can have up to 60 cameras.
        The camera sits `distance` units from the center of that face and looks along `look`, straight at it:
        look=[0, 1, 0] films from the south towards the north; look=[-1, 1, -0.5] films from the south-east and above.
        Pick a block that shows the motion you want to follow: the core for the whole machine, a booster for
        its separation, a wheel hub's neighbour for the wheel. A camera on a spinning block spins with it.
        The reply describes the view in words: which blocks are in front and where in the image, what hides or
        cuts them, what is out of the frame, and the settings that would frame the whole machine. Adjust with
        that text first; use preview_cameras for the final look. A control script can switch between cameras
        by name while the simulation runs.
        When changing a camera, give only what changes; everything else is kept, unless you change the mode,
        which puts distance, fov and smooth back to the defaults of the new mode.
        Example, a chase view: place_camera(name="chase", block_id="1", face="A", look=[0, 1, -0.4], distance=25).

        Args:
            name (str): Name used to preview and switch to this camera, for example "chase"
            block_id (Union[str, int, None]): Block to follow; required for a new camera
            face (str | None): Face of that block, from get_block_details; required for a new camera
            look (List[float] | None): Viewing direction [East, North, Up] at the build pose; required for a new camera
            mode (str | None): "upright" (default) follows position and heading and keeps the horizon level;
                "tracking" also banks and pitches with the block; "first_person" looks out from the mount point;
                "custom" turns with the block without rolling, with its own fov and predict
            distance (float | None): Units from the face, 0.1 to 200. Default 20, or 0.1 in first_person
            fov (float | None): Vertical field of view in degrees, 5 to 120; small values zoom in. Only
                first_person (default 60) and custom (default 41) have one, the others use the player's game option
            pan (float | None): Turn the view right (negative: left), degrees, to put the subject off center
            tilt (float | None): Turn the view up (negative: down), degrees
            roll (float | None): Roll of the view, degrees
            smooth (float | None): 0 follows closely, 1 lags far behind. Default 0.5, or 0 in first_person.
                Use a low value for fast machines
            predict (float | None): custom only, 0 to 10: aim ahead of a moving block
            size (float | None): Size of the visible camera body, 0.12 to 1 (default). Use a small value on
                small parts; it does not change the view

        Returns:
            str: Where the camera is and what is in its view
        """
        old = self.cameras.get(name) if isinstance(name, str) else None
        given = {
            "block_id": None if block_id is None else str(block_id), "face": face, "look": look, "mode": mode,
            "distance": distance, "fov": fov, "pan": pan, "tilt": tilt, "roll": roll, "smooth": smooth, "predict": predict,
            "size": size,
        }
        given = {key: value for key, value in given.items() if value is not None}
        try:
            if old is None:
                missing = [key for key in ("block_id", "face", "look") if key not in given]
                if missing:
                    raise ValueError(f"There is no camera {name!r} yet; a new one also needs: {', '.join(missing)}.")
                used = {camera.key for camera in self.cameras.values()}
                key = next((key for key in CAMERA_KEYS if key not in used), None)
                if key is None:
                    raise ValueError(f"A machine can have at most {len(CAMERA_KEYS)} cameras.")
                camera = Camera(name=name, key=key, **given)
            else:
                kept = dict(vars(old))
                if given.get("mode", old.mode) != old.mode:
                    kept.update(distance=None, fov=None, smooth=None)
                camera = Camera(**{**kept, **given})
            block = self.blocks.get(camera.block_id)
            if block is None:
                raise ValueError(f"Specified block {camera.block_id} not found.")
            if isinstance(block, Connector) or camera.face not in block.faces:
                raise ValueError(f"Block {camera.block_id} {block.name} does not have face {camera.face}.")
            if old is None or (old.block_id, old.face) != (camera.block_id, camera.face):
                if not block.faces[camera.face].sticky:
                    raise ValueError(f"Face {camera.face} of block {camera.block_id} {block.name} is already occupied.")
        except ValueError as exc:
            self.update_prompt(pre_msg=issue("place_camera", str(exc), "Use get_block_details(block_id) for the faces, or get_machine_summary() for the cameras, and retry."))
            self.log_failed_operation("place_camera", str(exc))
            return self.prompt
        from .camera_preview import describe_views

        self.cameras[name] = camera
        self.update_prompt(pre_msg=f"{'Placed' if old is None else 'Changed'} {camera.caption(block)}\n"
                                   + describe_views(self, [camera])[0])
        self.record_op = True
        return self.prompt

    @operation(group="camera")
    def remove_camera(self, name: str):
        """
        Remove an in-game camera.

        Args:
            name (str): Name of the camera

        Returns:
            str: Status message
        """
        if name not in self.cameras:
            error_message = f"There is no camera {name!r}. Cameras: {', '.join(self.cameras) or 'none'}."
            self.update_prompt(pre_msg=issue("remove_camera", error_message, "Use get_machine_summary() to list the cameras."))
            self.log_failed_operation("remove_camera", error_message)
            return self.prompt
        del self.cameras[name]
        self.update_prompt(pre_msg=f"Removed camera {name}.")
        self.record_op = True
        return self.prompt

    def in_collision(self):
        is_collision, collision_pairs = self.collision_manager.in_collision_internal(return_names=True)
        return is_collision, collision_pairs

    def _collision_pair_signed_distance(self, *, block_id_a: str, block_id_b: str) -> float:
        block_a = self.blocks.get(block_id_a)
        block_b = self.blocks.get(block_id_b)
        if block_a is None:
            raise ValueError(f"Block {block_id_a} not found for collision distance check.")
        if block_b is None:
            raise ValueError(f"Block {block_id_b} not found for collision distance check.")

        pair_manager = CollisionManager()
        pair_manager.add_object(block_id_a, block_a.collider)
        pair_manager.add_object(block_id_b, block_b.collider)
        distance, _pair = pair_manager.min_distance_internal(return_names=True)
        return float(distance)

    def _blocks_are_directly_attached(self, *, block_id_a: str, block_id_b: str) -> bool:
        block_a = self.blocks.get(block_id_a)
        block_b = self.blocks.get(block_id_b)
        if block_a is None:
            raise ValueError(f"Block {block_id_a} not found for attachment collision check.")
        if block_b is None:
            raise ValueError(f"Block {block_id_b} not found for attachment collision check.")

        if block_a.start_point is not None and str(block_a.start_point.local_id) == str(block_b.local_id):
            return True
        if block_b.start_point is not None and str(block_b.start_point.local_id) == str(block_a.local_id):
            return True
        return False

    def _significant_collision_pairs(
        self,
        *,
        collision_pairs: set[tuple[str, str]],
    ) -> list[tuple[str, str, float]]:
        significant_pairs = []
        for block_id_a, block_id_b in collision_pairs:
            if self._blocks_are_directly_attached(
                block_id_a=block_id_a,
                block_id_b=block_id_b,
            ):
                continue
            distance = self._collision_pair_signed_distance(
                block_id_a=block_id_a,
                block_id_b=block_id_b,
            )
            significant_pairs.append((block_id_a, block_id_b, distance))
        return significant_pairs
    
    def collision_detect(self, target_block_id = False):
        is_collision, collision_pairs = self.in_collision()
        
        if is_collision:
            significant_pairs = self._significant_collision_pairs(
                collision_pairs=collision_pairs,
            )
            if len(significant_pairs) == 0:
                return None

            block = self.blocks.get(target_block_id) if target_block_id else self.blocks.get(str(self.uid))
            if target_block_id:
                block_label = f"block {block.local_id} <{block.name}>"
            else:
                block_label = f"new block <{self.blocks[str(self.uid)].name}>"
            collision_msg = [f"Operation failed! The {block_label} overlaps with existing blocks and it's been restored to previous state already, please try again"]
            for i, j, distance in significant_pairs:
                collision_msg.append(f"Overlapping detected between <ID {self.blocks[i].local_id}: {self.blocks[i].name}> and <ID {self.blocks[j].local_id}: {self.blocks[j].name}> (signed distance {distance:.4f})")
            
            return '\n'.join(collision_msg)
        else:
            return None
    
    # Machine visualization
    def outline_mesh(self):
        return trimesh.util.concatenate([block.outline for block in self.blocks.values()])

    def compute_spawn_height(self, *, clearance: float = 0.1, rotation: List[float] = [0, 0, 0, 1]) -> float:
        """
        Infer the Global Position y that rests the machine's lowest collision
        geometry ``clearance`` units above the ground, using each block's real
        collider mesh (falling back to the connector's outline mesh, since
        connectors have no solid collider).

        Args:
            clearance (float): Gap in game units to leave between the lowest
                collision point and the ground when the machine spawns.
            rotation (List[float]): Global rotation quaternion [x, y, z, w]
                the machine will spawn with; the lowest point is computed
                after applying this rotation.

        Returns:
            float: Global Position y that achieves the requested clearance.
        """
        if len(self.blocks) == 0:
            raise RuntimeError("Cannot compute spawn height: machine has no blocks.")

        rot_quat = quaternion.quaternion(rotation[3], rotation[0], rotation[1], rotation[2]).normalized()
        rot_mat = quaternion.as_rotation_matrix(rot_quat)
        rotated_y_axis = rot_mat[1, :]

        min_y: float | None = None
        for block in self.blocks.values():
            mesh = block.collider if block.collider is not None else block.outline
            if mesh is None or len(mesh.vertices) == 0:
                raise RuntimeError(
                    f"Block '{block.name}' (id={block.local_id}) has no collider or outline "
                    "geometry; cannot compute spawn height."
                )
            block_min_y = float(np.min(np.asarray(mesh.vertices, dtype=np.float64) @ rotated_y_axis))
            if min_y is None or block_min_y < min_y:
                min_y = block_min_y

        return clearance - min_y

    @operation(group="control")
    def configure_telemetry(self, target_block_id: str | list[str]):
        """
        Configure BuildArena ToolKit full telemetry through machine-level .bsg data.

        Args:
            target_block_id (str | list[str]): Local block id or ids in this Machine; their BSG GUIDs are written to telemetry.target_guids.

        Returns:
            str: Status message about telemetry configuration.
        """
        if isinstance(target_block_id, str):
            target_block_ids = [target_block_id]
        elif isinstance(target_block_id, list) and all(isinstance(item, str) for item in target_block_id):
            target_block_ids = target_block_id
        else:
            raise ValueError("Telemetry target_block_id must be a string or a list of strings.")

        if not target_block_ids:
            raise ValueError("Telemetry target_block_id list cannot be empty.")

        missing_ids = [block_id for block_id in target_block_ids if block_id not in self.blocks]
        if missing_ids:
            raise ValueError(f"Telemetry target block ids are not in the machine: {', '.join(missing_ids)}.")

        target_blocks = [self.blocks[block_id] for block_id in target_block_ids]
        self.telemetry_config = {
            "sample_rate_hz": TELEMETRY_SAMPLE_RATE_HZ,
            "target_block_ids": target_block_ids,
            "target_guids": [block.guid for block in target_blocks],
            "output_basename": self.name,
        }
        target_summary = ", ".join(
            f"{block_id} ({block.name}, guid={block.guid})"
            for block_id, block in zip(target_block_ids, target_blocks)
        )
        return (
            f"ToolKit telemetry configured: targets {target_summary}, "
            f"sample_rate_hz={TELEMETRY_SAMPLE_RATE_HZ} (fixed)."
        )

    # Machine export
    def to_xml(self, shift_virtual: List[float] = [0, 0, 0], rotation: List[float] = [0, 0, 0, 1], spawn_y: float | None = None):
        from .xml_builder import BsgDocument, XmlNode, machine_node, position_node, rotation_node

        resolved_spawn_y = spawn_y if spawn_y is not None else self.compute_spawn_height(rotation=rotation)

        root = machine_node(name=self.name)

        # Global
        global_node = XmlNode(tag="Global")
        global_node.add(position_node(shift_virtual[0], resolved_spawn_y - shift_virtual[1], shift_virtual[2]))
        global_node.add(rotation_node(rotation[0], rotation[1], rotation[2], rotation[3]))
        root.add(global_node)

        # Machine Data (BuildArena ToolKit telemetry)
        machine_data = XmlNode(tag="Data")
        required_mods = ""
        if self.telemetry_config is not None:
            required_mods = besiege_required_mod_entry(
                mod_id=TOOLKIT_MOD_ID,
                version=TOOLKIT_MOD_VERSION,
                name=TOOLKIT_MOD_NAME,
            )
        machine_data.add(XmlNode(tag="StringArray", attrs={"key": "requiredMods"}, text=required_mods))
        if self.telemetry_config is not None:
            machine_data.add(XmlNode(tag="Boolean", attrs={"key": "telemetry.enabled"}, text="True"))
            machine_data.add(XmlNode(tag="Single", attrs={"key": "telemetry.sample_rate_hz"}, text=str(self.telemetry_config["sample_rate_hz"])))
            machine_data.add(XmlNode(tag="String", attrs={"key": "telemetry.target_guids"}, text=";".join(self.telemetry_config["target_guids"])))
            machine_data.add(XmlNode(tag="String", attrs={"key": "telemetry.output_basename"}, text=self.telemetry_config["output_basename"]))
            machine_data.add(XmlNode(tag="String", attrs={"key": "telemetry.profile"}, text="full"))
        root.add(machine_data)

        # Blocks
        blocks_node = XmlNode(tag="Blocks")
        first_key = next(k for k, b in self.blocks.items() if b.name == "Starting Block")
        first_block = self.blocks.pop(first_key)
        blocks_node.add(first_block.to_xml_node())
        for block in self.blocks.values():
            blocks_node.add(block.to_xml_node())
        self.blocks[first_key] = first_block
        # Cameras come last, so they never shift the index of a block
        for camera in self.cameras.values():
            blocks_node.add(camera.to_xml_node(self.blocks[camera.block_id], rotation))
        root.add(blocks_node)

        return BsgDocument(root=root).render()
    
    # Save and load machine
    def _write_machine_files(self, *, output_dir: Path, bsg_data: str) -> tuple[Path, Path]:
        output_dir.mkdir(parents=True, exist_ok=True)
        bsg_file_path = output_dir / f"{self.name}.bsg"
        output_sequence_path = output_dir / f"{self.name}.json"
        with open(bsg_file_path, 'w', encoding='utf-8') as file:
            file.write(bsg_data)
        self.save_operation_history(file_path=str(output_sequence_path))
        return bsg_file_path, output_sequence_path

    def _local_machine_mirror_dir(self) -> Path:
        return resolve_project_path(path=Path(".local") / "Machine" / self.name)

    def to_file(self, output_dir, shift_virtual: List[float] = [0, 0, 0], rotation: List[float] = [0, 0, 0, 1], spawn_y: float | None = None):
        """
        Save the machine .bsg and operation history JSON files into output_dir.
        Named with the machine name.
        
        Args:
            output_dir (str): Directory to save the machine files to.
            spawn_y (float | None): Global Position y to spawn at. When None
                (the default), it is inferred from the machine's collision
                geometry so the machine lands on the ground instead of
                bouncing/falling from a fixed height.
        """
        bsg_data = self.to_xml(shift_virtual=shift_virtual, rotation=rotation, spawn_y=spawn_y)
        primary_output_dir = Path(output_dir)
        bsg_file_path, output_sequence_path = self._write_machine_files(
            output_dir=primary_output_dir,
            bsg_data=bsg_data,
        )
        self.output_sequence_path = str(output_sequence_path)

        local_mirror_dir = self._local_machine_mirror_dir()
        mirror_written = False
        if local_mirror_dir.resolve() != primary_output_dir.resolve():
            self._write_machine_files(output_dir=local_mirror_dir, bsg_data=bsg_data)
            mirror_written = True

        if mirror_written:
            print(f'machine saved as {bsg_file_path}, mirrored to {local_mirror_dir / f"{self.name}.bsg"}')
        else:
            print(f'machine saved as {bsg_file_path}')
    
    def from_file(self, file_path):
        self.output_sequence_path = Path(file_path)
        operation_history = self.load_operation_history(self.output_sequence_path)
        self.rebuild_from_history(operation_history)
        return self
        
    # Save and load operation sequence
    def save_operation_history(self, file_path):
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(self.operation_history, f, indent=2)

    def load_operation_history(self, file_path) -> List[Dict[str, Any]]:
        with open(file_path, 'r', encoding='utf-8') as f:
            operation_history = json.load(f)
        return operation_history
    
    # Rebuild the machine according to the history
    def rebuild_from_history(self, operation_history=None):
        # Use current history if new one provided
        if operation_history is None:
            operation_history = self.operation_history
        
        # Reset the machine
        self.reset()
        # Execute each operation in sequence
        for op in operation_history:
            if op["op"] in self.operations:
                self.operations[op["op"]](**op["params"])
    
    # Save and load full operation history
    def init_full_op_history(self):
        self._full_history_on_disk = None
        if not os.path.exists(self.full_op_history_path):
            self.operation_history_full = []
        else:
            self.operation_history_full = json.load(open(self.full_op_history_path, 'r', encoding='utf-8'))
    
    def save_full_op_history(self):
        """Save the full history after an operation.

        Only the new entries are written, in place of the closing bracket. Writing the
        whole file again each time makes every operation slower than the one before.
        """
        if not self.write_full_history:
            return
        path = self.full_op_history_path
        entries = self.operation_history_full
        os.makedirs(os.path.dirname(path), exist_ok=True)

        saved = 0
        if self._full_history_on_disk is not None:
            saved_path, count, size = self._full_history_on_disk
            if (saved_path == path and 0 < count <= len(entries)
                    and os.path.exists(path) and os.path.getsize(path) == size):
                saved = count
        if saved and saved == len(entries):
            return

        # The same text as json.dump(entries, indent=2).
        body = ",\n  ".join(
            json.dumps(entry, indent=2).replace("\n", "\n  ") for entry in entries[saved:]
        )
        closing = "\n]".replace("\n", os.linesep).encode("utf-8")
        if saved:
            text = ",\n  " + body
        else:
            text = "[\n  " + body if entries else "["
        data = text.replace("\n", os.linesep).encode("utf-8")
        with open(path, "r+b" if saved else "wb") as f:
            if saved:
                f.seek(-len(closing), os.SEEK_END)
            f.write(data + (closing if entries else b"]"))
            self._full_history_on_disk = (path, len(entries), f.tell())
