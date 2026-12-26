"""Time-lapse plan of a build film: which states are shown, and which part of the build each shot covers.

The default film shows every operation for a moment while the camera circles the machine. For a machine of
some thousand operations that takes hours to render and the interesting place is always far away. A time-lapse
shows only every n-th state ("jump") and cuts between a few fixed viewpoints that glide slowly from the top down.
This module has no Blender dependency, so that the plan can be tested.
"""
from __future__ import annotations

import numpy as np

CAMERA_OPERATIONS = {"place_camera", "remove_camera"}


def shown_steps(history: list[dict], jumps: int) -> list[int]:
    """1-based numbers of the operations whose result is shown: evenly spread, always with the first and the last."""
    building = [i for i, item in enumerate(history, 1) if item["op"] not in CAMERA_OPERATIONS]
    if jumps < 2:
        raise ValueError("A time-lapse needs at least two states.")
    picks = np.unique(np.round(np.linspace(0, len(building) - 1, min(jumps, len(building)))).astype(int))
    chosen = [building[i] for i in picks]
    if chosen[-1] != len(history):
        chosen[-1] = len(history)
    return chosen


def split_shots(places: np.ndarray, shots: int, shortest: float = .06) -> list[int]:
    """Cut the build where the work moves on to another place.

    places: one row per jump, the mean position of the blocks it adds (no NaN). Returns the first jump of each shot.
    The cuts minimise the spread of the places inside the shots (optimal one-dimensional segmentation).
    """
    places = np.asarray(places, float)
    n = len(places)
    shots = max(1, min(shots, n))
    least = max(1, min(int(round(shortest * n)), n // shots))
    total = np.vstack([np.zeros(places.shape[1]), np.cumsum(places, 0)])
    square = np.concatenate([[0.], np.cumsum((places ** 2).sum(1))])

    def spread(a, b):  # sum of squared distances to the mean of rows a..b-1, for an array of starts a
        count = b - a
        return square[b] - square[a] - ((total[b] - total[a]) ** 2).sum(-1) / count

    best = np.full((shots + 1, n + 1), np.inf)
    origin = np.zeros((shots + 1, n + 1), int)
    best[0, 0] = 0
    for k in range(1, shots + 1):
        for b in range(k * least, n + 1):
            starts = np.arange((k - 1) * least, b - least + 1)
            cost = best[k - 1, starts] + spread(starts, b)
            i = int(np.argmin(cost))
            best[k, b], origin[k, b] = cost[i], starts[i]
    cuts, b = [], n
    for k in range(shots, 0, -1):
        b = int(origin[k, b])
        cuts.append(b)
    return cuts[::-1]


def jump_frames(cuts: list[int], jumps: int, frames_per_shot: int) -> list[int]:
    """1-based film frame at which each jump appears. Every shot has the same length, whatever it has to show."""
    result = []
    for shot, first in enumerate(cuts):
        last = cuts[shot + 1] if shot + 1 < len(cuts) else jumps
        for j in range(first, last):
            result.append(1 + shot * frames_per_shot + (j - first) * frames_per_shot // (last - first))
    return result
