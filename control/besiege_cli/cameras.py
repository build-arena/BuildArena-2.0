"""Cameras stored in a machine: their names, and switching them from a timeline.

A camera is switched on by a press of its activation key. A press of the key of
the camera that is already on returns to the free view, so the switches of a
timeline are worked out in order, from the state each one leaves behind.
"""
from __future__ import annotations

from typing import Iterable

from buildarena.camera import CAMERA_BLOCK_ID, CAMERA_NAME_KEY

from .machine import BlockInstance

PRESS_SECONDS = 0.1
MIN_SWITCH_SECONDS = 0.2


def named_cameras(blocks: Iterable[BlockInstance]) -> dict[str, BlockInstance]:
    """Cameras by name. One without a name of its own, such as a camera added by
    hand in the game, is ``camera_1``, ``camera_2``... in file order."""
    cameras = [block for block in blocks if int(block.block_id) == CAMERA_BLOCK_ID]
    result: dict[str, BlockInstance] = {}
    for number, block in enumerate(cameras, start=1):
        name = block.data.get(CAMERA_NAME_KEY, "").strip() or f"camera_{number}"
        if name in result:
            # The game copies the stored name along with a duplicated camera
            name = f"{name}_{number}"
        if name in result:
            raise ValueError(f"Two cameras are both named {name!r}.")
        result[name] = block
    return result


def cameras_are_last(blocks: list[BlockInstance]) -> bool:
    """True if leaving the cameras out keeps the index of every other block."""
    is_camera = [int(block.block_id) == CAMERA_BLOCK_ID for block in blocks]
    return any(is_camera) and is_camera == sorted(is_camera)


def is_camera_event(event: dict[str, object]) -> bool:
    return "camera" in event


def resolve_camera_events(
    events: Iterable[dict[str, object]],
    blocks: Iterable[BlockInstance],
    *,
    offset_seconds: float = 0.0,
) -> list[dict[str, object]]:
    """Turn ``{"time": t, "camera": name or None}`` into key presses.

    ``offset_seconds`` is the hold before the controller starts. A switch at
    time 0 is not delayed by it: that camera is on from the first moment.
    """
    cameras = named_cameras(blocks)
    rows: list[dict[str, object]] = []
    active: str | None = None
    previous: float | None = None
    for event in sorted(events, key=lambda item: float(item["time"])):
        name, asked = event["camera"], float(event["time"])
        if name is not None and name not in cameras:
            raise ValueError(
                f"Timeline event at time={asked} switches to unknown camera {name!r}. "
                f"Cameras on this machine: {', '.join(cameras) or 'none'}.")
        time = asked + offset_seconds if asked > 0 else 0.0
        if previous is not None and time - previous < MIN_SWITCH_SECONDS - 1e-9:
            raise ValueError(f"Camera switches must be at least {MIN_SWITCH_SECONDS} s apart (time={asked}).")
        previous = time
        if name == active:
            continue
        block = cameras[active if name is None else name]
        active = name
        for moment, value in ((time, 1.0), (time + PRESS_SECONDS, 0.0)):
            rows.append({
                "time": round(moment, 4),
                "channel_id": f"{block.guid}:keylist_0",
                "block_guid": block.guid,
                "block_id": block.block_id,
                "block_name": block.name,
                "channel": "keylist_0",
                "key": "",
                "value": value,
                "local_index": block.local_index,
                "semantic_member_kind": "",
                "keylist_index": 0,
            })
    return rows
