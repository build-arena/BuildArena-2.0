# Starship Flight 16 replica: tower catch, booster transfer and a train of 24 satellites

## One-command run

First complete the [game and MOD prerequisites](../../../README.md#before-setup-complete-the-prerequisites),
then pass [one-command setup](../../../README.md#one-command-setup)
(`.local/setup-report.json`: `status=passed`). Only then run this from the repository
root in PowerShell, with no other example running:

```powershell
uv run python control/examples/starship_flight16/run.py
```

This command rebuilds the machine from `machine.json` (4,916 MCP operations, about 15 to 20 minutes), launches Besiege, and
runs the complete automatic controller. Generated machines, logs, and telemetry are saved under `datacache/manual_cases/`.

Append `--edit-before-start` to place cameras before the mission, or `--prepare-only` to rebuild without starting the
simulation. See the [root README](../../../README.md#run-the-automatic-machine-examples) for camera and recording instructions.

## Overview

Starship Flight 16 flew on 2026-12-21 from Starbase Pad 2 with Super Heavy **B23** and Ship **S43**. The booster came back
to the launch tower and was caught by its arms 6 min 29 s after liftoff, then lowered and taken away so that the same tower
could catch the ship later. The ship reached a circular orbit with one more burn and released 24 Starlink V3 satellites, three
of them with cameras.

This example flies that sequence on **LONE ORB** with one machine of 1,141 blocks: the stack, the launch tower with its two
catch arms, and a transporter. One controller flies the booster, the ship, the satellites and the tower at the same time. The
ship stays in orbit; its own return is not part of the example. Time is compressed: the catch comes about a minute after
liftoff, and the whole mission takes about 5 minutes of simulation.

Distances are in game units (one unit is about 2 m at the 1:2 scale of the stack). The tuned numbers belong to this simulation,
not to the real vehicle.

One recorded flight:

| T+ (s) | Event |
| ---: | --- |
| 0 | Liftoff, 33 engines |
| 12 | Main engine cutoff |
| 13 | Hot staging |
| 17 | Boostback burn |
| 34 | Landing burn |
| 34 | Ship engine cutoff |
| 48 | Ship in circular orbit |
| 52 | Booster caught by the tower arms |
| 61 | First three satellites released |
| 114 | Booster stands on the transporter, transporter leaves |
| 157 | Arms ready for the ship |
| 160 | All 24 satellites released, wings open |
| 210 | 24 satellites on one orbit at equal distances |

## Runtime and source map

`run.py` delegates to `control/run_example.py`, which rebuilds `machine.json`, applies `mission.py` (including the spawn height
the machine was saved with) and runs full telemetry at **25 Hz** on LONE ORB.

| File | Content |
| --- | --- |
| `controller.py` | control loop, camera switching, `flight_events.json` and `steps.jsonl` |
| `flight.py` | sequence of both stages: ascent, hot staging, boostback, catch, orbit insertion |
| `tower.py` | catch arms, rope hoist, transporter |
| `deploy.py`, `dispenser.py`, `satellite.py` | payload bay door, elevator rack, release, wings, phasing, attitude |
| `rig.py`, `nav.py` | parts and rigid body state, engine and thruster allocation, attitude laws, orbit helpers |
| `parts.py` | name, build ID, mass and pose of every part, block sliders, rope geometry |
| `shots.py` | camera schedule by flight event |

## The machine

Everything is built with the operations of the BuildArena MCP server; `rescale_block` makes the shapes.

- **Super Heavy**: 33 Booster blocks in rings of 3, 10 and 20. Inside the steel skin (Metal Blades) sit two separate tanks as
  in the real booster: three large barrels for oxygen around a central downcomer, a common dome, and full width methane
  barrels above. An open truss on top carries the ship and lets the exhaust out during hot staging. Three grid fins at
  90/90/180 degrees; two pins below them carry the booster on the catch rails.
- **Starship**: three small sea-level engines and three larger vacuum engines (different sizes by scale), the same two-tank
  layout, four flaps on the leeward side, and a payload bay with a slot door. The black tiles of the windward side are left
  out because of their weight.
- **Payload**: 24 satellites in eight layers of three on an elevator rack with a three-joint lifting arm. A satellite is a flat
  Ballast with four Steering Thrusters, two folding wings and a camera. Its Decoupler pushes it out through the slot.
- **Tower**: four-column lattice with cladding, a counterweight, guide rails and a carriage with two arms. The arms are
  box trusses with four chords, rails for the pins and steel cladding. Six Rope Winches at the top carry the carriage, the arms and the booster, like
  a tower crane.
- **Transporter**: eight wheels, a stand for the booster and ten Grabbers that lock it.

## What the blocks showed

- **Ropes are cut by sharp blocks.** One touch of a Metal Blade snaps a rope for good, and the skin is made of blades. The arms
  therefore close only when the booster has come down far enough for the ropes to pass it.
- **A Decoupler joins only what its small trigger really touches.** Its reach is about 0.13 at this scale, and the joint faces
  of a Fuel Barrel do not cover its whole bottom. With decouplers beside those faces the ship stood on the booster without a
  joint, dropped by a few hundredths at the start, and in about one start of five the jolt broke the plates below it, which
  then hit a tank and set it off. All six decouplers now sit under a joint face, and the plates have extra braces.
- **Fuel barrels explode when a loose block hits them.** The skin therefore keeps at least 0.15 distance from the tanks.
- **Exhaust stays on after a shutdown with a zero slider.** The game does not stop the particles of an engine whose `fthrust`
  reads zero at that moment. The controller releases the key and leaves a tiny slider value.
- **Rope winches run at 0.6 u/s or more.** Slower speeds are made of pulses, and a pulse lasts at least 0.12 s, because shorter
  key presses can fall between two frames of the game.
- **Look again before setting a load down.** The hanging booster swings by up to 0.9. If its foot is beside the stand on average
  just before it touches, the hoist waits while the arms turn and the transporter moves under it.
- **Brace every column joint up to the load.** The hoist hangs from the last two column pieces. In one of four flights the bare
  joint below them opened while the booster hung on the ropes, and the whole crane head came down. Braces across every joint up
  to the crown carry the bending moment now.
- **Heavy arms on hinges swing at about 1 Hz.** A stiff servo amplifies this until an arm breaks off. The arms move by feed
  forward and are trimmed on the slow average of the error.
- **Cameras need a size of at least 0.12.** A smaller camera block does not reach the block it sits on and stays behind.

## Evidence and limitations

- Work in progress. All five recorded flights of this machine caught the booster and released the 24 satellites. Three of them
  ran long enough to reach the final formation; in the one that was measured, every satellite was within 2 units of its slot.
- The transfer of the booster is not reliable yet: in one flight the top of the tower broke, in one the booster fell over when the
  transporter left, because a catch pin was held by the end stop of an arm.
- The tower stands on the ground by its weight; it is not anchored.
- The ship quick-disconnect arm of the real tower is left out.
- The stack still sways a little when the simulation starts. If it leans too far at the planned ignition time, the controller
  waits for it to settle and otherwise reports a scrub; run the example again in that case.
