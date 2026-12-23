"""Draw what a machine's cameras see, without starting the game.

A small software renderer: real block meshes and textures from the game's own
skin folder when it is available, collision shapes otherwise. It shows the
machine as built, on a flat ground; in-game light, terrain and motion differ.
"""
from __future__ import annotations

import functools
import math
from dataclasses import dataclass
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
    """One rendered image and what is in it."""

    camera: "Camera"
    image: Image.Image
    coverage: dict[str, float]          # build ID -> share of the image, visible pixels only
    bounds: tuple[float, float, float, float] | None   # left, top, right, bottom of the machine, 0..1

    def summary(self, machine: "Machine") -> str:
        name = self.camera.name
        if not self.coverage:
            return f"{name}: no part of the machine is in view. Check look, distance, pan and tilt."
        total = sum(self.coverage.values())
        left, top, right, bottom = self.bounds
        cut = [side for side, hit in (
            ("left", left <= 0.002), ("top", top <= 0.002), ("right", right >= 0.998), ("bottom", bottom >= 0.998)) if hit]
        largest = sorted(self.coverage.items(), key=lambda item: -item[1])[:6]
        return (
            f"{name}: the machine fills {total:.0%} of the image, across {left:.0%} to {right:.0%} of the width "
            f"and {top:.0%} to {bottom:.0%} of the height"
            + (f"; it reaches the {', '.join(cut)} edge" if cut else "; fully in frame")
            + f". {len(self.coverage)} of {len(machine.blocks)} blocks visible, largest: "
            + ", ".join(f"{key} {machine.blocks[key].name} {share:.1%}" for key, share in largest) + ".")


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


def render_views(machine: "Machine", cameras: Iterable["Camera"], *, width: int = 960, height: int = 540) -> list[View]:
    """Render each camera at the build pose."""
    scene = _scene(machine)
    # The machine is spawned just above the ground, so its ground sits below the lowest point.
    ground = -machine.compute_spawn_height()
    return [_render(machine, scene, camera, ground, width, height) for camera in cameras]


def _render(machine, scene, camera, ground, out_width, out_height) -> View:
    keys, textures, world, uv, owner = scene
    width, height = out_width * SUPERSAMPLE, out_height * SUPERSAMPLE
    position, view = camera.pose(machine.blocks[camera.block_id])
    half = math.tan(math.radians(camera.vertical_fov) / 2.0)
    slope_x, slope_y = np.meshgrid(
        ((np.arange(width) + 0.5) / width * 2 - 1) * half * width / height,
        (1 - (np.arange(height) + 0.5) / height * 2) * half)
    image = _background(position, view, slope_x, slope_y, ground).reshape(-1, 3)

    normal = np.cross(world[:, 1] - world[:, 0], world[:, 2] - world[:, 0])
    # Like the game, skip faces that point away: a camera inside a block sees out.
    facing = np.einsum("ij,ij->i", normal, position - world[:, 0]) > 0
    lit = normal[facing] / np.maximum(np.linalg.norm(normal[facing], axis=1, keepdims=True), 1e-12)
    source = np.arange(int(facing.sum()))
    points, coords, source = _clip_near((world[facing] - position) @ view, uv[facing], source)
    pixel_owner = np.full(width * height, -1)
    if len(points):
        inverse = 1.0 / points[..., 2]
        screen = np.stack([
            (points[..., 0] * inverse / (half * width / height) + 1) / 2 * width,
            (1 - points[..., 1] * inverse / half) / 2 * height], axis=-1)
        front, closest = _nearest_triangles(screen, inverse, width, height)
        hit = np.nonzero(front >= 0)[0]
        tri = front[hit]
        px, py = hit % width + 0.5, hit // width + 0.5
        a, b, c = screen[tri, 0], screen[tri, 1], screen[tri, 2]
        weight = np.stack([_edge(b, c, px, py), _edge(c, a, px, py), _edge(a, b, px, py)], axis=1)
        weight = weight / weight.sum(axis=1, keepdims=True) * inverse[tri] / closest[hit][:, None]
        texel = np.einsum("ij,ijk->ik", weight, coords[tri])
        blocks = owner[facing][source[tri]]
        light = 0.42 + 0.72 * np.clip(lit[source[tri]] @ _SUN, 0.0, 1.0)
        for index in np.unique(blocks):
            chosen = blocks == index
            texture = textures[index]
            rows, columns = texture.shape[:2]
            u = np.floor(texel[chosen, 0] % 1.0 * columns).astype(int) % columns
            v = np.floor((1.0 - texel[chosen, 1] % 1.0) * rows).astype(int) % rows
            image[hit[chosen]] = np.clip(texture[v, u] * light[chosen, None], 0.0, 1.0)
        pixel_owner[hit] = blocks

    pixels = Image.fromarray((np.clip(image, 0, 1).reshape(height, width, 3) * 255).astype(np.uint8))
    seen, counts = np.unique(pixel_owner[pixel_owner >= 0], return_counts=True)
    bounds = None
    if len(seen):
        covered = pixel_owner.reshape(height, width) >= 0
        columns, rows = np.nonzero(covered.any(axis=0))[0], np.nonzero(covered.any(axis=1))[0]
        bounds = (columns[0] / width, rows[0] / height, (columns[-1] + 1) / width, (rows[-1] + 1) / height)
    return View(
        camera=camera, image=pixels.resize((out_width, out_height), Image.Resampling.BOX),
        coverage={keys[i]: n / pixel_owner.size for i, n in zip(seen, counts)}, bounds=bounds)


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
