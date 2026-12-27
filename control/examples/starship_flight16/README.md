# Starship Flight 16 replica: both stages caught by the tower, and a train of 24 satellites

## One-command run

First complete the [game and MOD prerequisites](../../../README.md#before-setup-complete-the-prerequisites),
then pass [one-command setup](../../../README.md#one-command-setup)
(`.local/setup-report.json`: `status=passed`). Only then run this from the repository
root in PowerShell, with no other example running:

```powershell
uv run python control/examples/starship_flight16/run.py
```

This command rebuilds the machine from `machine.json` (6,196 MCP operations, about 10 to 20 minutes), launches Besiege, and
runs the complete automatic controller. Generated machines, logs, and telemetry are saved under `datacache/manual_cases/`.

Append `--edit-before-start` to place cameras before the mission, or `--prepare-only` to rebuild without starting the
simulation. See the [root README](../../../README.md#run-the-automatic-machine-examples) for camera and recording instructions.

## Overview

Starship Flight 16 flew on 2026-12-21 from Starbase Pad 2 with Super Heavy **B23** and Ship **S43**. The booster came back
to the launch tower and was caught by its arms 6 min 29 s after liftoff, then lowered and taken away. The ship reached a circular orbit
with one more burn and released 24 Starlink V3 satellites, three of them with cameras. About 21 and a half hours after liftoff it left the orbit,
and the emptied tower caught it as well ([timeline](https://www.starbaseevents.com/flights/16),
[report](https://spaceflightnow.com/2026/12/22/double-catch-historic-milestone-for-spacexs-revolutionary-starship-launcher/)).

This example flies that sequence on **LONE ORB** with one machine of 1,559 blocks (1,499 parts and 60 cameras, which the game also counts as blocks): the stack, the launch tower with its two
catch arms, and a transporter. One controller flies the booster, the ship, the satellites and the tower at the same time. At the end the
booster stands on the transporter 60 units away from the tower, the ship hangs on the arms, and the satellites follow each other on one orbit.
Time is compressed: the booster is caught about a minute after liftoff, and the whole mission takes about five and a half minutes of simulation.

Distances are in game units (one unit is about 2 m at the 1:2 scale of the stack). The tuned numbers belong to this simulation,
not to the real vehicle.

## Runtime and source map

`run.py` delegates to `control/run_example.py`, which rebuilds `machine.json`, applies `mission.py` (including the spawn height
the machine was saved with) and runs full telemetry at **25 Hz** on LONE ORB.

| Source | Main responsibility |
| --- | --- |
| `controller.py` | control loop, camera switching, check of the start, `flight_events.json` and `steps.jsonl` |
| `flight.py` | sequence of both stages: ascent, hot staging, boostback, booster catch, orbit insertion |
| `ship_return.py` | the way back of the ship: deorbit burn, belly-first entry, flip, landing burn, catch |
| `arc.py` | free fall and braking arc in the plane of the orbit, Newton solver for the arc |
| `tower.py` | catch arms, rope hoist, transporter, second catch |
| `deploy.py`, `dispenser.py`, `satellite.py` | payload bay door, elevator rack, release, wings, phasing, attitude |
| `rig.py`, `nav.py` | parts and rigid body state, engine and thruster allocation, attitude laws, orbit helpers |
| `mission.py` | settings of the run: environment, spawn height, number of starts |
| `parts.py` | name, build ID, mass and pose of every part, block sliders, rope geometry |
| `shots.py` | camera schedule by flight event |

## 1. Mission timeline

Events of a flight started with the command above (`flight_events.json`), in seconds after liftoff:

| T+ (s) | Event |
| ---: | --- |
| -5 | Ship umbilical arm folds up |
| -1 | Ignition, 33 engines |
| 0 | Liftoff |
| 10 | Main engine cutoff at a height of 285, hot staging |
| 15 – 21 | Boostback burn |
| 31 | Ship engine cutoff; booster landing burn |
| 32 – 37 | Insertion burn, ship in a round orbit (655 × 651) |
| 46 | First satellites released |
| 48 | Booster caught by the tower arms, 0.04 beside the planned point |
| 54 | Booster engines off |
| 58 – 131 | Transporter drives in, arms turn, booster is lowered onto it |
| 144 | All 24 satellites released |
| 148 | Transporter drives away |
| 196 | Arms open and ready for the ship |
| 209 | Booster parked, 60 from the hand-over point |
| 235 | 24 satellites on one orbit at equal distances; ship turns round |
| 259 – 263 | Deorbit burn |
| 285 | Landing flip |
| 292 | Ship landing burn |
| 316 | Ship caught by the same arms, 0.18 beside the planned point |
| 322 | Engines off, ship hangs on the arms |

## 2. The machine

Everything is built with the operations of the BuildArena MCP server; `rescale_block` makes the shapes and `place_camera` sets the
cameras. Both come from [pull request 15](https://github.com/build-arena/BuildArena-2.0/pull/15), and both are recorded in the history.

- **Super Heavy**: 33 Booster blocks in rings of 3, 10 and 20, each with the nozzle diameter and length of a sea-level Raptor. Fuel Lines
  feed the outer ring, which sits outside the reach of the tanks. Inside the steel skin (Metal Blades) sit two separate tanks as
  in the real booster: three large barrels for oxygen around a central downcomer, a common dome, and full width methane
  barrels above. Twelve long stringers run along the tanks past their seams. An open truss on top carries the ship and lets the exhaust out
  during hot staging. Three grid fins at 90/90/180 degrees; two pins below them carry the booster on the catch rails.
- **Starship**: three sea-level engines and three larger vacuum engines (different sizes by scale), the same two-tank
  layout, four flaps on the leeward side, and a payload bay with a slot door. 143 staggered tiles over the steel on
  the windward side and on the flaps form the heat shield; the thousands of small tiles of the real ship would be too heavy. The latch posts of
  the payload rack are small tanks with Fuel Lines to the main tank, like the header tanks of the real ship.
- **Catch hardware of the ship**: two pins below the forward flaps. On the real ship they sit about 39 m above the aft skirt
  ([dimensions](https://github.com/spacecraft-models/starship/blob/main/dimensions.md)), here at the same height. The heat shield faces away from the tower.
- **Nine small landing engines** are hidden in the skirt between the six visible ones. This is the one part of the ship that the real one does not have: even
  with an empty payload bay the ship weighs 1.7 times what its six engines lift in this game.
- **Payload**: 24 satellites in eight layers of three on an elevator rack with a three-joint lifting arm. A satellite is a flat
  Ballast with four Steering Thrusters, two folding wings and a camera. Its Decoupler pushes it out through the slot.
- **Tower**: four-column lattice with cladding, a counterweight, guide rails and a carriage with two arms. The arms are
  box trusses with four chords, rails for the pins and steel cladding. Six Rope Winches at the top carry the carriage, the arms and the booster, like
  a tower crane.
- **Ship umbilical arm**: a truss on the tower that reaches to the aft end of the ship. On the real pad it swings away sideways at liftoff.
  Here the ropes of the catch arms fan out on both sides of it, so it folds up between the two carriage ropes in the last four seconds
  before ignition and then lies in front of the tower.
- **Transporter**: eight wheels, a stand for the booster and ten Grabbers that lock it.

The scale is about 1:2 (one unit is two metres). Measured on the built machine, in metres of the real vehicle:

| | Flight 16 | This machine |
| --- | ---: | ---: |
| Stack height | 124.4 | 124.4 |
| Super Heavy with hot stage ring | 72.3 | 72.3 |
| Starship | 52.1 | 52.1 |
| Diameter | 9.0 | 8.9 |
| Booster engines | 33 (3 + 10 + 20) | 33 (3 + 10 + 20) |
| Ship engines | 3 sea level + 3 vacuum | 3 sea level + 3 vacuum |
| Nozzle diameter, sea level | 1.3 | 1.30 on both stages |
| Nozzle diameter, vacuum | close to 2.3 [1] | 2.30 |
| Vacuum to sea-level nozzle diameter | 1.77 | 1.77 |
| Engine length, sea level | 3.1 [2] | 3.11 on both stages |
| Engine length, vacuum | about 4.5, a third-party estimate [3] | 4.51 |
| Grid fins | 3 | 3, at 90, 90 and 180 degrees |
| Ship catch pins above the aft skirt | about 39.0 | 39.0 |
| Satellites | 24 | 24 |

SpaceX publishes no drawing of the vacuum engine. [1] is a paper of the German Aerospace Center, which takes the figure from Wikipedia
(2024) and pictures of the engine bay and finds that it fits an expansion ratio of about 100
([Herberhold et al. 2025](https://doi.org/10.1007/s12567-025-00625-8)). [2] is [Wikipedia](https://en.wikipedia.org/wiki/SpaceX_Raptor),
[3] is [BYT Engine Sims](https://esim.byt.tools/raptor/how-it-works/).

To render the build as a time-lapse film with Blender (see [rendering](../../../docs/rendering.md)):

```powershell
uv run --extra render python scripts/render_history.py control/examples/starship_flight16/machine.json --fps 60 --samples 16 --timelapse-seconds 37 --timelapse-jumps 480 --timelapse-shots 5 --hero-seconds 7 --tail-seconds 0
```

## 3. State, environment and engine allocation

**Environment model** (`rig.py`). The planet has its centre at (0, −600, 0) and a radius of 600. Gravity is min(22, GM/r²) with GM = 8,456,800.
Air density is ρ = (e^(−h/500) − e^(−1)) / (1 − e^(−1)) up to h = 500 and zero above; the drag is about 0.123·ρ·v.
An engine with slider p pushes with F₀ = 0.35·p·(600 − min((v/2p)², 450)), less 0.45·min(v, F₀) for a speed v along its thrust.

**State.** Position, speed, spin and inertia of each body are mass-weighted over its live blocks, with masses that follow the fuel readings.
The attitude is the weighted average of the parts that turn with the hull; doors, lifting arms and other parts more than 0.1 rad off are left out.

**Allocation.** The thrust of every engine comes from a bounded least-squares fit of [total thrust, pitch torque, yaw torque] about the live centre of
mass, turned into slider values with the engine model. What the engines cannot give goes to the Steering Thrusters, which have a fit of
their own. The torque law is a damped second-order response in every axis, with feed-forward of the planned turn rate; large turns are limited in rate and acceleration.

## 4. Ascent, hot staging and booster return

The stack holds its place over the pad up to a height of 60 and then leans east, up to 50 degrees at a height of 230. The pitch command is limited to
6 degrees/s and 2 degrees/s², because the engines have a short lever arm. At staging the three sea-level engines of the ship start before the latches open, and the
vacuum engines join when the ship is 5.2 away.

The booster turns with cold gas alone until the gap to the ship has grown by 40. During the **boostback burn** a predictor flies the rest of the way: free fall with drag, then a
landing burn that takes out the side speed. The burn moves the predicted landing point onto the tower, and its thrust fades over the last 200 units, so that the cut-off
happens at a small, steady thrust.

The **landing burn** starts when the sink rate reaches 0.96·√(1.1² + 2·7.6·(h − 3)), with h the height of the catch pins above the rails. It leads to a gate 17 above the rails
with 4 units/s left. From there the booster sinks between the arms, and it waits above them if it is more than 1.5 off centre or the arms are still open.

The **sideways motion** is planned anew in every step. The tilt answers slowly, so a plain position and speed loop overshoots towards the tower. The controller
computes minimum-snap paths from the present position, speed, tilt and tilt rate to rest and upright over the arms, takes the shortest one the engines can fly
(tilt and angular acceleration are limited), and flies its beginning.

When the pins rest on the rails, the engines hand the weight over to the arms within 6.5 s: a third at once, so that friction holds the pins, the rest slowly.

## 5. Orbit insertion and the satellite train

The ship climbs with a guidance law for height, climb rate and speed at cutoff, coasts to the top of its path and rounds off the orbit with all six engines. The
Steering Thrusters take out the last climb rate. The orbit of the moment in which the bay door opens is the reference for everything that follows: satellite n
belongs 30 + 10·(23 − n) ahead of the ship, and the ship itself holds its own place with a weak spring and damper.

The rack lifts one layer after the other to the slot. A satellite is released only when the rack hangs still and the one before it has left the bay. Each satellite then runs through these modes:

1. **free / unfold**: fly out through the slot with the attitude of the ship, then swing out both wings.
2. **phase**: go to the slot with two burns. The Clohessy-Wiltshire equations give the speed that leads there in the chosen time; the satellite points its bus normal along the
   needed speed change, burns, coasts, turns and brakes.
3. **trim**: turn the bus normal into the direction of flight and burn away what is left of the angular momentum error.
4. **hold**: bus normal up, long side along the track. The thrusters now push only up and down, and that is enough: a radial speed x' changes the
   speed along the track by −2ωx', so the along-track error sets the wanted radial speed.

If the angular momentum error comes back and lasts longer than 1.5 s, the satellite returns to *trim*.

## 6. Tower: catch, hoist and hand-over

`tower.py` runs a fixed sequence: `track` (arms at 14 degrees), `close`, `hold`, `drivein`, `slew`, `align`, `lower`, `open`, `driveout`, `back`, `ready`, and for the ship
`track2`, `close2`, `hold2`.

- **Arms.** Both hinges of an arm get one command. It is a limited speed profile sent as feed-forward and trimmed on the slow average of the error, because a stiff servo would drive the
  1 Hz swing of the arm.
- **Hoist.** Six Rope Winches carry the carriage and the arm tips. Rope is paid out by feed-forward, which also covers the change of rope length while the arms turn. At rest the hoist
  measures for 8 s, makes up the error once, and measures again.
- **Align and lower.** First both arm tips are brought to the same height. Then the controller looks where the booster really hangs and moves transporter and arms until both agree. It stops
  above the stand for one swing of the load and checks again before it sets the booster down.
- **Drive-out.** The arms open and turn until the booster stands in the middle between them, the Grabbers hold it, and the transporter pulls away slowly and parks.

## 7. Ship return and second catch

The ship starts home when the train stands, the bay door is shut and the tower is ready. It turns retrograde and predicts, five times a second, where a burn that starts now
would bring it down to the height of the flip. It starts the burn when this point reaches the planned one, and ends it on the prediction with the actual speed.

It enters with the heat shield ahead at 70 degrees to the airflow. The way from there to the arms is a **braking arc with four unknowns**: the moment of the flip, the tilt, the holding time and the
thrust. A damped Newton iteration (`arc.py`) finds them so that the arc ends beside the arms at the right height with the right two speeds. It is solved again four to five times a second
during the entry and the burn, with the thrust measured in flight, because a few percent more or less move the end of the arc by tens of units.

The last metres are flown as for the booster: gate, minimum-snap path, closing arms, slow hand-over of the weight. The plan also includes the lag of the
engines. The ship stays on the arms.

## 8. What the blocks showed in flight

- **A joint needs depth, not only contact.** A block joins what its end sphere touches at the start, and the simulation starts with a
  jolt. The beams of the launch table once reached only 0.015 into the legs. The planner still saw a joint, but the upper ring fell off
  at the start, the table no longer held the tower, and in two flights the tower tipped over as soon as the booster hung on it. The beams now
  reach 0.15 deep.
- **An engine needs a way to its fuel.** A Booster block burns only when it touches a tank or a Fuel Line leads to one. With full size nozzles the
  outer ring no longer reaches the tanks, so twenty Fuel Lines feed it. A Fuel Line also has a pose of its own that says nothing about the
  stage, so the controller leaves these blocks out when it averages the attitude.
- **The thrust slider of an engine ends at 2.** Eight engines at full slider lift the empty booster with only 12 percent to spare. That was
  too little to stop a sink rate at the rails: the pins went below them and the booster fell. Thirteen engines now brake and hover, and eight remain while the
  weight goes over to the rails.
- **The altitude at engine cutoff sets the time for the way back.** Cutoff at 250 instead of 284 saves fuel, but the return is then too short to brake
  sideways, and the booster flew into the tower twice.
- **A long stack breaks at its weakest seam in the first second.** Two small end joints held the seam between the common dome and the upper
  tanks, and five of nine starts failed. Long braces that pass several seams by carry the jolt now: 8 of 8 starts in a row held.
- **More weight finds the next joint.** The booster with full size engines is about a fifth heavier when it is caught. In one of four flights the joint below
  the long log of the front columns opened from 0.02 to 0.07 within two seconds and the hoist came down. With braces around that joint
  and longer ones past it, the same joint stays closed to within 0.001.
- **Thrust follows the slider about 0.3 s late.** The boostback burn used to end with a short taper, so the engines pushed on after the
  cut-off by a different amount each time. The landing point moved by up to 15, and with bad luck the booster touched the tower. The taper
  is now three times as long, the cut-off happens at a small, steady thrust, and the aim point lies further away from the tower.
- **An engine burns everything in a sphere in front of its nozzle.** The centre is 1.25 and the radius 0.45 times its length scale. The
  long vacuum engines reach the wooden posts of the hot-staging truss with it. The posts then break off seconds later and fall down
  together with the booster. The three sea-level engines therefore start first, and the vacuum engines follow when the ship is 5.2 away.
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
  to the crown carry the bending moment now, and three long rear stays on each side hold the upper tower back like the stays of a crane.
- **Keep thin plates away from the ends of braces.** The end of a brace looks for its partner in a sphere that grows with the size
  of the brace. The highest southern stay had joined the edge of a cladding plate 0.42 away instead of the column. In all ten
  measured flights the load of the caught booster pulled this plate off by 0.16 to 0.24 and the stay went slack. Nine of the ten
  still landed the booster on the transporter, in the other one the tower fell during the turn. Now the side plates end at the inner
  edge of the rear columns, and a third stay shares the load.
- **A winch must not answer to the sway of its own tower.** The load bounces on the ropes at about 1 Hz and sways with the tower in
  4 to 6 s. Left alone, both die out within about 6 s. Winches that corrected every movement kept the sway going until joints opened.
  The hoist now stands still while it waits, measures over 8 s and makes up the error once.
- **Level the arms before you measure.** A height difference of 0.1 between the arm tips moves the foot of the hanging booster by 0.5. In one flight the controller
  took this for a wrong direction and turned the arms by up to 14 degrees after it. That tore both ropes of the south arm, and nobody noticed: the booster still came
  down, but 200 s later the arm sank under the ship, which slid off and fell. The tips are now brought to the same height first, and the
  turn is limited to 6.5 degrees.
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
- **A control step can be long.** The payload lift is almost straight at the ends of its travel. When the computer was busy and a step
  took more than about 0.1 s, the height profile ran 0.001 past its goal, the inverse kinematics had no solution there, and the
  controller stopped in the middle of the deployment. The profile now ends exactly at its goal for steps of any length.
- **Armour plates weigh nothing in the telemetry.** The skin and the tiles add drag and collision boxes, but the mass and the centre of mass have to be worked out
  without them. The thrust measured in flight is about 0.945 times the value of the slider.
- **An engine loses thrust with speed.** At 60 to 80 units per second along its axis an engine pushes only about half as hard. The three sea-level engines alone were
  therefore too weak to round off the orbit: it stayed at 608 by 590, decayed, and the ship came down 180 s after liftoff. All six engines burn now.
- **Below about 600 an orbit does not last.** The insertion aims at 645 to 655, the steering thrusters take out the last climb rate, and the bay door opens only then.
- **Take the attitude from parts that do not move.** Bay door, lifting arms and a loose rack turned the average attitude by 3.5 degrees, enough to make the returning ship hover
  12 units beside the tower until its fuel was gone. Parts that differ from the reference by more than 0.1 rad are left out now; the error is 0.04 degrees.
- **Cameras need a size of at least 0.12.** A smaller camera block does not reach the block it sits on and stays behind.

## Evidence and limitations

- Measured with this machine: in the last seven complete flights in a row, four of them with filming, both stages came back to the tower,
  all 24 satellites were released and none of the 1,559 blocks was lost. At the moment of the catch the booster was 0.04 to 0.15 and the ship 0.18 to 0.35
  beside the planned point, both sinking at no more than 0.25 per second and tilted by at most 0.6 degrees. The seventh flight was started with the command above, on a freshly rebuilt machine; it is the one in the timeline.
- All 24 satellites were on station 217 to 241 s after liftoff. From 20 s later until the end of the flight, about 190 s, they stayed 9.4 to 10.6 apart in two
  longer flights (planned: 10), at an altitude of 656 and 648. The bus normals pointed up within 0.2 degrees (median); a satellite that corrects its orbit turns by up to 90 degrees for a few seconds.
- In a third flight one satellite drifted out of its slot for a while and came as close as 3.0 to its neighbour before it returned. Nothing touched.
- The machines before this one did not get that far: they lost the booster to a tipping tower, tore ropes, or reached the tower with a ship that
  could not hover. The lessons are in the list above.
- Keeping the slot takes a short turn now and then. The thrusters only push along the bus normal, so when the orbit error of a
  satellite has grown too large, it turns its normal into the direction of flight (up to 88 degrees), burns briefly and turns back. In two
  flights of the machine before this one, which stayed under control for 51 and 64 s after the last satellite was on station, this happened three times, for about 8 s
  each; the distance to the next satellite stayed between 10.00 and 10.37 and the height changed by up to 0.22.
- Earlier builds failed in other ways: 8 of 46 starts collapsed until the decoupler joints were corrected, towers broke under the
  hanging booster, and once the booster fell over at the drive-out. The tower is the most delicate part; if it is damaged, the ship
  and the satellites still finish their flight.
- The tower stands on the ground by its weight; it is not anchored.
- The umbilical arm of the ship folds up instead of swinging sideways, and it rises by 14.5 degrees towards the ship. A level arm
  would come so close to the hull that the search spheres of two skin plates could tie the ship to the tower.
- The stack still sways a little when the simulation starts. If it leans too far at the planned ignition time, the controller
  waits for it to settle. A start that cannot fly (the stack leans, the hoist ropes do not hold, the engines do not burn) is reported
  within a few seconds, and `run_example.py` starts the simulation again, up to three times. The files of a failed start are kept in
  `failed_start_<n>/`.
- The full telemetry of 1,559 blocks needs about 17 GB of memory and a few minutes of writing after the flight.
- All 39 visible engines have the diameter and length of the table. The collision box of an engine block is square, so the outer ring of the booster is slightly
  wider than the real one.
- The return is simplified. Entry heating does not exist here, the deorbit burn uses three engines (the real ship used one), and in the landing burn the vacuum engines
  and the nine hidden engines help. The ship is caught with about a quarter of its fuel left and stays on the arms; it is not set down on the launch table.
- The parked booster stays on the transporter in sight of the tower.
- Wing, flap and heat shield panels are flat blocks; the shape is a close replica in outline, not in every detail.
