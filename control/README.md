# BuildArena Control

This directory is the public Python interface for running and controlling
Besiege machines with BuildArena ToolKit 2.0.9.

## Requirements

**First complete the [game and MOD prerequisites](../README.md#before-setup-complete-the-prerequisites),
then pass [one-command setup](../README.md#one-command-setup), then run examples.**
You need an installed licensed Steam copy of Besiege, both DLC (The Splintered
Sea and The Broken Beyond), and the downloaded BuildArena ToolKit Workshop item
3795335349. Setup must finish successfully with `.local/setup-report.json`
recording `status=passed`; `uv sync` alone does not prepare the game.

- Python 3.12+ and `uv`
- Besiege with the verified BuildArena ToolKit 2.0.9 Release enabled
- `BESIEGE_DATA_PATH` set to `Besiege_Data` on Windows and Linux, or to
  `Besiege.app/Contents` on macOS
- A channel catalog produced or verified by `scripts/setup.ps1` (Windows) or
  `scripts/setup.sh` (macOS and Linux), placed at
  `blocks/block_channel_catalog.json` or passed with `--catalog`

Install dependencies from the repository root. Windows PowerShell:

```powershell
uv sync
```

macOS and Linux:

```bash
uv sync
```

Run commands from this directory. Windows PowerShell:

```powershell
cd control
uv run python -m besiege_cli --help
```

macOS and Linux:

```bash
cd control
uv run python -m besiege_cli --help
```

## Complete machine examples

Each directory below contains one `machine.json` MCP operation history and
Python code only. After setup passes, run from the repository root, one example
at a time. The PowerShell block is the Windows form; macOS and Linux run the
same commands in a terminal:

```powershell
uv run python control/examples/rocket_orbit_return/run.py
uv run python control/examples/transforming_car_aerobatics/run.py
uv run python control/examples/shuttle_booster_recovery/run.py
uv run python control/examples/starship_flight14/run.py
uv run python control/examples/starship_flight16/run.py
```

The tasks are rocket orbit-and-return, transforming-car aerial aerobatics,
shuttle flight with twin-booster recovery, a Starship Flight 14 replica
(hot staging, booster return, orbit, payload deploy, and ship recovery), and a Starship Flight 16 replica
(tower catch of both stages, booster transfer by crane and transporter, and 24 satellites that line up in a train). The common implementation is
[`run_example.py`](./run_example.py); setup invokes its rocket preparation and
launch functions as well. Existing experimental folders and old recording
packages remain available separately.

Append `--edit-before-start --camera-bsg MyCameraMachine` to preload and wait for
camera placement. Save As `MyCameraMachine`, then type `yes`. On later runs,
use only `--camera-bsg MyCameraMachine`. A history rebuild uses stable GUIDs,
so camera saves remain reusable for the same history. Start with a new camera
save for these reorganized examples; older frozen-package saves use other GUIDs.

Rebuilding shows a tqdm progress bar. There is no countdown or recording reminder;
the default tail time is 20 simulation seconds. `--prepare-only` rebuilds without touching the game;
`--run-dir PATH` selects a new/empty output folder within Git-ignored datacache. The normal output location is
`datacache/manual_cases/`, which retains this workstation's D-drive junction.
No BSG, runtime JSON, telemetry, report, or video is generated in example folders.
No CLI screen recording or camera follow is enabled.

An example's `mission.py` holds its `ENVIRONMENT` and `CLEAR_PREFIX`. Two more settings are optional:

- `SPAWN_Y`: the spawn height the machine was saved with. Without it the runner works out a height that leaves a small gap below the lowest block.
- `START_ATTEMPTS`: how often the simulation may be started. The runner starts again only when the controller wrote
  `failed_start.json` (`{"reason": "..."}`) into the run directory; the files of that start are kept in `failed_start_<n>/`.
  Any other failure ends the run at once.

The shuttle's geometry comes entirely from its MCP history. Its final native
hinge limits and blade flips are applied during preparation; hardware roles and
measured servo calibration are rebound by Build ID to the rebuilt GUIDs. The
calibration constants live in Python code, not additional source JSON files.

## Run a controller

### Film a run with the machine's own cameras

Cameras placed with the `place_camera` build tool are saved in the BSG, with their
names. `inspect-machine` lists them. A Python controller switches by name:

```python
client.switch_camera("chase")   # client.cameras lists the names
client.switch_camera(None)      # back to the free view
```

The switch leaves control channels and sliders as they are, and asking for the
camera that is already on does nothing, so it can sit inside a control loop. In a
timeline, add camera events next to the control events:

```json
{"time": 0, "camera": "chase"},
{"time": 6.5, "camera": "side"},
{"time": 12, "camera": null}
```

Switches in a timeline are at least 0.2 s apart. A switch at time 0 is not delayed
by `--pre-controller-hold`. The view stays on the last camera after the controller
ends. Do not press camera keys by hand or combine this with `--camera-follow`: the
script would lose track of which camera is on.

The controller sees the machine without its cameras, exactly as described below for
`--camera-bsg`, so adding cameras does not change how a controller behaves. Cameras
added by hand can be switched too; without a stored name they are `camera_1`,
`camera_2`... in BSG order.

On macOS `--record` films the part of the main display where the game window was when
recording started. Keep the game in front: another window on top of it is filmed too.

### Add cameras before starting physics

Use `run --edit-before-start --camera-bsg MyCameraMachine` to load the source
machine in build mode and wait for terminal confirmation. Add Camera Blocks in
Besiege, **Save As** `MyCameraMachine`, return to the same terminal, and type
`yes`. A bare name resolves to `Besiege_Data/SavedMachines/MyCameraMachine.bsg`;
an explicit BSG path is also accepted. If that variant already exists, it is
preloaded for incremental camera edits; save it again before confirming.

The runner snapshots the saved BSG, prepares fresh run IDs and bindings, then
loads that prepared camera variant and starts normally. It does not reload the
camera-free original. No controller timeout or physics hold runs during the
editing wait. `cancel`, EOF, or Ctrl+C cancels the wait without starting physics.
Missing, unchanged, incomplete, or invalid saves keep the prompt open.

To reuse cameras without another editing pause, pass only `--camera-bsg`:

```powershell
uv run python -m besiege_cli run --bsg machine.bsg --controller controller.py --edit-before-start --camera-bsg MyCameraMachine
uv run python -m besiege_cli run --bsg machine.bsg --controller controller.py --camera-bsg MyCameraMachine
```

Keep original block GUIDs, order, transforms and existing saved settings intact;
append only Camera Blocks (id 58). Source files are never written by the CLI.
All numeric saved fields allow absolute differences strictly below `1e-3`
in their respective units, with no relative tolerance. Equivalent rotations
and connector recentering are also recognized; identity, order and nonnumeric
settings remain checked.
Euler endpoint rotations are converted to normalized quaternion components
and compared with that same tolerance (including equivalent q/-q), avoiding
false changes from Unity's float32 Euler conversion near gimbal lock.
Live telemetry defaults to the original GUIDs so camera targets cannot bias
controllers that average all samples; explicit `--track-*` selections still take
precedence. Offline telemetry remains full-machine. `camera_edit.json` and
`input_manifest.json` record the baseline, camera source hashes and added GUIDs.
Camera Blocks (id 58) are not ordinary control channels: `send_channels` and
`send_keys` cannot reach them, only `switch_camera` and timeline camera events can.
All other blocks retain strict channel validation. Without such a switch the CLI
does not activate camera keys. Screen recording remains opt-in.
For camera variants, the controller's `BUILDARENA_MACHINE_BSG` points to
`controller_machine.bsg`, a hardware description excluding Camera Blocks.
The game still loads the full prepared BSG including cameras. This preserves
strict hardware-list assertions in frozen controllers; both paths and hashes
are recorded in the camera receipt and input manifest.
The managed SDK view subtracts the fixed manual-camera count from
`alive_block_count` to match that hardware description; raw BAT4 and offline
telemetry are unchanged. Original block loss still trips count guards; camera
loss conservatively trips them as well. The offset is recorded in the receipt.
Before publishing the subscription and starting simulation, the CLI waits for
the orchestrator's active `run_id` to acknowledge the newly written manifest.
The installed ToolKit polls manifests periodically; writing the file alone is
not an acknowledgement. Missing acknowledgement stops startup on timeout.

Live Python controller (orbit mission):

```powershell
uv run python -m besiege_cli run `
  --bsg machine.bsg `
  --controller examples\reusable_heavy_launcher_orbit.py `
  --sandbox "LONE ORB" `
  --telemetry-hz 10
```

Timeline controller (`buildarena.control_timeline.v2`):

```json
{
  "schema": "buildarena.control_timeline.v2",
  "events": [
    {"time": 0.5, "block": 1, "channel": "ThrustKey", "value": 1.0}
  ]
}
```

```powershell
uv run python -m besiege_cli run `
  --bsg machine.bsg `
  --controller timeline.json `
  --sandbox "BARREN EXPANSE"
```

The CLI validates the machine and controller before launch, binds every run to
a unique run ID, and writes outputs under `datacache/runs/`.

## Useful commands

```powershell
uv run python -m besiege_cli inspect-machine --bsg machine.bsg
uv run python -m besiege_cli configure-telemetry --bsg machine.bsg --all-targets
uv run python -m besiege_cli convert-recording --help
uv run python -m telemetry merge-telemetry --help
```

Build history is the authoritative record of construction; `.bsg` is its export.
`inspect-machine` replays the paired history to describe the structure and uses
the BSG for saved control addressing. Pairing checks order, count, type and name;
it does not prove that an externally edited BSG still matches the history.
Re-export from history if the files diverged.

Reports start with an overview, then build structure, controls, warnings and
optional details. Build IDs identify authoring objects. SDK/timeline examples
explicitly label their BSG-index selectors; those are not build IDs or runtime
action indices. `--verbose` adds full captions, faces, saved fields, export GUIDs
and KeyList bindings. `--out` exports a channel map, not the text report.
Positions and directions reuse the builder's `Vector.coordinates`,
`Orientation.caption`, block descriptors and spin descriptions: East/West,
North/South, Up/Down and compass angles. No quaternion decoding is needed to
read a block's orientation.

Channel names are the catalog semantic names
(`ThrustKey`, `LeftKey`) used by `send_channels`. Slider names are the
authored `MSlider.Key` values in `blocks/control_descriptors/`
(`fthrust`, `speed`) used by `send_sliders`. Block names have no aliases:
prefab strings such as `ReactionSteeringBlock` are dump metadata and must
not be used to select blocks. Control channels accept only their canonical
name, explicit descriptor aliases, and `keylist_<index>` position addresses.
Names are case-sensitive; `leftKey` on a hinge and `LeftKey` on a reaction
wheel are distinct per-block contracts.

## Control name binding

[`keylist_bindings.py`](../blocks/control_descriptors/keylist_bindings.py)
declares verified KeyList positions explicitly. Description order and keyboard
remapping cannot change these addresses. Descriptions without verified slots
are not exposed as controls. Catalog generation and loading reject missing,
extra, duplicate, or conflicting declared slots; re-probe the installed game
and update the declaration if its layout changes.

Each CLI run writes `control_bindings.json` in its run directory and passes
`BUILDARENA_CONTROL_BINDINGS` to the controller. `ControllerClient.from_environment()`
joins this run-bound mapping to `block_table.json` by GUID, local block index,
and KeyList index. The game-published action index remains authoritative.
Missing channels, conflicting runtime names, stale run IDs, and unsupported
binding versions fail before the controller sends actions. `client.channels`
then exposes the same canonical names as `inspect-machine` and timeline commands.

For a standalone SDK client, pass `bindings_path=...` with a binding file
generated for that run. Without it, the SDK exposes only runtime-published
names and position addresses; it cannot reconstruct block types from the
current v4 block table. BSG/catalog files are not runtime address sources.

## Initialize a controller before physics

For machines that cannot stand without feedback during Python startup, use
`run --controller-prestart --pre-controller-hold 0`. This opt-in mode starts
the Python subprocess before simulation and requires a readiness handshake.
Timeline controllers and nonzero pre-controller holds are rejected.

Finish imports/model initialization, create and arm the SDK client, then
atomically write the following object to the path in
`BUILDARENA_CONTROLLER_READY` (only set in prestart mode):

```python
ready_path = os.environ.get("BUILDARENA_CONTROLLER_READY")
if ready_path:
    atomic_write_json(Path(ready_path), {
        "schema": "buildarena.controller_ready.v1",
        "run_id": os.environ["BUILDARENA_RUN_ID"],
    })
frame = client.wait_until_running(timeout=60)
channels = client.load_block_table()
```

Use `atomic_write_json` from `controller_sdk.protocol`. Runtime block tables
are available after simulation starts; do not wait for them before the
handshake. The runner checks the run ID and schema, waits at most 15 seconds
for readiness within the controller timeout, and terminates the subprocess
if readiness or simulation startup fails. This removes process initialization
from the uncontrolled physics interval; it does not guarantee real-time
telemetry delivery or a stable gait.

## Telemetry contention and deadlines

`read_sample(timeout=0.05)` and `read_bulk_batch(timeout=0.05)` return a
consistent commit or raise `SnapshotUnavailableError` for transient publication
contention. They retain marker/buffer/sequence validation and use bounded
backoff. A marker or buffer caught mid-rewrite (empty, or not yet decodable)
is retried within the read budget; an empty file at the deadline is reported as
`SnapshotUnavailableError`, while data that still does not decode at the
deadline raises the codec error itself. Permanent I/O errors fail immediately.
A changed marker is checked before decoding an abandoned buffer; it is not
evidence that the current committed frame is corrupt.

`next_sample`, `next_bulk_batch`, `wait_until_running`, and `wait_until_applied`
retry contention within their own overall deadline. Controllers should use
these waiting APIs instead of matching error strings or stacking fresh
timeouts. Old frames are never returned as new samples. A controller must
handle prolonged telemetry loss according to its own control policy.

`client.telemetry_read_stats` exposes retries, unavailable read windows, last
and maximum read durations, and `receipt_age_seconds` since receiving a distinct
frame. This age measures local freshness, not game-to-controller latency.
`close()` sends an empty action snapshot, waits for acknowledgement through
transient contention, and always disarms in `finally`. A failed acknowledgement
still raises after disarming; it must not be reported as confirmed game release.

One-command setup is `scripts/setup.ps1`. It requires the published Workshop
item [BuildArena ToolKit](https://steamcommunity.com/sharedfiles/filedetails/?id=3795335349).

Legacy protocol v3 files, split-mod IDs, ToolKit 1.x metadata, and
`tracker.*` keys are rejected explicitly. No compatibility fallback is used.


## Reading telemetry and control values

Keep these sources separate:

- Build configuration: authored settings reconstructed from history.
- Export configuration: fields saved in the BSG; not a live measurement.
- Catalog metadata: channel descriptions and slider ranges/defaults. Unknown
  entries remain unknown; a default is not the saved or effective value.
- Runtime metadata: the loaded block table, including available slider ranges
  and `initial_value` when published. Initial values are not continuous readings.
- Control request: values sent by the controller. `sequence_applied` reports
  protocol application; it does not establish physical success.
- Telemetry observation: valid values in a received frame. A command target or
  a catalog description cannot substitute for a missing observation.

Frame identity and availability:

- `sequence`: telemetry publication sequence; a repeated frame is not a new sample.
- `episode`: simulation episode identity. Keep histories and derivatives separate
  across episode changes.
- `simulation_time`: simulation time in seconds, not wall-clock time.
- `field_mask` / `machine_field_mask`: included target/machine fields. Inclusion
  does not guarantee that every target has a valid reading.
- `valid` and optional `*_valid` flags: check before using values; invalid storage
  values must not be interpreted as measured zero.
- `receipt_age_seconds`: local elapsed time since receipt of a distinct frame;
  not game-to-controller latency. The caller defines acceptable staleness.

Target fields are `position`, `rotation`, `velocity`, `angular_velocity`,
`fuel`, `fire`, `steam`, `ice`, `health` and `buoyancy`. Machine fields are
`machine_integrity` and `alive_block_count`. The `full` profile enables all;
`position-only` enables position alone. Optional resource/condition fields have
field-specific validity flags. The codec defines record layout, not physical
calibration: do not infer SI units, physical joint limits or applicability from
field names. Where the installed producer's contract does not establish units
or reference frames, those semantics are unknown.

Telemetry arrays retain the producer's format. The builder's compass renderer
operates on authoring vectors; do not feed telemetry arrays into it without an
established frame/component-order conversion. No conversion or new physical
observation is introduced by this presentation change.
