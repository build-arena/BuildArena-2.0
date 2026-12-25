# Starship Flight 16 replica: tower catch, booster transfer and a train of 24 satellites

## One-command run

First complete the [game and MOD prerequisites](../../../README.md#before-setup-complete-the-prerequisites),
then pass [one-command setup](../../../README.md#one-command-setup)
(`.local/setup-report.json`: `status=passed`). Only then run this from the repository
root in PowerShell, with no other example running:

```powershell
uv run python control/examples/starship_flight16/run.py
```

This command rebuilds the machine from `machine.json` (4,964 MCP operations, about 10 to 20 minutes), launches Besiege, and
runs the complete automatic controller. Generated machines, logs, and telemetry are saved under `datacache/manual_cases/`.

Append `--edit-before-start` to place cameras before the mission, or `--prepare-only` to rebuild without starting the
simulation. See the [root README](../../../README.md#run-the-automatic-machine-examples) for camera and recording instructions.

## Overview

Starship Flight 16 flew on 2026-12-21 from Starbase Pad 2 with Super Heavy **B23** and Ship **S43**. The booster came back
to the launch tower and was caught by its arms 6 min 29 s after liftoff, then lowered and taken away so that the same tower
could catch the ship later. The ship reached a circular orbit with one more burn and released 24 Starlink V3 satellites, three
of them with cameras.

This example flies that sequence on **LONE ORB** with one machine of 1,165 blocks: the stack, the launch tower with its two
catch arms, and a transporter. One controller flies the booster, the ship, the satellites and the tower at the same time. The
ship stays in orbit; its own return is not part of the example. Time is compressed: the catch comes about a minute after
liftoff, and the whole mission takes about 5 minutes of simulation.

Distances are in game units (one unit is about 2 m at the 1:2 scale of the stack). The tuned numbers belong to this simulation,
not to the real vehicle.

One recorded flight:

| T+ (s) | Event |
| ---: | --- |
| 0 | Liftoff, 33 engines |
| 13 | Main engine cutoff |
| 13 | Hot staging |
| 17 | Boostback burn |
| 34 | Landing burn |
| 37 | Ship engine cutoff |
| 52 | Booster caught by the tower arms |
| 52 | Ship in circular orbit |
| 64 | First three satellites released |
| 136 | Booster stands on the transporter, transporter leaves |
| 166 | All 24 satellites released, wings open |
| 179 | Arms ready for the ship |
| 220 | 24 satellites on one orbit at equal distances |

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
  layout, four flaps on the leeward side, and a payload bay with a slot door. 35 large panels over the steel on the windward
  side and eight on the flaps stand for the heat shield; the thousands of small tiles of the real ship would be too heavy.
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
  just before it touches, the hoist waits above the stand while the arms turn and the transporter moves under it. Turning the arms
  when the foot already sits in the locks bends the tower instead.
- **Brace every column joint up to the load.** The hoist hangs from the last two column pieces. In one of four flights the bare
  joint below them opened while the booster hung on the ropes, and the whole crane head came down. Braces across every joint up
  to the crown carry the bending moment now, and two long rear stays on each side hold the upper tower back like the stays of a crane.
- **A winch must not answer to the sway of its own tower.** The load bounces on the ropes at about 1 Hz and sways with the tower in
  4 to 6 s. Left alone, both die out within about 6 s. Winches that corrected every movement kept the sway going until joints opened.
  The hoist now stands still while it waits, measures over 8 s and makes up the error once.
- **Know where an arm ends.** To centre the open arms on the booster, the controller once turned the north arm to 95 degrees. The arm
  meets the tower columns at 86 degrees, and it levered its own guide rail off. The arm now stops at 83.5 degrees, and the transporter
  steers harder onto its line, so that less centring is needed.
- **Leave the load some air.** Fully closed arms left only 0.1 to 0.3 beside the steel skin. A swaying booster touched them, lost one plate
  and then a dozen more. The arms now stay 2 degrees open while they carry; the pins still lie on the whole width of the rails.
- **Open arms must stand in the middle of the booster.** The pins lie anywhere across the wide rails. If the booster stands close to one
  arm, the end stop of that arm holds its pin when the transporter pulls away, and the booster falls over.
- **Heavy arms on hinges swing at about 1 Hz.** A stiff servo amplifies this until an arm breaks off. The arms move by feed
  forward and are trimmed on the slow average of the error.
- **A slot kept by thrust can hide a wrong orbit.** With the bus facing the planet a satellite can only push up and down, and that is
  enough to stay in its slot, but it cannot change the angular momentum. An error of 0.15 in speed stayed unseen, and 20 s after the
  controller ended the spacing had grown from 10 to between 6 and 15. Each satellite now turns once into the direction of flight,
  burns this error away and turns back. The reported block velocity is that of the centre of mass; correcting it once more was wrong.
- **Rotation is damped, even in orbit.** The spin of a free satellite falls by about 3 percent per second. A satellite that faces the planet has
  to turn once per orbit, so it needs its thrusters for the attitude all the time.
- **Unload the scene before the machine is loaded again.** When this machine was loaded into a scene that had already held one,
  8 of 9 starts ended with a `NullReferenceException` in every physics step (`FuelBlockBehaviour.CheckFuelLines`). The game
  then stops updating all later blocks: ropes do not hold and engines do not burn. With the scene unloaded first it did not happen
  in seven starts in a row, so the runner uses `--reload-sandbox` for this example.
- **The tower should stand at the height it was saved with.** With the feet 0.028 inside the ground, 4 of 8 starts ended with a burst fuel
  barrel or open joints; at the saved height it was 1 of 8. The sample is small, so this is a tendency and not a proof.
- **Cameras need a size of at least 0.12.** A smaller camera block does not reach the block it sits on and stays behind.

## Evidence and limitations

- Measured with this machine and the final tower control: in eight of eight flights that left the pad the booster was caught,
  turned, set down on the transporter (0.07 to 0.32 beside the middle of the stand), driven away, and the arms went back to the
  ready position. No block was lost. Three of these flights were made with the one-command runner.
- With the final satellite control (three flights) all 24 satellites were on station 206 to 221 s after liftoff. At the end of the
  controller they were 9.97 to 10.06 apart (planned: 10), their heights differed by less than 0.1 at an altitude of 677 to 689, and
  the bus normals pointed up within 0.5 degrees. About 20 s after the controller let go the spacing was still 9.90 to 10.23; before
  the last change it was 6.3 to 14.7. The attitude does need control: after 20 s without it a bus is about 30 degrees off.
- The same machine with earlier versions of the tower control completed one transfer out of three. In one flight the north
  arm levered its guide rail off and the booster got stuck at the drive-out, in the other the arms scraped plates off the booster.
- Earlier builds failed in other ways: 8 of 46 starts collapsed until the decoupler joints were corrected, towers broke under the
  hanging booster, and once the booster fell over at the drive-out. The tower is the most delicate part; if it is damaged, the ship
  and the satellites still finish their flight.
- The tower stands on the ground by its weight; it is not anchored.
- The ship quick-disconnect arm of the real tower is left out.
- The stack still sways a little when the simulation starts. If it leans too far at the planned ignition time, the controller
  waits for it to settle. A start that cannot fly (the stack leans, the hoist ropes do not hold, the engines do not burn) is reported
  within a few seconds, and `run_example.py` starts the simulation again, up to three times. The files of a failed start are kept in
  `failed_start_<n>/`.
- The full telemetry of 1,165 blocks needs about 17 GB of memory and a few minutes of writing after the flight.
- Wing, flap and heat shield panels are flat blocks; the shape is a close replica in outline, not in every detail.
