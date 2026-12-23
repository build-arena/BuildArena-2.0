"""Describe and draw what a machine's cameras see, without starting the game.

A small software renderer: real block meshes and textures from the game's own
skin folder when it is available, collision shapes otherwise. It shows the
machine as built, on a flat ground; in-game light, terrain and motion differ.
"""
from __future__ import annotations

import functools
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .collider_loader import load_dump
from .paths import get_besiege_data_path

if TYPE_CHECKING:
    from .build import Block, Machine
    from .camera import Camera

NEAR = 0.3   # the game's near plane for block cameras
SUPERSAMPLE = 2
_SUN = np.array([0.45, 0.80, -0.40]) / np.linalg.norm([0.45, 0.80, -0.40])
_CHUNK = 4_000_000


@dataclass
class View:
    """One rendered image and the description of what is in it."""

    camera: "Camera"
    image: Image.Image
    text: str


# --- Meshes ------------------------------------------------------------------

def _matrix(wxyz: list[float]) -> np.ndarray:
    import quaternion
    return quaternion.as_rotation_matrix(quaternion.quaternion(*wxyz).normalized())


def _read_obj(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Triangles (n, 3, 3) and their texture coordinates (n, 3, 2), in Unity axes."""
    points, coords, corners = [], [], []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "v":
            points.append([float(v) for v in parts[1:4]])
        elif parts[0] == "vt":
            coords.append([float(v) for v in parts[1:3]])
        elif parts[0] == "f":
            face = []
            for item in parts[1:]:
                ids = (item.split("/") + [""])[:2]
                v = int(ids[0])
                t = int(ids[1]) if ids[1] else 0
                face.append((v - 1 if v > 0 else len(points) + v, t - 1 if t > 0 else len(coords) + t if t else -1))
            corners += [(face[0], face[i], face[i + 1]) for i in range(1, len(face) - 1)]
    points = np.asarray(points, dtype=float).reshape(-1, 3)
    coords = np.asarray(coords + [[0.0, 0.0]], dtype=float)
    corners = np.asarray(corners, dtype=int).reshape(-1, 3, 2)
    # Unity mirrors x on import and reverses the corner order to match.
    corners = corners[:, ::-1]
    return points[corners[..., 0]] * [-1.0, 1.0, 1.0], coords[corners[..., 1]]


@functools.lru_cache(maxsize=None)
def _skin_mesh(block_id: int):
    """(triangles in block axes, uv, texture) from the game files, or None."""
    entry = load_dump().get(block_id)
    if not entry:
        return None
    try:
        folder = get_besiege_data_path() / "Skins" / "Template" / str(entry.get("name", ""))
    except (RuntimeError, FileNotFoundError):
        return None
    meshes = sorted(folder.glob("*.obj")) if folder.is_dir() else []
    textures = sorted(folder.glob("*.png")) if meshes else []
    visual = next((v for v in entry.get("visuals", [])
                   if v.get("has_renderer") and v.get("in_vis_hierarchy") and v.get("object_name") == "Vis"), None)
    if len(meshes) != 1 or not textures or visual is None:
        return None
    triangles, uv = _read_obj(meshes[0])
    if not len(triangles):
        return None
    triangles = triangles * visual["local_scale"] @ _matrix(visual["local_rotation"]).T + visual["local_position"]
    with Image.open(textures[0]) as image:
        texture = np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0
    return triangles, uv, texture


def _block_mesh(block: "Block"):
    """World triangles, uv and texture; collision shape in plain colour as a fallback."""
    mesh = None if block.type == "connection" else _skin_mesh(int(block.id))
    if mesh is not None:
        triangles, uv, texture = mesh
        geo = block.geo
        return (triangles * geo.scale.virtual) @ geo.rotation.rot_mat.T + geo.position.virtual, uv, texture
    outline = block.outline
    if outline is None or not len(outline.faces):
        return None
    triangles = np.asarray(outline.triangles, dtype=float)
    colour = (0.35, 0.37, 0.40) if block.type == "connection" else (0.62, 0.50, 0.38)
    return triangles, np.zeros((len(triangles), 3, 2)), np.full((1, 1, 3), colour, dtype=np.float32)


# --- Drawing -----------------------------------------------------------------

def _clip_near(points: np.ndarray, uv: np.ndarray, owner: np.ndarray):
    """Cut camera-space triangles at the near plane."""
    inside = points[..., 2] > NEAR
    count = inside.sum(axis=1)
    keep = count == 3
    out_p, out_t, out_o = [points[keep]], [uv[keep]], [owner[keep]]
    for wanted in (1, 2):
        rows = np.nonzero(count == wanted)[0]
        if not len(rows):
            continue
        # Turn each triangle so that its odd corner comes first
        odd = np.argmax(inside[rows] if wanted == 1 else ~inside[rows], axis=1)
        order = (odd[:, None] + np.arange(3)) % 3
        p = np.take_along_axis(points[rows], order[..., None], axis=1)
        t = np.take_along_axis(uv[rows], order[..., None], axis=1)
        mix = ((NEAR - p[:, :1, 2]) / (p[:, 1:, 2] - p[:, :1, 2]))[..., None]
        cut_p = p[:, :1] + mix * (p[:, 1:] - p[:, :1])
        cut_t = t[:, :1] + mix * (t[:, 1:] - t[:, :1])
        if wanted == 1:
            parts = [(np.stack([p[:, 0], cut_p[:, 0], cut_p[:, 1]], 1), np.stack([t[:, 0], cut_t[:, 0], cut_t[:, 1]], 1))]
        else:
            parts = [
                (np.stack([cut_p[:, 0], p[:, 1], p[:, 2]], 1), np.stack([cut_t[:, 0], t[:, 1], t[:, 2]], 1)),
                (np.stack([cut_p[:, 0], p[:, 2], cut_p[:, 1]], 1), np.stack([cut_t[:, 0], t[:, 2], cut_t[:, 1]], 1)),
            ]
        for part_p, part_t in parts:
            out_p.append(part_p)
            out_t.append(part_t)
            out_o.append(owner[rows])
    return np.concatenate(out_p), np.concatenate(out_t), np.concatenate(out_o)


def _edge(a, b, x, y):
    return (b[..., 0] - a[..., 0]) * (y - a[..., 1]) - (b[..., 1] - a[..., 1]) * (x - a[..., 0])


def _nearest_triangles(screen: np.ndarray, inverse_depth: np.ndarray, width: int, height: int):
    """Index of the front triangle at every pixel (-1 for none) and its 1/depth."""
    front = np.full(width * height, -1, dtype=np.int64)
    closest = np.zeros(width * height)
    low = np.ceil(screen.min(axis=1) - 0.5).astype(np.int64).clip(0)
    high = np.floor(screen.max(axis=1) - 0.5).astype(np.int64)
    high = np.minimum(high, [width - 1, height - 1])
    size = (high - low + 1).clip(0)
    area = _edge(screen[:, 0], screen[:, 1], screen[:, 2, 0], screen[:, 2, 1])
    todo = np.nonzero((size.prod(axis=1) > 0) & (np.abs(area) > 1e-9))[0]
    # Rows of pixels, so that one huge triangle can be split over several chunks
    rows_of = np.repeat(todo, size[todo, 1])
    first = np.repeat(np.cumsum(size[todo, 1]) - size[todo, 1], size[todo, 1])
    row = low[rows_of, 1] + np.arange(len(rows_of)) - first
    ends = np.cumsum(size[rows_of, 0])
    start = 0
    while start < len(rows_of):
        base = ends[start - 1] if start else 0
        stop = max(start + 1, int(np.searchsorted(ends, base + _CHUNK, side="right")))
        lengths = size[rows_of[start:stop], 0]
        tri = np.repeat(rows_of[start:stop], lengths)
        x = low[tri, 0] + np.arange(len(tri)) - np.repeat(np.cumsum(lengths) - lengths, lengths)
        y = np.repeat(row[start:stop], lengths)
        a, b, c = screen[tri, 0], screen[tri, 1], screen[tri, 2]
        px, py = x + 0.5, y + 0.5
        wa, wb = _edge(b, c, px, py) / area[tri], _edge(c, a, px, py) / area[tri]
        wc = 1.0 - wa - wb
        hit = (wa >= 0) & (wb >= 0) & (wc >= 0)
        tri, pixel = tri[hit], (y * width + x)[hit]
        depth = (wa[hit] * inverse_depth[tri, 0] + wb[hit] * inverse_depth[tri, 1] + wc[hit] * inverse_depth[tri, 2])
        order = np.argsort(depth, kind="stable")   # the nearest is written last
        tri, pixel, depth = tri[order], pixel[order], depth[order]
        nearer = depth > closest[pixel]
        front[pixel[nearer]], closest[pixel[nearer]] = tri[nearer], depth[nearer]
        start = stop
    return front, closest


def _background(position, view, slope_x, slope_y, ground: float) -> np.ndarray:
    """Sky and a flat ground with a 5-unit grid, brighter every 25 units."""
    height, width = slope_x.shape
    rays = slope_x[..., None] * view[:, 0] + slope_y[..., None] * view[:, 1] + view[:, 2]
    rays /= np.linalg.norm(rays, axis=-1, keepdims=True)
    sky = np.clip(rays[..., 1], 0.0, 1.0)[..., None]
    image = (1.0 - sky) * [0.66, 0.76, 0.82] + sky * [0.27, 0.42, 0.58]
    drop = position[1] - ground
    down = rays[..., 1] * math.copysign(1.0, drop) < -1e-4
    reach = np.where(down, abs(drop) / np.maximum(np.abs(rays[..., 1]), 1e-4), 0.0)
    where = position + rays * reach[..., None]
    colour = np.broadcast_to(np.array([0.42, 0.50, 0.50]), image.shape).copy()
    pixel = reach * 2.0 / height * np.abs(slope_y).max() / np.maximum(np.abs(rays[..., 1]), 0.05)
    for spacing, strength in ((5.0, 0.10), (25.0, 0.22)):
        near_line = np.minimum(*(np.abs((where[..., axis] + spacing / 2) % spacing - spacing / 2) for axis in (0, 2)))
        line = np.clip(1.5 - near_line / np.maximum(pixel, 0.03), 0.0, 1.0) * np.clip(1.5 - 4.0 * pixel / spacing, 0.0, 1.0)
        colour += strength * line[..., None]
    haze = np.clip(reach / 400.0, 0.0, 1.0)[..., None]
    colour = (1.0 - haze) * colour + haze * [0.66, 0.76, 0.82]
    return np.where(down[..., None], colour, image)


def _scene(machine: "Machine"):
    keys, meshes = [], []
    for key, block in machine.blocks.items():
        mesh = _block_mesh(block)
        if mesh is not None:
            keys.append(key)
            meshes.append(mesh)
    owner = np.repeat(np.arange(len(meshes)), [len(mesh[0]) for mesh in meshes])
    return keys, [mesh[2] for mesh in meshes], np.concatenate([mesh[0] for mesh in meshes]), \
        np.concatenate([mesh[1] for mesh in meshes]), owner


@dataclass
class _Trace:
    """What every pixel of a camera hits first."""

    position: np.ndarray
    view: np.ndarray            # columns right, up, forward
    half: float                 # tangent of half the vertical field of view
    width: int
    height: int
    owner: np.ndarray           # block index per pixel, -1 for none
    inverse_depth: np.ndarray   # per pixel
    hit: np.ndarray             # pixels that hit a block, then per such pixel:
    texel: np.ndarray           # texture coordinate
    normal: np.ndarray          # unit surface normal

    def grid(self) -> np.ndarray:
        return self.owner.reshape(self.height, self.width)


def _pixel_slopes(half: float, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    return np.meshgrid(
        ((np.arange(width) + 0.5) / width * 2 - 1) * half * width / height,
        (1 - (np.arange(height) + 0.5) / height * 2) * half)


def _to_screen(points: np.ndarray, half: float, width: int, height: int) -> np.ndarray:
    depth = points[..., 2]
    return np.stack([
        (points[..., 0] / depth / (half * width / height) + 1) / 2 * width,
        (1 - points[..., 1] / depth / half) / 2 * height], axis=-1)


def _trace(machine, scene, camera, width: int, height: int) -> _Trace:
    _, _, world, uv, owner = scene
    position, view = camera.pose(machine.blocks[camera.block_id])
    half = math.tan(math.radians(camera.vertical_fov) / 2.0)
    normal = np.cross(world[:, 1] - world[:, 0], world[:, 2] - world[:, 0])
    # Like the game, skip faces that point away: a camera inside a block sees out.
    facing = np.nonzero(np.einsum("ij,ij->i", normal, position - world[:, 0]) > 0)[0]
    points, coords, source = _clip_near((world[facing] - position) @ view, uv[facing], facing)
    screen = _to_screen(points, half, width, height)
    front, closest = _nearest_triangles(screen, 1.0 / points[..., 2], width, height)
    hit = np.nonzero(front >= 0)[0]
    tri = front[hit]
    px, py = hit % width + 0.5, hit // width + 0.5
    a, b, c = screen[tri, 0], screen[tri, 1], screen[tri, 2]
    weight = np.stack([_edge(b, c, px, py), _edge(c, a, px, py), _edge(a, b, px, py)], axis=1)
    weight = weight / weight.sum(axis=1, keepdims=True) / points[tri, :, 2] / closest[hit][:, None]
    pixel_owner = np.full(width * height, -1)
    pixel_owner[hit] = owner[source[tri]]
    hit_normal = normal[source[tri]]
    return _Trace(
        position, view, half, width, height, pixel_owner, closest, hit,
        texel=np.einsum("ij,ijk->ik", weight, coords[tri]),
        normal=hit_normal / np.maximum(np.linalg.norm(hit_normal, axis=1, keepdims=True), 1e-12))


def _ground(machine: "Machine") -> float:
    # The machine is spawned just above the ground, so its ground sits below the lowest point.
    return -machine.compute_spawn_height()


def render_views(machine: "Machine", cameras: Iterable["Camera"], *, width: int = 960, height: int = 540) -> list[View]:
    """Render each camera at the build pose."""
    scene, ground = _scene(machine), _ground(machine)
    return [View(camera, _paint(scene, _trace(machine, scene, camera, width * SUPERSAMPLE, height * SUPERSAMPLE), ground),
                 _describe(machine, scene, camera, ground)) for camera in cameras]


def _paint(scene, trace: _Trace, ground: float) -> Image.Image:
    textures = scene[1]
    slopes = _pixel_slopes(trace.half, trace.width, trace.height)
    image = _background(trace.position, trace.view, *slopes, ground).reshape(-1, 3)
    blocks = trace.owner[trace.hit]
    light = 0.42 + 0.72 * np.clip(trace.normal @ _SUN, 0.0, 1.0)
    for index in np.unique(blocks):
        chosen = blocks == index
        texture = textures[index]
        rows, columns = texture.shape[:2]
        u = np.floor(trace.texel[chosen, 0] % 1.0 * columns).astype(int) % columns
        v = np.floor((1.0 - trace.texel[chosen, 1] % 1.0) * rows).astype(int) % rows
        image[trace.hit[chosen]] = np.clip(texture[v, u] * light[chosen, None], 0.0, 1.0)
    pixels = Image.fromarray((np.clip(image, 0, 1).reshape(trace.height, trace.width, 3) * 255).astype(np.uint8))
    return pixels.resize((trace.width // SUPERSAMPLE, trace.height // SUPERSAMPLE), Image.Resampling.BOX)


# --- In words ----------------------------------------------------------------

_TEXT_SIZE = (480, 270)   # enough to tell what is in front of what
_LISTED = 12


def describe_views(machine: "Machine", cameras: Iterable["Camera"]) -> list[str]:
    """What each camera sees at the build pose, in words."""
    scene, ground = _scene(machine), _ground(machine)
    return [_describe(machine, scene, camera, ground) for camera in cameras]


def _box(mask: np.ndarray) -> tuple[float, float, float, float]:
    """Left, top, right, bottom of the set pixels, as shares of the image."""
    columns, rows = np.nonzero(mask.any(axis=0))[0], np.nonzero(mask.any(axis=1))[0]
    height, width = mask.shape
    return columns[0] / width, rows[0] / height, (columns[-1] + 1) / width, (rows[-1] + 1) / height


def _span(box) -> str:
    left, top, right, bottom = box
    return f"x {left:.0%}-{right:.0%}, y {top:.0%}-{bottom:.0%}"


def _sides(points: np.ndarray, half: float, aspect: float) -> list[str]:
    """Image edges that camera-space points lie beyond."""
    x, y, z = points.T
    beyond = (("left", -x > half * aspect * z), ("right", x > half * aspect * z), ("top", y > half * z), ("bottom", -y > half * z))
    return [side for side, over in beyond if over.any()]


def _where_outside(points: np.ndarray, half: float, aspect: float) -> str:
    if (points[:, 2] <= NEAR).all():
        return "behind the camera"
    x, y, z = points.mean(axis=0)
    if z <= NEAR:
        return "beside the camera"
    over = {"right": x / (half * aspect * z), "left": -x / (half * aspect * z), "above": y / (half * z), "below": -y / (half * z)}
    return "past the " + {"right": "right edge", "left": "left edge", "above": "top edge", "below": "bottom edge"}[max(over, key=over.get)]


def _names(machine, keys: list[str]) -> str:
    """'Wheel 3, 4; Log 7', short even for a machine of hundreds of blocks."""
    groups: dict[str, list[str]] = {}
    for key in keys:
        groups.setdefault(machine.blocks[key].name, []).append(key)
    return "; ".join(
        f"{name} {', '.join(ids[:8])}" + (f" and {len(ids) - 8} more" if len(ids) > 8 else "") for name, ids in groups.items())


def _frame_all(machine, camera: "Camera", world: np.ndarray, aspect: float) -> "Camera | None":
    """The same viewing direction with distance, pan and tilt that center the whole machine at 90% of the image."""
    block, half = machine.blocks[camera.block_id], math.tan(math.radians(camera.vertical_fov) / 2.0)
    corners, roll = world.reshape(-1, 3), math.radians(camera.roll)
    distance, pan, tilt = max(camera.setting("distance"), 1.0), 0.0, 0.0
    for _ in range(40):
        trial = replace(camera, distance=distance, pan=pan, tilt=tilt)
        position, view = trial.pose(block)
        x, y, z = ((corners - position) @ view).T
        if z.min() <= NEAR:
            distance *= 1.5
        else:
            x, y = x / z, y / z
            size = max(np.ptp(x) / aspect, np.ptp(y)) / 2.0 / half
            right, up = (x.max() + x.min()) / 2, (y.max() + y.min()) / 2
            if abs(size - 0.9) < 0.005 and max(abs(right), abs(up)) < 0.005 * half:
                return replace(camera, distance=round(distance, 1), pan=round(pan, 1), tilt=round(tilt, 1))
            distance *= size / 0.9
            pan += math.degrees(math.atan(right * math.cos(roll) + up * math.sin(roll)))
            tilt += math.degrees(math.atan(up * math.cos(roll) - right * math.sin(roll)))
        if not 0.1 <= distance <= 200.0 or max(abs(pan), abs(tilt)) > 90.0:
            return None
    return None


def _describe(machine, scene, camera, ground: float) -> str:
    keys, _, world, _, owner = scene
    width, height = _TEXT_SIZE
    aspect = width / height
    trace = _trace(machine, scene, camera, width, height)
    grid, half = trace.grid(), trace.half
    points = (world - trace.position) @ trace.view
    reach = camera.setting("distance")
    lines = [f"View of {camera.name} as built, in image shares: x from the left edge, y from the top."]
    if camera.mode != "first_person":
        lines.append(f"At the mount point, {reach:g} units away, the image is {2 * half * aspect * reach:.1f} units wide and {2 * half * reach:.1f} high.")

    machine_area = int((grid >= 0).sum())
    front, barely, hidden, outside, cuts = [], [], [], {}, set()
    for index, key in enumerate(keys):
        mine = owner == index
        corners = points[mine].reshape(-1, 3)
        seen = grid == index
        # The silhouette this block would have with nothing in front of it
        clipped, _, _ = _clip_near(points[mine], np.zeros((int(mine.sum()), 3, 2)), np.zeros(int(mine.sum()), dtype=int))
        alone = np.zeros(width * height, dtype=bool)
        if len(clipped):
            alone = _nearest_triangles(_to_screen(clipped, half, width, height), 1.0 / clipped[..., 2], width, height)[0] >= 0
        alone = alone.reshape(height, width)
        blockers = [keys[i] for i in _most_common(grid[alone & ~seen & (grid >= 0)])]
        if seen.any():
            note = []
            lost = 1.0 - seen.sum() / max(int((alone | seen).sum()), 1)
            if lost >= 0.1 and blockers:
                note.append(f"{lost:.0%} hidden behind {_names(machine, blockers[:2])}")
            # Measured on the part in front of the camera, not on corners behind it
            cut = _sides(clipped.reshape(-1, 3), half, aspect)
            if cut:
                note.append(f"cut by the {' and '.join(cut)} edge")
            depth = 1.0 / float(np.median(trace.inverse_depth.reshape(height, width)[seen]))
            (barely if lost >= 0.95 or seen.sum() < 0.005 * machine_area else front).append((
                int(seen.sum()), key, f"{_span(_box(seen))}, {depth:.1f} units away" + "".join(f", {n}" for n in note)))
        elif alone.any() and blockers:
            hidden.append((key, blockers[0]))
        elif alone.any() or not _sides(corners, half, aspect):
            hidden.append((key, None))   # only its inside faces the camera, or smaller than a pixel
        else:
            outside.setdefault(_where_outside(corners, half, aspect), []).append(key)
        if len(clipped):
            cuts.update(_sides(clipped.reshape(-1, 3), half, aspect))

    if front or barely:
        covered = grid >= 0
        cut = [side for side in ("left", "right", "top", "bottom") if side in cuts]
        lines.append(f"The machine fills {covered.mean():.0%} of the image, {_span(_box(covered))}; "
                     + (f"it goes beyond the {', '.join(cut)} edge." if cut else "all of it is inside the frame."))
        front.sort(key=lambda item: -item[0])
        lines.append(f"In front ({len(front)} of {len(machine.blocks)} blocks clearly visible), largest first:")
        shown = [row for i, row in enumerate(front) if i < _LISTED or row[1] == camera.block_id]
        for count, key, text in shown:
            mark = " (camera is mounted here)" if key == camera.block_id else ""
            share = count / covered.size
            lines.append(f"  {key} {machine.blocks[key].name}{mark}: {share:.{1 if share >= 0.01 else 2}%} of the image, {text}")
        listed = {row[1] for row in shown}
        rest = [row[1] for row in front if row[1] not in listed]
        if rest:
            lines.append(f"  Smaller: {_names(machine, rest)}")
        if barely:
            lines.append(f"Barely visible, almost entirely covered or tiny: {_names(machine, [row[1] for row in barely])}")
        count, key, _ = max(front + barely)
        if count / covered.size > 0.5:
            lines.append(f"{key} {machine.blocks[key].name} alone takes more than half of the image and blocks the view.")
    else:
        lines.append("No part of the machine can be seen.")
    behind: dict = {}
    for key, blocker in hidden:
        behind.setdefault(blocker, []).append(key)
    if len(behind) > 5:   # a big machine: which blocks matters more than what hides each one
        lines.append(f"In the view but hidden by other blocks: {_names(machine, [key for key, _ in hidden])}")
        behind = {}
    for blocker, group in behind.items():
        lines.append("In the view but hidden" + (f", mostly behind {blocker} {machine.blocks[blocker].name}" if blocker else "")
                     + f": {_names(machine, group)}")
    for where, group in outside.items():
        lines.append(f"Out of the frame, {where}: {_names(machine, group)}")
    if camera.block_id not in {row[1] for row in front + barely}:
        lines.append(f"The camera's own block, {camera.block_id} {machine.blocks[camera.block_id].name}, cannot be seen.")

    slope_x, slope_y = _pixel_slopes(half, width, height)
    down = (slope_x * trace.view[1, 0] + slope_y * trace.view[1, 1] + trace.view[1, 2]) < 0
    floor = float((down & (grid < 0)).mean())
    sky = float((~down & (grid < 0)).mean())
    lines.append(f"Behind the machine: ground {floor:.0%}, sky {sky:.0%} of the image.")
    if trace.position[1] < ground:
        lines.append(f"The camera is {ground - trace.position[1]:.1f} units below the ground, and the game keeps cameras above it, so its view will differ. Aim more downward or shorten the distance.")

    if camera.mode != "first_person":
        fit = _frame_all(machine, camera, world, aspect)
        if fit is not None and (abs(fit.distance / reach - 1) > 0.05 or abs(fit.pan - camera.pan) > 1 or abs(fit.tilt - camera.tilt) > 1):
            lines.append(f"To center the whole machine at 90% of the image from this direction: distance={fit.distance:g}, pan={fit.pan:g}, tilt={fit.tilt:g}.")
    return "\n".join(lines)


def _most_common(values: np.ndarray) -> list[int]:
    found, counts = np.unique(values, return_counts=True)
    return [int(i) for i in found[np.argsort(-counts)]]


def contact_sheet(views: list[View]) -> Image.Image:
    """All views in one labelled image."""
    columns = 1 if len(views) == 1 else 2 if len(views) <= 4 else 3
    width, height = views[0].image.size
    rows = math.ceil(len(views) / columns)
    sheet = Image.new("RGB", (columns * width, rows * height), (24, 26, 30))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=max(14, height // 24))
    for index, view in enumerate(views):
        x, y = index % columns * width, index // columns * height
        sheet.paste(view.image, (x, y))
        draw.text((x + 12, y + 8), f"{view.camera.name}  ({view.camera.mode})", font=font,
                  fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
    return sheet
