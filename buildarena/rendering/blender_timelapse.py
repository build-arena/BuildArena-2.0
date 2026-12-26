"""Camera direction of a time-lapse (runs inside Blender, called by blender_scene.py).

Every shot looks from one fixed side at the part of the machine that grows in it, and glides slowly past the
work: it follows the general trend of the building height, and goes from the top down where there is none. The last shot pulls back until the finished machine is in the picture.
"""
from __future__ import annotations

import math

import bpy
from mathutils import Vector
import numpy as np

from timelapse import glide, jump_frames, split_shots

LENS = 40


def boxes(groups):
    result = {}
    for guid, objects in groups.items():
        corners = np.array([obj.matrix_world @ Vector(c) for obj in objects for c in obj.bound_box], float)
        result[guid] = (corners.min(0), corners.max(0))
    return result


def work_places(steps, box):
    """Mean position of the blocks each jump adds and keeps; jumps that only remove or change blocks take the place of their neighbours."""
    final, current = set(steps[-1]["active"]), set()
    places = np.full((len(steps), 3), np.nan)
    for j, step in enumerate(steps):
        active = set(step["active"])
        added = [g for g in active - current if g in final]
        if added:
            places[j] = np.mean([(box[g][0] + box[g][1]) / 2 for g in added], 0)
        current = active
    known = ~np.isnan(places[:, 0])
    index = np.arange(len(steps))
    for axis in range(3):
        places[:, axis] = np.interp(index, index[known], places[known, axis])
    return places


def clearest_side(low, high, standing, box, previous):
    """Azimuth from which the fewest standing blocks hide the work; the side changes from shot to shot."""
    middle, reach = (low + high) / 2, max(high[0] - low[0], high[1] - low[1]) / 2
    centers = np.array([(box[g][0] + box[g][1]) / 2 for g in standing]) if standing else np.zeros((0, 3))
    best = None
    for degrees in range(-180, 180, 15):
        angle = math.radians(degrees)
        view, side = np.array([math.cos(angle), math.sin(angle)]), np.array([-math.sin(angle), math.cos(angle)])
        away = (centers[:, :2] - middle[:2]) @ view
        hides = (away > reach * .6) & (abs((centers[:, :2] - middle[:2]) @ side) < reach + .5) \
            & (centers[:, 2] > low[2] - 1) & (centers[:, 2] < high[2] + 1)
        cost = float(hides.sum()) / max(1, len(centers)) * 8
        if previous is not None:
            turn = abs((angle - previous + math.pi) % (2 * math.pi) - math.pi)
            cost += .5 * max(0., 1 - turn / math.radians(50)) + .25 * max(0., turn / math.radians(110) - 1)
        cost += .1 * abs(math.sin(2 * angle)) * -1  # a view across the corner shows two sides
        if best is None or cost < best[0]:
            best = (cost, angle)
    return best[1]


def backdrop(scene):
    """The camera looks above the edge of the floor now: a dark wall that continues it, without changing the ambient light."""
    tree = scene.world.node_tree
    ambient = next(n for n in tree.nodes if n.type == "BACKGROUND")
    output = next(n for n in tree.nodes if n.type == "OUTPUT_WORLD")
    ray, mix = tree.nodes.new("ShaderNodeLightPath"), tree.nodes.new("ShaderNodeMixShader")
    wall, where = tree.nodes.new("ShaderNodeBackground"), tree.nodes.new("ShaderNodeTexCoord")
    split, ramp = tree.nodes.new("ShaderNodeSeparateXYZ"), tree.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[0].color = 0., (.0200, .0260, .0378, 1)
    ramp.color_ramp.elements[1].position, ramp.color_ramp.elements[1].color = .55, (.0060, .0080, .0135, 1)
    tree.links.new(where.outputs["Generated"], split.inputs[0])
    tree.links.new(split.outputs["Z"], ramp.inputs[0])
    tree.links.new(ramp.outputs[0], wall.inputs[0])
    tree.links.new(ray.outputs["Is Camera Ray"], mix.inputs[0])
    tree.links.new(ambient.outputs[0], mix.inputs[1])
    tree.links.new(wall.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], output.inputs[0])


