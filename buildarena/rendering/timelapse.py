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


def split_shots(places: np.ndarray, shots: int, balance: float = .15) -> list[int]:
    """Cut the build where the work moves on to another place.

    places: one row per jump, the mean position of the blocks it adds (no NaN). Returns the first jump of each shot.
    The cuts minimise the spread of the places inside the shots (optimal one-dimensional segmentation); balance is
    the price of shots that hold much more or much less than their share of the build.
    """
    places = np.asarray(places, float)
    n = len(places)
    shots = max(1, min(shots, n))
    total = np.vstack([np.zeros(places.shape[1]), np.cumsum(places, 0)])
    square = np.concatenate([[0.], np.cumsum((places ** 2).sum(1))])
    whole = max(square[n] - (total[n] ** 2).sum() / n, 1e-9)

    def price(a, b):  # relative spread of rows a..b-1 plus the balance term, for an array of starts a
        count = b - a
        spread = square[b] - square[a] - ((total[b] - total[a]) ** 2).sum(-1) / count
        return spread / whole + balance / shots * (count * shots / n - 1) ** 2

    best = np.full((shots + 1, n + 1), np.inf)
    origin = np.zeros((shots + 1, n + 1), int)
    best[0, 0] = 0
    for k in range(1, shots + 1):
        for b in range(k, n + 1):
            starts = np.arange(k - 1, b)
            cost = best[k - 1, starts] + price(starts, b)
            i = int(np.argmin(cost))
            best[k, b], origin[k, b] = cost[i], starts[i]
    cuts, b = [], n
    for k in range(shots, 0, -1):
        b = int(origin[k, b])
        cuts.append(b)
    return cuts[::-1]


def glide(heights: np.ndarray, low: float, high: float, view: float) -> tuple[float, float]:
    """Height of the picture centre at the start and at the end of a shot.

    The camera follows the general trend of the work. Where there is none it glides a little from the top down.
    """
    slope, start = np.polyfit(np.arange(len(heights)), heights, 1) if len(heights) > 2 else (0., float(np.mean(heights)))
    a, b = start, start + slope * (len(heights) - 1)
    inner_low, inner_high = low + view * .33, high - view * .33
    if inner_low > inner_high:
        inner_low = inner_high = (low + high) / 2
    a, b = float(np.clip(a, inner_low, inner_high)), float(np.clip(b, inner_low, inner_high))
    if abs(b - a) < view * .12:
        middle = (a + b) / 2
        a, b = middle + view * .06, middle - view * .06
    return a, b


def jump_frames(cuts: list[int], jumps: int, frames_per_shot: int) -> list[int]:
    """1-based film frame at which each jump appears. Every shot has the same length, whatever it has to show."""
    result = []
    for shot, first in enumerate(cuts):
        last = cuts[shot + 1] if shot + 1 < len(cuts) else jumps
        for j in range(first, last):
            result.append(1 + shot * frames_per_shot + (j - first) * frames_per_shot // (last - first))
    return result