def direct(scene, camera, groups, timeline, config):
    """Key the camera of every shot. Returns the film frame of each jump and a report of the shots."""
    steps, plan = timeline["steps"], timeline["timelapse"]
    box = boxes(groups)
    final = set(steps[-1]["active"])
    places = work_places(steps, box)
    if plan.get("cuts"):
        cuts = [0] + [next(i for i, step in enumerate(steps) if step["step"] >= c) for c in plan["cuts"]]
    else:
        cuts = split_shots(places, plan["shots"])
    length = plan["shot_frames"]
    frames = jump_frames(cuts, len(steps), length)
    camera.data.lens = LENS
    across = 18 / LENS                                                  # tangent of half the horizontal field of view
    upright = across * config["height"] / config["width"]
    ground = min(b[0][2] for b in box.values())
    camera.parent = None
    camera.constraints.clear()
    camera.rotation_mode = "QUATERNION"
    report, side, last_turn = [], None, None

    def key(frame, focus, distance, azimuth, elevation, mode="LINEAR"):
        nonlocal last_turn
        position = np.asarray(focus) + distance * np.array([
            math.cos(elevation) * math.cos(azimuth), math.cos(elevation) * math.sin(azimuth), math.sin(elevation)])
        position[2] = max(position[2], ground + .4)
        turn = (Vector(focus) - Vector(position)).to_track_quat("-Z", "Y")
        if last_turn is not None and turn.dot(last_turn) < 0:
            turn.negate()
        last_turn = turn
        camera.location, camera.rotation_quaternion = Vector(position), turn
        for path in ("location", "rotation_quaternion"):
            camera.keyframe_insert(path, frame=frame)

    for shot, first in enumerate(cuts):
        end = cuts[shot + 1] if shot + 1 < len(cuts) else len(steps)
        before = set(steps[first - 1]["active"]) if first else set()
        work = [g for g in set(steps[end - 1]["active"]) - before if g in final] or list(steps[end - 1]["active"])
        lows, highs = np.array([box[g][0] for g in work]), np.array([box[g][1] for g in work])
        low, high = np.percentile(lows, 4, axis=0), np.percentile(highs, 96, axis=0)
        side = clearest_side(low, high, [g for g in before if g in final], box, side)
        middle, size = (low + high) / 2, high - low
        width = max(abs(size[0] * math.sin(side)) + abs(size[1] * math.cos(side)), 2.)
        depth = abs(size[0] * math.cos(side)) + abs(size[1] * math.sin(side))
        tall = max(size[2], 1.5)
        view = max(tall * (.55 if tall > width * 1.5 else .8 if tall > width * .8 else 1.05), width * 1.12 * upright / across)
        distance = view / 2 / upright + depth / 2
        from_z, to_z = glide(places[first:end, 2], low[2], high[2], view)
        rising = to_z > from_z
        start, stop = np.array([middle[0], middle[1], from_z]), np.array([middle[0], middle[1], to_z])
        a, b = 1 + shot * length, (shot + 1) * length
        samples = max(2, length // 15)
        for i in range(samples + 1):
            u = i / samples
            key(a + (b - a) * u, start * (1 - u) + stop * u, distance, side + math.radians(8) * (u - .5),
                math.radians((7 + 9 * u) if rising else (16 - 9 * u)))
        report.append({"first_frame": a, "first_step": steps[first]["step"], "last_step": steps[end - 1]["step"],
                       "azimuth": round(math.degrees(side), 1), "view_height": round(float(view), 2), "direction": "up" if rising else "down"})
    # the reveal: from the upper part of the machine down and back until all of it is in the picture
    build_end = len(cuts) * length
    lows, highs = np.array([box[g][0] for g in final]), np.array([box[g][1] for g in final])
    low, high = lows.min(0), highs.max(0)
    middle, size = (low + high) / 2, high - low
    side = clearest_side(low, high, [], box, side)
    width = abs(size[0] * math.sin(side)) + abs(size[1] * math.cos(side))
    depth = abs(size[0] * math.cos(side)) + abs(size[1] * math.sin(side))
    full = max(size[2] * 1.16, width * 1.12 * upright / across)
    hero = timeline["hero_frames"] + timeline["tail_frames"]
    samples = max(2, hero // 10)
    for i in range(samples + 1):
        u = i / samples
        s = min(1., u * 1.12)
        s = s * s * (3 - 2 * s)
        view = full * (.45 + .55 * s)
        focus = middle + [0, 0, (size[2] - view * .86) / 2 * (1 - s)]
        key(build_end + 1 + (hero - 1) * u, focus, view / 2 / upright + depth / 2, side + math.radians(14) * (u - .5),
            math.radians(12 - 6 * s))
    cut_frames = {1 + shot * length for shot in range(len(cuts) + 1)}
    for curve in fcurves(camera):
        for point in curve.keyframe_points:
            point.interpolation = "BEZIER"
            point.handle_left_type = point.handle_right_type = "AUTO_CLAMPED"
        for a, b in zip(curve.keyframe_points, curve.keyframe_points[1:]):
            if b.co[0] in cut_frames:                                   # a cut, not a flight from shot to shot
                a.interpolation = "CONSTANT"
    farthest = max(size) * 30
    camera.data.clip_start, camera.data.clip_end = .2, farthest
    backdrop(scene)
    return frames, report


def fcurves(datablock):
    """The curves of an object; Blender 5 keeps them in the channel bag of an action slot."""
    action, slot = datablock.animation_data.action, datablock.animation_data.action_slot
    if hasattr(action, "fcurves"):
        return list(action.fcurves)
    return [curve for layer in action.layers for strip in layer.strips for curve in strip.channelbag(slot).fcurves]
